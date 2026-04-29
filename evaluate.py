import os
import json
import time
from pymongo import MongoClient
from dotenv import load_dotenv
import voyageai
from langchain_ollama import OllamaEmbeddings
from opensearchpy import OpenSearch
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

load_dotenv()

# --- Config ---
MONGO_URI = os.getenv("MONGO_URI")
DB_NAME = os.getenv("DB_NAME", "detective_academy")
CHUNKS_COLLECTION_NAME = "evidence_chunks"
DOCS_COLLECTION_NAME = "evidence_documents"

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434")
VOYAGE_API_KEY = os.getenv("VOYAGE_API_KEY")
VOYAGE_EMBEDDING_MODEL = os.getenv("VOYAGE_EMBEDDING_MODEL", "voyage-4-large")

OPENSEARCH_URL = os.getenv("OPENSEARCH_URL", "https://localhost:9200")
OPENSEARCH_USER = os.getenv("OPENSEARCH_USER", "admin")
OPENSEARCH_PASSWORD = os.getenv("OPENSEARCH_PASSWORD", "StrongPassword123!")

# --- Initialize Clients ---
mongo_client = MongoClient(MONGO_URI)
db = mongo_client[DB_NAME]
chunks_collection = db[CHUNKS_COLLECTION_NAME]
docs_collection = db[DOCS_COLLECTION_NAME]

vo = voyageai.Client(api_key=VOYAGE_API_KEY)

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

print("✅ Evaluation Clients Initialized.")

# --- Helper Functions ---
def get_voyage_embedding(text: str, retries=5):
    for i in range(retries + 1):
        try:
            response = vo.embed(texts=[text], model=VOYAGE_EMBEDDING_MODEL, input_type="query")
            return response.embeddings[0]
        except Exception as e:
            if "rate limit" in str(e).lower() and i < retries:
                print(f"⚠️ Voyage AI Rate Limit hit during evaluation. Retrying in 25s... (Attempt {i+1}/{retries})")
                time.sleep(25)
                continue
            raise e

def reciprocal_rank_fusion(vector_results, keyword_results, k=60):
    scores = {}
    for rank, doc in enumerate(vector_results):
        doc_id = str(doc["_id"])
        scores[doc_id] = scores.get(doc_id, 0) + 1 / (k + rank + 1)
    for rank, doc in enumerate(keyword_results):
        doc_id = str(doc["_id"])
        scores[doc_id] = scores.get(doc_id, 0) + 1 / (k + rank + 1)
    
    all_docs = {str(d["_id"]): d for d in vector_results + keyword_results}
    sorted_ids = sorted(scores.keys(), key=lambda x: scores[x], reverse=True)
    
    return [all_docs[doc_id] for doc_id in sorted_ids]

# --- Retrieval Functions ---
def retrieve_mongodb(query: str, top_k: int = 5):
    t0 = time.time()
    q_vector = get_voyage_embedding(query)
    embed_ms = (time.time() - t0) * 1000
    
    t1 = time.time()
    vector_results = list(chunks_collection.aggregate([
        {"$vectorSearch": {"index": "vector_index", "path": "embedding", "queryVector": q_vector, "numCandidates": 100, "limit": top_k}},
        {"$addFields": {"score": {"$meta": "vectorSearchScore"}}}
    ]))
    keyword_results = list(chunks_collection.aggregate([
        {"$search": {"index": "fulltext_index", "text": {"query": query, "path": "text"}}},
        {"$limit": top_k},
        {"$addFields": {"score": {"$meta": "searchScore"}}}
    ]))
    
    hybrid_results = reciprocal_rank_fusion(vector_results, keyword_results)
    retrieved_chunks = hybrid_results[:top_k]
    
    results = []
    for c in retrieved_chunks:
        parent = docs_collection.find_one({"_id": c["parent_document_id"]})
        results.append(parent["filename"] if parent else "Unknown")
        
    search_ms = (time.time() - t1) * 1000
    return results, embed_ms + search_ms

def retrieve_opensearch(query: str, top_k: int = 5):
    t0 = time.time()
    q_vector = local_embeddings.embed_query(query)
    embed_ms = (time.time() - t0) * 1000
    
    t1 = time.time()
    os_query = {
        "size": top_k,
        "query": {
            "hybrid": {
                "queries": [
                    {"match": {"text": query}},
                    {"knn": {"embedding": {"vector": q_vector, "k": top_k}}}
                ]
            }
        },
        "_source": ["metadata"]
    }
    res = os_client.search(index="evidence_chunks", body=os_query, search_pipeline="hybrid-pipeline")
    hits = res['hits']['hits']
    
    results = []
    for hit in hits:
        source = hit['_source']
        results.append(source.get("metadata", {}).get("source", "Unknown"))
        
    search_ms = (time.time() - t1) * 1000
    return results, embed_ms + search_ms

# --- Metrics ---
def calculate_metrics(retrieved_files, expected_file):
    hit = 1 if expected_file in retrieved_files else 0
    mrr = 0
    if hit:
        rank = retrieved_files.index(expected_file) + 1
        mrr = 1.0 / rank
    return hit, mrr

# --- Main Evaluation Loop ---
if __name__ == "__main__":
    with open("eval_dataset.json", "r", encoding="utf-8") as f:
        dataset = json.load(f)
        
    print(f"\n🚀 Starting Evaluation on {len(dataset)} queries...\n")
    
    results_summary = {
        "mongodb": {"hits": 0, "mrr_sum": 0.0, "total_ms": 0.0},
        "opensearch": {"hits": 0, "mrr_sum": 0.0, "total_ms": 0.0}
    }
    
    for idx, item in enumerate(dataset):
        query = item["question"]
        expected = item["expected_source"]
        
        print(f"[{idx+1}/{len(dataset)}] Q: {query}")
        print(f"   Expected: {expected}")
        
        # MongoDB Eval
        mongo_files, mongo_ms = retrieve_mongodb(query)
        m_hit, m_mrr = calculate_metrics(mongo_files, expected)
        results_summary["mongodb"]["hits"] += m_hit
        results_summary["mongodb"]["mrr_sum"] += m_mrr
        results_summary["mongodb"]["total_ms"] += mongo_ms
        
        # OpenSearch Eval
        os_files, os_ms = retrieve_opensearch(query)
        o_hit, o_mrr = calculate_metrics(os_files, expected)
        results_summary["opensearch"]["hits"] += o_hit
        results_summary["opensearch"]["mrr_sum"] += o_mrr
        results_summary["opensearch"]["total_ms"] += os_ms
        
        print(f"   [MongoDB]    Hit: {m_hit} | MRR: {m_mrr:.2f} | Time: {mongo_ms:.0f}ms")
        print(f"   [OpenSearch] Hit: {o_hit} | MRR: {o_mrr:.2f} | Time: {os_ms:.0f}ms\n")
        
    n = len(dataset)
    print("=" * 50)
    print("📊 EVALUATION RESULTS SUMMARY")
    print("=" * 50)
    print(f"MongoDB (Atlas Hybrid + Voyage AI):")
    print(f"  - Hit Rate (Top-5): {results_summary['mongodb']['hits']/n*100:.1f}%")
    print(f"  - MRR:              {results_summary['mongodb']['mrr_sum']/n:.3f}")
    print(f"  - Avg Latency:      {results_summary['mongodb']['total_ms']/n:.0f} ms\n")
    
    print(f"OpenSearch (k-NN + bge-m3):")
    print(f"  - Hit Rate (Top-5): {results_summary['opensearch']['hits']/n*100:.1f}%")
    print(f"  - MRR:              {results_summary['opensearch']['mrr_sum']/n:.3f}")
    print(f"  - Avg Latency:      {results_summary['opensearch']['total_ms']/n:.0f} ms")
    print("=" * 50)
