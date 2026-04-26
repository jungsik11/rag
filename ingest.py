import os
import time
import json
from pymongo import MongoClient
from langchain_community.document_loaders import PyPDFLoader
from langchain_experimental.text_splitter import SemanticChunker
from langchain_ollama import OllamaEmbeddings
from langchain_core.documents import Document
from dotenv import load_dotenv
import voyageai

# 1. Load configuration from .env
load_dotenv()

MONGO_URI = os.getenv("MONGO_URI")
DB_NAME = os.getenv("DB_NAME", "detective_academy")
DOCS_COLLECTION_NAME = "evidence_documents"
CHUNKS_COLLECTION_NAME = "evidence_chunks"

VOYAGE_API_KEY = os.getenv("VOYAGE_API_KEY")
VOYAGE_EMBEDDING_MODEL = os.getenv("VOYAGE_EMBEDDING_MODEL", "voyage-4-large")

# 2. Initialize MongoDB and Voyage AI
client = MongoClient(MONGO_URI)
db = client[DB_NAME]
docs_collection = db[DOCS_COLLECTION_NAME]
chunks_collection = db[CHUNKS_COLLECTION_NAME]

vo = voyageai.Client(api_key=VOYAGE_API_KEY)

def ingest():
    """
    Reads PDFs from './pdf_documents', chunks them, 
    generates embeddings using Voyage AI, and stores in MongoDB.
    """
    print(f"🚀 Initializing Ingestion with Voyage AI [{VOYAGE_EMBEDDING_MODEL}]...")
    
    # Removed: Automatic clearing of collections to support incremental updates.
    # To clear the database, run manually in MongoDB shell if needed.
    
    pdf_dir = "./pdf_documents"
    if not os.path.exists(pdf_dir):
        print(f"❌ Directory {pdf_dir} not found.")
        return

    # Text Splitter Configuration (Semantic Chunking)
    print("🧠 Initializing Semantic Chunker with local Ollama embeddings (nomic-embed-text)...")
    local_embeddings = OllamaEmbeddings(
        model="nomic-embed-text", 
        base_url="http://localhost:11434"
    )
    text_splitter = SemanticChunker(
        local_embeddings,
        breakpoint_threshold_type="percentile" # Breaks chunks based on semantic similarity drops
    )

    # Support both PDF and JSON files
    source_files = [f for f in os.listdir(pdf_dir) if f.endswith(".pdf") or f.endswith(".json")]
    
    if not source_files:
        print("📭 No supported files found in ./pdf_documents.")
        return

    for filename in source_files:
        filepath = os.path.join(pdf_dir, filename)
        
        # Check if already ingested (Idempotency)
        if docs_collection.find_one({"filename": filename}):
            print(f"⏩ Skipping {filename} (already ingested)")
            continue

        print(f"📄 Processing: {filename}...")
        
        try:
            # 1. Load and Split Document
            if filename.endswith(".pdf"):
                loader = PyPDFLoader(filepath)
                pages = loader.load()
                chunks = text_splitter.split_documents(pages)
            elif filename.endswith(".json"):
                with open(filepath, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    # Convert law JSON structure to LangChain Documents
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
            
            # 2. Prepare chunks for ingestion
            all_chunk_docs = []
            batch_size = 10  # Stay under 10K TPM limit (approx 3-5k tokens/min with this size)
            print(f"   Generated {len(chunks)} chunks.")
            
            for i in range(0, len(chunks), batch_size):
                batch = [c.page_content for c in chunks[i:i + batch_size]]
                
                # Handling Rate Limits for Free Tier (3 RPM / 10K TPM)
                print(f"   Generating embeddings for batch {i//batch_size + 1}/{ (len(chunks)-1)//batch_size + 1}... (waiting 22s)")
                time.sleep(22) 
                
                response = vo.embed(texts=batch, model=VOYAGE_EMBEDDING_MODEL, input_type="document")
                embeddings = response.embeddings
                
                for idx, (chunk, embedding) in enumerate(zip(chunks[i:i + batch_size], embeddings)):
                    all_chunk_docs.append({
                        "text": chunk.page_content,
                        "metadata": chunk.metadata,
                        "embedding": embedding,
                        "chunk_index": i + idx
                    })
            
            # 3. Save Parent Document Metadata & Chunks atomically (effectively)
            doc_metadata = {
                "filename": filename,
                "upload_time": time.time(),
                "chunk_count": len(chunks)
            }
            parent_id = docs_collection.insert_one(doc_metadata).inserted_id
            
            for cdoc in all_chunk_docs:
                cdoc["parent_document_id"] = parent_id
            
            if all_chunk_docs:
                chunks_collection.insert_many(all_chunk_docs)

        except Exception as e:
            print(f"❌ Error processing {filename}: {e}")

    print(f"\n✅ All documents ingested successfully using Voyage AI [{VOYAGE_EMBEDDING_MODEL}]!")

if __name__ == "__main__":
    ingest()
