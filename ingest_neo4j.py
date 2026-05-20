import os
from dotenv import load_dotenv
from langchain_community.document_loaders import PyPDFLoader
from langchain_neo4j import Neo4jGraph, Neo4jVector
from langchain_experimental.graph_transformers import LLMGraphTransformer
from langchain_ollama import ChatOllama, OllamaEmbeddings
from langchain_core.documents import Document

# 환경 변수 로드
load_dotenv()

# 1. Neo4j 연결 설정
# 로컬 실행 시 localhost, 도커 내부 실행 시 neo4j
NEO4J_URI = os.getenv("NEO4J_URI", "bolt://localhost:7687")
NEO4J_USERNAME = os.getenv("NEO4J_USERNAME", "neo4j")
NEO4J_PASSWORD = os.getenv("NEO4J_PASSWORD", "password123")

graph = Neo4jGraph(
    url=NEO4J_URI,
    username=NEO4J_USERNAME,
    password=NEO4J_PASSWORD
)

# 2. LLM 설정 (그래프 추출용)
# 로컬 Ollama의 gpt-oss 모델 사용
llm = ChatOllama(
    model=os.getenv("OLLAMA_LLM_MODEL", "gpt-oss"),
    base_url=os.getenv("OLLAMA_URL", "http://localhost:11434"),
    temperature=0
)

# 2.5 임베딩 설정 (벡터 검색용)
embeddings = OllamaEmbeddings(
    model="bge-m3",
    base_url=os.getenv("OLLAMA_URL", "http://localhost:11434")
)

import glob
import json

# 3. 문서 로드 및 변환 (PDF)
def ingest_pdf_to_graph(file_path):
    print(f"\n📄 PDF 문서 로드 중: {file_path}")
    try:
        loader = PyPDFLoader(file_path)
        pages = loader.load()
        
        # 샘플링: 앞의 5페이지만 처리
        pages_to_process = pages[:5]
        print(f"📑 총 {len(pages_to_process)}페이지를 로드했습니다. 청킹을 시작합니다.")

        # 더 작은 단위로 청킹 (LLM 부하 감소)
        from langchain_text_splitters import RecursiveCharacterTextSplitter
        text_splitter = RecursiveCharacterTextSplitter(chunk_size=1000, chunk_overlap=100)
        chunks = text_splitter.split_documents(pages_to_process)
        print(f"🧩 {len(chunks)}개의 청크로 분할되었습니다.")

        llm_transformer = LLMGraphTransformer(llm=llm)
        
        for i, chunk in enumerate(chunks):
            print(f"🧠 그래프 데이터 추출 중 ({i+1}/{len(chunks)} 청크)...")
            graph_documents = llm_transformer.convert_to_graph_documents([chunk])
            
            print(f"💾 Neo4j에 {len(graph_documents)}개의 그래프 문서 저장 중...")
            graph.add_graph_documents(
                graph_documents, 
                baseEntityLabel=True, 
                include_source=True
            )
            
            # 2.6 소스 문서 노드(Document)에 임베딩 추가
            print(f"🧬 소스 문서 노드에 임베딩 생성 및 저장 중...")
            vector_db = Neo4jVector.from_documents(
                [chunk],
                embeddings,
                url=NEO4J_URI,
                username=NEO4J_USERNAME,
                password=NEO4J_PASSWORD,
                index_name="vector",
                node_label="Document",
                text_node_property="text",
                embedding_node_property="embedding"
            )
        
        print(f"✅ {os.path.basename(file_path)} 인입 완료!")
    except Exception as e:
        print(f"❌ {file_path} 처리 중 오류 발생: {e}")

# 3.5 문서 로드 및 변환 (JSON)
def ingest_json_to_graph(file_path):
    print(f"\n📄 JSON 문서 로드 중: {file_path}")
    try:
        with open(file_path, 'r', encoding='utf-8') as f:
            data = json.load(f)
        
        # 샘플링: 상위 20개 항목만 (더 넓은 범위 수집)
        items_to_process = data[:20]
        print(f"📑 총 {len(items_to_process)}개 항목을 처리합니다.")

        llm_transformer = LLMGraphTransformer(llm=llm)
        
        for i, item in enumerate(items_to_process):
            content = item.get("content", "")
            if not content.strip():
                continue
                
            metadata = {
                "source": os.path.basename(file_path),
                "chapter": item.get("chapter", ""),
                "section": item.get("section", ""),
                "article": item.get("article", "")
            }
            doc = Document(page_content=content, metadata=metadata)
            
            print(f"🧠 그래프 데이터 추출 중 ({i+1}/{len(items_to_process)} 항목)...")
            graph_documents = llm_transformer.convert_to_graph_documents([doc])

            print(f"💾 Neo4j에 {len(graph_documents)}개의 그래프 문서 저장 중...")
            graph.add_graph_documents(
                graph_documents, 
                baseEntityLabel=True, 
                include_source=True
            )

            # 2.6 소스 문서 노드(Document)에 임베딩 추가
            print(f"🧬 소스 문서 노드에 임베딩 생성 및 저장 중...")
            vector_db = Neo4jVector.from_documents(
                [doc],
                embeddings,
                url=NEO4J_URI,
                username=NEO4J_USERNAME,
                password=NEO4J_PASSWORD,
                index_name="vector",
                node_label="Document",
                text_node_property="text",
                embedding_node_property="embedding"
            )
            
        print(f"✅ {os.path.basename(file_path)} 인입 완료!")
    except Exception as e:
        print(f"❌ {file_path} 처리 중 오류 발생: {e}")

# 3.6 기존 인입된 소스 목록 조회
def get_existing_sources():
    print("🔍 DB에서 기존 인입된 소스 목록 조회 중...")
    try:
        # Document 노드의 source 속성을 조회
        result = graph.query("MATCH (n:Document) RETURN DISTINCT n.source AS source")
        return {record["source"] for record in result if record["source"]}
    except Exception as e:
        print(f"⚠️ 기존 소스 조회 실패: {e}")
        return set()

if __name__ == "__main__":
    # 1. 기존 인입 목록 확인
    existing_sources = get_existing_sources()
    print(f"✅ 기존에 {len(existing_sources)}개의 소스가 인입되어 있습니다.")

    # 2. 인입 대상 폴더 및 파일 패턴 설정
    PDF_DIR = "pdf_documents"
    JSON_DIR = "pdf_documents"
    ROOT_PDF = "MongoDB Brochure web 250402.pdf"

    # 모든 PDF와 JSON 파일 수집
    all_pdfs = glob.glob(os.path.join(PDF_DIR, "*.pdf"))
    if os.path.exists(ROOT_PDF):
        all_pdfs.append(ROOT_PDF)
        
    all_jsons = glob.glob(os.path.join(JSON_DIR, "*.json"))

    print(f"🚀 총 {len(all_pdfs)}개의 PDF와 {len(all_jsons)}개의 JSON 파일을 검사합니다.")
    
    # 3. PDF 처리 (미인입 파일만)
    for pdf_file in all_pdfs:
        # source 저장 형식에 맞춰 체크 (상대경로 혹은 파일명)
        if pdf_file in existing_sources or os.path.basename(pdf_file) in existing_sources:
            print(f"⏩ 이미 인입됨 (Skipping): {pdf_file}")
            continue
            
        if os.path.exists(pdf_file):
            ingest_pdf_to_graph(pdf_file)
            # 인입 후 목록 업데이트 (중복 방지)
            existing_sources.add(pdf_file)
        else:
            print(f"⚠️ 파일을 찾을 수 없습니다: {pdf_file}")

    # 4. JSON 처리 (미인입 파일만)
    for json_file in all_jsons:
        if json_file in existing_sources or os.path.basename(json_file) in existing_sources:
            print(f"⏩ 이미 인입됨 (Skipping): {json_file}")
            continue
            
        ingest_json_to_graph(json_file)
        existing_sources.add(json_file)
        
    print("\n🏁 모든 문서 인입 프로세스 종료!")
