# RAG 성능 평가 결과 (OpenSearch + Local Ollama gpt-oss)

## Ragas 평가 요약

*모든 다른 프레임워크를 제거하고 Ragas 단독으로 10개 샘플을 평가했습니다.*

| 프레임워크 | Faithfulness (사실성/환각여부) | Answer Relevance (답변 관련성) |
|---|---|---|
| **Ragas** | 0.99 | 0.92 |

* **Faithfulness**: LLM이 주어진 문서(Context)의 내용만을 바탕으로 답변을 작성했는지 평가합니다.
* **Answer Relevance**: 사용자의 질문 의도를 명확하게 파악하고 관련된 답변을 했는지 평가합니다.
