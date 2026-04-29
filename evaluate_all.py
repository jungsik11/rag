import os
import json
import time
import asyncio
import pandas as pd
import re
from dotenv import load_dotenv

# --- Ragas Imports ---
from ragas.metrics import Faithfulness, AnswerRelevancy
from ragas import evaluate as ragas_evaluate
from ragas.run_config import RunConfig
from datasets import Dataset
from langchain_ollama import OllamaEmbeddings, ChatOllama
from langchain_core.outputs import ChatResult
from sentence_transformers import CrossEncoder

load_dotenv(override=True)

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434")

# --- Custom Ollama Wrapper (Timeout & JSON Extraction) ---
class RobustOllama(ChatOllama):
    def _extract_json(self, text):
        # Extract everything from the first '{' or '[' to the last '}' or ']'
        match = re.search(r'(\{.*\}|\[.*\])', text, re.DOTALL)
        if match:
            return match.group(1)
        return text.replace("```json\n", "").replace("```json", "").replace("```", "").strip()

    def invoke(self, input, *args, **kwargs):
        res = super().invoke(input, *args, **kwargs)
        if isinstance(res.content, str):
            res.content = self._extract_json(res.content)
        return res

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        res = super()._generate(messages, stop=stop, run_manager=run_manager, **kwargs)
        if res.generations:
            for gen in res.generations:
                if isinstance(gen.text, str):
                    gen.text = self._extract_json(gen.text)
                if hasattr(gen, "message") and isinstance(gen.message.content, str):
                    gen.message.content = gen.text
        return res

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        res = await super()._agenerate(messages, stop=stop, run_manager=run_manager, **kwargs)
        if res.generations:
            for gen in res.generations:
                if isinstance(gen.text, str):
                    gen.text = self._extract_json(gen.text)
                if hasattr(gen, "message") and isinstance(gen.message.content, str):
                    gen.message.content = gen.text
        return res

eval_llm = RobustOllama(
    model="gpt-oss", 
    temperature=0, 
    base_url=OLLAMA_URL
)

eval_embeddings = OllamaEmbeddings(model="bge-m3", base_url=OLLAMA_URL)
reranker = CrossEncoder("BAAI/bge-reranker-v2-m3")

def generate_answer(query: str, contexts: list) -> str:
    context_str = "\n".join(contexts)
    prompt = f"""[경고] 반드시 아래의 '제공된 정보'만 사용하여 질문에 답하십시오. 정보에 없는 내용은 절대로 지어내지 말고, 정보가 부족하면 '알 수 없음'이라고 기재하십시오.
먼저 질문에 답하기 위해 정보를 어떻게 조합할지 속으로 논리적으로 생각한 후, 최종 답변을 깔끔하게 작성하십시오.

제공된 정보:
{context_str}

질문: {query}
답변:"""
    return eval_llm.invoke(prompt).content

def run_evaluations():
    print("🚀 Generating answers using Robust Ollama gpt-oss...")
    with open("eval_dataset.json", "r", encoding="utf-8") as f:
        dataset = json.load(f)
        
    data_for_ragas = {"question": [], "answer": [], "contexts": []}
    
    from evaluate import os_client
    
    # Evaluate 10 items
    for item in dataset[:10]:  
        query = item["question"]
        
        # 1. HyDE
        hyde_prompt = f"질문: {query}\n위 질문에 대한 가상의 핵심 답변을 한 문단으로 작성해 주세요."
        hyde_res = eval_llm.invoke(hyde_prompt).content
        expanded_query = f"{query} {hyde_res}"
        
        # 2. Embedding
        q_vector = eval_embeddings.embed_query(expanded_query)
        
        # 3. Retrieve 10 candidates
        os_query = {
            "size": 10,
            "query": {
                "hybrid": {
                    "queries": [
                        {"match": {"text": query}},
                        {"knn": {"embedding": {"vector": q_vector, "k": 10}}}
                    ]
                }
            },
            "_source": ["text"]
        }
        res = os_client.search(index="evidence_chunks", body=os_query, search_pipeline="hybrid-pipeline")
        candidates = [hit["_source"].get("text", "") for hit in res["hits"]["hits"]]
        
        # 4. Rerank
        if candidates:
            pairs = [[query, cand] for cand in candidates]
            scores = reranker.predict(pairs)
            scored_candidates = sorted(zip(candidates, scores), key=lambda x: x[1], reverse=True)
            contexts = [c[0] for c in scored_candidates[:3]]
        else:
            contexts = []
        
        answer = generate_answer(query, contexts)
        
        data_for_ragas["question"].append(query)
        data_for_ragas["answer"].append(answer)
        data_for_ragas["contexts"].append(contexts)
        
    print("✅ Answers generated. Starting Ragas evaluation...")
    
    # 2. Ragas
    ragas_faithfulness, ragas_relevancy = 0.0, 0.0
    try:
        # Prevent timeout with very long timeout and 1 worker
        config = RunConfig(max_workers=1, timeout=3600)
        ragas_ds = Dataset.from_dict(data_for_ragas)
        ragas_res = ragas_evaluate(
            ragas_ds, 
            metrics=[Faithfulness(), AnswerRelevancy()], 
            llm=eval_llm, 
            embeddings=eval_embeddings,
            run_config=config,
            raise_exceptions=False
        )
        print("Ragas Raw Result:", ragas_res)
        df = ragas_res.to_pandas()
        
        ragas_faithfulness = df["faithfulness"].mean() if "faithfulness" in df else 0.0
        ragas_relevancy = df["answer_relevancy"].mean() if "answer_relevancy" in df else 0.0
        
        # In case mean is NaN
        if pd.isna(ragas_faithfulness): ragas_faithfulness = 0.0
        if pd.isna(ragas_relevancy): ragas_relevancy = 0.0
        
        df.to_csv("ragas_detailed_results.csv", index=False)
        print("✅ Detailed Ragas results saved to ragas_detailed_results.csv")
    except Exception as e:
        print(f"Ragas Error: {e}")
        import traceback
        traceback.print_exc()
        
    # 3. Format to Markdown
    md_content = f"""# RAG 성능 평가 결과 (OpenSearch + Local Ollama gpt-oss)

## Ragas 평가 요약

*모든 다른 프레임워크를 제거하고 Ragas 단독으로 10개 샘플을 평가했습니다.*

| 프레임워크 | Faithfulness (사실성/환각여부) | Answer Relevance (답변 관련성) |
|---|---|---|
| **Ragas** | {ragas_faithfulness:.2f} | {ragas_relevancy:.2f} |

* **Faithfulness**: LLM이 주어진 문서(Context)의 내용만을 바탕으로 답변을 작성했는지 평가합니다.
* **Answer Relevance**: 사용자의 질문 의도를 명확하게 파악하고 관련된 답변을 했는지 평가합니다.
"""
    with open("eval_results.md", "w", encoding="utf-8") as f:
        f.write(md_content)
        
    print("🎉 All evaluations finished! Results saved to eval_results.md")

if __name__ == "__main__":
    import warnings
    warnings.filterwarnings("ignore")
    run_evaluations()
