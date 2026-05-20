import os
import sys
import time
import urllib3
import requests
from pymongo import MongoClient
from opensearchpy import OpenSearch
from dotenv import load_dotenv

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

load_dotenv()

# --- Configs ---
MONGO_URI = os.getenv("MONGO_URI")
DB_NAME = os.getenv("DB_NAME", "detective_academy")
OPENSEARCH_URL = os.getenv("OPENSEARCH_URL", "https://localhost:9200")
OPENSEARCH_USER = os.getenv("OPENSEARCH_USER", "admin")
OPENSEARCH_PASSWORD = os.getenv("OPENSEARCH_PASSWORD", "StrongPassword123!")
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434")

def check_services():
    print("🔍 Checking RAG System dependencies and services...")
    all_ok = True

    # 1. Check Ollama
    try:
        res = requests.get(f"{OLLAMA_URL}/api/tags", timeout=5)
        if res.status_code == 200:
            print("✅ Ollama: Running (HTTP 200)")
        else:
            print(f"❌ Ollama: Returned status {res.status_code}")
            all_ok = False
    except Exception as e:
        print(f"❌ Ollama: Not available at {OLLAMA_URL} ({e})")
        all_ok = False

    # 2. Check OpenSearch
    try:
        host = OPENSEARCH_URL.replace("https://", "").replace("http://", "").split(":")[0]
        port = int(OPENSEARCH_URL.split(":")[-1])
        os_client = OpenSearch(
            hosts=[{'host': host, 'port': port}],
            http_auth=(OPENSEARCH_USER, OPENSEARCH_PASSWORD),
            use_ssl=True if "https" in OPENSEARCH_URL else False,
            verify_certs=False,
            ssl_show_warn=False,
            timeout=5
        )
        if os_client.ping():
            print("✅ OpenSearch: Connected and Pinged Successfully")
        else:
            print("❌ OpenSearch: Ping Failed")
            all_ok = False
    except Exception as e:
        print(f"❌ OpenSearch: Connection Error ({e})")
        all_ok = False

    # 3. Check MongoDB
    try:
        mongo_client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=5000)
        mongo_client.admin.command('ping')
        print("✅ MongoDB: Connected and Pinged Successfully")
    except Exception as e:
        print(f"❌ MongoDB: Connection Error ({e})")
        all_ok = False

    return all_ok

def main():
    print("=" * 60)
    print("🚀 Solaris Hybrid RAG Data Pipeline Orchestrator")
    print("=" * 60)
    
    if not check_services():
        print("\n❌ Pipeline aborted due to missing dependencies. Please ensure Docker compose and Ollama are running.")
        sys.exit(1)
        
    print("\n📦 Starting Ingestion Processes...")
    
    # 1. Run OpenSearch Ingestion
    print("\n[Step 1/2] Ingesting documents into OpenSearch (Local Vector)...")
    t0 = time.time()
    try:
        from ingest_opensearch import ingest as ingest_opensearch
        ingest_opensearch()
    except Exception as e:
        print(f"❌ OpenSearch Ingestion failed: {e}")
        sys.exit(1)
    os_time = time.time() - t0
    
    # 2. Run MongoDB Ingestion
    print("\n[Step 2/2] Ingesting documents into MongoDB (Atlas Hybrid)...")
    t1 = time.time()
    try:
        from ingest import ingest as ingest_mongodb
        ingest_mongodb()
    except Exception as e:
        print(f"❌ MongoDB Ingestion failed: {e}")
        sys.exit(1)
    mongo_time = time.time() - t1
    
    print("\n" + "=" * 60)
    print("📊 Pipeline Execution Summary Statistics")
    print("=" * 60)
    print(f"⏱️ OpenSearch Ingestion Time: {os_time:.1f}s")
    print(f"⏱️ MongoDB Ingestion Time:    {mongo_time:.1f}s")
    
    # Fetch DB Counts
    try:
        # MongoDB counts
        mongo_client = MongoClient(MONGO_URI)
        db = mongo_client[DB_NAME]
        m_docs = db["evidence_documents"].count_documents({})
        m_chunks = db["evidence_chunks"].count_documents({})
        
        # OpenSearch counts
        host = OPENSEARCH_URL.replace("https://", "").replace("http://", "").split(":")[0]
        port = int(OPENSEARCH_URL.split(":")[-1])
        os_client = OpenSearch(
            hosts=[{'host': host, 'port': port}],
            http_auth=(OPENSEARCH_USER, OPENSEARCH_PASSWORD),
            use_ssl=True if "https" in OPENSEARCH_URL else False,
            verify_certs=False,
            ssl_show_warn=False
        )
        res = os_client.count(index="evidence_chunks")
        os_chunks = res.get("count", 0)
        
        print(f"\n📂 MongoDB Stats:")
        print(f"  - Total Documents: {m_docs} files")
        print(f"  - Total Chunks:    {m_chunks} chunks")
        print(f"\n📂 OpenSearch Stats:")
        print(f"  - Total Chunks:    {os_chunks} chunks")
        
    except Exception as e:
        print(f"\n⚠️ Could not retrieve final statistics: {e}")
        
    print("\n🎉 Pipeline Execution Completed Successfully!")
    print("=" * 60)

if __name__ == "__main__":
    main()
