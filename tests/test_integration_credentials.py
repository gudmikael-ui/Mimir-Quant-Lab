from fastapi.testclient import TestClient

from conftest import TOKEN
from core.agents import llm_client
from core.agents.api_error_handler import handle_api_error

ROTATED = "rotated-test-token-00000000000000000000"


def test_checkout_cannot_replace_explicit_token_or_origins(app_factory, monkeypatch, tmp_path):
    app_factory()
    from services.api.main import load_checkout_env
    monkeypatch.setenv("MIMIR_API_TOKEN", ROTATED)
    monkeypatch.setenv("MIMIR_ALLOWED_ORIGINS", "")
    env = tmp_path / ".env"
    env.write_text(f"MIMIR_API_TOKEN={TOKEN}\nMIMIR_ALLOWED_ORIGINS=https://old.example\n")
    load_checkout_env(env)
    import os
    assert os.environ["MIMIR_API_TOKEN"] == ROTATED
    assert os.environ["MIMIR_ALLOWED_ORIGINS"] == ""


def test_restart_rotates_bearer_token_and_never_echoes_it(app_factory):
    for accepted, rejected in [(TOKEN, ROTATED), (ROTATED, TOKEN)]:
        with TestClient(app_factory(token=accepted)) as client:
            valid = client.get("/api/session", headers={"Authorization": f"Bearer {accepted}"})
            invalid = client.get("/api/session", headers={"Authorization": f"Bearer {rejected}"})
            assert (valid.status_code, invalid.status_code) == (200, 401)
            for result in (valid, invalid):
                assert accepted not in result.text and rejected not in result.text


def test_chat_error_discloses_neither_provider_exception_nor_request(client, monkeypatch, capsys):
    from services.api.routers import chat
    marker = "synthetic-provider-secret"
    async def fail(*args):
        raise RuntimeError(f"Provider authentication failed with {marker}")
    monkeypatch.setattr(chat, "_handle_pattern", fail)
    response = client.post("/chat", json={"message": "synthetic-private-request", "mode": "pattern"})
    assert response.status_code == 200
    assert response.json()["data"]["error"]["category"] == "llm_provider"
    for output in (response.text, capsys.readouterr().out):
        assert marker not in output and "synthetic-private-request" not in output


def test_provider_failure_is_replaced_before_reaching_other_callers(monkeypatch, capsys):
    import pytest
    marker = "synthetic-upstream-key"

    class FakeClient:
        def with_options(self, **kwargs):
            raise RuntimeError(marker)

    monkeypatch.setattr(llm_client, "_active_provider", lambda: "openai")
    monkeypatch.setattr(llm_client, "_get_openai_compat_client", FakeClient)
    monkeypatch.setattr(llm_client, "LLM_MAX_RETRIES", 0)
    with pytest.raises(RuntimeError, match="Model provider: request failed") as error:
        llm_client.chat_completion("test", "test")
    assert marker not in str(error.value)
    assert error.value.__suppress_context__
    assert marker not in handle_api_error(error.value).reply
    assert marker not in capsys.readouterr().out
