"""Structure-only table parsing and reverse coverage."""

import re
from collections import defaultdict
from html import unescape

from .o3 import table_audit


def plain(x):
    return unescape(re.sub("<[^>]+>", "", x)).strip()


def rows(text):
    """Map physical cells to logical columns, preserving rowspan and colspan."""
    occupied = {}
    for ri, row in enumerate(
        re.finditer(r"<tr\b[^>]*>(.*?)</tr>", text, re.IGNORECASE | re.DOTALL)
    ):
        items = []
        col = 0
        for cell in re.finditer(
            r"<t[dh]\b([^>]*)>(.*?)</t[dh]>", row[1], re.IGNORECASE | re.DOTALL
        ):
            while occupied.get(col, 0) > ri:
                col += 1
            attrs = {
                k.lower(): int(v)
                for k, v in re.findall(
                    r"""(rowspan|colspan)\s*=\s*['"]?(\d+)""", cell[1], re.IGNORECASE
                )
            }
            cols = list(range(col, col + min(1024, max(1, attrs.get("colspan", 1)))))
            for c in cols:
                occupied[c] = ri + attrs.get("rowspan", 1)
            items.append(
                {
                    "columns": cols,
                    "text": plain(cell[2]),
                    "span": [row.start(1) + cell.start(2), row.start(1) + cell.end(2)],
                }
            )
            col += len(cols)
        if items:
            yield ri, items


def coverage(text, blocks, spans, notes=()):
    cells = table_audit(text, spans)
    logical = list(rows(text))
    columns = defaultdict(list)
    for i, cell in enumerate(cells):
        r, c = cell["row"], cell["cell"]
        cols = [c]
        if r < len(logical) and c < len(logical[r][1]):
            cols = logical[r][1][c]["columns"]
        cell["columns"] = cols
        for col in cols:
            columns[col].append(i)
    annotations = []
    for i, block in enumerate(blocks):
        for field in ("footnotes", "notes"):
            for j, note in enumerate(block.get(field, [])):
                raw = note.get("content") if isinstance(note, dict) else note
                annotations.append(
                    {
                        "block": i,
                        "field": field,
                        "index": j,
                        "text": raw,
                        "cited": any((i, field, j) == k for k in notes),
                    }
                )
    return {
        "cells": cells,
        "columns": [
            {
                "column": k,
                "cells": len(v),
                "cited": sum(cells[i]["cited"] for i in v),
                "uncited": [i for i in v if not cells[i]["cited"]],
            }
            for k, v in sorted(columns.items())
        ],
        "annotations": annotations,
        "review_notes": any(not n["cited"] for n in annotations),
        "unparsed": not cells,
    }
