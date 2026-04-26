import streamlit as st
import requests
import json

# --- [설정] 수사 본부 연결 ---
# 실제 사용하는 AWS API GATEWAY 엔드포인트로 설정해야 합니다
API_ENDPOINT = "https://<ooo>.execute-api.ap-northeast-2.amazonaws.com/default/rag-workshop-backend"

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
st.set_page_config(page_title="AI 문서 탐정 대시보드", layout="wide")

st.markdown("""
<style>
    /* 사용자/어시스턴트 메시지 컨테이너 스타일 */
    div[data-testid="stChatMessage"]:has(div[data-testid="chatAvatarIcon-user"]) { background-color: #f0f2f6; border-radius: 10px; padding: 12px; margin-bottom: 10px; }
    div[data-testid="stChatMessage"]:has(div[data-testid="chatAvatarIcon-assistant"]) { background-color: #ffffff; border: 1px solid #e0e0e0; border-radius: 10px; padding: 12px; margin-bottom: 10px; }
    
    /* [수정] st.divider() 대신 사용할 커스텀 HR 태그의 스타일 (더욱 강력하고 안정적) */
    .compact-hr {
        margin-top: 0.3rem; /* 상단 여백 최소화 */
        margin-bottom: 0.7rem; /* 하단 여백 최소화 */
        border-top: 1px solid #ddd; /* 선 색상 */
        border-bottom: none; /* 기본 그림자나 이중선 제거 */
    }
</style>
""", unsafe_allow_html=True)

with st.sidebar:
    st.header("🛠️ AI 수사 도구함")
    st.image("detective_logo.png", width=150)
    st.markdown("이 시스템은 다음과 같은 최첨단 AI 수사 도구를 활용합니다:")
    tech_stack_md = """
    - **증거 분석**: <a href="https://upstage.ai" target="_blank">Upstage AI</a>
    - **증거 보관 및 검색**: <a href="https://www.mongodb.com/atlas" target="_blank">MongoDB Atlas</a>
    - **수사본부 인프라**: <a href="https://aws.amazon.com/lambda" target="_blank">AWS Lambda</a>
    """
    st.markdown(tech_stack_md, unsafe_allow_html=True)
    st.markdown("---")
    st.subheader("💡 추천 수사 단서")
    example_queries = ["고혈압 약 먹는데 보험 가입 가능한가요?", "금융 사기에 따라서 구제를 받기 위한 방법을 정리해서 알려주세요", "계약서에 고지가 누락 됐거나 의도적으로 작게 표시가 되어 있어서 이슈가 있습니다. 어떻게 해야하나요?"]
    for q in example_queries:
        if st.button(q, use_container_width=True, key=f"btn_{q}"):
            st.session_state.prompt_from_button = q
    st.markdown("---")
    if st.button("📂 새로운 사건 시작 (기록 초기화)"):
        st.session_state.clear()
        st.rerun()

st.title("🕵️ AI 문서 탐정 대시보드")
st.caption("진실은 항상 데이터 속에 있습니다. 수사를 시작하세요.")

if "messages" not in st.session_state:
    st.session_state.messages = []
if "last_result" not in st.session_state:
    st.session_state.last_result = None

chat_column, analysis_column = st.columns([6, 4])

with chat_column:
    st.subheader("💬 수사 기록")
    st.caption("AI 분석관 '솔라리스'와의 대화 기록입니다.")
    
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
        with st.spinner("AI 분석관 '솔라리스'가 보고서를 작성하고 있습니다..."):
            try:
                response = requests.post(API_ENDPOINT, json={"query": last_user_message}, timeout=90)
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
                
                # --- [수정] '총 백엔드 처리 시간'을 왼쪽 정렬 레이블과 오른쪽 정렬 값으로 변경 ---
                st.markdown(
                    f"""
                    <p style="margin-bottom: 0; font-size: 0.95em; font-weight: 600;">
                        총 백엔드 처리 시간
                        <span style="font-size: 1.2em; font-weight: bold; color: #0068c9; float: right;">{total_time:.0f} ms</span>
                    </p>
                    """, unsafe_allow_html=True
                )
                
                # --- [수정] st.divider() 대신 커스텀 스타일이 적용된 <hr> 태그 사용 ---
                st.markdown('<hr class="compact-hr">', unsafe_allow_html=True)

                def perf_metric_md(label, value, unit="ms"):
                    return f"""
                    <div style="text-align: center; line-height: 1.2;">
                        <span style="font-size: 0.9em; font-weight: 600; color: #4a4a4a;">{label}</span>
                        <br>
                        <span style="font-size: 1.1em; font-weight: bold; color: #0068c9;">{value:.0f} {unit}</span>
                    </div>
                    """

                cols = st.columns(3)
                cols[0].markdown(perf_metric_md("1️⃣ 임베딩", query_perf.get('embedding_ms', 0)), unsafe_allow_html=True)
                cols[1].markdown(perf_metric_md("2️⃣ Atlas 검색", query_perf.get('atlas_search_ms', 0)), unsafe_allow_html=True)
                cols[2].markdown(perf_metric_md("3️⃣ LLM 생성", query_perf.get('llm_generation_ms', 0)), unsafe_allow_html=True)
            else:
                st.info("검색 성능 데이터를 찾을 수 없습니다.")

        with st.expander("📚 분석 기반 증거 목록", expanded=True):
            retrieved_docs = result.get("retrieved_docs", [])
            if not retrieved_docs:
                st.warning("분석에 활용할 만한 증거를 찾지 못했습니다.")
            else:
                for i, doc in enumerate(retrieved_docs):
                    with st.container(border=True):
                        doc_id = doc.get('_id', 'ID 정보 없음')
                        st.markdown(f"**증거 파일 #{i+1}** | `...{str(doc_id)[-6:]}`")
                        
                        final_score = doc.get('finalScore', 0)
                        text_rrf_score = doc.get('textRRFScore', 0)
                        vector_rrf_score = doc.get('vectorRRFScore', 0)
                        score_caption = (
                            f"**최종 신뢰도:** `{final_score:.4g}` "
                            f"(키워드: `{text_rrf_score:.4g}`, 의미: `{vector_rrf_score:.4g}`)"
                        )
                        st.caption(score_caption)
                        
                        chunks = doc.get('relatedChunks', [])
                        if chunks:
                            st.markdown("**발견된 단서(Chunks):**")
                            parent_html_content = doc.get('content', {}).get('html', '원본 문서 내용을 찾을 수 없습니다.')
                            for j, chunk in enumerate(chunks):
                                chunk_text = chunk.get('text', '내용 없음')
                                chunk_score = chunk.get('vectorScore', 0)
                                with st.expander(f"단서 #{j+1}: {chunk_text[:50].strip()}..."):
                                    st.markdown(f"> {chunk_text}")
                                    st.progress(chunk_score, text=f"의미 유사도: {chunk_score:.4f}")
                                    with st.popover("📜 원본 문서 보기", use_container_width=True):
                                        st.markdown(f"##### 📄 원본 문서 (ID: `...{str(doc_id)[-6:]}`)")
                                        st.text_area(
                                            "Content", 
                                            value=parent_html_content, 
                                            height=400, 
                                            disabled=True, 
                                            label_visibility="collapsed",
                                            key=f"parent_doc_content_{doc_id}_{j}" 
                                        )
    else:
        st.info("이곳에 AI 분석관의 수사 과정이 실시간으로 표시됩니다.")

st.markdown("<hr><p style='text-align:center; font-size:12px; color:gray;'>Digital Detective Agency - Workshop Edition</p>", unsafe_allow_html=True)
