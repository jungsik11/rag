import os
import json
import time
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from pymongo import MongoClient
from dotenv import load_dotenv
import voyageai
from langchain_ollama import ChatOllama, OllamaEmbeddings
from opensearchpy import OpenSearch
import urllib3
from sentence_transformers import CrossEncoder
from langchain_neo4j import Neo4jGraph, GraphCypherQAChain, Neo4jVector

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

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

OPENSEARCH_URL = os.getenv("OPENSEARCH_URL", "https://localhost:9200")
OPENSEARCH_USER = os.getenv("OPENSEARCH_USER", "admin")
OPENSEARCH_PASSWORD = os.getenv("OPENSEARCH_PASSWORD", "StrongPassword123!")

# 2. Initialize Clients (Safe Initialization)
mongo_client = None
db = None
docs_collection = None
chunks_collection = None
vo = None
os_client = None
local_embeddings = None
reranker = None
hyde_llm = None
report_llm = None
graph_chain = None
neo4j_vector = None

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
    
    # Initialize Ollama LLM (Local) with long timeout
    report_llm = ChatOllama(model=OLLAMA_LLM_MODEL, base_url=OLLAMA_URL, format="json", timeout=300)
    hyde_llm = ChatOllama(model=OLLAMA_LLM_MODEL, base_url=OLLAMA_URL, timeout=300)
    
    # Initialize Reranker
    print("📥 Loading Reranker model (BAAI/bge-reranker-v2-m3)...")
    reranker = CrossEncoder("BAAI/bge-reranker-v2-m3")
    
    # Initialize OpenSearch and Local Embeddings
    host = OPENSEARCH_URL.replace("https://", "").replace("http://", "").split(":")[0]
    port = int(OPENSEARCH_URL.split(":")[-1])
    os_client = OpenSearch(
        hosts=[{'host': host, 'port': port}],
        http_compress=True,
        http_auth=(OPENSEARCH_USER, OPENSEARCH_PASSWORD),
        use_ssl=True if "https" in OPENSEARCH_URL else False,
        verify_certs=False,
        ssl_assert_hostname=False,
        ssl_show_warn=False
    )
    local_embeddings = OllamaEmbeddings(model="bge-m3", base_url=OLLAMA_URL)
    # Neo4j GraphRAG disabled
    print("🕸️ Neo4j GraphRAG disabled by user request.")
    
    print(f"✅ Backend Clients Initialized (Ollama LLM [{OLLAMA_LLM_MODEL}] + Voyage AI + OpenSearch)")

except Exception as e:
    print(f"❌ Backend Initialization Error: {e}")

# --- Models ---
class QueryRequest(BaseModel):
    query: str
    db_choice: str = "mongodb"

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
    3. [경고] 반드시 주어진 '증거 자료'에 명시된 내용만 사용하십시오. 증거에 없는 내용은 절대로 지어내지 말고, 증거가 부족하면 '알 수 없음' 또는 '증거 불충분'이라고 명확히 기재하십시오.
    """
    
    user_prompt = f"""
    아래 '증거 자료'를 분석하여 '수사 지시'에 대한 보고서를 JSON 형식으로 제출하십시오.
    [증거 자료]
    {context}
    [수사 지시]
    {question}
    
    [출력 형식 (JSON)]
    {{
        "thought_process": "이 질문에 답하기 위해 어떤 증거를 참조할 것이며, 어떻게 결론을 도출할 것인지 1~2문장으로 논리적으로 서술하십시오.",
        "executive_summary": "수사 지시에 대한 핵심 결론을 요약",
        "key_findings": ["발견 사항 1", "발견 사항 2", ...],
        "evidence_references": ["참조 문서 파일명 리스트"],
        "conclusion": "최종 결론"
    }}
    """
    
    if report_llm is None:
        return {
            "executive_summary": "기록 생성 실패: LLM이 초기화되지 않았습니다.",
            "key_findings": [],
            "evidence_references": [],
            "conclusion": "설정 오류"
        }

    try:
        response = report_llm.invoke([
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

    if request.db_choice == "opensearch":
        # === OPENSEARCH LOGIC ===
        t0 = time.time()
        try:
            # 1. HyDE (Hypothetical Document Embeddings)
            print(f"🔍 Generating HyDE hypothetical document for: {request.query}")
            hyde_prompt = f"질문: {request.query}\n위 질문에 대한 가상의 핵심 답변을 한 문단으로 작성해 주세요."
            hyde_res = hyde_llm.invoke(hyde_prompt).content
            expanded_query = f"{request.query} {hyde_res}"
            
            # 2. Embedding expanded query
            q_vector = local_embeddings.embed_query(expanded_query)
            perf["embedding_ms"] = (time.time() - t0) * 1000
            
            t1 = time.time()
            # 3. Retrieve 15 candidates
            print(f"📂 Searching candidates in OpenSearch...")
            os_query = {
                "size": 15,
                "query": {
                    "hybrid": {
                        "queries": [
                            {"match": {"text": request.query}},
                            {"knn": {"embedding": {"vector": q_vector, "k": 15}}}
                        ]
                    }
                },
                "_source": ["text", "metadata"]
            }
            res = os_client.search(index="evidence_chunks", body=os_query, search_pipeline="hybrid-pipeline")
            hits = res['hits']['hits']
            
            candidates = []
            for hit in hits:
                source = hit['_source']
                candidates.append({
                    "_id": hit['_id'],
                    "text": source.get("text", ""),
                    "parent_doc": {"filename": source.get("metadata", {}).get("source", "Unknown")}
                })
            
            # 4. Re-ranking
            if candidates and reranker:
                print(f"⚖️ Re-ranking {len(candidates)} candidates...")
                pairs = [[request.query, cand["text"]] for cand in candidates]
                rerank_scores = reranker.predict(pairs)
                for idx, cand in enumerate(candidates):
                    cand["rerank_score"] = float(rerank_scores[idx])
                
                # Sort by rerank score and take top 5
                retrieved_chunks = sorted(candidates, key=lambda x: x["rerank_score"], reverse=True)[:5]
            else:
                retrieved_chunks = candidates[:5]
                
        except Exception as e:
            print(f"❌ OpenSearch Hybrid+Rerank Error: {e}")
            retrieved_chunks = []
        perf["opensearch_ms"] = (time.time() - t1) * 1000

    elif request.db_choice == "graphrag":
        # === GRAPHRAG LOGIC (DISABLED) ===
        t0 = time.time()
        retrieved_chunks = [{"text": "GraphRAG는 현재 비활성화되어 있습니다.", "parent_doc": {"filename": "System"}}]
        structured_answer = {
            "thought_process": "GraphRAG가 비활성화되어 요청을 처리할 수 없습니다.",
            "executive_summary": "GraphRAG 비활성화됨",
            "key_findings": ["사용자가 그래프 DB를 비활성화하도록 설정함"],
            "evidence_references": [],
            "conclusion": "검색 실패 (GraphRAG 비활성화)"
        }
        perf["graph_rag_ms"] = (time.time() - t0) * 1000
        return {
            "structured_answer": structured_answer,
            "retrieved_docs": retrieved_chunks,
            "query_performance": perf
        }

    else:
        # === MONGODB LOGIC (Original) ===
        t0 = time.time()
        try:
            if not vo:
                raise ValueError("Voyage AI client not initialized")
            q_vector = get_query_embedding(request.query)
            perf["embedding_ms"] = (time.time() - t0) * 1000
        except Exception as e:
            print(f"❌ Embedding Error: {e}")
            return {"error": f"Embedding failed: {e}"}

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
    
    print(f"📝 Generating structured report using {OLLAMA_LLM_MODEL}...")
    structured_answer = generate_report(context_str, request.query)
    perf["llm_generation_ms"] = (time.time() - t2) * 1000
    print(f"✅ Generation complete in {perf['llm_generation_ms']:.2f}ms")

    # Conversion of BSON ObjectId to String
    def stringify_docs(docs):
        for doc in docs:
            if "_id" in doc: doc["_id"] = str(doc["_id"])
            if "parent_document_id" in doc: doc["parent_document_id"] = str(doc["parent_document_id"])
            if "parent_doc" in doc and "_id" in doc["parent_doc"]: doc["parent_doc"]["_id"] = str(doc["parent_doc"]["_id"])
        return docs

    perf["total_backend_ms"] = (time.time() - start_time) * 1000
    print(f"🏁 Total backend processing time: {perf['total_backend_ms']:.2f}ms")

    return {
        "structured_answer": structured_answer,
        "retrieved_docs": stringify_docs(retrieved_chunks),
        "query_performance": perf
    }

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8001)