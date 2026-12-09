"""Resumable meeting processing, independent of HTTP request handling."""

from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Callable

from .action_extraction import ACTION_INSTRUCTION
from .action_schemas import GeneratedActions
from .config import TRANSCRIPTION_DEFAULTS
from .decision_tracking import INSTRUCTION, DecisionReviewGenerator, GeneratedDecisions
from .media import MediaInputError
from .observability import timed_stage
from .schemas import Transcript
from .storage import JsonStore
from .summarization import GeminiGenerator, SummaryError


@dataclass(frozen=True)
class PipelineDependencies:
    transcribe: Callable
    settings: Callable
    summarize: Callable
    extract_actions: Callable
    track_decisions: Callable


def run_pipeline(
    path: Path,
    state: dict,
    environment_root: Path,
    store: JsonStore,
    dependencies: PipelineDependencies,
    worker=None,
):
    """Persist each finished stage and retain it if a later stage fails."""

    def stage(name):
        state.update(status="processing", stage=name, error=None)
        store.save(path, "state.json", state)

    try:
        result = store.read(path / "result.json") if (path / "result.json").exists() else {}
        if worker:
            result = worker(path, state)
            store.save(path, "result.json", result)
        else:
            if "transcript" not in result:
                stage("Transcribing and identifying speakers")
                t = dependencies.transcribe(
                    path / "recording",
                    environment_root,
                    start=state["start"],
                    duration=state["duration"],
                    skip_diarization=not state["diarize"],
                    **TRANSCRIPTION_DEFAULTS.model_dump(),
                )
                result["transcript"] = t.model_dump(mode="json")
                store.save(path, "result.json", result)
            t = Transcript.model_validate(result["transcript"])
            settings = dependencies.settings(environment_root)
            meeting_date = (
                date.fromisoformat(state["meeting_date"]) if state["meeting_date"] else None
            )
            for name, label, fn in [
                (
                    "summary",
                    "Summarizing",
                    lambda: dependencies.summarize(t, settings.model, GeminiGenerator(settings)),
                ),
                (
                    "actions",
                    "Extracting tasks and deadlines",
                    lambda: dependencies.extract_actions(
                        t,
                        settings.model,
                        GeminiGenerator(
                            settings, schema=GeneratedActions, instruction=ACTION_INSTRUCTION
                        ),
                        meeting_date,
                    ),
                ),
                (
                    "decisions",
                    "Tracking decision changes",
                    lambda: dependencies.track_decisions(
                        t,
                        settings.model,
                        DecisionReviewGenerator(
                            GeminiGenerator(
                                settings,
                                schema=GeneratedDecisions,
                                instruction=INSTRUCTION,
                                max_output_tokens=16384,
                            )
                        ),
                        meeting_date,
                    ),
                ),
            ]:
                if name not in result:
                    stage(label)
                    with timed_stage(name, state["id"]):
                        result[name] = fn().model_dump(mode="json")
                    store.save(path, "result.json", result)
        state.update(status="completed", stage="Ready", error=None)
    except Exception as exc:
        state.update(
            status="failed",
            error=str(exc)
            if isinstance(exc, (SummaryError, MediaInputError))
            else "Processing failed. Check the recording and local model setup; completed stages are preserved.",
        )
    finally:
        store.save(path, "state.json", state)
