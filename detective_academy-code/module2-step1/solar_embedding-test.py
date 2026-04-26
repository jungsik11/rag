from langchain_upstage import UpstageEmbeddings
import numpy as np
import os
from dotenv import load_dotenv

# 환경변수 로드
load_dotenv()

# 쿼리 전용 임베딩 모델
query_embeddings = UpstageEmbeddings(model="solar-embedding-1-large-query")

# 문장 전용 임베딩 모델
passage_embeddings = UpstageEmbeddings(model="solar-embedding-1-large-passage")

# 테스트 텍스트
texts = [
    "안녕, 만나서 반가워.",
    "LangChain simplifies the process of building applications with large language models",
    "랭체인 한국어 튜토리얼은 LangChain의 공식 문서, cookbook 및 다양한 실용 예제를 바탕으로 하여 사용자가 LangChain을 더 쉽고 효과적으로 활용할 수 있도록 구성되어 있습니다.",
    "LangChain은 초거대 언어모델로 애플리케이션을 구축하는 과정을 단순화합니다.",
    "Retrieval-Augmented Generation (RAG) is an effective technique for improving AI responses.",
]

# 쿼리 임베딩
embedded_query = query_embeddings.embed_query("LangChain에 대해서 상세히 알려주세요.")
print(f"쿼리 임베딩 차원: {len(embedded_query)}")  # 4096

# 문서 임베딩
embedded_documents = passage_embeddings.embed_documents(texts)

# 유사도 계산
similarity = np.array(embedded_query) @ np.array(embedded_documents).T

# 유사도 기준 내림차순 정렬
sorted_idx = similarity.argsort()[::-1]

# 결과 출력
print("[Query] LangChain에 대해서 상세히 알려주세요.\n====================================")
for i, idx in enumerate(sorted_idx):
    print(f"[{i}] 유사도: {similarity[idx]:.3f} | {texts[idx]}")
    print()