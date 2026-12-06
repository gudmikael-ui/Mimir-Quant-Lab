import asyncio

from fastapi.testclient import TestClient
import pandas as pd
import pytest

from conftest import TOKEN
from core.agents.request_budget import RequestBudget, request_budget, run_blocking
from services.api import security
from services.api.store import artifact_owner

AUTH = {"Authorization": f"Bearer {TOKEN}"}
BAR = {"time": 1700000000, "open": 100, "high": 101, "low": 99, "close": 100}


@pytest.mark.parametrize("token,status", [(TOKEN, 401), ("", 503), ("too-short", 503)])
def test_authentication_fails_closed(app_factory, token, status):
    with TestClient(app_factory(token=token)) as client:
        assert client.get("/health").json() == {"status": "ok"}
        assert client.get("/").status_code == 200
        assert client.get("/skills").status_code == status
        assert client.get("/api/session", headers=AUTH).status_code == (200 if token == TOKEN else 503)
        assert client.get("/openapi.json").status_code == status


def test_cors_is_exact_and_does_not_allow_cookies(app_factory):
    origin = "https://frontend.example"
    with TestClient(app_factory(origins=origin)) as client:
        denied = client.get("/skills", headers={**AUTH, "Origin": f"{origin}.invalid"})
        assert denied.status_code == 403
        assert "access-control-allow-origin" not in denied.headers
        allowed = client.get("/skills", headers={**AUTH, "Origin": origin})
        assert allowed.status_code == 200
        assert allowed.headers["cache-control"] == "no-store"
        assert allowed.headers["access-control-allow-origin"] == origin
        assert "access-control-allow-credentials" not in allowed.headers
        preflight = client.options("/sync-dataset", headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "Authorization, Content-Type",
        })
        assert preflight.status_code == 200
        assert preflight.headers["access-control-allow-origin"] == origin
        assert client.post("/sync-dataset", headers={**AUTH, "Origin": "http://testserver"},
                           json={"dataset_id": "test", "data": [], "metadata": {}}).status_code == 400


@pytest.mark.parametrize("value", ["*", "https://*.example.com", "https://example.com/path",
                                    "https://user@example.com", "file://example.com"])
def test_cors_configuration_refuses_wildcards_and_non_origins(value):
    with pytest.raises(ValueError):
        security.parse_origins(value)


def test_ownership_scopes_dataset_script_and_result_reads_and_writes(client, clean_store):
    other = artifact_owner.set("different-owner")
    try:
        clean_store.save_dataset("shared-id", pd.DataFrame([BAR]), {"owner": "other"})
        clean_store.save_script("id", {"script": "other"})
        clean_store.save_result("id", {"result": "other"})
    finally:
        artifact_owner.reset(other)
    assert client.post("/analyze", json={"dataset_id": "shared-id", "analyses": ["trend"]}).status_code == 404
    response = client.post("/sync-dataset", json={"dataset_id": "shared-id", "data": [BAR], "metadata": {"owner": "mine"}})
    assert response.status_code == 200
    assert clean_store.list_datasets() == []
    assert clean_store.get_script("id") is None
    assert clean_store.get_result("id") is None
    own = artifact_owner.set("single-owner")
    try:
        assert clean_store.list_datasets() == ["shared-id"]
        assert clean_store.get_metadata("shared-id") == {"owner": "mine"}
        assert clean_store.get_script("id") is None
        assert clean_store.get_result("id") is None
        clean_store.save_script("id", {"script": "mine"})
        clean_store.save_result("id", {"result": "mine"})
        assert clean_store.get_script("id") == {"script": "mine"}
        assert clean_store.get_result("id") == {"result": "mine"}
        assert not clean_store.delete_dataset("missing")
    finally:
        artifact_owner.reset(own)
    other = artifact_owner.set("different-owner")
    try:
        assert clean_store.get_metadata("shared-id") == {"owner": "other"}
        assert clean_store.get_script("id") == {"script": "other"}
        assert clean_store.get_result("id") == {"result": "other"}
    finally:
        artifact_owner.reset(other)


def test_limits_fixed_and_streaming_body_before_parsing(client, monkeypatch):
    monkeypatch.setattr(security, "MAX_BODY", 64)
    assert client.post("/plan", content=b"x" * 65).status_code == 413
    chunks = (chunk for chunk in (b"x" * 40, b"x" * 25))
    assert client.post("/plan", content=chunks).status_code == 413
    assert client.post("/plan", content=b"a", headers={"Content-Encoding": "gzip"}).status_code == 415
    assert client.post("/plan", headers={"Content-Length": "invalid"}).status_code == 400


def test_dataset_shape_and_store_capacity_are_bounded(client, clean_store, monkeypatch):
    from services.api import store as storage
    monkeypatch.setattr(storage, "MAX_RECORDS", 1)
    bad = client.post("/sync-dataset", json={
        "dataset_id": "bad", "data": [{**BAR, "open": "untrusted-invalid-value"}], "metadata": {},
    })
    assert bad.status_code == 422
    assert "untrusted-invalid-value" not in bad.text
    for name, expected in [("first", 200), ("first", 200), ("second", 429)]:
        response = client.post("/sync-dataset", json={"dataset_id": name, "data": [BAR], "metadata": {}})
        assert response.status_code == expected
    wide_csv = ",".join(f"c{i}" for i in range(65)) + "\n"
    result = client.post("/upload", files={"file": ("wide.csv", wide_csv)})
    assert result.status_code == 413


def test_rates_throttle_failures_and_expensive_requests(app_factory):
    with TestClient(app_factory()) as client:
        assert all(client.get("/skills").status_code == 401 for _ in range(20))
        assert client.get("/skills").status_code == 429
        assert client.get("/skills", headers=AUTH).status_code == 200
        # Invalid payloads consume admission budget without running a provider.
        assert all(client.post("/plan", headers=AUTH, json={}).status_code == 422 for _ in range(12))
        rejected = client.post("/plan", headers=AUTH, json={})
        assert rejected.status_code == 429
        assert rejected.headers["retry-after"] == "60"


def test_budget_limits_duration_parallelism_and_cleans_identity(monkeypatch):
    monkeypatch.setattr(security, "MAX_IN_FLIGHT", 1)
    monkeypatch.setattr(security, "RequestBudget", lambda _: RequestBudget(0.15))

    async def scenario():
        started = asyncio.Event()

        async def slow_app(scope, receive, send):
            assert artifact_owner.get() == "single-owner"
            assert request_budget.get() is not None
            started.set()
            await asyncio.sleep(1)

        perimeter = security.ApiPerimeter(slow_app, token=TOKEN, origins=())
        scope = {"type": "http", "scheme": "https", "path": "/plan", "method": "POST",
                 "headers": [(b"authorization", AUTH["Authorization"].encode())]}

        async def request():
            messages = []
            async def receive():
                return {"type": "http.request", "body": b""}
            async def send(message):
                messages.append(message)
            await perimeter(scope, receive, send)
            assert artifact_owner.get() == "local" and request_budget.get() is None
            return messages[0]["status"]

        running = asyncio.create_task(request())
        await started.wait()
        assert await request() == 429
        assert await running == 504
        assert perimeter.in_flight == 0

    asyncio.run(scenario())


def test_model_budget_counts_attempts_and_is_propagated_to_offloaded_work():
    async def scenario():
        budget = RequestBudget(5, calls=2, output_tokens=10, network_attempts=1)
        token = request_budget.set(budget)
        try:
            assert await run_blocking(lambda: request_budget.get()) is budget
            assert budget.reserve_network_attempt() > 0
            with pytest.raises(RuntimeError, match="research budget"):
                budget.reserve_network_attempt()
            assert budget.reserve_model_attempt(8, 100) > 0
            with pytest.raises(RuntimeError, match="budget"):
                budget.reserve_model_attempt(3, 100)
            with pytest.raises(RuntimeError, match="budget"):
                budget.reserve_model_attempt(1, 128_001)
            assert budget.reserve_model_attempt(2, 100) > 0
            with pytest.raises(RuntimeError, match="budget"):
                budget.reserve_model_attempt(0, 1)
        finally:
            request_budget.reset(token)
    asyncio.run(scenario())
