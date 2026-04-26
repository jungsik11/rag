import os
import json
import time
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from pymongo import MongoClient
from dotenv import load_dotenv
import voyageai
from langchain_ollama import ChatOllama

# 1. Load environment variables
load_dotenv()

app = FastAPI()

# Configuration from .env
MONGO_URI = os.getenv("MONGO_URI")
DB_NAME = os.getenv("DB_NAME", "detective_academy")
DOCS_COLLECTION_NAME = "evidence_documents"
CHUNKS_COLLECTION_NAME = "evidence_chunks"

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434")
OLLAMA_LLM_MODEL = os.getenv("OLLAMA_LLM_MODEL", "gpt-oss")

VOYAGE_API_KEY = os.getenv("VOYAGE_API_KEY")
VOYAGE_EMBEDDING_MODEL = os.getenv("VOYAGE_EMBEDDING_MODEL", "voyage-4-large")

# 2. Initialize Clients (Safe Initialization)
mongo_client = None
db = None
docs_collection = None
chunks_collection = None
vo = None
llm = None

try:
    if not MONGO_URI:
        raise ValueError("MONGO_URI is missing in .env")
    
    mongo_client = MongoClient(MONGO_URI)
    db = mongo_client[DB_NAME]
    docs_collection = db[DOCS_COLLECTION_NAME]
    chunks_collection = db[CHUNKS_COLLECTION_NAME]
    
    # Initialize Voyage AI Client
    if not VOYAGE_API_KEY:
        raise ValueError("VOYAGE_API_KEY is missing in .env")
        
    vo = voyageai.Client(api_key=VOYAGE_API_KEY)
    
    # Initialize Ollama LLM (Local)
    llm = ChatOllama(model=OLLAMA_LLM_MODEL, base_url=OLLAMA_URL, format="json")
    print(f"✅ Backend Clients Initialized (Ollama LLM [{OLLAMA_LLM_MODEL}] + Voyage AI Embeddings)")

except Exception as e:
    print(f"❌ Backend Initialization Error: {e}")

# --- Models ---
class QueryRequest(BaseModel):
    query: str

# --- Helper Functions ---

def get_query_embedding(text: str, retries=2):
    """Generate embedding using Voyage AI with simple retry for rate limits (3 RPM)."""
    for i in range(retries + 1):
        try:
            response = vo.embed(texts=[text], model=VOYAGE_EMBEDDING_MODEL, input_type="query")
            return response.embeddings[0]
        except Exception as e:
            if "rate limit" in str(e).lower() and i < retries:
                print(f"⚠️ Voyage AI Rate Limit hit during query. Retrying in 25s...")
                time.sleep(25)
                continue
            raise e

def get_vector_search_pipeline(query_vector: list, limit: int = 20):
    """Atlas Vector Search Pipeline (semantic)."""
    return [
        {
            "$vectorSearch": {
                "index": "vector_index", 
                "path": "embedding",
                "queryVector": query_vector,
                "numCandidates": 100,
                "limit": limit
            }
        },
        {"$addFields": {"score": {"$meta": "vectorSearchScore"}}}
    ]

def get_keyword_search_pipeline(query_text: str, limit: int = 20):
    """Atlas Search Pipeline (keyword/BM25)."""
    return [
        {
            "$search": {
                "index": "fulltext_index",
                "text": {
                    "query": query_text,
                    "path": "text"
                }
            }
        },
        {"$limit": limit},
        {"$addFields": {"score": {"$meta": "searchScore"}}}
    ]

def reciprocal_rank_fusion(vector_results, keyword_results, k=60):
    """
    Combines two ranked lists using Reciprocal Rank Fusion.
    k is a smoothing parameter (default 60).
    """
    scores = {}
    
    # Process vector results
    for rank, doc in enumerate(vector_results):
        doc_id = str(doc["_id"])
        scores[doc_id] = scores.get(doc_id, 0) + 1 / (k + rank + 1)
        
    # Process keyword results
    for rank, doc in enumerate(keyword_results):
        doc_id = str(doc["_id"])
        scores[doc_id] = scores.get(doc_id, 0) + 1 / (k + rank + 1)
    
    # Merge documents (prioritizing the ones with higher RRF score)
    all_docs = {str(d["_id"]): d for d in vector_results + keyword_results}
    sorted_ids = sorted(scores.keys(), key=lambda x: scores[x], reverse=True)
    
    final_results = []
    for doc_id in sorted_ids:
        doc = all_docs[doc_id]
        doc["rrf_score"] = scores[doc_id]
        final_results.append(doc)
        
    return final_results

def generate_report(context: str, question: str):
    """Generates a structured investigation report using Ollama (gpt-oss)."""
    system_prompt = """
    당신은 AI 분석관 '솔라리스(Solaris)'입니다. 당신의 임무는 제공된 '증거 자료(Context)'에 기반하여, 
    탐정님의 '수사 지시(Question)'에 대한 '수사 보고서'를 JSON 형식으로 생성하는 것입니다.
    # 임무 지침:
    1. 반드시 한국어로 답변하십시오.
    2. 출력은 반드시 순수 JSON 형태여야 합니다(Markdown 등 다른 형식 제외).
    3. 정확한 증거에 기반하십시오. 만약 증거가 부족하면 솔직하게 보고하십시오.
    """
    
    user_prompt = f"""
    아래 '증거 자료'를 분석하여 '수사 지시'에 대한 보고서를 JSON 형식으로 제출하십시오.
    [증거 자료]
    {context}
    [수사 지시]
    {question}
    
    [출력 형식 (JSON)]
    {{
        "executive_summary": "수사 지시에 대한 핵심 결론을 요약",
        "key_findings": ["발견 사항 1", "발견 사항 2", ...],
        "evidence_references": ["참조 문서 파일명 리스트"],
        "conclusion": "최종 결론"
    }}
    """
    
    if llm is None:
        return {
            "executive_summary": "기록 생성 실패: LLM이 초기화되지 않았습니다.",
            "key_findings": [],
            "evidence_references": [],
            "conclusion": "설정 오류"
        }

    try:
        response = llm.invoke([
            ("system", system_prompt),
            ("user", user_prompt)
        ])
        return json.loads(response.content)
    except Exception as e:
        print(f"LLM Generation Error: {e}")
        return {
            "executive_summary": f"기록 생성 중 오류 발생: {e}",
            "key_findings": [],
            "evidence_references": [],
            "conclusion": "분석 실패"
        }

@app.post("/query")
async def query_rag(request: QueryRequest):
    start_time = time.time()
    perf = {}

    # 1. Query Embedding (Voyage AI)
    t0 = time.time()
    try:
        if not vo:
            raise ValueError("Voyage AI client not initialized")
        q_vector = get_query_embedding(request.query)
        perf["embedding_ms"] = (time.time() - t0) * 1000
    except Exception as e:
        print(f"❌ Embedding Error: {e}")
        return {"error": f"Embedding failed: {e}"}

    # 2. Hybrid Retrieval (Vector + Keyword with RRF)
    t1 = time.time()
    try:
        # Run searches in parallel (effectively sequential here for simplicity)
        vector_results = list(chunks_collection.aggregate(get_vector_search_pipeline(q_vector)))
        keyword_results = list(chunks_collection.aggregate(get_keyword_search_pipeline(request.query)))
        
        # Apply Reciprocal Rank Fusion
        hybrid_results = reciprocal_rank_fusion(vector_results, keyword_results)
        
        # Take Top 5 and attach parent document info
        retrieved_chunks = hybrid_results[:5]
        for c in retrieved_chunks:
            parent = docs_collection.find_one({"_id": c["parent_document_id"]})
            c["parent_doc"] = parent if parent else {"filename": "Unknown"}

    except Exception as e:
        print(f"❌ Hybrid Search Error: {e}")
        # Fallback to simple regex if Atlas Search fails
        retrieved_chunks = list(chunks_collection.find({
            "text": {"$regex": request.query, "$options": "i"}
        }).limit(5))
        for c in retrieved_chunks:
            parent = docs_collection.find_one({"_id": c["parent_document_id"]})
            c["parent_doc"] = parent if parent else {"filename": "Unknown"}
    
    perf["atlas_search_ms"] = (time.time() - t1) * 1000

    # 3. Generation (Ollama)
    t2 = time.time()
    
    # Format context string
    context_list = []
    for c in retrieved_chunks:
        filename = c.get('parent_doc', {}).get('filename', 'Unknown')
        context_list.append(f"증거({filename}): {c['text']}")
    context_str = "\n\n".join(context_list) if context_list else "제공된 증거 자료가 없습니다."
    
    structured_answer = generate_report(context_str, request.query)
    perf["llm_generation_ms"] = (time.time() - t2) * 1000

    # Conversion of BSON ObjectId to String
    def stringify_docs(docs):
        for doc in docs:
            doc["_id"] = str(doc["_id"])
            if "parent_document_id" in doc: doc["parent_document_id"] = str(doc["parent_document_id"])
            if "parent_doc" in doc: doc["parent_doc"]["_id"] = str(doc["parent_doc"]["_id"])
        return docs

    perf["total_backend_ms"] = (time.time() - start_time) * 1000

    return {
        "structured_answer": structured_answer,
        "retrieved_docs": stringify_docs(retrieved_chunks),
        "query_performance": perf
    }

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8001)