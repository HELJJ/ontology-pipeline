import unicodedata
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.step1_ingest.processing.quality_gate import fingerprint

Text = Annotated[str, Field(pattern=r"\S")]
Refs = Annotated[tuple[Text, ...], Field(min_length=1)]
Status = Literal[
    "draft",
    "pending_review",
    "approved",
    "edited",
    "rejected",
    "stale_review",
    "frozen",
]
APPROVED = {"approved", "edited", "frozen"}


class EvidenceIntegrityError(ValueError):
    pass


def norm(value):
    if isinstance(value, str):
        return " ".join(unicodedata.normalize("NFKC", value).casefold().split())
    if isinstance(value, (tuple, list)):
        return [norm(v) for v in value]
    if isinstance(value, dict):
        return {k: norm(v) for k, v in value.items()}
    return value


def identifier(prefix, *keys):
    return prefix + "-" + fingerprint(keys)[:16]


class IRRecord(BaseModel):
    model_config = ConfigDict(
        frozen=True, strict=True, extra="forbid", allow_inf_nan=False
    )


class Identified(IRRecord):
    id: str = ""

    def identity(self):
        raise NotImplementedError

    @model_validator(mode="after")
    def assign_id(self):
        expected = self.identity()
        if self.id and self.id != expected:
            raise ValueError("noncanonical id")
        object.__setattr__(self, "id", expected)
        return self

    @property
    def content_digest(self):
        return fingerprint(
            self.model_dump(
                mode="json", exclude={"version", "review_status", "content_digest"}
            )
        )
