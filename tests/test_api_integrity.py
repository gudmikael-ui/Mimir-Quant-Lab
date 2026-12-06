import pytest


def test_static_export_keeps_api_routes_reachable(client):
    assert "<title>Fixture</title>" in client.get("/").text
    assert client.get("/_next/static/fixture.js").text == "// asset"
    assert client.get("/skills").status_code == 200
    for path in ("/health", "/api/status"):
        response = client.get(path)
        assert response.status_code == 200
        assert response.json()["status"] == "ok"


@pytest.mark.parametrize("path", ["/run-backtest", "/simulate", "/run-pattern"])
def test_request_scripts_are_disabled(client, clean_store, path):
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
    detail = response.json()["detail"]
    assert detail["error"] == "legacy_python_disabled"
    assert "JavaScript" in detail["message"] and "Server-side Python is disabled" in detail["message"]
