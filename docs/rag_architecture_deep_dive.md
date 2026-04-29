# 🛡️ Advanced RAG Architecture Deep Dive: Solaris Project

본 문서는 Solaris 프로젝트에 적용된 고도화된 RAG(Retrieval-Augmented Generation) 파이프라인의 아키텍처와 각 단계별 튜닝 기술을 상세히 설명합니다. 단순히 문서를 찾아주는 수준을 넘어, 추론 능력과 정확도를 극한으로 끌어올린 아키텍처입니다.

---

## 1. 데이터 인입 및 가공 (Ingestion Phase)

### 🧩 시맨틱 청킹 (Semantic Chunking)
*   **기술**: `LangChain Experimental SemanticChunker`
*   **설명**: 문서를 고정된 글자 수(Recursive Character)로 자르는 대신, 문장 간의 **의미적 유사도**를 분석하여 자릅니다.
*   **작동 원리**: 문장들을 벡터로 변환한 후, 인접한 문장 사이의 거리가 갑자기 멀어지는 지점(Breakpoint)을 찾아냅니다. 
*   **장점**: 하나의 청크가 하나의 완결된 의미를 담게 되어, 검색 시 문맥이 잘리는 현상을 원천 방지합니다.

---

## 2. 검색 최적화 (Retrieval Phase)

### 🔍 하이브리드 검색 (Hybrid Search)
*   **기술**: `OpenSearch Hybrid Query (BM25 + k-NN)`
*   **설명**: 키워드 기반의 전통적 검색(BM25)과 의미 기반의 벡터 검색(k-NN)을 결합합니다.
*   **작동 원리**: 
    1.  사용자 질문에서 핵심 단어를 뽑아 BM25 점수를 매깁니다.
    2.  질문의 의미를 임베딩(`bge-m3`)하여 벡터 유사도 점수를 매깁니다.
    3.  `Normalization Processor`를 통해 두 점수를 5:5 비율로 정규화하여 합산합니다.
*   **장점**: 고유 명사(법안 번호, 모델명)는 키워드로 잡고, 추상적인 질문은 벡터로 잡아 검색 누락을 최소화합니다.

### 🚀 HyDE (Hypothetical Document Embeddings - 쿼리 확장)
*   **기술**: `LLM Query Expansion`
*   **설명**: 사용자의 질문을 그대로 검색하지 않고, LLM이 미리 '가짜 답변'을 써보게 합니다.
*   **작동 원리**: 
    - 사용자가 "예비군 훈련 보상비"라고 물으면, LLM이 "예비군 훈련에 참여한 사람에게는 하루 15,000원의 보상비가 지급된다..."와 같은 **가상의 답변**을 먼저 생성합니다.
    - 이 가상 답변을 원본 질문과 합쳐서 벡터 검색을 수행합니다.
*   **장점**: 질문과 답변의 형태 차이에서 오는 검색 실패를 방지하고, 정답에 더 가까운 문서를 찾아오게 합니다.

---

## 3. 정밀 재정렬 (Re-ranking Phase)

### ⚖️ Cross-Encoder Re-ranker
*   **기술**: `BAAI/bge-reranker-v2-m3`
*   **설명**: 검색 엔진이 가져온 상위 15개의 후보군을 다시 한번 꼼꼼하게 검토합니다.
*   **작동 원리**: 
    - 1단계(OpenSearch)가 '빠르게' 후보를 골라온다면, 2단계(Re-ranker)는 질문과 각 문서를 1:1로 대조하여 **진짜 연관성**을 채점합니다.
    - 0~1 사이의 정밀한 점수로 정렬하여 가장 완벽한 상위 5개만 생성 단계로 넘깁니다.
*   **장점**: 검색 결과에 섞인 '비슷해 보이지만 정답은 아닌' 노이즈 문서를 완벽하게 제거합니다.

---

## 4. 답변 생성 (Generation Phase)

### 🧠 Chain of Thought (CoT - 사고의 사슬)
*   **기술**: `Thought Process field in JSON`
*   **설명**: LLM이 대답을 내놓기 전, 반드시 자신의 논리적 사고 과정을 먼저 서술하도록 강제합니다.
*   **작동 원리**: 
    - 출력 JSON 형식의 가장 첫 번째 필드로 `"thought_process"`를 할당합니다.
    - AI는 "이 질문은 어떤 법령을 참조해야 하며, 해당 법령의 몇 조를 근거로 결론을 낼 것인가"를 먼저 글로 씁니다.
*   **장점**: AI가 대답 도중 스스로 논리적 모순을 발견하게 되어 환각(Hallucination)이 극적으로 줄어듭니다.

### 🚫 환각 방지 시스템 (Hallucination Prevention)
*   **기술**: `Strict System Prompting`
*   **설명**: "주어진 문서에 없는 내용은 절대로 지어내지 말 것"이라는 강력한 시스템 제약 조건을 겁니다.
*   **장점**: 데이터에 근거하지 않은 AI의 자의적 해석을 방지하여 수사 보고서의 신뢰도를 보장합니다.

---

## 아키텍처 요약도

```mermaid
graph TD
    User([사용자 질문]) --> HyDE[HyDE: 가설 답변 생성]
    HyDE --> Hybrid[OpenSearch: 하이브리드 검색]
    Hybrid -- "상위 15개 후보" --> Rerank[Cross-Encoder: 정밀 재정렬]
    Rerank -- "최종 엄선 5개" --> CoT[LLM: CoT 기반 답변 생성]
    CoT --> Report[최종 수사 보고서]
```

Solaris RAG 시스템은 위와 같은 4단계 파이프라인을 통해, 단순한 챗봇을 넘어선 전문적인 AI 분석관으로서의 성능을 제공합니다.
