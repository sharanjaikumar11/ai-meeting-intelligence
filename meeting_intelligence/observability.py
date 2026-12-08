"""Metadata-only stage timing; never log meeting content or exception messages."""

import json
import logging
import time
from collections.abc import Iterator
from contextlib import contextmanager

logger = logging.getLogger(__name__)


@contextmanager
def timed_stage(stage: str, job_id: str) -> Iterator[None]:
    started = time.perf_counter()
    status = "completed"
    error_type = None
    try:
        yield
    except Exception as exc:
        status = "failed"
        error_type = type(exc).__name__
        raise
    finally:
        logger.info(
            json.dumps(
                {
                    "event": "stage_finished",
                    "stage": stage,
                    "job_id": job_id,
                    "status": status,
                    "duration_seconds": time.perf_counter() - started,
                    "error_type": error_type,
                }
            )
        )
