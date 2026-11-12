from fastapi.testclient import TestClient
from app.main import app
import uuid

client = TestClient(app)

def test_translate_summary_no_login():
    response = client.post("/api/v1/translate/summary", json={"document_id": str(uuid.uuid4())})
    assert response.status_code == 401

def test_extract_keywords_no_login():
    response = client.post("/api/v1/translate/keywords", json={"document_id": str(uuid.uuid4())})
    assert response.status_code == 401