import json
from datetime import datetime, timedelta
from typing import Any, Literal

from pydantic import Field, NonNegativeInt, model_validator

from src.common.schemas import Digest

from .base import IRRecord, Text, identifier


class ReviewRecord(IRRecord):
    review_id: str = ""
    target_type: Literal[
        "skeleton_class",
        "skeleton_relation",
        "concept",
        "ontology_element",
        "statement",
        "unclassified",
        "scope_document",
        "extraction_rule",
    ]
    target_id: Text
    target_content_digest: Digest
    decision: Literal["approved", "edited", "rejected", "deferred"]
    edits: dict[str, Any] = Field(default_factory=dict)
    reviewer: Text
    reviewed_at: datetime
    sequence_no: NonNegativeInt = 0
    reason: Text | None = None
    source_channel: Literal["table_import", "yaml_commit", "cli"]
    batch_id: Text | None = None

    @model_validator(mode="after")
    def check(self):
        if self.reviewed_at.utcoffset() != timedelta(0):
            raise ValueError("UTC required")
        if bool(self.edits) != (self.decision == "edited"):
            raise ValueError("edits/decision mismatch")
        key = identifier(
            "rev",
            self.target_type,
            self.target_id,
            self.reviewed_at.isoformat(),
            self.reviewer,
            self.sequence_no,
        )
        if self.review_id and key != self.review_id:
            raise ValueError("invalid review_id")
        object.__setattr__(self, "review_id", key)
        return self


def status(item, record):
    if record is None:
        return (
            "draft"
            if getattr(item, "review_status", None) == "draft"
            else "pending_review"
        )
    if item.content_digest != record.target_content_digest:
        return "stale_review"
    return "pending_review" if record.decision == "deferred" else record.decision


def project(item, record):
    state = status(item, record)
    if state == "edited":
        data = item.model_dump(mode="json", exclude={"content_digest"})
        for key, value in record.edits.items():
            if key in ("definition", "label", "aliases"):
                data[key] = value
            elif key in data["payload"]:
                data["payload"][key] = value
            else:
                raise ValueError(f"unsupported element edit: {key}")
        item = type(item).model_validate_json(json.dumps(data))
    return item.model_copy(update={"review_status": state})
