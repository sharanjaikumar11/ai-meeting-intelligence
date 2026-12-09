import base64
import json

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from meeting_intelligence.auth import (
    FailureLimiter,
    account_path,
    add_account,
    install_auth,
    remove_account,
    verify,
)

PASSWORD = "test-only-long-password"


def client(root, monkeypatch, enabled="1"):
    monkeypatch.setenv("MEETING_AUTH_REQUIRED", enabled)
    app = FastAPI()
    install_auth(app, root)

    @app.get("/api/private")
    def private(request: Request):
        return {"user": request.state.user}

    @app.get("/health/live")
    def live():
        return {"status": "ok"}

    return TestClient(app)


def test_authentication_protects_api_docs_and_revokes_immediately(tmp_path, monkeypatch):
    add_account(tmp_path, "Alice", PASSWORD)
    c = client(tmp_path, monkeypatch)
    assert c.get("/health/live").status_code == 200
    for route in ["/api/private", "/docs", "/openapi.json"]:
        response = c.get(route)
        assert response.status_code == 401
        assert response.headers["www-authenticate"].startswith("Basic")
    assert c.get("/api/private", auth=("alice", "wrong")).status_code == 401
    response = c.get("/api/private", auth=("alice", PASSWORD))
    assert response.json() == {"user": "alice"}
    assert response.headers["cache-control"] == "no-store"
    remove_account(tmp_path, "alice")
    assert c.get("/api/private", auth=("alice", PASSWORD)).status_code == 401


def test_missing_or_corrupt_accounts_fail_closed(tmp_path, monkeypatch):
    c = client(tmp_path, monkeypatch)
    assert c.get("/api/private", auth=("alice", PASSWORD)).status_code == 401
    account_path(tmp_path).parent.mkdir(exist_ok=True)
    account_path(tmp_path).write_text("not json")
    assert c.get("/api/private", auth=("alice", PASSWORD)).status_code == 401


@pytest.mark.parametrize(
    "header", ["Basic !!!", "Bearer token", "Basic " + base64.b64encode(b"no-colon").decode()]
)
def test_malformed_credentials_are_generic_denial(tmp_path, monkeypatch, header):
    c = client(tmp_path, monkeypatch)
    response = c.get("/api/private", headers={"Authorization": header})
    assert response.status_code == 401
    assert response.json() == {"detail": "Sign in with your meeting account."}


def test_accounts_use_unique_salts_and_never_save_plaintext(tmp_path):
    add_account(tmp_path, "alice", PASSWORD)
    add_account(tmp_path, "bob", PASSWORD)
    text = account_path(tmp_path).read_text()
    assert PASSWORD not in text
    users = json.loads(text)
    assert users["alice"]["hash"] != users["bob"]["hash"]
    assert verify(tmp_path, "alice", PASSWORD) == "alice"
    with pytest.raises(ValueError):
        add_account(tmp_path, "alice", PASSWORD)
    with pytest.raises(ValueError):
        add_account(tmp_path, "local", PASSWORD)
    with pytest.raises(ValueError):
        add_account(tmp_path, "../escape", PASSWORD)
    with pytest.raises(ValueError):
        add_account(tmp_path, "short", "short")


def test_explicit_local_mode_and_invalid_mode(tmp_path, monkeypatch):
    assert client(tmp_path, monkeypatch, "0").get("/api/private").json() == {"user": "local"}
    with pytest.raises(ValueError):
        client(tmp_path, monkeypatch, "true")


def test_remote_runtime_cannot_silently_downgrade_to_local(tmp_path, monkeypatch):
    client(tmp_path, monkeypatch, "1")
    with pytest.raises(ValueError, match="requires remote authentication"):
        client(tmp_path, monkeypatch, "0")


def test_failure_throttle_and_bounded_state(tmp_path, monkeypatch):
    c = client(tmp_path, monkeypatch)
    for _ in range(10):
        assert c.get("/api/private", headers={"Authorization": "Basic !!!"}).status_code == 401
    assert c.get("/api/private", auth=("alice", PASSWORD)).status_code == 429
    limiter = FailureLimiter()
    for value in range(2000):
        limiter.failed(str(value))
    assert len(limiter.entries) <= 1024
    assert not limiter.allowed("new-address")
