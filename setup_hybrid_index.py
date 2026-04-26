import os
from pymongo import MongoClient
from dotenv import load_dotenv
import time

load_dotenv()

MONGO_URI = os.getenv("MONGO_URI")
DB_NAME = os.getenv("DB_NAME", "detective_academy")
CHUNKS_COLLECTION_NAME = "evidence_chunks"

def setup_hybrid_index():
    client = MongoClient(MONGO_URI)
    db = client[DB_NAME]
    collection = db[CHUNKS_COLLECTION_NAME]

    # Definition for Hybrid Search Index (Search 1.0)
    # This supports both 'text' for keyword and 'knnVector' for semantic search.
    index_definition = {
        "name": "hybrid_search_index",
        "type": "search",
        "definition": {
            "mappings": {
                "dynamic": False,
                "fields": {
                    "embedding": {
                        "dimensions": 1024,
                        "similarity": "cosine",
                        "type": "knnVector"
                    },
                    "text": {
                        "type": "text",
                        "analyzer": "lucene.standard"
                    }
                }
            }
        }
    }

    try:
        print(f"Creating search index 'hybrid_search_index' on {CHUNKS_COLLECTION_NAME}...")
        collection.create_search_index(index_definition)
        print("✅ Index creation request sent. It may take a few minutes to become READY.")
        
        # Monitor status
        while True:
            status = list(collection.list_search_indexes("hybrid_search_index"))
            if status and status[0].get("queryable"):
                print("🚀 Index is now READY and queryable!")
                break
            print("...Waiting for index to be ready (this can take 1-3 minutes)...")
            time.sleep(30)
            
    except Exception as e:
        print(f"❌ Error creating index: {e}")

if __name__ == "__main__":
    setup_hybrid_index()
