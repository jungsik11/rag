from langchain_upstage import UpstageEmbeddings
import numpy as np
import os
from dotenv import load_dotenv

# 환경변수 로드
load_dotenv()

# 임베딩 모델 초기화
passage_embeddings = UpstageEmbeddings(model="solar-embedding-1-large-passage")

# 테스트 문장들
sentences = [
    "데이터베이스 성능을 최적화하는 방법",
    "DB 속도를 향상시키는 기법",
    "오늘 날씨가 좋네요",
    "금일 기상 상태가 양호합니다",
    "계약서에서 리스크를 분석해야 한다",
    "법적 위험 요소를 검토해야 한다"
]

# 임베딩 생성
embeddings = passage_embeddings.embed_documents(sentences)

# 유사도 매트릭스 계산
similarity_matrix = np.zeros((len(sentences), len(sentences)))
for i in range(len(sentences)):
    for j in range(len(sentences)):
        similarity_matrix[i][j] = np.dot(embeddings[i], embeddings[j])

print("의미적 유사도 매트릭스:")
for i, sentence in enumerate(sentences):
    print(f"{i}: {sentence}")
print("\n유사도 (0~1, 높을수록 유사):")
print(similarity_matrix)