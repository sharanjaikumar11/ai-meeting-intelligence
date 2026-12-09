import json
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from meeting_intelligence import web
from meeting_intelligence.auth import add_account

ORIGIN = "https://meetings.example.ts.net"
PASSWORD = "test-password-only-123"


def setup_remote(monkeypatch, root, users=("alice", "bob")):
    monkeypatch.setenv("MEETING_AUTH_REQUIRED", "1")
    monkeypatch.setenv("MEETING_PUBLIC_ORIGIN", ORIGIN)
    for user in users:
        add_account(root, user, PASSWORD)


def client(root, worker=None):
    result = TestClient(
        web.create_app(root, worker or (lambda p, s: {"transcript": {"segments": []}})),
        base_url=ORIGIN,
        headers={"Origin": ORIGIN},
    )
    result.auth = ("alice", PASSWORD)
    return result


def stored(root, name, owner=None, result=None):
    path = root / "outputs" / "web" / name
    path.mkdir(parents=True)
    state = {"id": name, "name": "private", "status": "failed", "stage": "test"}
    if owner is not None:
        state["owner"] = owner
    (path / "state.json").write_text(json.dumps(state))
    (path / "result.json").write_text(json.dumps(result or {"private": "content"}))
    return name


def test_owner_isolation_all_routes_and_legacy_meetings(tmp_path, monkeypatch):
    setup_remote(monkeypatch, tmp_path)
    own = stored(tmp_path, "a" * 32, "alice")
    other = stored(tmp_path, "b" * 32, "bob")
    legacy = stored(tmp_path, "c" * 32)
    local = stored(tmp_path, "d" * 32, "local")
    with client(tmp_path) as c:
        assert [m["id"] for m in c.get("/api/meetings").json()] == [own]
        assert c.get(f"/api/meetings/{own}/download").status_code == 200
        for hidden in (other, legacy, local):
            for suffix in ("", "/download"):
                response = c.get(f"/api/meetings/{hidden}{suffix}")
                assert response.status_code == 404
                assert "content" not in response.text
            assert c.post(f"/api/meetings/{hidden}/retry").status_code == 404
            assert (
                c.post(
                    f"/api/meetings/{hidden}/questions", json={"question": "What happened?"}
                ).status_code
                == 404
            )
        assert c.get("/api/meetings").headers["cache-control"] == "no-store"


def test_remote_requires_exact_origin_and_host(tmp_path, monkeypatch):
    setup_remote(monkeypatch, tmp_path)
    with client(tmp_path) as c:
        for origin in ("", "https://evil.example", ORIGIN + "/"):
            response = c.post(
                "/api/meetings",
                files={"recording": ("test.wav", b"audio")},
                headers={"Origin": origin},
            )
            assert response.status_code == 403
        assert c.get("/api/meetings", headers={"Host": "evil.example"}).status_code == 400
        assert (
            c.post(
                "/api/meetings",
                files={"recording": ("test.wav", b"audio")},
                headers={"Sec-Fetch-Site": "cross-site"},
            ).status_code
            == 403
        )


@pytest.mark.parametrize(
    "origin",
    ["", "http://meeting.test", "https://x/path", "https://x/", "https://u:p@x", "https://*.test"],
)
def test_remote_invalid_origin_fails_startup(tmp_path, monkeypatch, origin):
    monkeypatch.setenv("MEETING_AUTH_REQUIRED", "1")
    monkeypatch.setenv("MEETING_PUBLIC_ORIGIN", origin)
    with pytest.raises(ValueError, match="exact HTTPS origin"):
        web.create_app(tmp_path)


def test_sequential_queue_limits_and_duplicate_retry(tmp_path, monkeypatch):
    setup_remote(monkeypatch, tmp_path)
    release = threading.Event()
    entered = threading.Event()
    drained = threading.Event()
    calls = []

    def worker(path, state):
        calls.append(state["id"])
        entered.set()
        assert release.wait(10)
        if len(calls) == 3:
            drained.set()
        return {"transcript": {"segments": []}}

    try:
        with client(tmp_path, worker) as c:

            def upload(user="alice", data=b"audio"):
                return c.post(
                    "/api/meetings", files={"recording": ("test.wav", data)}, auth=(user, PASSWORD)
                )

            # Failed upload releases its reservation.
            assert upload(data=b"").status_code == 400
            first = upload()
            assert first.status_code == 202
            assert entered.wait(5)
            second = upload()
            third = upload("bob")
            assert second.status_code == third.status_code == 202
            assert upload().status_code == 429
            assert len(calls) == 1
            assert c.post(f"/api/meetings/{second.json()['id']}/retry").status_code == 409
            assert c.get(f"/api/meetings/{second.json()['id']}").json()["status"] == "queued"
            release.set()
            assert drained.wait(5)
        assert calls == [first.json()["id"], second.json()["id"], third.json()["id"]]
    finally:
        release.set()


def test_global_queue_limit(tmp_path, monkeypatch):
    setup_remote(monkeypatch, tmp_path, ("alice", "bob", "carol", "dave", "eve"))
    release = threading.Event()

    def worker(path, state):
        assert release.wait(10)
        return {}

    try:
        with client(tmp_path, worker) as c:
            for user in ("alice", "bob", "carol", "dave"):
                for _ in range(2):
                    assert (
                        c.post(
                            "/api/meetings",
                            files={"recording": ("test.wav", b"audio")},
                            auth=(user, PASSWORD),
                        ).status_code
                        == 202
                    )
            assert (
                c.post(
                    "/api/meetings",
                    files={"recording": ("test.wav", b"audio")},
                    auth=("eve", PASSWORD),
                ).status_code
                == 429
            )
            release.set()
    finally:
        release.set()


def test_only_one_qa_request_at_a_time_and_slot_released(tmp_path, monkeypatch):
    from test_day03 import transcript

    setup_remote(monkeypatch, tmp_path)
    job = stored(tmp_path, "a" * 32, "alice", {"transcript": transcript().model_dump(mode="json")})
    release = threading.Event()
    entered = threading.Event()

    def ask(*args):
        entered.set()
        assert release.wait(10)
        return {"answer": "test"}

    monkeypatch.setattr(web, "ask", ask)
    monkeypatch.setattr(
        web, "settings_from_environment", lambda root: SimpleNamespace(model="test", api_key="test")
    )
    try:
        with client(tmp_path) as c, ThreadPoolExecutor(max_workers=1) as pool:
            endpoint = f"/api/meetings/{job}/questions"
            first = pool.submit(c.post, endpoint, json={"question": "Why?"})
            assert entered.wait(5)
            assert c.post(endpoint, json={"question": "Why?"}).status_code == 429
            release.set()
            assert first.result().status_code == 200
            assert c.post(endpoint, json={"question": "Why?"}).status_code == 200
    finally:
        release.set()
