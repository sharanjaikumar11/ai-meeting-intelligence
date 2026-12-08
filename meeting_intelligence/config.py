"""Validated transcription defaults shared by the application entry points."""

from pydantic import BaseModel, ConfigDict, Field


class TranscriptionSettings(BaseModel):
    """Keep user-facing defaults explicit without changing historical API defaults."""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    model_name: str = Field(default="small", min_length=1)
    language: str = Field(default="en", min_length=1)
    threads: int = Field(default=4, ge=1, strict=True)
    diarization_context: float = Field(default=300, ge=0)
    beam_size: int | None = Field(default=None, ge=1, strict=True)


TRANSCRIPTION_DEFAULTS = TranscriptionSettings()
