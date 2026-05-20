# 1. Base Image - uv 공식 이미지 사용 (고속 빌드)
FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim

# 2. 작업 디렉토리 설정
WORKDIR /app

# 시스템 의존성 설치 (psutil 등 컴파일이 필요한 패키지용)
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    python3-dev \
    && rm -rf /var/lib/apt/lists/*

# 3. 환경 변수 설정
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH"

# 4. 의존성 파일 복사 및 설치 (캐싱 최적화)
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-install-project --no-dev

# 5. 소스 코드 및 필요 리소스 복사
COPY . .

# 6. 프로젝트 대상을 설치하여 실행 가능한 상태로 만듦
RUN uv sync --frozen --no-dev

# 7. 기본 포트 설정 (백엔드 기준, 컴포즈에서 재정의됨)
EXPOSE 8001 8501

# 실행 명령어는 docker-compose.yml에서 각각 지정합니다.
