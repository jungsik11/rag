from langchain_upstage import UpstageEmbeddings
import numpy as np
import os
from dotenv import load_dotenv

# 환경변수 로드
load_dotenv()

# 임베딩 모델 초기화
passage_embeddings = UpstageEmbeddings(model="solar-embedding-1-large-passage")

# 한국어-영어 쌍
korean_english_pairs = [
    ("데이터베이스 성능 최적화", "Database Performance Optimization"),
    ("인공지능 기술 발전", "Artificial Intelligence Technology Development"),
    ("머신러닝 모델 학습", "Machine Learning Model Training")
]

# 각 언어별 임베딩
korean_texts = [pair[0] for pair in korean_english_pairs]
english_texts = [pair[1] for pair in korean_english_pairs]

korean_embeddings = passage_embeddings.embed_documents(korean_texts)
english_embeddings = passage_embeddings.embed_documents(english_texts)

# 언어 간 유사도 확인
for i, (korean, english) in enumerate(korean_english_pairs):
    similarity = np.dot(korean_embeddings[i], english_embeddings[i])
    print(f"한국어: {korean}")
    print(f"영어: {english}")
    print(f"유사도: {similarity:.3f}\n")