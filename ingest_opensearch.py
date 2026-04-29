import os
import time
import json
from langchain_community.document_loaders import PyPDFLoader
from langchain_experimental.text_splitter import SemanticChunker
from langchain_ollama import OllamaEmbeddings
from langchain_core.documents import Document
from opensearchpy import OpenSearch, helpers
from dotenv import load_dotenv
import urllib3

# Suppress insecure request warnings for local development with self-signed certs
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# 1. Load configuration
load_dotenv()

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434")
OPENSEARCH_URL = os.getenv("OPENSEARCH_URL", "https://localhost:9200")
OPENSEARCH_USER = os.getenv("OPENSEARCH_USER", "admin")
OPENSEARCH_PASSWORD = os.getenv("OPENSEARCH_PASSWORD", "StrongPassword123!")

INDEX_NAME = "evidence_chunks"

def get_opensearch_client():
    # Parse host and port from URL (simple parsing for local development)
    host = OPENSEARCH_URL.replace("https://", "").replace("http://", "").split(":")[0]
    port = int(OPENSEARCH_URL.split(":")[-1])
    
    client = OpenSearch(
        hosts=[{'host': host, 'port': port}],
        http_compress=True,
        http_auth=(OPENSEARCH_USER, OPENSEARCH_PASSWORD),
        use_ssl=True if "https" in OPENSEARCH_URL else False,
        verify_certs=False,
        ssl_assert_hostname=False,
        ssl_show_warn=False
    )
    return client

def create_index_if_not_exists(client, index_name):
    # nomic-embed-text generates 768-dimensional vectors
    index_body = {
        "settings": {
            "index.knn": True,
            "number_of_shards": 1,
            "number_of_replicas": 0
        },
        "mappings": {
            "properties": {
                "text": {"type": "text"},
                "metadata": {"type": "object"},
                "embedding": {
                    "type": "knn_vector",
                    "dimension": 1024,
                    "method": {
                        "name": "hnsw",
                        "space_type": "l2",
                        "engine": "lucene"
                    }
                }
            }
        }
    }
    
    if not client.indices.exists(index=index_name):
        client.indices.create(index=index_name, body=index_body)
        print(f"Created OpenSearch index: {index_name}")
    else:
        print(f"Index {index_name} already exists.")

    # Create hybrid search pipeline
    pipeline_body = {
        "description": "Post processor for hybrid search",
        "phase_results_processors": [
            {
                "normalization-processor": {
                    "normalization": {
                        "technique": "min_max"
                    },
                    "combination": {
                        "technique": "arithmetic_mean",
                        "parameters": {
                            "weights": [0.5, 0.5]
                        }
                    }
                }
            }
        ]
    }
    try:
        client.transport.perform_request('PUT', '/_search/pipeline/hybrid-pipeline', body=pipeline_body)
        print("✅ Hybrid search pipeline 'hybrid-pipeline' registered.")
    except Exception as e:
        print(f"⚠️ Failed to create hybrid pipeline: {e}")

def ingest():
    """
    Reads PDFs from './pdf_documents', chunks them, 
    generates embeddings using local Ollama, and stores in OpenSearch.
    """
    print(f"🚀 Initializing Ingestion with OpenSearch and Ollama...")
    
    pdf_dir = "./pdf_documents"
    if not os.path.exists(pdf_dir):
        print(f"❌ Directory {pdf_dir} not found.")
        return

    # Text Splitter & Embedding Configuration
    print("🧠 Initializing Ollama embeddings (bge-m3)...")
    local_embeddings = OllamaEmbeddings(
        model="bge-m3", 
        base_url=OLLAMA_URL
    )
    
    text_splitter = SemanticChunker(
        local_embeddings,
        breakpoint_threshold_type="percentile"
    )

    # OpenSearch Connection
    os_client = get_opensearch_client()
    create_index_if_not_exists(os_client, INDEX_NAME)

    source_files = [f for f in os.listdir(pdf_dir) if f.endswith(".pdf") or f.endswith(".json")]
    
    if not source_files:
        print("📭 No supported files found in ./pdf_documents.")
        return

    for filename in source_files:
        filepath = os.path.join(pdf_dir, filename)
        
        # Simple idempotency check for this file
        query = {
            "query": {
                "match": {
                    "metadata.source.keyword": filename
                }
            }
        }
        try:
            res = os_client.search(index=INDEX_NAME, body=query, size=1)
            if res['hits']['total']['value'] > 0:
                print(f"⏩ Skipping {filename} (already ingested in OpenSearch)")
                continue
        except Exception as e:
            pass

        print(f"📄 Processing: {filename}...")
        
        try:
            # 1. Load and Split Document
            if filename.endswith(".pdf"):
                loader = PyPDFLoader(filepath)
                pages = loader.load()
                # Update source metadata to be just the filename
                for p in pages:
                    p.metadata["source"] = filename
                chunks = text_splitter.split_documents(pages)
            elif filename.endswith(".json"):
                with open(filepath, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    pages = []
                    for item in data:
                        content = item.get("content", "")
                        metadata = {
                            "source": filename,
                            "chapter": item.get("chapter", ""),
                            "section": item.get("section", ""),
                            "article": item.get("article", "")
                        }
                        pages.append(Document(page_content=content, metadata=metadata))
                    chunks = text_splitter.split_documents(pages)
            else:
                continue
            
            print(f"   Generated {len(chunks)} chunks. Generating embeddings...")
            
            # 2. Generate embeddings and prepare for OpenSearch
            # Using Ollama to embed the chunks
            texts = [chunk.page_content for chunk in chunks]
            
            # Batch embedding generation to avoid overloading local Ollama
            embeddings = []
            batch_size = 50
            for i in range(0, len(texts), batch_size):
                print(f"   Embedding batch {i//batch_size + 1}/{(len(texts)-1)//batch_size + 1}...")
                batch_texts = texts[i:i + batch_size]
                batch_embeddings = local_embeddings.embed_documents(batch_texts)
                embeddings.extend(batch_embeddings)
            
            # 3. Save to OpenSearch
            actions = []
            for idx, (chunk, embedding) in enumerate(zip(chunks, embeddings)):
                action = {
                    "_index": INDEX_NAME,
                    "_source": {
                        "text": chunk.page_content,
                        "metadata": chunk.metadata,
                        "embedding": embedding,
                        "chunk_index": idx,
                        "upload_time": time.time()
                    }
                }
                actions.append(action)
            
            if actions:
                print(f"   Indexing {len(actions)} vectors to OpenSearch...")
                helpers.bulk(os_client, actions)
                print(f"   Successfully indexed {filename}.")

        except Exception as e:
            print(f"❌ Error processing {filename}: {e}")

    print(f"\n✅ All documents ingested successfully using OpenSearch and Ollama!")

if __name__ == "__main__":
    ingest()
