# 🕵️ AI 하이브리드 문서 탐정 (Solaris RAG System)

본 프로젝트는 고도화된 하이브리드 RAG(Retrieval-Augmented Generation) 시스템을 구현한 솔루션입니다. 
문서를 고정 길이로 분할하는 기존 RAG 시스템의 한계를 극복하기 위해 **시맨틱 청킹(Semantic Chunking)**, **가설 답변 기반 쿼리 확장(HyDE)**, **하이브리드 검색(Keyword + Vector)** 및 **Cross-Encoder 기반 재정렬(Re-ranking)** 단계를 결합한 최신 RAG 설계 패턴을 적용하고 있습니다.

이 문서는 시스템의 주요 구성 파일과 동작 방식을 코드 단위로 명확하게 설명합니다.

---

## 🏛️ 전체 시스템 아키텍처

Solaris RAG 시스템은 대용량 법률 및 증거 문서에서 빠르고 정확하게 핵심 논리를 검색하고 구조화된 보고서를 생성하기 위해 다음 파이프라인을 거칩니다.

```mermaid
graph TD
    User([사용자 질문]) --> HyDE[HyDE: 가설 답변 생성 LLM]
    HyDE --> Search{검색 데이터베이스}
    
    %% OpenSearch Flow
    Search -- "OpenSearch 선택" --> OS_Search[OpenSearch: Hybrid Query]
    OS_Search --> OS_Pipeline[Min-Max 정규화 & 산술평균 결합]
    OS_Pipeline -- "상위 15개 후보군" --> Rerank[Cross-Encoder Re-ranker]
    
    %% MongoDB Flow
    Search -- "MongoDB 선택" --> Mongo_Vector[Atlas Vector Search]
    Search -- "MongoDB 선택" --> Mongo_Keyword[Atlas Keyword Search]
    Mongo_Vector --> RRF[Reciprocal Rank Fusion RRF]
    Mongo_Keyword --> RRF
    RRF -- "상위 5개 후보군" --> CoT[LLM: CoT 기반 답변 생성]
    
    Rerank -- "최종 엄선 5개" --> CoT
    CoT --> Report[최종 구조화 수사 보고서 JSON]
```

---

## 💻 코드 단위 주요 구성 요소 설명

### 1. 데이터 인입 및 전처리 (Ingestion Phase)

#### 🧩 `ingest_opensearch.py` (OpenSearch 인입 및 하이브리드 파이프라인 구성)
이 파일은 문서를 읽어 로컬 Ollama의 `bge-m3` 임베딩을 생성하고 OpenSearch 인덱스에 저장합니다. 또한 키워드와 벡터 점수를 50:50으로 정규화하여 합산해 주는 하이브리드 검색 파이프라인(`hybrid-pipeline`)을 생성합니다.

*   **OpenSearch 인덱스 및 매핑 생성 (`create_index_if_not_exists`)**:
    `knn_vector` 데이터 타입을 정의하여 `1024` 차원(`bge-m3` 출력 차원)의 HNSW 알고리즘 기반 벡터 검색 필드를 구성합니다.
    ```python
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
    ```
*   **정규화 하이브리드 파이프라인 등록**:
    키워드(BM25) 점수와 벡터 유사도 점수를 합산할 때 크기 차이로 인한 왜곡을 막기 위해 `min_max` 정규화 기법을 적용한 하이브리드 파이프라인을 OpenSearch에 동적으로 등록합니다.
    ```python
    pipeline_body = {
        "description": "Post processor for hybrid search",
        "phase_results_processors": [
            {
                "normalization-processor": {
                    "normalization": {"technique": "min_max"},
                    "combination": {
                        "technique": "arithmetic_mean",
                        "parameters": {"weights": [0.5, 0.5]}
                    }
                }
            }
        ]
    }
    client.transport.perform_request('PUT', '/_search/pipeline/hybrid-pipeline', body=pipeline_body)
    ```
*   **시맨틱 청킹 및 임베딩 처리**:
    텍스트를 의미가 바뀌는 위치에서 동적으로 쪼개주는 `SemanticChunker`를 사용하고, Ollama API의 과부하를 방지하기 위해 배치 크기(`50`) 단위로 묶어 로컬 `bge-m3` 임베딩을 추출한 후 bulk API로 인덱싱합니다.
    ```python
    text_splitter = SemanticChunker(
        local_embeddings,  # Ollama bge-m3
        breakpoint_threshold_type="percentile"
    )
    # ...
    embeddings = []
    for i in range(0, len(texts), batch_size):
        batch_texts = texts[i:i + batch_size]
        batch_embeddings = local_embeddings.embed_documents(batch_texts)
        embeddings.extend(batch_embeddings)
    ```

---

#### 🧩 `ingest.py` (MongoDB Atlas 하이브리드 인입)
MongoDB Atlas에 문서를 분할하여 저장하는 스크립트입니다. 의미론적 파싱을 거쳐 텍스트를 나눈 후, 고품질 임베딩 모델인 Voyage AI의 `voyage-4-large`를 호출하여 임베딩 데이터를 저장합니다.

*   **Voyage AI 임베딩 생성 및 속도 제한 관리 (Rate Limit Bypass)**:
    Voyage AI 무료 티어 속도 제한(3 RPM, 10K TPM)을 준수하기 위해 배치당 `10`개 단위 청크로 나눈 후 22초 대기 시간을 삽입하여 안정적으로 임베딩을 요청합니다.
    ```python
    batch_size = 10
    for i in range(0, len(chunks), batch_size):
        batch = [c.page_content for c in chunks[i:i + batch_size]]
        time.sleep(22)  # Rate Limit 우회
        response = vo.embed(texts=batch, model=VOYAGE_EMBEDDING_MODEL, input_type="document")
        embeddings = response.embeddings
    ```

---

### 2. 검색 및 리랭킹 파이프라인 (Retrieval & Re-ranking)

#### 🧩 `backend.py` (FastAPI 수사 본부 API 서버)
백엔드 서버는 사용자의 질문을 확장하고 최적의 문서를 검색하여 리랭킹 모델로 최종 정렬한 뒤, 분석 LLM에게 전달해 최종 수사 보고서를 생성합니다.

*   **HyDE (Hypothetical Document Embeddings) 적용**:
    질문 자체가 아닌, **그 질문에 대해 LLM이 미리 써본 가상의 답변**을 조합하여 임베딩 검색을 시도합니다. 이는 질문-문서 매칭 방식보다 답변-문서 매칭 방식이 검색 성공률이 높은 것에 기반합니다.
    ```python
    hyde_prompt = f"질문: {request.query}\n위 질문에 대한 가상의 핵심 답변을 한 문단으로 작성해 주세요."
    hyde_res = hyde_llm.invoke(hyde_prompt).content
    expanded_query = f"{request.query} {hyde_res}"
    q_vector = local_embeddings.embed_query(expanded_query)
    ```

*   **OpenSearch 하이브리드 통합 쿼리 (`opensearch` 분기)**:
    정규화 파이프라인(`hybrid-pipeline`)을 적용하여 질문에 대응하는 키워드 매칭과 HyDE 쿼리 벡터의 k-NN 매칭을 동시에 수행합니다.
    ```python
    os_query = {
        "size": 15,
        "query": {
            "hybrid": {
                "queries": [
                    {"match": {"text": request.query}},
                    {"knn": {"embedding": {"vector": q_vector, "k": 15}}}
                ]
            }
        },
        "_source": ["text", "metadata"]
    }
    res = os_client.search(index="evidence_chunks", body=os_query, search_pipeline="hybrid-pipeline")
    ```

*   **MongoDB Reciprocal Rank Fusion (RRF) 적용 (`mongodb` 분기)**:
    Atlas Vector Search 결과(의미 기반)와 Atlas Search 결과(키워드 기반)의 각 순위를 이용해 점수를 계산하는 RRF 정렬 알고리즘을 사용합니다.
    ```python
    def reciprocal_rank_fusion(vector_results, keyword_results, k=60):
        scores = {}
        for rank, doc in enumerate(vector_results):
            doc_id = str(doc["_id"])
            scores[doc_id] = scores.get(doc_id, 0) + 1 / (k + rank + 1)
            
        for rank, doc in enumerate(keyword_results):
            doc_id = str(doc["_id"])
            scores[doc_id] = scores.get(doc_id, 0) + 1 / (k + rank + 1)
        
        all_docs = {str(d["_id"]): d for d in vector_results + keyword_results}
        sorted_ids = sorted(scores.keys(), key=lambda x: scores[x], reverse=True)
        # ...
        return final_results
    ```

*   **Cross-Encoder 정밀 재정렬 (Re-ranking)**:
    OpenSearch로부터 전달받은 1차 후보군 15개에 대해 `BAAI/bge-reranker-v2-m3` 모델을 실행하여 질문과 문서 간의 정밀한 유사도를 채점하고 가장 관련성이 높은 최상위 `5`개 문서만을 취합합니다.
    ```python
    pairs = [[request.query, cand["text"]] for cand in candidates]
    rerank_scores = reranker.predict(pairs)
    for idx, cand in enumerate(candidates):
        cand["rerank_score"] = float(rerank_scores[idx])
    
    retrieved_chunks = sorted(candidates, key=lambda x: x["rerank_score"], reverse=True)[:5]
    ```

---

### 3. 보고서 생성 (Generation Phase)

*   **사고의 사슬(CoT, Chain of Thought) 및 환각(Hallucination) 차단 지침**:
    수사 보고서를 생성하는 LLM(`gpt-oss`)에 프롬프트를 내려 출력 포맷을 구조화된 JSON으로 지정하고, `"thought_process"` 필드를 선언하게 함으로써 논리적으로 모순 없는 근거 도출을 강제합니다. 또한 근거 자료(Context)에 기재되어 있지 않은 허위 사실을 지어내지 않도록 완벽하게 차단합니다.
    ```python
    system_prompt = """
    당신은 AI 분석관 '솔라리스(Solaris)'입니다. 당신의 임무는 제공된 '증거 자료(Context)'에 기반하여, 
    탐정님의 '수사 지시(Question)'에 대한 '수사 보고서'를 JSON 형식으로 생성하는 것입니다.
    # 임무 지침:
    1. 반드시 한국어로 답변하십시오.
    2. 출력은 반드시 순수 JSON 형태여야 합니다(Markdown 등 다른 형식 제외).
    3. [경고] 반드시 주어진 '증거 자료'에 명시된 내용만 사용하십시오. 증거에 없는 내용은 절대로 지어내지 말고, 증거가 부족하면 '알 수 없음' 또는 '증거 불충분'이라고 명확히 기재하십시오.
    """
    ```

---

### 4. 사용자 인터페이스 (Frontend Phase)

#### 🧩 `frontend.py` (Streamlit 대시보드)
사용자와 실시간으로 상호작용하고, 탐정 수사 기록을 렌더링하는 대시보드입니다.

*   **실시간 성능 분석 패널**:
    백엔드에서 계산해 반환한 수행 시간(`query_performance`) 메트릭을 UI 상단에 실시간으로 표시하여 시스템의 오버헤드를 한눈에 확인할 수 있게 돕습니다.
    ```python
    cols = st.columns(3)
    if "opensearch_ms" in query_perf:
        cols[0].metric("Ollama 임베딩", f"{query_perf.get('embedding_ms', 0):.0f} ms")
        cols[1].metric("OpenSearch k-NN", f"{query_perf.get('opensearch_ms', 0):.0f} ms")
    else:
        cols[0].metric("Voyage AI 임베딩", f"{query_perf.get('embedding_ms', 0):.0f} ms")
        cols[1].metric("Atlas 하이브리드", f"{query_perf.get('atlas_search_ms', 0):.0f} ms")
    
    cols[2].metric("Ollama (gpt-oss)", f"{query_perf.get('llm_generation_ms', 0):.0f} ms")
    ```

---

## 🛠️ 컨테이너 구성 및 실행 방법 (Neo4j 제외 버전)

프로젝트 루트 폴더에는 Neo4j가 제외된 경량 하이브리드 RAG 컨테이너 정보가 `docker-compose.yml`로 선언되어 있습니다.

### 1. `docker-compose.yml` 구성 파일
```yaml
services:
  # 🔍 OpenSearch 데이터베이스
  opensearch:
    image: opensearchproject/opensearch:latest
    container_name: opensearch-node
    environment:
      - discovery.type=single-node
      - bootstrap.memory_lock=true
      - "OPENSEARCH_JAVA_OPTS=-Xms1024m -Xmx1024m"
      - OPENSEARCH_INITIAL_ADMIN_PASSWORD=StrongPassword123!
    ulimits:
      memlock:
        soft: -1
        hard: -1
      nofile:
        soft: 65536
        hard: 65536
    ports:
      - "9200:9200"
      - "9600:9600"
    volumes:
      - opensearch-data:/usr/share/opensearch/data

  # 📊 OpenSearch 대시보드
  opensearch-dashboards:
    image: opensearchproject/opensearch-dashboards:latest
    container_name: opensearch-dashboards
    ports:
      - "5601:5601"
    environment:
      - OPENSEARCH_HOSTS=["https://opensearch:9200"]
      - OPENSEARCH_USERNAME=admin
      - OPENSEARCH_PASSWORD=StrongPassword123!
    depends_on:
      - opensearch

  # 🕵️ AI 문서 탐정 백엔드 (FastAPI)
  backend:
    build: .
    container_name: rag-backend
    ports:
      - "8001:8001"
    env_file:
      - .env
    environment:
      - OLLAMA_URL=http://host.docker.internal:11434
      - OPENSEARCH_URL=https://opensearch:9200
    command: ["python", "backend.py"]
    extra_hosts:
      - "host.docker.internal:host-gateway"
    depends_on:
      - opensearch

  # 🚀 AI 문서 탐정 대시보드 (Streamlit)
  frontend:
    build: .
    container_name: rag-frontend
    ports:
      - "8501:8501"
    env_file:
      - .env
    environment:
      - API_ENDPOINT=http://backend:8001/query
    command: ["streamlit", "run", "frontend.py", "--server.port=8501", "--server.address=0.0.0.0"]
    depends_on:
      - backend

volumes:
  opensearch-data:
```

### 2. 컨테이너 기동 및 로컬 서비스 주소
컨테이너 빌드 및 백그라운드 실행:
```bash
docker compose up -d --build
```

실행 후 브라우저를 통해 아래 주소로 접속 가능합니다.
*   **Streamlit 대시보드**: `http://localhost:8501`
*   **FastAPI API 문서**: `http://localhost:8001/docs`
*   **OpenSearch Dashboards**: `http://localhost:5601` (ID: `admin`, PW: `StrongPassword123!`)

### 3. 통합 데이터 파이프라인(Ingestion) 실행 명령어
데이터가 변경되거나 최초 구동 시 터미널에서 전체 서비스(Ollama, OpenSearch, MongoDB) 연결 상태를 자동으로 검증하고 인입을 동시 수행하는 파이프라인 오케스트레이터를 실행합니다:

```bash
# 로컬 가상 환경 패키지 활성화 및 통합 파이프라인 실행
.venv/bin/python run_pipeline.py
```
*(이미 데이터베이스에 적재된 파일들은 자동으로 건너뛰어(idempotent) 중복 적재되지 않으며, 인입 완료 후 데이터베이스별 저장 문서 개수 통계 보고서가 요약 출력됩니다.)*
