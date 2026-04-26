# lambda_function.py

import os
import json
import time
from pymongo import MongoClient
from openai import OpenAI # Upstage API는 OpenAI SDK와 호환됩니다.
# [제거] from langchain_upstage import UpstageGroundednessCheck

# --- 클라이언트 초기화 (Lambda 콜드 스타트 최적화) ---
MONGO_URI = os.getenv("MONGO_URI")
UPSTAGE_API_KEY = os.getenv("UPSTAGE_API_KEY")
DB_NAME = os.getenv("DB_NAME")
DOCS_COLLECTION_NAME = "evidence_documents"
CHUNKS_COLLECTION_NAME = "evidence_chunks"

try:
    mongo_client = MongoClient(MONGO_URI)
    db = mongo_client[DB_NAME]
    docs_collection = db[DOCS_COLLECTION_NAME]

    upstage_client = OpenAI(
        api_key=UPSTAGE_API_KEY,
        base_url="https://api.upstage.ai/v1"
    )
    # [제거] Langchain을 사용한 Groundedness Check 클라이언트 초기화 코드 제거
    
    print("Clients initialized successfully.")
except Exception as e:
    print(f"Error during client initialization: {e}")
    mongo_client = None

# --- 헬퍼 함수 (기존 코드와 동일) ---

def get_embedding(text, model="embedding-query"):
    """Upstage 임베딩 API를 호출하여 텍스트를 벡터로 변환합니다."""
    response = upstage_client.embeddings.create(input=[text], model=model)
    return response.data[0].embedding

def get_hybrid_search_pipeline(query_vector: list, query_text: str, params: dict):
    """MongoDB 하이브리드 검색 Aggregation Pipeline을 동적으로 생성합니다."""
    # 하이브리드 검색 파이프라인은 변경 없이 그대로 사용합니다.
    return [
        {'$search': {'index': 'default', 'compound': {'must': [{'text': {'query': query_text, 'path': 'content.html'}}], 'should': [{'compound': {'must': [{'text': {'query': query_text, 'path': 'elements.content.html', 'score': {'boost': {'value': 2.0}}}}], 'filter': [{'text': {'query': ['header', 'heading1'], 'path': 'elements.category'}}]}}]}}},
        {'$addFields': {'textScore': {'$meta': 'searchScore'}, 'searchType': 'text'}},
        {'$limit': 20}, {'$group': {'_id': None, 'docs': {'$push': '$$ROOT'}}},
        {'$unwind': {'path': '$docs', 'includeArrayIndex': 'textRank'}},
        {'$addFields': {'textRRFScore': {'$multiply': [params["text_weight"], {'$divide': [1.0, {'$add': ['$textRank', params["rrf_k"], 1]}]}]}}},
        {'$project': {'_id': '$docs._id', 'content': '$docs.content', 'elements': '$docs.elements', 'textScore': '$docs.textScore', 'textRRFScore': 1, 'searchType': '$docs.searchType'}},
        {'$unionWith': {'coll': CHUNKS_COLLECTION_NAME, 'pipeline': [{'$vectorSearch': {'index': 'vector_index', 'path': 'embedding', 'queryVector': query_vector, 'numCandidates': 100, 'limit': 50}}, {'$addFields': {'vectorScore': {'$meta': 'vectorSearchScore'}}}, {'$group': {'_id': '$parent_document_id', 'maxVectorScore': {'$max': '$vectorScore'}, 'chunks': {'$push': '$$ROOT'}}}, {'$sort': {'maxVectorScore': -1}}, {'$limit': 20}, {'$lookup': {'from': DOCS_COLLECTION_NAME, 'localField': '_id', 'foreignField': '_id', 'as': 'document'}}, {'$unwind': '$document'}, {'$group': {'_id': None, 'docs': {'$push': '$$ROOT'}}}, {'$unwind': {'path': '$docs', 'includeArrayIndex': 'vectorRank'}}, {'$addFields': {'vectorRRFScore': {'$multiply': [params["vector_weight"], {'$divide': [1.0, {'$add': ['$vectorRank', params["rrf_k"], 1]}]}]}}}, {'$project': {'_id': '$docs.document._id', 'content': '$docs.document.content', 'elements': '$docs.document.elements', 'vectorScore': '$docs.maxVectorScore', 'vectorRRFScore': 1, 'searchType': {'$literal': 'vector'}, 'relatedChunks': '$docs.chunks'}}]}},
        {'$group': {'_id': '$_id', 'docs': {'$push': '$$ROOT'}, 'textRRFScore': {'$max': {'$ifNull': ['$textRRFScore', 0]}}, 'vectorRRFScore': {'$max': {'$ifNull': ['$vectorRRFScore', 0]}}, 'searchTypes': {'$addToSet': '$searchType'}}},
        {'$addFields': {'finalScore': {'$add': ['$textRRFScore', '$vectorRRFScore']}, 'mergedDocument': {'$reduce': {'input': '$docs', 'initialValue': {}, 'in': {'$mergeObjects': ['$$value', '$$this']}}}}},
        {'$sort': {'finalScore': -1}}, {'$limit': params["final_limit"]},
        {'$replaceRoot': {'newRoot': {'$mergeObjects': ['$mergedDocument', {'finalScore': '$finalScore', 'textRRFScore': '$textRRFScore', 'vectorRRFScore': '$vectorRRFScore', 'searchTypes': '$searchTypes'}]}}},
        {'$project': {'_id': 1, 'content.html': 1, 'finalScore': 1, 'textRRFScore': 1, 'vectorRRFScore': 1, 'searchTypes': 1, 'relatedChunks': 1}}
    ]

def format_context_for_llm(docs: list) -> str:
    """검색된 MongoDB 문서들을 LLM이 이해하기 쉬운 컨텍스트 문자열로 변환합니다."""
    if not docs: return "검색된 관련 정보가 없습니다."
    context_parts = []
    for i, doc in enumerate(docs):
        if doc.get("relatedChunks"):
            chunk_contents = [chunk.get('text', '') for chunk in doc.get("relatedChunks", [])]
            content = "\n".join(chunk_contents)
        else:
            content = doc.get("content", {}).get("html", "")
        context_parts.append(f"[참고 자료 {i+1} (문서 ID: {doc.get('_id')})]\n{content}")
    return "\n\n---\n\n".join(context_parts)

def create_structured_prompt(context: str, question: str) -> list:
    """AI 분석관 '솔라리스'에게 구조화된 JSON 보고서 생성을 지시하는 시스템 및 사용자 프롬프트를 생성합니다."""
    system_prompt = """
    당신은 AI 분석관 '솔라리스(Solaris)'입니다. 당신의 임무는 제공된 '증거 자료(Context)'에 기반하여, 
    탐정님의 '수사 지시(Question)'에 대한 '수사 보고서'를 지정된 JSON 형식으로 생성하는 것입니다.
    # 임무 지침
    1. **결론 선 요약**: 보고서의 핵심 결론을 명확하고 간결하게 요약합니다.
    2. **핵심 발견 사항**: 결론을 뒷받침하는 주요 근거들을 3~5개의 핵심 항목으로 정리합니다.
    3. **증거 참조**: 답변의 모든 내용은 반드시 제공된 '증거 자료'에 명시된 문서 ID를 정확히 참조해야 합니다. ('[참고 자료 1 (문서 ID: ...)]' 형식)
    4. **엄격한 형식 준수**: 출력은 반드시 지정된 JSON 스키마를 따라야 합니다.
    """
    user_prompt = f"""
    아래 '증거 자료'를 분석하여 '수사 지시'에 대한 보고서를 JSON 형식으로 제출하십시오.
    [증거 자료]
    {context}
    [수사 지시]
    {question}
    """
    return [{"role": "system", "content": system_prompt}, {"role": "user", "content": user_prompt}]

investigation_report_schema = {
    "name": "investigation_report", "strict": True,
    "schema": {
        "type": "object",
        "properties": {
            "executive_summary": {"type": "string", "description": "수사 지시에 대한 핵심 결론을 2~3문장으로 요약합니다."},
            "key_findings": {"type": "array", "description": "결론을 뒷받침하는 핵심 발견 사항 목록입니다.", "items": {"type": "string"}},
            "evidence_references": {"type": "array", "description": "분석에 사용된 증거 자료의 문서 ID 목록입니다. ('[참고 자료 1 (문서 ID: ...)]' 형식)", "items": {"type": "string"}},
            "conclusion": {"type": "string", "description": "최종 결론 및 제언 사항을 기술합니다."}
        }, "required": ["executive_summary", "key_findings", "evidence_references", "conclusion"]
    }
}

# --- Lambda 핸들러 ---
def lambda_handler(event, context):
    try:
        query_performance = {}
        total_start_time = time.time()

        body = json.loads(event.get('body', '{}'))
        query = body.get('query')
        if not query:
            return {'statusCode': 400, 'body': json.dumps({'error': 'Query is missing'})}

        # --- 1. 쿼리 임베딩 (Embedding) ---
        embedding_start_time = time.time()
        query_vector = get_embedding(query)
        query_performance["embedding_ms"] = (time.time() - embedding_start_time) * 1000
        
        # --- 2. 문서 검색 (Retrieval) ---
        search_start_time = time.time()
        search_params = {"text_weight": 0.3, "vector_weight": 0.7, "rrf_k": 60, "final_limit": 3}
        pipeline = get_hybrid_search_pipeline(query_vector, query, search_params)
        retrieved_docs = list(docs_collection.aggregate(pipeline))
        query_performance["atlas_search_ms"] = (time.time() - search_start_time) * 1000

        # --- 3. 답변 생성 (Generation) ---
        formatted_context = format_context_for_llm(retrieved_docs)
        messages = create_structured_prompt(formatted_context, query)
        
        llm_start_time = time.time()
        chat_response = upstage_client.chat.completions.create(
            model="solar-pro",
            messages=messages,
            response_format={"type": "json_schema", "json_schema": investigation_report_schema}
        )
        query_performance["llm_generation_ms"] = (time.time() - llm_start_time) * 1000
        structured_answer = json.loads(chat_response.choices[0].message.content)

        # [제거] --- 4. 사실성 검증 (Grounding) --- 단계 전체 삭제

        query_performance["total_backend_ms"] = (time.time() - total_start_time) * 1000

        # --- 4. 최종 결과 반환 --- (주석 번호 수정)
        final_result = {
            "structured_answer": structured_answer,
            # [제거] "groundedness_check": groundedness_result,
            "retrieved_docs": retrieved_docs,
            "query_performance": query_performance
        }
        return {
            'statusCode': 200,
            'headers': {'Content-Type': 'application/json', 'Access-Control-Allow-Origin': '*'},
            'body': json.dumps(final_result, ensure_ascii=False, default=str)
        }
        
    except Exception as e:
        print(f"Error in lambda_handler: {e}")
        return {
            'statusCode': 500, 
            'headers': {'Content-Type': 'application/json', 'Access-Control-Allow-Origin': '*'},
            'body': json.dumps({'error': str(e)})
        }
