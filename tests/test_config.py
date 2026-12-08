"""Validate settings before expensive speech processing begins."""

import pytest
from pydantic import ValidationError

from meeting_intelligence.config import TranscriptionSettings


@pytest.mark.parametrize(
    "values",
    [
        {"threads": 0},
        {"threads": True},
        {"beam_size": 0},
        {"diarization_context": -1},
        {"diarization_context": float("inf")},
        {"model_name": ""},
        {"unknown_setting": 1},
    ],
)
def test_invalid_transcription_settings_rejected(values):
    with pytest.raises(ValidationError):
        TranscriptionSettings(**values)


def test_settings_preserve_application_defaults():
    settings = TranscriptionSettings()
    assert settings.model_dump() == {
        "model_name": "small",
        "language": "en",
        "threads": 4,
        "diarization_context": 300.0,
        "beam_size": None,
    }
