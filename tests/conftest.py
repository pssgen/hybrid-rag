"""Database tests use the throwaway database from docker-compose.test.yml, never the real one."""
import os

os.environ["NEO4J_URI"] = os.getenv("TEST_NEO4J_URI", "bolt://127.0.0.1:17687")
os.environ["NEO4J_PASSWORD"] = os.getenv("TEST_NEO4J_PASSWORD", "hybridrag-test")

os.environ["RAG_KEYSTORE"] = "memory"  # tests never touch the real credential store

import pytest  # noqa: E402


@pytest.fixture(scope="session")
def client():
    from fastapi.testclient import TestClient

    from app.db import ping
    if not ping():
        pytest.skip("Start the test database: docker compose -p hybrid-rag-test -f docker-compose.test.yml up -d")
    from app.main import app
    with TestClient(app) as c:
        yield c
