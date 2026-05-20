import streamlit as st
import requests
import json
import time

import os
# --- [Configuration] 수사 본부 연결 ---
# 로컬 실행 시 localhost, 도커 환경 시 환경 변수(docker-compose.yml)를 통해 backend:8001로 연결됩니다.
API_ENDPOINT = os.getenv("API_ENDPOINT", "http://localhost:8001/query")

# --- [UI] 수사 보고서 및 일반 메시지 렌더링 함수 ---
def render_investigation_report(report_data):
    st.markdown("##### 📄 수사 보고서")
    with st.container(border=True):
        st.markdown("##### 📝 집행 요약 (Executive Summary)")
        st.info(report_data.get("executive_summary", "요약 정보 없음"))
        st.markdown("##### 📌 핵심 발견 사항 (Key Findings)")
        findings = report_data.get("key_findings", [])
        if findings:
            for finding in findings:
                st.markdown(f"- {finding}")
        else:
            st.warning("핵심 발견 사항이 없습니다.")
        st.markdown("##### 📂 참조된 증거 파일 (Evidence References)")
        references = report_data.get("evidence_references", [])
        if references:
            for i in range(0, len(references), 4):
                cols = st.columns(4)
                for j in range(4):
                    if i + j < len(references):
                        with cols[j]:
                            st.success(references[i + j])
        else:
            st.warning("참조된 증거 파일이 없습니다.")
        st.markdown("##### 🏁 최종 결론 (Conclusion)")
        st.success(report_data.get("conclusion", "결론 정보 없음"))

def render_assistant_message(content):
    if isinstance(content, dict) and "executive_summary" in content:
        render_investigation_report(content)
    elif isinstance(content, str):
        st.markdown(content)
    else:
        st.error("알 수 없는 형식의 응답입니다. 전체 내용을 아래에 표시합니다.")
        st.json(content)

# --- [UI] 메인 시스템 인터페이스 ---
st.set_page_config(page_title="AI 문서 탐정 대시보드 - Hybrid", layout="wide")

st.markdown("""
<style>
    div[data-testid="stChatMessage"]:has(div[data-testid="chatAvatarIcon-user"]) { background-color: #f0f2f6; border-radius: 10px; padding: 12px; margin-bottom: 10px; }
    div[data-testid="stChatMessage"]:has(div[data-testid="chatAvatarIcon-assistant"]) { background-color: #ffffff; border: 1px solid #e0e0e0; border-radius: 10px; padding: 12px; margin-bottom: 10px; }
    .compact-hr { margin-top: 0.3rem; margin-bottom: 0.7rem; border-top: 1px solid #ddd; border-bottom: none; }
</style>
""", unsafe_allow_html=True)

with st.sidebar:
    st.header("🛠️ AI 하이브리드 수사 도구")
    st.image("detective_logo.png", width=150)
    st.markdown("이 시스템은 다음 하이브리드 기술 스택을 활용합니다:")
    tech_stack_md = """
    - **데이터 임베딩**: Voyage AI / Ollama
    - **분석 LLM**: Ollama (gpt-oss)
    - **데이터베이스**: MongoDB / OpenSearch / Neo4j (Graph)
    - **파서**: Open Source (PyPDF)
    """
    st.markdown(tech_stack_md)
    st.markdown("---")
    st.subheader("🗄️ 검색 데이터베이스 선택")
    
    db_options = {
        "MongoDB (Atlas Hybrid)": "mongodb",
        "OpenSearch (Local Vector)": "opensearch"
    }
    
    selected_db_label = st.radio(
        "검색에 사용할 엔진을 선택하세요",
        list(db_options.keys()),
        index=0 if st.session_state.get("db_choice", "mongodb") == "mongodb" else 1
    )
    st.session_state.db_choice = db_options[selected_db_label]

    st.markdown("---")
    st.subheader("💡 추천 수사 단서")
    example_queries = ["보험 약관에서 고혈압 관련 내용을 찾아주세요", "계약 위반 시 해지 절차는 어떻게 되나요?", "금융 실명제 위반 사례와 벌칙에 대해 알려주세요"]
    for q in example_queries:
        if st.button(q, use_container_width=True, key=f"btn_{q}"):
            st.session_state.prompt_from_button = q
    st.markdown("---")
    if st.button("📂 새로운 사건 시작 (초기화)"):
        st.session_state.clear()
        st.rerun()

st.title("🕵️ AI 문서 탐정 대시보드 (Hybrid RAG)")
st.caption("진실은 항상 데이터 속에 있습니다. 하이브리드 AI 수사관 솔라리스와 대화를 시작하세요.")

if "messages" not in st.session_state:
    st.session_state.messages = []
if "last_result" not in st.session_state:
    st.session_state.last_result = None
if "db_choice" not in st.session_state:
    st.session_state.db_choice = "mongodb"

chat_column, analysis_column = st.columns([6, 4])

with chat_column:
    st.subheader("💬 수사 기록")
    for message in st.session_state.messages:
        with st.chat_message(message["role"], avatar="🕵️" if message["role"] == "user" else "🤖"):
            if message["role"] == "assistant":
                render_assistant_message(message["content"])
            else:
                st.markdown(message["content"])

    prompt = st.session_state.pop("prompt_from_button", None) or st.chat_input("사건의 단서를 입력하여 수사를 시작하세요...")

    if prompt:
        st.session_state.messages.append({"role": "user", "content": prompt})
        st.rerun()

if st.session_state.messages and st.session_state.messages[-1]["role"] == "user":
    last_user_message = st.session_state.messages[-1]["content"]
    with st.chat_message("assistant", avatar="🤖"):
        with st.spinner("AI 분석관 '솔라리스'가 실시간으로 데이터를 분석 중입니다..."):
            try:
                response = requests.post(API_ENDPOINT, json={"query": last_user_message, "db_choice": st.session_state.db_choice}, timeout=300)
                response.raise_for_status()
                result = response.json()
                st.session_state.last_result = result
                assistant_response = result.get("structured_answer", "응답을 받지 못했습니다.")
                st.session_state.messages.append({"role": "assistant", "content": assistant_response})
                st.rerun()
            except Exception as e:
                error_message = f"오류 발생: {e}"
                st.error(error_message)
                st.session_state.messages.append({"role": "assistant", "content": error_message})

with analysis_column:
    st.subheader("🔬 실시간 분석 패널")
    
    if st.session_state.last_result:
        result = st.session_state.last_result
        
        with st.expander("⏱️ 실시간 검색 성능 분석", expanded=True):
            query_perf = result.get("query_performance", {})
            if query_perf:
                total_time = query_perf.get('total_backend_ms', 0)
                st.markdown(f"**총 처리 시간: {total_time:.0f} ms**")
                st.markdown('<hr class="compact-hr">', unsafe_allow_html=True)
                
                cols = st.columns(3)
                if "graph_rag_ms" in query_perf:
                    cols[0].metric("Cypher 생성", f"{query_perf.get('graph_rag_ms', 0):.0f} ms")
                    cols[1].metric("Neo4j 검색", "완료")
                elif "opensearch_ms" in query_perf:
                    cols[0].metric("Ollama 임베딩", f"{query_perf.get('embedding_ms', 0):.0f} ms")
                    cols[1].metric("OpenSearch k-NN", f"{query_perf.get('opensearch_ms', 0):.0f} ms")
                else:
                    cols[0].metric("Voyage AI 임베딩", f"{query_perf.get('embedding_ms', 0):.0f} ms")
                    cols[1].metric("Atlas 하이브리드", f"{query_perf.get('atlas_search_ms', 0):.0f} ms")
                
                cols[2].metric("Ollama (gpt-oss)", f"{query_perf.get('llm_generation_ms', 0):.0f} ms")
            else:
                st.info("성능 데이터 없음")

        with st.expander("📚 분석 기반 증거 목록", expanded=True):
            retrieved_docs = result.get("retrieved_docs", [])
            if not retrieved_docs:
                st.warning("증거를 찾지 못했습니다.")
            else:
                for i, doc in enumerate(retrieved_docs):
                    with st.container(border=True):
                        filename = doc.get("parent_doc", {}).get("filename", "Unknown")
                        st.markdown(f"**증거 파일 #{i+1}:** {filename}")
                        st.markdown(f"> {doc.get('text', '')[:200]}...")
    else:
        st.info("수사 과정이 여기에 실시간으로 표시됩니다.")

st.markdown("<hr><p style='text-align:center; font-size:12px; color:gray;'>Digital Detective Agency - Hybrid Edition</p>", unsafe_allow_html=True)
