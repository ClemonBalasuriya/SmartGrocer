"""FastAPI integration tests using temporary SmartGrocer databases."""

from pathlib import Path

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from smartgrocer import db
from smartgrocer.api.main import create_app


def _client(tmp_path: Path) -> tuple[TestClient, object]:
    conn = db.reset_db(tmp_path / "api.db")
    conn.close()
    app = create_app(tmp_path / "api.db")
    return TestClient(app), app


def test_health_is_public(tmp_path):
    client, _ = _client(tmp_path)
    response = client.get("/api/system/health")
    assert response.status_code == 200
    assert response.json()["data"]["status"] == "ok"


def test_owner_login_and_read_only_summary(tmp_path):
    client, _ = _client(tmp_path)
    login = client.post("/api/auth/login", json={"staff_id": 3, "pin": "1234"})
    assert login.status_code == 200
    token = login.json()["data"]["access_token"]

    response = client.get(
        "/api/dashboard/summary",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200
    data = response.json()["data"]
    assert "sales" in data
    assert "stock_value" in data


def test_login_rejects_cashier_and_missing_token(tmp_path):
    client, _ = _client(tmp_path)
    cashier_login = client.post("/api/auth/login", json={"staff_id": 2, "pin": "0000"})
    assert cashier_login.status_code == 403

    response = client.get("/api/dashboard/summary")
    assert response.status_code == 401


def test_inventory_summary_requires_valid_token(tmp_path):
    client, _ = _client(tmp_path)
    owner = client.post("/api/auth/login", json={"staff_id": 3, "pin": "1234"})
    token = owner.json()["data"]["access_token"]
    response = client.get(
        "/api/inventory/summary",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200
    assert "stock_value" in response.json()["data"]


def test_integrity_check_needs_owner_and_docs_are_hidden(tmp_path):
    client, _ = _client(tmp_path)
    assert client.get("/api/system/integrity").status_code == 401
    assert client.get("/api/docs").status_code == 404
    assert client.get("/api/openapi.json").status_code == 404
    owner = client.post("/api/auth/login", json={"staff_id": 3, "pin": "1234"})
    token = owner.json()["data"]["access_token"]
    r = client.get("/api/system/integrity", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200 and r.json()["data"]["integrity"] == "ok"
