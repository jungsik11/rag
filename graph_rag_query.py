import os
from dotenv import load_dotenv
from langchain_ollama import ChatOllama
from langchain_neo4j import Neo4jGraph, GraphCypherQAChain
from langchain.prompts import PromptTemplate

# 환경 변수 로드
load_dotenv()

# 1. Neo4j 연결
NEO4J_URI = os.getenv("NEO4J_URI", "bolt://localhost:7687")
NEO4J_USERNAME = os.getenv("NEO4J_USERNAME", "neo4j")
NEO4J_PASSWORD = os.getenv("NEO4J_PASSWORD", "password123")

graph = Neo4jGraph(
    url=NEO4J_URI,
    username=NEO4J_USERNAME,
    password=NEO4J_PASSWORD
)

# 2. LLM 설정
llm = ChatOllama(
    model=os.getenv("OLLAMA_LLM_MODEL", "gpt-oss"),
    base_url=os.getenv("OLLAMA_URL", "http://localhost:11434"),
    temperature=0
)

# 3. Graph Cypher QA Chain 설정
# 질문을 Cypher 쿼리로 변환하고, 실행 결과를 바탕으로 답변 생성
CYPHER_GENERATION_TEMPLATE = """Task:Generate Cypher statement to query a graph database.
Instructions:
Use only the provided relationship types and properties in the schema.
Do not use any other relationship types or properties that are not provided.
Schema:
{schema}
Note: Do not include any explanations or apologies in your responses.
Do not respond to any questions that might ask you to confirm anything other than the Cypher statement.
Do not include any text other than the generated Cypher statement.

The question is:
{question}"""

cypher_prompt = PromptTemplate(
    input_variables=["schema", "question"], 
    template=CYPHER_GENERATION_TEMPLATE
)

chain = GraphCypherQAChain.from_llm(
    llm, 
    graph=graph, 
    verbose=True,
    cypher_prompt=cypher_prompt,
    allow_dangerous_requests=True # Cypher 실행 허용
)

def query_graph_rag(query_text):
    print(f"🔍 질문: {query_text}")
    try:
        response = chain.invoke({"query": query_text})
        return response["result"]
    except Exception as e:
        return f"❌ 오류 발생: {str(e)}"

if __name__ == "__main__":
    # 테스트 질문
    # 예: "MongoDB의 주요 특징은 무엇인가요?" (데이터가 인입된 후 실행 가능)
    question = "MongoDB와 관련된 엔티티들을 모두 알려줘"
    result = query_graph_rag(question)
    print(f"\n🤖 답변:\n{result}")
