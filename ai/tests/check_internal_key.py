# Самоперевірка X-Internal-Key. Запуск з ai/: DATABASE_URL=postgresql+asyncpg://u:p@localhost/x .venv/bin/python tests/check_internal_key.py
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi.testclient import TestClient

from app.core.config import settings
from app.main import app

client = TestClient(app)
settings.AI_SERVICE_KEY = "test-key"

assert client.get("/").status_code == 200
assert client.post("/rag/process-book/1").status_code == 401
assert client.get("/debug/db-tags").status_code == 401
assert client.post("/rag/ask", json={"query": "x"}).status_code == 401
assert client.post("/rag/ask", json={}, headers={"X-Internal-Key": "wrong"}).status_code == 401
# Правильний ключ проходить далі, до валідації тіла (порожнє тіло → 422), без звернення до БД
assert client.post("/rag/ask", json={}, headers={"X-Internal-Key": "test-key"}).status_code == 422
assert client.get("/debug/db-tags", headers={"X-Internal-Key": b"\xe9"}).status_code == 401

# Без ключа: локально відкрито, поза development закрито
settings.AI_SERVICE_KEY = None
assert client.post("/rag/ask", json={}).status_code == 422
settings.ENVIRONMENT = "production"
assert client.post("/rag/ask", json={}).status_code == 503
assert client.get("/").status_code == 200

print("ok")
