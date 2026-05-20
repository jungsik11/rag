import os
from dotenv import load_dotenv
from neo4j import GraphDatabase

load_dotenv()

NEO4J_URI = os.getenv("NEO4J_URI", "bolt://localhost:7687")
NEO4J_USERNAME = os.getenv("NEO4J_USERNAME", "neo4j")
NEO4J_PASSWORD = os.getenv("NEO4J_PASSWORD", "password123")

def setup_vector_index():
    driver = GraphDatabase.driver(NEO4J_URI, auth=(NEO4J_USERNAME, NEO4J_PASSWORD))
    with driver.session() as session:
        # Create vector index for Document nodes on the 'embedding' property
        # bge-m3 dimension is 1024
        print("🔍 Checking/Creating Vector Index in Neo4j...")
        try:
            session.run("""
                CREATE VECTOR INDEX `vector` IF NOT EXISTS
                FOR (n:Document) ON (n.embedding)
                OPTIONS {indexConfig: {
                    `vector.dimensions`: 1024,
                    `vector.similarity_function`: 'cosine'
                }}
            """)
            print("✅ Vector index 'vector' created or already exists.")
        except Exception as e:
            print(f"❌ Error creating index: {e}")
    driver.close()

if __name__ == "__main__":
    setup_vector_index()
