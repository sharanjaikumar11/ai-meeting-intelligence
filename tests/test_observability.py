import json
import logging

import pytest

from meeting_intelligence.observability import timed_stage


def test_failed_stage_records_metadata_without_sensitive_error(caplog):
    with caplog.at_level(logging.INFO), pytest.raises(RuntimeError):
        with timed_stage("summary", "job123"):
            raise RuntimeError("private transcript and secret")
    event = json.loads(caplog.records[-1].message)
    assert event["status"] == "failed"
    assert event["duration_seconds"] >= 0
    assert event["error_type"] == "RuntimeError"
    assert "private" not in caplog.text
