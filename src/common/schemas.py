"""M4 document interchange models. Evidence paths are relative to middle blocks."""

from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    NonNegativeInt,
    PositiveFloat,
    PositiveInt,
    model_validator,
)

Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Unit = Annotated[float, Field(ge=0, le=1)]
BBox = tuple[Unit, Unit, Unit, Unit]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Evidence(Model):
    document_sha256: Digest
    result_sha256: Digest
    page_idx: NonNegativeInt
    block_idx: NonNegativeInt
    subpath: str = Field(default="", pattern=r"^(/content/[0-9]+)*$")
    index: int | None = None
    bbox: BBox | None = None

    @model_validator(mode="after")
    def check_box(self):
        if self.bbox is not None:
            x, y, right, bottom = self.bbox
            if x >= right or y >= bottom:
                raise ValueError("empty or reversed bbox")
        return self


class Formula(Model):
    kind: Literal["inline", "table", "display"]
    content: str
    evidence: Evidence
    # Half-open code point offsets within the HTML string for table equations.
    span: tuple[NonNegativeInt, NonNegativeInt] | None = None


class Fragment(Model):
    type: str
    evidence: Evidence
    content: str | None = None
    styles: list[str] = []
    image_path: str | None = None
    children: list["Fragment"] = []


class Annotation(Model):
    bbox: BBox
    content: str


class Block(Model):
    type: str
    evidence: Evidence
    content: str
    level: int | None = None
    continues_prev: bool | None = None
    fragments: list[Fragment]
    captions: list[Annotation] = []
    footnotes: list[Annotation] = []
    image_source: str | None = None
    formulas: list[Formula] = []
    quality_flags: list[str] = []


class PrintedCandidate(Model):
    text: str
    evidence: Evidence


class Page(Model):
    page_idx: NonNegativeInt
    physical_page: PositiveInt
    width_pt: PositiveFloat
    height_pt: PositiveFloat
    printed_candidates: list[PrintedCandidate] = []
    blocks: list[Block]
    quality_flags: list[str] = []


class Section(Model):
    title: str
    level: int | None
    evidence: Evidence


class Continuation(Model):
    previous: Evidence | None
    current: Evidence
    markers: list[Evidence] = []
    status: Literal["unverified", "conflict"]


class Document(Model):
    schema_version: Literal["1.0"]
    document_sha256: Digest
    result_sha256: Digest
    page_count: PositiveInt
    producer_version: str
    parse_mode: str
    preflight_level: str
    pages: list[Page]
    sections: list[Section]
    continuations: list[Continuation]
    quality_flags: list[str] = []

    @model_validator(mode="after")
    def check_positions(self):
        if self.page_count != len(self.pages):
            raise ValueError("page count mismatch")
        for i, page in enumerate(self.pages):
            if (page.page_idx, page.physical_page) != (i, i + 1):
                raise ValueError(f"page position mismatch at {i}")
            for j, block in enumerate(page.blocks):
                e = block.evidence
                if (
                    e.document_sha256,
                    e.result_sha256,
                    e.page_idx,
                    e.block_idx,
                    e.subpath,
                ) != (
                    self.document_sha256,
                    self.result_sha256,
                    i,
                    j,
                    "",
                ) or e.bbox is None:
                    raise ValueError(f"block position mismatch at pages/{i}/blocks/{j}")
        return self
