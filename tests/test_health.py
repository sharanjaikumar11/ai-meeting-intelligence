from fastapi.testclient import TestClient

from meeting_intelligence.web import create_app


def test_liveness_does_not_require_model_credentials(tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        assert client.get("/health/live").json() == {"status": "ok"}


def test_readiness_returns_safe_failure(tmp_path, monkeypatch):
    def unavailable(root):
        raise RuntimeError("private environment details")

    monkeypatch.setattr("meeting_intelligence.media.ffmpeg_tools", unavailable)
    with TestClient(create_app(tmp_path)) as client:
        response = client.get("/health/ready")
        assert response.status_code == 503
        assert "private" not in response.text
