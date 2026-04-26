#!/usr/bin/env python3
"""
Upstage Document Parsing API 호출 및 MongoDB Atlas 저장 스크립트
Ubuntu 22.04 환경용

사용법:
1. python3 document_parser.py --filepath <디렉토리 경로> --api-key <UPSTAGE_API_KEY> --mongo-uri <MONGO_URI>
2. 또는 환경변수로 설정: export UPSTAGE_API_KEY="your_key" && export MONGO_URI="your_uri"
"""

import os
import sys
import json
import argparse
import requests
import glob
from datetime import datetime
from typing import Dict, Any, Optional
from urllib.parse import urlparse
import logging
import pymongo
from pymongo import MongoClient
from pymongo.errors import ServerSelectionTimeoutError, ConnectionFailure

# 로깅 설정
logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)


class DocumentParser:
    """Upstage Document Parsing API와 MongoDB Atlas 연동 클래스"""

    def __init__(
        self,
        api_key: str,
        mongo_uri: str,
        db_name: str = "detective_academy",
        collection_name: str = "evidence_documents",
    ):
        """
        DocumentParser 초기화

        Args:
            api_key: Upstage API 키
            mongo_uri: MongoDB Atlas 연결 문자열
            db_name: 데이터베이스 이름
            collection_name: 컬렉션 이름
        """
        self.api_key = api_key
        self.mongo_uri = mongo_uri
        self.db_name = db_name
        self.collection_name = collection_name
        self.upstage_api_url = "https://api.upstage.ai/v1/document-digitization"

        # MongoDB 클라이언트 초기화
        self.mongo_client = None
        self.db = None
        self.collection = None

        # MongoDB 연결
        self._connect_mongodb()

    def _connect_mongodb(self):
        """MongoDB Atlas에 연결"""
        try:
            # MongoDB 연결 옵션 설정 (timeout 포함)
            self.mongo_client = MongoClient(
                self.mongo_uri,
                serverSelectionTimeoutMS=10000,  # 서버 선택 타임아웃: 10초
                connectTimeoutMS=10000,  # 연결 타임아웃: 10초
                socketTimeoutMS=30000,  # 소켓 타임아웃: 30초
                maxPoolSize=10,  # 최대 연결 풀 크기
                retryWrites=True,  # 쓰기 재시도 활성화
            )

            # 연결 테스트 (ping 명령으로 서버 응답 확인)
            self.mongo_client.admin.command("ping")

            # 데이터베이스와 컬렉션 초기화
            self.db = self.mongo_client[self.db_name]
            self.collection = self.db[self.collection_name]

            logger.info(
                f"MongoDB Atlas 연결 성공: {self.db_name}.{self.collection_name}"
            )

        except ServerSelectionTimeoutError as e:
            logger.error(f"MongoDB 서버 선택 타임아웃: {e}")
            raise Exception(
                f"MongoDB 서버에 연결할 수 없습니다. 네트워크 연결과 URI를 확인하세요."
            )
        except ConnectionFailure as e:
            logger.error(f"MongoDB 연결 실패: {e}")
            raise Exception(
                f"MongoDB 연결에 실패했습니다. URI와 인증 정보를 확인하세요."
            )
        except Exception as e:
            logger.error(f"MongoDB 연결 중 예상치 못한 오류: {e}")
            raise

    def call_document_parsing_api(self, file_path: str) -> Dict[str, Any]:
        """
        단계 1: Upstage Document Parsing API 호출

        Args:
            file_path: 파싱할 파일 경로

        Returns:
            API 응답 데이터
        """
        logger.info(f"Document Parsing API 호출 시작: {file_path}")

        # 파일 존재 확인
        if not os.path.exists(file_path):
            raise FileNotFoundError(f"파일을 찾을 수 없습니다: {file_path}")

        # 파일 크기 확인 (업로드 제한 체크)
        file_size = os.path.getsize(file_path)
        if file_size > 10 * 1024 * 1024:  # 10MB 제한
            raise ValueError(f"파일 크기가 너무 큽니다: {file_size} bytes (최대 10MB)")

        # 파일 업로드를 위한 multipart/form-data 요청
        try:
            with open(file_path, "rb") as file:
                files = {"document": file}

                # API 호출
                response = requests.post(
                    self.upstage_api_url,
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    data={"base64_encoding": "['figure']", "model": "document-parse"},
                    files=files,
                    timeout=60,  # 60초 타임아웃
                )

                if response.status_code == 200:
                    result = response.json()
                    logger.info("Document Parsing API 호출 성공")
                    return result
                else:
                    logger.error(
                        f"API 호출 실패: {response.status_code} - {response.text}"
                    )
                    raise Exception(f"API 호출 실패: {response.status_code}")

        except requests.exceptions.RequestException as e:
            logger.error(f"API 요청 중 오류 발생: {e}")
            raise
        except Exception as e:
            logger.error(f"파일 처리 중 오류 발생: {e}")
            raise

    def save_to_mongodb(
        self, parsed_data: Dict[str, Any], original_file_path: str
    ) -> str:
        """
        단계 2: MongoDB Atlas에 파싱된 데이터 저장

        Args:
            parsed_data: Document Parsing API 응답 데이터
            original_file_path: 원본 파일 경로

        Returns:
            저장된 문서의 ObjectId
        """
        logger.info("MongoDB Atlas에 데이터 저장 시작")

        try:
            # 저장할 문서 구조 생성
            document = {
                "file_info": {
                    "original_path": original_file_path,
                    "file_name": os.path.basename(original_file_path),
                    "file_size": os.path.getsize(original_file_path),
                    "uploaded_at": datetime.utcnow(),
                },
                "parsing_info": {
                    "parsed_at": datetime.utcnow(),
                    "api_version": "v1",
                    "status": "completed",
                },
                "content": parsed_data.get("content", {}),
                "elements": parsed_data.get("elements", []),
                "metadata": {
                    "total_elements": len(parsed_data.get("elements", [])),
                    "document_type": parsed_data.get("document_type", "unknown"),
                    "confidence_score": parsed_data.get("confidence_score", 0.0),
                },
            }

            # MongoDB에 문서 삽입
            if self.collection is None:
                raise Exception("MongoDB collection is not initialized")

            result = self.collection.insert_one(document)

            logger.info(f"MongoDB 저장 성공 - Document ID: {result.inserted_id}")
            return str(result.inserted_id)

        except Exception as e:
            logger.error(f"MongoDB 저장 실패: {e}")
            raise

    def process_document(self, file_path: str) -> str:
        """
        전체 문서 처리 프로세스 (단계 1 + 단계 2)

        Args:
            file_path: 처리할 파일 경로

        Returns:
            저장된 문서의 ObjectId
        """
        logger.info(f"문서 처리 시작: {file_path}")

        try:
            # 단계 1: Document Parsing API 호출
            parsed_data = self.call_document_parsing_api(file_path)

            # 단계 2: MongoDB Atlas에 저장
            document_id = self.save_to_mongodb(parsed_data, file_path)

            logger.info(f"문서 처리 완료 - Document ID: {document_id}")
            return document_id

        except Exception as e:
            logger.error(f"문서 처리 실패: {e}")
            raise

    def close(self):
        """MongoDB 연결 종료"""
        if self.mongo_client:
            self.mongo_client.close()
            logger.info("MongoDB 연결 종료")

def get_pdf_files(directory: str) -> list:
    """지정된 디렉토리에서 모든 PDF 파일의 경로를 찾아 리스트로 반환"""
    return glob.glob(os.path.join(directory, "*.pdf"))

def main():
    """메인 함수"""
    parser = argparse.ArgumentParser(
        description="Upstage Document Parsing API 호출 및 MongoDB Atlas 저장"
    )
    parser.add_argument("--filepath", required=True, help="처리할 PDF 파일들이 있는 디렉토리 경로")
    parser.add_argument(
        "--api-key", help="Upstage API 키 (환경변수 UPSTAGE_API_KEY 사용 가능)"
    )
    parser.add_argument(
        "--mongo-uri", help="MongoDB Atlas 연결 문자열 (환경변수 MONGO_URI 사용 가능)"
    )
    parser.add_argument(
        "--db-name", default="detective_academy", help="데이터베이스 이름"
    )
    parser.add_argument(
        "--collection-name", default="evidence_documents", help="컬렉션 이름"
    )

    args = parser.parse_args()

    # API 키와 MongoDB URI 확인
    api_key = args.api_key or os.environ.get("UPSTAGE_API_KEY")
    mongo_uri = args.mongo_uri or os.environ.get("MONGO_URI")

    if not api_key:
        logger.error(
            "Upstage API 키가 필요합니다. --api-key 옵션이나 UPSTAGE_API_KEY 환경변수를 설정하세요."
        )
        sys.exit(1)

    if not mongo_uri:
        logger.error(
            "MongoDB URI가 필요합니다. --mongo-uri 옵션이나 MONGO_URI 환경변수를 설정하세요."
        )
        sys.exit(1)

    # DocumentParser 인스턴스 생성
    parser_instance = None
    try:
        parser_instance = DocumentParser(
            api_key=api_key,
            mongo_uri=mongo_uri,
            db_name=args.db_name,
            collection_name=args.collection_name,
        )

        # 지정된 경로에서 PDF 파일 목록 가져오기
        pdf_files = get_pdf_files(args.filepath)
        
        if not pdf_files:
            logger.warning(f"지정된 경로에 PDF 파일이 없습니다: {args.filepath}")
            sys.exit(0)
            
        logger.info(f"총 {len(pdf_files)}개의 PDF 파일을 처리합니다.")

        # 각 PDF 파일 처리
        for pdf_file in pdf_files:
            try:
                document_id = parser_instance.process_document(pdf_file)
                print(f"✅ '{os.path.basename(pdf_file)}' 처리 완료! Document ID: {document_id}")
            except Exception as e:
                logger.error(f"'{os.path.basename(pdf_file)}' 파일 처리 중 오류 발생: {e}")

    except Exception as e:
        logger.error(f"처리 중 심각한 오류 발생: {e}")
        sys.exit(1)
    finally:
        if parser_instance:
            parser_instance.close()


if __name__ == "__main__":
    main()
