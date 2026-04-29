# Ragas 평가 프레임워크 동작 원리 및 코드 상세 분석

이 문서에서는 Ragas(Retrieval Augmented Generation Assessment)가 RAG 시스템의 성능을 어떻게 평가하는지, 그리고 현재 백그라운드에서 실행 중인 `evaluate_all.py` 코드가 Ragas와 어떻게 상호작용하는지 단계별로 상세히 설명합니다.

---

## 1. Ragas 평가의 핵심 흐름 (evaluate_all.py)

현재 우리의 스크립트에서 Ragas를 호출하는 핵심 코드는 다음과 같습니다.

```python
# Ragas 평가 시작 코드
ragas_ds = Dataset.from_dict(data_for_ragas)
ragas_res = ragas_evaluate(
    ragas_ds, 
    metrics=[Faithfulness(), AnswerRelevancy()], 
    llm=eval_llm, 
    embeddings=eval_embeddings,
    run_config=config,
    raise_exceptions=False
)
```

1. **데이터 준비 (`ragas_ds`)**: Ragas는 평가를 위해 3가지 필수 데이터를 요구합니다.
   - `question`: 사용자가 한 질문
   - `contexts`: 검색 엔진(OpenSearch)이 찾아준 참고 문서들
   - `answer`: LLM(현재 gpt-oss)이 작성한 최종 답변
2. **평가관 지정 (`llm=eval_llm`, `embeddings=eval_embeddings`)**: Ragas 자체가 점수를 매기는 것이 아니라, **Ragas가 심사위원 역할을 할 LLM에게 프롬프트를 보내 점수를 대신 매기게** 합니다. 
3. **평가 지표 (`metrics`)**: 우리는 현재 `Faithfulness`와 `AnswerRelevancy` 두 가지 지표를 사용하고 있습니다.

---

## 2. 평가 지표별 내부 동작 원리

Ragas가 내부적으로 LLM에게 어떤 프롬프트를 보내어 점수를 계산하는지 분석해 보겠습니다.

### 💡 Metric 1: Faithfulness (사실성 / 환각 여부)
**목적**: LLM이 지어낸 말(Hallucination)을 하지 않고, 오직 검색된 문서(`contexts`)에 있는 내용만으로 답변(`answer`)을 했는지 평가합니다.

> [!NOTE]
> **Ragas의 내부 채점 2단계 프로세스**
> 
> **[Step 1] 주장 추출 (Statement Extraction)**
> Ragas는 LLM에게 질문(`question`)과 답변(`answer`)을 주고 다음과 같이 명령합니다.
> *"주어진 질문과 답변을 보고, 답변에 포함된 정보들을 개별 문장(Statement) 단위로 쪼개어 추출해라."*
> 
> **[Step 2] 사실성 검증 (Verification)**
> Ragas는 추출된 개별 문장들과 검색된 문서(`contexts`)를 다시 LLM에게 주면서 명령합니다.
> *"이 문장들이 주어진 문서 내용으로 증명(지원)되는지 참(Yes)/거짓(No)으로 판별해라."*

* **점수 계산 공식**: `(문서로 증명된 문장의 수) / (추출된 전체 문장의 수)`
* **비용/시간**: 답변 하나를 평가하기 위해 LLM을 **최소 2번 이상 호출**해야 합니다.

---

### 💡 Metric 2: Answer Relevancy (답변 관련성)
**목적**: LLM의 답변이 사용자의 질문 의도를 정확하게 파악하고 핵심을 찌르는 답변을 했는지 평가합니다.

> [!TIP]
> **Ragas의 내부 채점 3단계 프로세스 (역엔지니어링 방식)**
> 
> **[Step 1] 질문 역추론 (Reverse Question Generation)**
> Ragas는 재미있게도 원본 질문을 숨긴 채, LLM에게 답변(`answer`)만 줍니다.
> *"이 답변을 보고, 원래 사용자가 어떤 질문을 했을지 질문 3개를 유추해서 만들어봐."*
> 
> **[Step 2] 벡터 임베딩 변환 (Embedding)**
> Ragas는 LLM이 유추해 낸 가짜 질문 3개와 사용자의 진짜 원본 질문(`question`)을 모두 임베딩 모델(`bge-m3`)을 통해 벡터(숫자 배열)로 변환합니다.
> 
> **[Step 3] 코사인 유사도 계산 (Cosine Similarity)**
> 가짜 질문들과 진짜 질문 간의 유사도를 계산합니다. 만약 답변이 핵심을 찌르고 있다면 역으로 유추해 낸 질문도 원본 질문과 똑같을 것이므로 유사도 점수가 매우 높게(1.0에 가깝게) 나옵니다. 반면 동문서답을 했다면 유사도가 낮게 나옵니다.

* **비용/시간**: LLM을 통해 질문 3개를 생성해야 하며, 임베딩 모델 연산까지 추가됩니다.

---

## 3. 로컬 모델(gpt-oss) 사용 시 왜 이렇게 오래 걸릴까?

앞선 동작 원리를 보면, 10개의 질문을 평가하기 위해 Ragas가 내부적으로 수행하는 작업량은 엄청납니다.

- **1문제 당 LLM 호출 횟수**: 
  1. 우리가 답변을 생성할 때 (1번)
  2. Faithfulness를 위해 주장을 쪼갤 때 (1번)
  3. Faithfulness를 위해 참/거짓 판별할 때 (1번 이상)
  4. Answer Relevancy를 위해 가짜 질문을 3개 생성할 때 (1번)
- **결과**: 문제 1개당 LLM을 평균 4번씩 호출해야 합니다. 현재 사용 중인 로컬 모델이 대답을 한 번 하는 데 30초~1분이 걸린다고 가정하면, 1문제당 **평균 3분 ~ 5분**이 소요되며 10문제는 약 30분 ~ 50분이 걸리게 됩니다.

---

## 4. 로컬 환경의 치명적 문제점과 우리의 해결책 (Custom Regex)

가장 큰 문제는 Ragas가 위 단계들을 거치면서 LLM에게 **반드시 특정 JSON 양식으로 대답할 것**을 요구한다는 점입니다.

```json
// Ragas가 요구하는 완벽한 JSON 예시
{
  "statements": [
    "전자금융거래 책임은 제9조에 명시되어 있다.",
    "이용자의 고의나 중과실이 있으면 책임이 면제될 수 있다."
  ]
}
```

하지만 로컬 오픈소스 모델(`gpt-oss`, `llama3.1`)들은 대화형 챗봇으로 학습되었기 때문에 다음과 같이 엉뚱한 대화를 섞어버립니다.

```text
// 로컬 모델의 실제 출력 예시
네, 알겠습니다. 요청하신 문장 분리 결과를 JSON으로 드리겠습니다.
```json
{
  "statements": [ ... ]
}
```
도움이 되셨길 바랍니다!
```

이런 출력이 나오면 기존 구버전 Ragas는 파싱에 실패하여 0점(NaN)을 줘버렸습니다. 그래서 우리는 `evaluate_all.py`에 다음과 같은 **강력한 정규표현식 추출기**를 만들어 덮어씌웠습니다.

```python
# evaluate_all.py 내부의 커스텀 파서
def _extract_json(self, text):
    # 정규표현식을 통해 앞뒤의 잡담을 무시하고 오직 처음 등장하는 '{' 또는 '[' 부터 
    # 마지막으로 닫히는 '}' 또는 ']' 부분까지만 강제로 도려내서 반환합니다.
    match = re.search(r'(\{.*\}|\[.*\])', text, re.DOTALL)
    if match:
        return match.group(1)
    return text.replace("```json\n", "").replace("```json", "").replace("```", "").strip()
```

이 커스텀 클래스(`RobustOllama`)가 적용됨으로써, 현재 백그라운드에서 돌아가고 있는 평가는 파싱 에러 없이 무사히 JSON만 추출하여 정상적인 점수를 계산해 내고 있습니다.
