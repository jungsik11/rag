import os
from dotenv import load_dotenv
from langchain_neo4j import Neo4jGraph
from langchain_experimental.graph_transformers import LLMGraphTransformer
from langchain_ollama import ChatOllama
from langchain_core.documents import Document

load_dotenv()

llm = ChatOllama(
    model=os.getenv("OLLAMA_LLM_MODEL", "gpt-oss"),
    base_url=os.getenv("OLLAMA_URL", "http://localhost:11434"),
    temperature=0
)

llm_transformer = LLMGraphTransformer(llm=llm)

doc = Document(page_content="Elon Musk is the CEO of Tesla and SpaceX. He was born in South Africa.")

print("Extracting...")
try:
    graph_documents = llm_transformer.convert_to_graph_documents([doc])
    print(f"Extracted {len(graph_documents)} documents.")
    for gdoc in graph_documents:
        print(f"Nodes: {gdoc.nodes}")
        print(f"Relationships: {gdoc.relationships}")
except Exception as e:
    print(f"Extraction failed: {e}")
