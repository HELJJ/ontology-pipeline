"""O2 exhaustive extraction. The only inputs are O1 terms releases."""

import re
import unicodedata
from collections.abc import Callable

from src.ontology.contracts import Context, Material, Term, Terms
from src.step1_ingest.processing.quality_gate import fingerprint

_WIDTH = {c: c - 0xFEE0 for c in range(0xFF01, 0xFF5F)}


def normalize(value: str) -> str:
    # Keep scientific notation, subscripts and superscripts distinct.
    return " ".join(unicodedata.normalize("NFC", value.translate(_WIDTH)).split())


def names(raw: str) -> tuple[str, ...]:
    # M6 retains each bilingual name as a single source line.
    match = re.fullmatch(
        r"(.*?[\u3400-\u9fff）)])\s+([A-Za-z][A-Za-z /()-]*)", raw.strip()
    )
    parts = match.groups() if match else (raw,)
    return tuple(part.strip() for part in parts)


def _extract(row: Material):
    unit = row.unit
    entry = unit.term
    if unit.role != "term" or not entry or not entry.names:
        raise ValueError("missing M6 term")
    labels = tuple(name for line in entry.names for name in names(line))
    definition = entry.definition.strip()

    # M6 can join adjacent blocks with or without a newline.
    def compact(s):
        return "".join(s.split())

    original = compact(unit.source_text)
    for field in (*labels, definition):
        if not compact(field) or compact(field) not in original:
            raise ValueError("ungrounded M6 term")
    return labels, definition


def handle(context: Context, progress: Callable[[int], None]) -> Terms:
    rows = context.materials
    if context.stage != "terms" or "terms" not in context.request.stages or not rows:
        raise PermissionError("requires terms context")
    groups = {}
    last = -1
    for position, row in enumerate(rows, 1):
        if "terms" not in row.purposes or row.unit_id != row.unit.id:
            raise PermissionError("unreleased term")
        labels, definition = _extract(row)
        # Preserve case in definitions (including physical units) and symbols.
        key = (normalize(labels[0]), normalize(definition))
        aliases, refs, _original = groups.setdefault(key, ({}, {}, definition))
        for name in labels:
            aliases.setdefault(normalize(name), name)
        refs[row.citation] = None
        percent = position * 99 // len(rows)
        if percent != last:
            progress(percent)
            last = percent
    items = []
    for key, (variants, refs, definition) in sorted(groups.items()):
        label, *aliases = variants.values()
        items.append(
            Term(
                id="term-" + fingerprint(list(key)),
                label=label,
                aliases=tuple(aliases),
                definition=definition,
                evidence=tuple(refs),
            )
        )
    return Terms(schema_version="1.0", stage="terms", items=tuple(items))
