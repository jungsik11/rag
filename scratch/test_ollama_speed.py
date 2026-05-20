import time
import requests
import json

def test_ollama():
    url = "http://localhost:11434/api/generate"
    data = {
        "model": "gpt-oss",
        "prompt": "Hello, how are you? Answer in one sentence.",
        "stream": False
    }
    
    print("Sending request to Ollama...")
    start = time.time()
    try:
        response = requests.post(url, json=data, timeout=120)
        end = time.time()
        print(f"Ollama response received in {end - start:.2f} seconds.")
        print(f"Response: {response.json().get('response')}")
    except Exception as e:
        print(f"Error: {e}")

if __name__ == "__main__":
    test_ollama()
