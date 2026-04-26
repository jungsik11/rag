import os
import voyageai
from pymongo import MongoClient
from dotenv import load_dotenv

load_dotenv()

# Config
MONGO_URI = os.getenv("MONGO_URI")
DB_NAME = os.getenv("DB_NAME", "detective_academy")
VOYAGE_API_KEY = os.getenv("VOYAGE_API_KEY")
VOYAGE_EMBEDDING_MODEL = os.getenv("VOYAGE_EMBEDDING_MODEL", "voyage-4-large")

# Clients
client = MongoClient(MONGO_URI)
db = client[DB_NAME]
vo = voyageai.Client(api_key=VOYAGE_API_KEY)

def test_search(query):
    print(f"🔍 Testing Vector Search for: '{query}'")
    
    # 1. Embed Query
    print(f"   Generating embedding with {VOYAGE_EMBEDDING_MODEL}...")
    q_vector = vo.embed(texts=[query], model=VOYAGE_EMBEDDING_MODEL, input_type="query").embeddings[0]
    
    # 2. Atlas Vector Search
    print(f"   Searching MongoDB Atlas...")
    pipeline = [
        {
            "$vectorSearch": {
                "index": "vector_index",
                "path": "embedding",
                "queryVector": q_vector,
                "numCandidates": 100,
                "limit": 3
            }
        },
        {
            "$project": {
                "text": 1,
                "score": {"$meta": "vectorSearchScore"}
            }
        }
    ]
    
    results = list(db["evidence_chunks"].aggregate(pipeline))
    
    if not results:
        print("❌ No results found. (Did you set numDimensions to 1024 / index: 'vector_index' in Atlas UI?)")
    else:
        print(f"✅ Found {len(results)} matches!")
        for idx, res in enumerate(results):
            print(f"   [{idx+1}] Score: {res['score']:.4f} | Text: {res['text'][:100]}...")

if __name__ == "__main__":
    test_search("사건의 배후 인물은 누구인가?") # Example investigative query
