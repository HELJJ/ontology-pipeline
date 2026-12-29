"""Narrow continuation proof. Never modify cells, flatten spans or drop notes."""

import re

VERSION = "+checked-rowspan-v1"


def _rows(html):
    m = re.fullmatch(r"<table><tbody>(.*)</tbody></table>", html)
    if not m:
        return []
    rows = re.findall(r"<tr>(.*?)</tr>", m[1])
    if "".join("<tr>" + r + "</tr>" for r in rows) != m[1]:
        return []
    result = []
    for row in rows:
        cells = re.findall(r'<td( rowspan="2")?>([^<>]+)</td>', row)
        if not cells or "".join(f"<td{a}>{v}</td>" for a, v in cells) != row:
            return []
        result.append(cells)
    return result


def proven(left, right):
    """Single header, exact rectangular grid, two-row groups local to one page."""
    first, second = _rows(left), _rows(right)
    if min(len(first), len(second)) < 2 or first[0] != second[0]:
        return False
    header = first[0]
    width = len(header)
    if (
        width < 3
        or any(a or not v.strip() for a, v in header)
        or header[0][1] != "序号"
    ):
        return False
    expected = 1
    merged = False
    for page in (first, second):
        carry = 0
        for cells in page[1:]:
            if len(cells) + carry != width or any(not v.strip() for a, v in cells):
                return False
            spans = sum(bool(a) for a, v in cells)
            if carry:
                if spans:
                    return False
                carry = 0
                continue
            if cells[0][1] != str(expected):
                return False
            expected += 1
            if spans:
                if spans >= width or not all(a for a, v in cells[:spans]):
                    return False
                merged = True
                carry = spans
        if carry:
            return False
    return merged


def verify_pdf(root, doc, data):
    from hashlib import sha256

    import pymupdf

    raw = (root / "original.pdf").read_bytes()
    if sha256(raw).hexdigest() != doc.document_sha256:
        raise ValueError("PDF identity")
    with pymupdf.open(stream=raw, filetype="pdf") as pdf:
        for edge in data["relations"]:
            if "verified_local_rowspan_and_sequence" not in edge["reasons"]:
                continue
            for key in ("previous", "current"):
                i, j = map(int, edge[key].split("/")[2::2])
                b = doc.pages[i].blocks[j]
                text = b.captions[0].content + re.sub("<[^>]*>", "", b.content)
                page = re.sub(r"\s+", "", pdf[i].get_text())
                if page.count(re.sub(r"\s+", "", text)) != 1:
                    raise ValueError("caption or cells do not match original PDF")
