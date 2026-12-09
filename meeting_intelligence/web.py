"""Local Day 7 web application. Run with python -m meeting_intelligence.web."""

import argparse
import logging
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .action_extraction import extract_actions
from .auth import install_auth
from .decision_tracking import track_decisions
from .jobs import PipelineDependencies, run_pipeline
from .pipeline import transcribe
from .qa import INSTRUCTION as QA_INSTRUCTION
from .qa import GeneratedAnswer, QAReviewGenerator, ask
from .schemas import Transcript
from .storage import JsonStore
from .summarization import GeminiGenerator, SummaryError, settings_from_environment, summarize


class Question(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    question: str = Field(min_length=1, max_length=2000)


def configure_stage_logging():
    """Enable stage metadata without enabling verbose model/provider logs."""
    logger = logging.getLogger("meeting_intelligence.observability")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    if not logger.handlers:
        logger.addHandler(logging.StreamHandler())


def create_app(environment_root: Path, worker=None):
    remote = os.environ.get("MEETING_AUTH_REQUIRED", "0") == "1"
    public_origin = os.environ.get("MEETING_PUBLIC_ORIGIN", "").strip()
    allowed_hosts = ["127.0.0.1", "localhost", "testserver"]
    if remote:
        parsed = urlsplit(public_origin)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.path
            or parsed.query
            or parsed.fragment
            or "*" in parsed.netloc
        ):
            raise ValueError(
                "Remote access requires MEETING_PUBLIC_ORIGIN as an exact HTTPS origin."
            )
        allowed_hosts.append(parsed.hostname)
    pool = ThreadPoolExecutor(max_workers=1)

    @asynccontextmanager
    async def lifespan(app):
        try:
            yield
        finally:
            # Let the current job finish and persist its state before process exit.
            pool.shutdown(wait=True, cancel_futures=True)

    app = FastAPI(title="Meeting Intelligence", lifespan=lifespan)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts)
    root = environment_root / "outputs/web"
    root.mkdir(parents=True, exist_ok=True)
    lock = threading.RLock()
    busy = {}
    qa_slot = threading.BoundedSemaphore(1)
    store = JsonStore()
    static = Path(__file__).parent / "static"
    app.mount("/static", StaticFiles(directory=static), name="static")

    @app.middleware("http")
    async def same_origin(request: Request, call_next):
        origin = request.headers.get("origin")
        expected = public_origin if remote else str(request.base_url).rstrip("/")
        if request.method not in {"GET", "HEAD", "OPTIONS"} and (
            (remote and origin != expected)
            or (origin and origin != expected)
            or request.headers.get("sec-fetch-site") == "cross-site"
        ):
            from fastapi.responses import JSONResponse

            return JSONResponse(
                {"detail": "Cross-origin requests are not permitted."}, status_code=403
            )
        response = await call_next(request)
        if remote:
            response.headers["Cache-Control"] = "no-store"
        return response

    install_auth(app, environment_root)

    def owned(state, user):
        # Historical unowned meetings belong only to local mode, never a new user.
        owner = state.get("owner", "local")
        if owner == "local":
            return not remote and user == "local"
        return owner == user

    def folder(job_id, user):
        if len(job_id) != 32 or any(c not in "0123456789abcdef" for c in job_id):
            raise HTTPException(404, "Meeting not found")
        path = root / job_id
        if not (path / "state.json").exists():
            raise HTTPException(404, "Meeting not found")
        if not owned(read(path / "state.json"), user):
            raise HTTPException(404, "Meeting not found")
        return path

    def save(path, name, value):
        with lock:
            store.save(path, name, value)

    def read(path):
        with lock:
            return store.read(path)

    def pipeline(path, state):
        dependencies = PipelineDependencies(
            transcribe=transcribe,
            settings=settings_from_environment,
            summarize=summarize,
            extract_actions=extract_actions,
            track_decisions=track_decisions,
        )
        try:
            run_pipeline(path, state, environment_root, store, dependencies, worker)
        finally:
            with lock:
                busy.pop(state["id"], None)

    def reserve(job_id, user):
        with lock:
            if job_id in busy:
                raise HTTPException(409, "Meeting is already queued or processing.")
            if not remote and busy:
                raise HTTPException(409, "Another meeting is processing. Please wait.")
            if remote and (len(busy) >= 8 or list(busy.values()).count(user) >= 2):
                raise HTTPException(
                    429, "Processing queue is full. Try again after a job finishes."
                )
            busy[job_id] = user

    def launch(path, state):
        try:
            state.update(status="queued", stage="Queued", error=None)
            save(path, "state.json", state)
            pool.submit(pipeline, path, state)
        except Exception:
            with lock:
                busy.pop(state["id"], None)
            raise

    @app.get("/")
    def index():
        return FileResponse(static / "index.html")

    @app.get("/health/live")
    def liveness():
        return {"status": "ok"}

    @app.get("/health/ready")
    def readiness():
        from .media import ffmpeg_tools

        try:
            ffmpeg_tools(environment_root)
            settings_from_environment(environment_root)
        except (RuntimeError, ValueError):
            raise HTTPException(503, "Media tools or Gemini configuration unavailable.") from None
        return {"status": "ready", "model_access_verified": False}

    @app.get("/api/meetings")
    def meetings(request: Request):
        items = []
        for p in root.glob("*/state.json"):
            state = read(p)
            if not owned(state, request.state.user):
                continue
            if state["status"] in {"queued", "processing"} and state["id"] not in busy:
                state.update(
                    status="interrupted", error="Server restarted. Retry to continue saved stages."
                )
            items.append(state)
        return items[::-1]

    @app.post("/api/meetings", status_code=202)
    async def upload(
        request: Request,
        recording: UploadFile = File(...),
        diarize: bool = Form(True),
        start: float = Form(0, ge=0, allow_inf_nan=False),
        duration: float | None = Form(None, gt=0, allow_inf_nan=False),
        meeting_date: date | None = Form(None),
    ):
        job_id = uuid4().hex
        path = root / job_id
        size = 0
        submitted = False
        try:
            reserve(job_id, request.state.user)
            path.mkdir()
            with (path / "recording").open("wb") as out:
                while chunk := await recording.read(1024 * 1024):
                    size += len(chunk)
                    if size > 500 * 1024 * 1024:
                        raise HTTPException(413, "Maximum upload size is 500 MB.")
                    out.write(chunk)
            if not size:
                raise HTTPException(400, "Recording is empty.")
            state = dict(
                id=job_id,
                owner=request.state.user,
                name=Path(recording.filename or "Meeting").name,
                status="queued",
                stage="Queued",
                error=None,
                start=start,
                duration=duration,
                diarize=diarize,
                meeting_date=meeting_date.isoformat() if meeting_date else None,
            )
            launch(path, state)
            submitted = True
            return state
        except Exception:
            if path.exists() and not (path / "state.json").exists():
                (path / "recording").unlink(missing_ok=True)
                path.rmdir()
            raise
        finally:
            if not submitted:
                with lock:
                    busy.pop(job_id, None)
            await recording.close()

    @app.get("/api/meetings/{job_id}")
    def get_meeting(job_id: str, request: Request):
        path = folder(job_id, request.state.user)
        state = read(path / "state.json")
        if state["status"] in {"queued", "processing"} and job_id not in busy:
            state["status"] = "interrupted"
        state["result"] = read(path / "result.json") if (path / "result.json").exists() else {}
        return state

    @app.post("/api/meetings/{job_id}/retry", status_code=202)
    def retry(job_id: str, request: Request):
        path = folder(job_id, request.state.user)
        state = read(path / "state.json")
        if state["status"] == "completed":
            raise HTTPException(409, "Meeting already completed.")
        reserve(job_id, request.state.user)
        launch(path, state)
        return {"status": "queued"}

    @app.get("/api/meetings/{job_id}/download")
    def download(job_id: str, request: Request):
        path = folder(job_id, request.state.user) / "result.json"
        if not path.exists():
            raise HTTPException(409, "No results yet.")
        return FileResponse(path, media_type="application/json", filename="meeting.json")

    @app.post("/api/meetings/{job_id}/questions")
    def question(job_id: str, body: Question, request: Request):
        data = get_meeting(job_id, request)["result"]
        if "transcript" not in data:
            raise HTTPException(409, "Transcript is not ready.")
        if not qa_slot.acquire(blocking=False):
            raise HTTPException(429, "Question answering is busy. Please try again shortly.")
        try:
            settings = settings_from_environment(environment_root)
            generator = QAReviewGenerator(
                GeminiGenerator(settings, schema=GeneratedAnswer, instruction=QA_INSTRUCTION)
            )
            return ask(
                Transcript.model_validate(data["transcript"]),
                body.question,
                settings.model,
                generator,
            )
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(
                503, str(exc) if isinstance(exc, SummaryError) else "Question answering failed."
            ) from None
        finally:
            qa_slot.release()

    return app


if __name__ == "__main__":
    import uvicorn

    p = argparse.ArgumentParser()
    p.add_argument("--environment-root", type=Path, required=True)
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--host", default="127.0.0.1")
    args = p.parse_args()
    configure_stage_logging()
    uvicorn.run(create_app(args.environment_root), host=args.host, port=args.port)
