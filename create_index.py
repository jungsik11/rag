import os
import time
from pymongo import MongoClient
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

MONGO_URI = os.getenv("MONGO_URI")
DB_NAME = os.getenv("DB_NAME", "detective_academy")
COLLECTION_NAME = "evidence_chunks"
INDEX_NAME = "vector_index"

def create_vector_index():
    print(f"🔄 Connecting to MongoDB Cluster to create index...")
    client = MongoClient(MONGO_URI)
    db = client[DB_NAME]
    collection = db[COLLECTION_NAME]

    # Vector Index Definition (Matches embeddinggemma 1024 dimensions)
    index_definition = {
        "fields": [
            {
                "numDimensions": 1024,
                "path": "embedding",
                "similarity": "cosine",
                "type": "vector"
            }
        ]
    }

    try:
        print(f"📡 Sending createSearchIndexes command for '{INDEX_NAME}'...")
        # Note: This is an Atlas-specific command
        db.command({
            "createSearchIndexes": COLLECTION_NAME,
            "indexes": [
                {
                    "name": INDEX_NAME,
                    "definition": index_definition
                }
            ]
        })
        print(f"✅ Vector index creation request sent successfully!")
        print(f"⏳ Indexing might take a few minutes. Check Atlas UI for status.")
        
    except Exception as e:
        if "already exists" in str(e).lower():
            print(f"ℹ️ Index '{INDEX_NAME}' already exists.")
        else:
            print(f"❌ Error creating index: {e}")
            print("\n💡 Manual creation might be required if your Atlas tier doesn't support API creation.")
            print("Settings to use in Atlas UI:")
            print(f"  - Collection: {COLLECTION_NAME}")
            print(f"  - Index Name: {INDEX_NAME}")
            print(f"  - Configuration (JSON): {index_definition}")

    client.close()

if __name__ == "__main__":
    create_vector_index()
