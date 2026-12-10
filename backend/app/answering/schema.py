"""The structured output a generator must return (ADR-009)."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field


class _Strict(BaseModel):
    model_config = ConfigDict(extra="ignore")


class DraftStatement(_Strict):
    text: Annotated[str, Field(min_length=1, max_length=2000)]
    kind: Literal["fact", "inference"]
    markers: Annotated[list[str], Field(max_length=10)] = Field(default_factory=list)
    quotes: Annotated[list[str], Field(max_length=10)] = Field(default_factory=list)


class DraftConflict(_Strict):
    summary: Annotated[str, Field(min_length=1, max_length=1000)]
    markers: Annotated[list[str], Field(max_length=10)] = Field(default_factory=list)


class AnswerDraft(_Strict):
    statements: Annotated[list[DraftStatement], Field(max_length=30)] = Field(default_factory=list)
    conflicts: Annotated[list[DraftConflict], Field(max_length=10)] = Field(default_factory=list)
    follow_ups: Annotated[list[Annotated[str, Field(max_length=200)]], Field(max_length=5)] = Field(
        default_factory=list
    )
    insufficient: bool = False
