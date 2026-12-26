from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


Review = Literal["pending", "in_review", "changes_requested", "approved"]
PurposeName = Literal["terms", "rag", "cq"]
Version = Annotated[int, Field(ge=0)]
Text = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=256)
]
Ratio = Annotated[float, Field(ge=0, le=1)]
Pointer = Annotated[str, Field(pattern=r"^/pages/[0-9]+/blocks/[0-9]+$")]


class Purpose(Model):
    decision: Literal["pass", "review", "block"]
    reasons: list[str]
    scope: list[str]
    released: list[str]
    groups: list[int]


class Gate(Model):
    terms: Purpose
    rag: Purpose
    cq: Purpose


Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class Waiver(Model):
    actor: Text
    reason: Text
    at: datetime
    items: list[Text] = Field(min_length=1)
    purposes: list[PurposeName] = Field(min_length=1)
    released: dict[PurposeName, list[str]]
    version: Version
    gate_version: Version
    result_sha256: Digest


class Summary(Model):
    id: str
    name: str
    pages: int
    version: Version
    review: Review
    quality: Literal["PASS", "WARNING", "FAILED"]
    issue_count: int
    gate: Gate
    gate_version: Version
    result_sha256: str
    waiver: Waiver | None = None


class Queue(Model):
    items: list[Summary]
    total: int


class Block(Model):
    id: str
    source: Literal["mineru", "docling"]
    path: str
    middle_path: Pointer | None
    type: str
    content: str
    level: int | None = None
    excluded: bool = False
    bbox: tuple[Ratio, Ratio, Ratio, Ratio] | None


class Page(Model):
    physical_page: int
    page_idx: int
    printed: str | None
    width_pt: float
    height_pt: float
    version: Version
    blocks: list[Block]


class Location(Model):
    page_idx: int | None
    block_id: Pointer | None
    subpath: str | None


class Issue(Model):
    id: str
    code: str
    severity: str
    message: str
    locations: list[Location]


class Command(Model):
    result_sha256: Digest
    base_version: Version
    actor: Text
    reason: Text


class Content(Model):
    block_id: Pointer
    field: Literal["content"]
    value: str


class Kind(Model):
    block_id: Pointer
    field: Literal["type"]
    value: Text


class Level(Model):
    block_id: Pointer
    field: Literal["level"]
    value: int | None


class Exclude(Model):
    block_id: Pointer
    field: Literal["excluded"]
    value: bool


class Binding(Model):
    kind: Literal["cover", "term", "folio", "clause"]
    following: list[Pointer] = Field(max_length=26)


class Structure(Model):
    block_id: Pointer
    field: Literal["structure"]
    value: Binding | None


Edit = Annotated[
    Content | Kind | Level | Exclude | Structure, Field(discriminator="field")
]


class Patch(Command):
    edits: list[Edit] = Field(min_length=1)


class Transition(Command):
    review: Review


class WaiverCommand(Command):
    items: list[Text] = Field(min_length=1)
    purposes: list[PurposeName] = Field(min_length=1)
    confirmed: Literal[True]


class RevokeWaiver(Command):
    revoke: Literal[True] = True


class Revision(Model):
    version: Version
    review: Review
    gate_version: Version


class Job(Model):
    id: str
    document_id: str
    version: Version
    status: Literal["queued", "running", "succeeded", "failed", "superseded"]
    error: str | None


class Event(Model):
    at: datetime
    version: Version
    command: Patch | Transition | WaiverCommand | RevokeWaiver | Command
    action: Literal["patch", "review", "recompute", "waiver", "revoke_waiver"]
    job_id: str | None
    before: list[Edit]


class Conflict(Model):
    code: Literal["version_conflict"]
    current_version: Version
