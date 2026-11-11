from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)

def test_translate_summary():
    response = client.post("/api/v1/translate/summary", json={"text": "This is a test paper about laser welding."})
    assert response.status_code in [200, 401, 403]

def test_extract_keywords():
    response = client.post("/api/v1/translate/keywords", json={"text": "This is a test paper about laser welding."})
    assert response.status_code in [200, 401, 403]