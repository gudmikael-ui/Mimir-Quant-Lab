import importlib

from fastapi.testclient import TestClient
import pytest

from services.api import store as storage
from services.api.store import DataStore

TOKEN = "local-test-token-000000000000000000000000"


@pytest.fixture
def app_factory(monkeypatch, tmp_path):
    monkeypatch.setenv("VIBE_TRADE_CONFIG_DIR", str(tmp_path / "config"))
    assets = tmp_path / "site"
    (assets / "_next" / "static").mkdir(parents=True)
    (assets / "index.html").write_text("<title>Fixture</title>", encoding="utf-8")
    (assets / "_next" / "static" / "fixture.js").write_text("// asset", encoding="utf-8")
    monkeypatch.setenv("VIBE_TRADE_FRONTEND_DIR", str(assets))

    def create(token=TOKEN, origins=""):
        monkeypatch.setenv("MIMIR_API_TOKEN", token)
        monkeypatch.setenv("MIMIR_ALLOWED_ORIGINS", origins)
        from services.api import main

        return importlib.reload(main).app

    return create


@pytest.fixture
def client(app_factory):
    with TestClient(app_factory(), headers={"Authorization": f"Bearer {TOKEN}"}) as test_client:
        yield test_client


@pytest.fixture
def clean_store(monkeypatch):
    # Routers retain references to the module singleton. Clear and restore its
    # buckets with fresh isolated dictionaries for each integration case.
    empty = DataStore()
    for name in ("_datasets", "_scripts", "_results"):
        monkeypatch.setattr(storage.store, name, getattr(empty, name))
    return storage.store
