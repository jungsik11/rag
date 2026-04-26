import requests
import json
import time

API_URL = "http://localhost:8001/query"

def test_search(query):
    print(f"\n🔍 Testing Query: '{query}'")
    payload = {"query": query}
    
    try:
        response = requests.post(API_URL, json=payload)
        response.raise_for_status()
        data = response.json()
        
        print(f"✅ Status Code: {response.status_code}")
        print(f"⏱️ Total Backend Time: {data['query_performance']['total_backend_ms']:.2f}ms")
        print(f"⏱️ Atlas Search Time: {data['query_performance']['atlas_search_ms']:.2f}ms")
        
        print("\n📄 Top Retrieved Chunks (Hybrid RRF):")
        for i, chunk in enumerate(data['retrieved_docs']):
            filename = chunk['parent_doc']['filename']
            rrf_score = chunk.get('rrf_score', 'N/A')
            print(f"{i+1}. [{filename}] (RRF Score: {rrf_score})")
            print(f"   Text: {chunk['text'][:150]}...")
            print("-" * 30)
            
        print("\n🧠 AI Solaris Report:")
        print(json.dumps(data['structured_answer'], indent=2, ensure_ascii=False))
        
    except Exception as e:
        print(f"❌ Error during test: {e}")

if __name__ == "__main__":
    # Test with a query that benefits from both vector and keyword search
    # e.g., a specific legal term (keyword) in a situational context (vector)
    test_search("보험계약에서 특별약관 제5조의 부가 서비스는 무엇입니까?")
    time.sleep(2)
    test_search("개인정보 보호법 제15조와 제16조의 차이점이 뭐야?")
