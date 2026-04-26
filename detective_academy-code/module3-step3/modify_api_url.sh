cp -f streamlit_app.py.org streamlit_app.py
API_NAME="rag-workshop-backend-API"
ENDPOINT=$(aws apigatewayv2 get-apis --query "Items[?Name=='${API_NAME}'].ApiEndpoint" --output text)
FULL_URL="${ENDPOINT}/default/rag-workshop-backend"
echo $FULL_URL

# streamlit_app.py 내 API_ENDPOINT 값을 FULL_URL로 자동 변경
sed -i "s|^API_ENDPOINT = \".*\"|API_ENDPOINT = \"${FULL_URL}\"|" ./streamlit_app.py
