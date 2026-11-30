import importlib

from fastapi.testclient import TestClient
import pytest


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("VIBE_TRADE_CONFIG_DIR", str(tmp_path / "config"))
    assets = tmp_path / "site"
    assets.mkdir()
    (assets / "index.html").write_text("<title>Fixture</title>", encoding="utf-8")
    (assets / "fixture.js").write_text("// asset", encoding="utf-8")
    monkeypatch.setenv("VIBE_TRADE_FRONTEND_DIR", str(assets))

    from services.api import main

    with TestClient(importlib.reload(main).app) as test_client:
        yield test_client


def test_static_export_keeps_api_routes_reachable(client):
    assert "<title>Fixture</title>" in client.get("/").text
    assert client.get("/fixture.js").text == "// asset"
    assert client.get("/skills").status_code == 200
    for path in ("/health", "/api/status"):
        response = client.get(path)
        assert response.status_code == 200
        assert response.json()["status"] == "ok"


@pytest.mark.parametrize("path", ["/run-backtest", "/simulate", "/run-pattern"])
def test_request_scripts_are_disabled(client, path):
    dataset_id = "phase-1a-regression"
    response = client.post("/sync-dataset", json={
        "dataset_id": dataset_id,
        "data": [{"time": 1700000000, "open": 100, "high": 101, "low": 99, "close": 100}],
        "metadata": {},
    })
    assert response.status_code == 200
    body = {"dataset_id": dataset_id}
    if path == "/run-pattern":
        body["script"] = "results = []"
    else:
        body["strategy"] = {"script": "def entry_condition(*args): return None\ndef exit_condition(*args): return False"}
    response = client.post(path, json=body)
    assert response.status_code == 403
    assert response.json()["detail"] == "Server-side Python script execution is disabled."
