# Upstage Document Parsing API + MongoDB Atlas 연동

Upstage Document Parsing API와 MongoDB Atlas 연동을 위한 Python 스크립트입니다.

## 사전 요구사항

### Ubuntu 22.04 환경
- Ubuntu 22.04 LTS
- Python 3.10+
- sudo 권한

### 외부 서비스
- MongoDB Atlas 계정 및 클러스터
- Upstage API 키

## 설치 및 설정

### 1. 자동 설치 (권장)

```bash
# 스크립트 실행 권한 부여
chmod +x setup.sh

# 자동 설치 실행
./setup.sh
```

### 2. 수동 설치

```bash
# 시스템 패키지 업데이트
sudo apt update && sudo apt upgrade -y

# Python 및 필수 패키지 설치
sudo apt install -y python3 python3-pip python3-venv curl wget git

# 가상환경 생성 및 활성화
python3 -m venv venv
source venv/bin/activate

# Python 패키지 설치
pip install --upgrade pip
pip install -r requirements.txt

# 실행 권한 부여
chmod +x document_parser.py test_document_parser.py
```

## 환경변수 설정

```bash
# Upstage API 키 설정
export UPSTAGE_API_KEY="your_upstage_api_key_here"

# MongoDB Atlas 연결 문자열 설정
export MONGO_URI="mongodb+srv://<username>:<password>@detective.pzjfthz.mongodb.net/"
```

## 사용법

### 1. 환경 테스트

```bash
# 가상환경 활성화
source venv/bin/activate

# 테스트 실행
python3 test_document_parser.py sample.pdf
```

### 2. 문서 처리

```bash
# 기본 사용법
python3 document_parser.py --file sample.pdf

# 고급 옵션
python3 document_parser.py \
  --file sample.pdf \
  --api-key "your_api_key" \
  --mongo-uri "your_mongo_uri" \
  --db-name "custom_db" \
  --collection-name "custom_collection"
```

## 지원 파일 형식

- PDF (.pdf)
- 이미지 파일 (.jpg, .jpeg, .png)
- 문서 파일 (.docx, .doc)

## 데이터 구조

MongoDB에 저장되는 문서 구조:

```json
{
  "file_info": {
    "original_path": "파일경로",
    "file_name": "파일명",
    "file_size": 1234567,
    "uploaded_at": "2024-01-01T00:00:00Z"
  },
  "parsing_info": {
    "parsed_at": "2024-01-01T00:00:00Z",
    "api_version": "v1",
    "status": "completed"
  },
  "content": {
    // Upstage API 응답 데이터
  },
  "elements": [
    // 파싱된 요소들
  ],
  "metadata": {
    "total_elements": 10,
    "document_type": "invoice",
    "confidence_score": 0.95
  }
}
```

## 문제 해결

### MongoDB 연결 오류
- 연결 문자열 확인
- 네트워크 접근 권한 확인
- 사용자 인증 정보 확인

### API 호출 오류
- API 키 유효성 확인
- 파일 크기 제한 (10MB) 확인
- 네트워크 연결 확인

### 권한 오류
```bash
# 실행 권한 부여
chmod +x document_parser.py test_document_parser.py
```

## 보안 고려사항

1. **API 키 보호**: 환경변수로 설정하고 코드에 하드코딩하지 않음
2. **MongoDB 보안**: Atlas 네트워크 액세스 설정 확인
3. **파일 업로드**: 신뢰할 수 있는 파일만 처리

## 로그 확인

```bash
# 실시간 로그 확인
tail -f /var/log/syslog | grep document_parser

# 스크립트 로그 확인
python3 document_parser.py --file sample.pdf 2>&1 | tee parser.log
``` 