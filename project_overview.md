# RAG(검색 증강 생성) 프로젝트 분석

이 문서는 현재 디렉토리에 있는 파일들을 분석하여 프로젝트의 구조, 목적, 그리고 실행 방법을 설명합니다.

## 1. 프로젝트 개요

이 프로젝트는 **Upstage LLM 모델과 MongoDB Atlas Vector Search를 활용한 RAG(Retrieval-Augmented Generation) 파이프라인을 구축**하는 것을 목표로 합니다. 사용자가 질문을 하면, 관련된 문서를 벡터 데이터베이스에서 검색하고, 이 정보를 바탕으로 LLM이 답변을 생성하는 질의응답 시스템입니다.

- **Frontend:** Streamlit (`app.py`)
- **Backend:** FastAPI (`main.py`)
- **Orchestration:** LangChain
- **LLM & Embedding:** Upstage
- **Vector Database:** MongoDB Atlas Vector Search
- **Containerization:** Docker (`docker-compose.yml`, `Dockerfile`)

## 2. 디렉토리 및 주요 파일 설명

### 📄 **핵심 애플리케이션 파일**

- **`app.py`**: 사용자가 질문을 입력하고 답변을 확인할 수 있는 **Streamlit 기반의 웹 프론트엔드**입니다. 백엔드 API (`/api/chat`)를 호출하여 결과를 받아옵니다.
- **`main.py`**: **FastAPI로 구현된 백엔드 서버**입니다. `/api/chat` 엔드포인트를 통해 요청을 받아 LangChain으로 구성된 RAG 파이프라인을 실행하고, Upstage LLM을 통해 최종 답변을 생성하여 반환합니다.
- **`backend.py`**: `main.py`와 유사한 FastAPI 백엔드 코드로 보이며, 개발 과정에서 사용되었거나 다른 버전의 백엔드일 수 있습니다.
- **`Dockerfile`**: 프론트엔드와 백엔드 서비스를 실행하기 위한 **Docker 이미지를 빌드**하는 설정 파일입니다.
- **`docker-compose.yml`**: `frontend`와 `backend` 두 개의 서비스를 정의하고, Docker 컨테이너를 한번에 실행 및 관리하기 위한 파일입니다.

### 📂 **데이터 및 데이터 처리**

- **`pdf_documents/`**, **`json_document/`**: RAG의 기반이 되는 원본 문서들(PDF, JSON 형식)이 저장된 디렉토리입니다.
- **`ingest.py`**, **`ingest_json.py`**: 이 디렉토리의 문서들을 읽어 벡터 임베딩으로 변환한 후 **MongoDB Atlas Vector Search에 저장(Ingest)하는 스크립트**입니다. `main.py` 실행 전에 이 스크립트를 먼저 실행하여 데이터를 준비해야 합니다.

### ⚙️ **설정 및 의존성**

- **`.env`**: MongoDB 접속 정보, Upstage API 키 등 민감한 정보를 환경 변수로 관리하는 파일입니다.
- **`requirements.txt`**, **`pyproject.toml`**: `fastapi`, `streamlit`, `langchain`, `langchain-upstage`, `pymongo` 등 프로젝트에 필요한 **Python 라이브러리 목록**을 정의합니다.
- **`uv.lock`**: `uv` 패키지 관리자를 통해 생성된 lock 파일로, 정확한 버전의 의존성을 보장합니다.

### 🎓 **교육 및 테스트 자료**

- **`detective_academy-code/`**: 프로젝트의 각 기능(문서 파싱, 의미 유사도 검색, 하이브리드 검색 등)을 단계별로 학습할 수 있는 **워크샵 또는 튜토리얼 코드**가 포함되어 있습니다.
- **`test_ollama.py`**, **`check_mongo.py`**: 각각 Ollama 모델과 MongoDB 연결을 테스트하기 위한 유틸리티 스크립트입니다.

## 3. 실행 방법 (예상)

1.  **환경 변수 설정**: `.env` 파일에 `UPSTAGE_API_KEY`, `MONGO_URI`, `MONGO_DB_NAME`, `MONGO_COLLECTION_NAME` 등 필요한 값을 채워넣습니다.
2.  **데이터 인덱싱**: 아래 명령어 중 하나를 실행하여 `pdf_documents` 또는 `json_document` 폴더의 데이터를 MongoDB에 적재합니다.
    ```bash
    python ingest.py 
    # 또는
    python ingest_json.py
    ```
3.  **애플리케이션 실행**: Docker Compose를 사용하여 프론트엔드와 백엔드 서버를 실행합니다.
    ```bash
    docker-compose up --build -d
    ```
4.  **서비스 확인**: 웹 브라우저에서 `http://localhost:8501` 주소로 접속하여 Streamlit으로 만들어진 UI를 확인합니다.

---
