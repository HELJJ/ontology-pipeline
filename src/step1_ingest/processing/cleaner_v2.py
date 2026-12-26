"""M5 V2. All operations use half-open Unicode offsets into Block.content."""

import re

from src.common.schemas import Block, Document, Formula

from .cleaner_roles import roles

# Ordered from identifiers to shorter tokens. Overlapping locks are allowed.
_LOCKS = {
    "doi": r"(?i:doi\s*[:：]\s*[^\n，。；]+|10\.\s*\d{4,9}\s*/[^\n，。；]+)",
    "url": r"(?i:(?:https?://|www\.)[^\s，。；]+)",
    "standard": r"(?<![A-Za-z])(?:GB|JB|DL|SL|TB|DB\d*|JGJ|JT|NB|ISO|IEC|ASTM|EN|DIN|SAC|ICS|CCS)(?:\s*/\s*[A-Z]+)*\s*[A-Z]?\s*\d+(?:[ \t]*[.:—/-][ \t]*\d+)*",
    "model": r"(?<![A-Za-z])[A-Z][A-Za-z]*[ \t]*[.-]?[ \t]*\d+(?:[ \t]*[.-][ \t]*\d+)*\.?",
    "numbering_or_model": r"(?<!\d)\d+(?:\.[ \t]*\d+){2,}",
    "scientific": r"\d+(?:\. *\d+)?(?:[ \t]*(?:[×x]|\\times)[ \t]*10[ \t]*\^?|[Ee])\s*(?:\{?[+\-−]?\d+\}?|[⁺⁻⁰¹²³⁴⁵⁶⁷⁸⁹]+)",
    "chainage": r"[Kk]\d+\s*\+\s*\d+(?:\. *\d+)?",
    "operator": r"[<>≤≥≠≈±=]+|\\(?:leqslant|geqslant|leq?|geq?|pm)\b|不(?:小于|大于|低于|高于|超过|少于)|至少|至多|超过|大于|小于",
    "exponent": r"<sup>.*?</sup>|\^\{[^}]+\}|[⁺⁻⁰¹²³⁴⁵⁶⁷⁸⁹]+",
    "unit": r"(?<![A-Za-z])(?:[mkcµμ]?m|[mk]?g|k?W|[kM]?Pa|[mL]|lx|dB(?:\(A\))?|℃|°|%|Hz|s|min|h)(?:[²³]|<sup>\d+</sup>)?(?:[ \t]*/[ \t]*(?:s|min|h|m)[²³]?)*(?![a-zA-Z])",
}
_PATTERNS = {k: re.compile(v) for k, v in _LOCKS.items()}
_DECIMAL = re.compile(r"(?<=\d)\.([ \u3000]+)(?=\d)")
_MEASURE = (
    r"(?:[kcm]?m|[mk]?g|k?W|[kM]?Pa|℃|°|%|万元|亿元|万人|户|人|吨|元)(?![A-Za-z])"
)
_QUANTITY = re.compile(r"\d+(?: *[～~] *\d+(?:\. *\d+)?)? *" + _MEASURE)
_GROUP = re.compile(r"(?<![.\dA-Za-z])\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?!\d)")
_CJK = re.compile(r"[一-鿿](?: [一-鿿]){4,}")
_NEGATION = re.compile(r"不得|禁止|严禁|不应|不能|不可|不允许|不|未|无|勿|非")
_LAYOUT = re.compile(r"[\t|│]|\n|\r| {3,}|<t[rdh>]|(?:^|\s)目\s*录")
_NON_BODY = {
    "navigation",
    "repeated_top",
    "repeated_bottom",
    "isolated_number",
    "page_chain",
    "navigation_page_candidate",
}


def _formula_locks(block: Block, locations=None):
    expected = []

    def visit(items, path):
        for index, f in enumerate(items):
            ev = f.evidence
            sub = f"{path}/content/{index}"
            if ev.subpath != sub or any(
                getattr(ev, k) != getattr(block.evidence, k)
                for k in ("page_idx", "block_idx", "document_sha256", "result_sha256")
            ):
                raise ValueError("fragment_evidence")
            if f.type == "table_body":
                for m in re.finditer(r"<eq>(.*?)</eq>", f.content or "", re.DOTALL):
                    expected.append(
                        Formula(kind="table", content=m[1], span=m.span(1), evidence=ev)
                    )
            elif f.type in {"equation", "equation_inline", "equation_display"}:
                expected.append(
                    Formula(
                        kind="inline" if f.type == "equation_inline" else "display",
                        content=f.content,
                        evidence=ev,
                    )
                )
            visit(f.children, sub)

    visit(block.fragments, "")
    if expected != block.formulas:
        raise ValueError("formula_fragment_or_span")
    locks = []
    # Match each rendering independently. A caption can contain the same
    # equation as a cell, and the cell's raw HTML span belongs to neither.
    surfaces = {"content": block.content}
    for suffix, items in (("_caption", block.captions), ("_footnote", block.footnotes)):
        parts = [f for f in block.fragments if f.type.endswith(suffix)]
        if len(parts) != len(items):
            raise ValueError("annotation_count")
        for part, item in zip(parts, items, strict=True):
            surfaces[part.evidence.subpath] = item.content
    cursors = dict.fromkeys(surfaces, 0)
    delimiters = dict.fromkeys(surfaces, 0)
    for f in expected:
        root = "/".join(f.evidence.subpath.split("/")[:3])
        key = root if root in surfaces else "content"
        token = f.content if f.kind == "display" else "$" + f.content + "$"
        start = surfaces[key].find(token, cursors[key])
        if start < 0:
            raise ValueError("formula_rendering")
        cursors[key] = start + len(token)
        delimiters[key] += token.count("$")
        if locations is not None:
            locations.append(
                {
                    "fragment": f.evidence.subpath,
                    "span": f.span,
                    "surface": key,
                    "start": start,
                    "end": cursors[key],
                }
            )
        if key == "content":
            locks.append((start, cursors[key], "formula_" + f.kind))
    if any(s.count("$") != delimiters[k] for k, s in surfaces.items()):
        raise ValueError("unmatched_math_delimiter")
    return locks


def _protected(block, locations):
    locks = _formula_locks(block, locations)
    tags = {
        i
        for m in re.finditer(r"</?[a-zA-Z][^>]*>", block.content)
        for i in range(*m.span())
    }
    for name, pattern in _PATTERNS.items():
        locks.extend(
            (m.start(), m.end(), name)
            for m in pattern.finditer(block.content)
            if name != "operator" or m.start() not in tags
        )
    return sorted(locks)


def _proposals(s, body):
    for m in _DECIMAL.finditer(s):
        a, b = m.span(1)
        left = s[: a - 1]
        right = s[b:]
        prefix = re.sub(r"\d+$", "", left)
        # Never join a leading clause, citation, identifier or multipart number.
        clear = (
            body
            and prefix.strip()
            and not re.search(r"(?:[A-Za-z.第章节条图表]|[.]\s+)\s*$", prefix)
            and _QUANTITY.match(right)
        )
        yield (
            a,
            b,
            "decimal_spacing" if clear else "number_or_decimal",
            "",
            0.98 if clear else 0.45,
            "clean" if clear else None,
        )
    for m in _GROUP.finditer(s):
        tail = s[m.end() :].lstrip()
        clear = (
            body
            and not re.search(r"(?:[.第图表]|[A-Za-z])\s*$", s[: m.start()])
            and (
                re.match(_MEASURE, tail)
                or re.match(r"\$\\mathrm\{" + _MEASURE + r"\}", tail)
            )
        )
        for gap in re.finditer(r"\s", m[0]):
            a = m.start() + gap.start()
            yield (
                a,
                a + 1,
                "thousands",
                "",
                0.95 if clear else 0.4,
                "normalized" if clear else None,
            )
    if not body:
        return
    if len(s) >= 24 and re.search("[，。；]", s) and not re.search(r" {2,}|[：:]", s):
        for m in _CJK.finditer(s):
            if re.search(r"[A-Za-z0-9] *$", s[: m.start()]) or re.match(
                r" *[A-Za-z0-9]", s[m.end() :]
            ):
                continue
            for a in range(m.start() + 1, m.end(), 2):
                yield a, a + 1, "cjk_spacing", "", 0.96, "clean"
    for m in re.finditer(r"^ +| +$| {2}(?=\$)|(?<=\$) {2}", s):
        yield (
            m.start(),
            m.end(),
            "horizontal_space",
            "" if m.start() == 0 or m.end() == len(s) else " ",
            0.99,
            "clean",
        )


def restore(view, changes):
    """Undo a view's ordered edits, verifying each result slice."""
    for c in reversed(changes):
        a, b = c["result_start"], c["result_end"]
        if view[a:b] != c["after"]:
            raise ValueError("result_slice")
        view = view[:a] + c["before"] + view[b:]
    return view


def _render(s, events, view):
    result = []
    cursor = delta = 0
    edits = []
    for event in events:
        if not event["applied"] or event["view"] not in {"clean", view}:
            continue
        a, b = event["start"], event["end"]
        if (
            a < cursor
            or s[a:b] != event["before"]
            or not event["before"].isspace()
            or event["after"].strip()
        ):
            raise ValueError("invalid_edit")
        result.extend([s[cursor:a], event["after"]])
        cursor = b
        start = a + delta
        edits.append(
            dict(event, result_start=start, result_end=start + len(event["after"]))
        )
        delta += len(event["after"]) - (b - a)
    return "".join(result) + s[cursor:], edits


def _verify(block, result, edits, locks):
    s = block.content
    if block.model_copy(update={"content": result.content}) != result:
        raise ValueError("structure")
    _formula_locks(result)
    # Exact non-whitespace stream equality covers signs, digits, exponents,
    # units, operators and their relative order, including unlisted symbols.
    if re.sub(r"\s+", "", s) != re.sub(r"\s+", "", result.content) or _NEGATION.findall(
        s
    ) != _NEGATION.findall(result.content):
        raise ValueError("ordered_symbols_or_negation")
    if restore(result.content, edits) != s:
        raise ValueError("reverse")
    for a, b, _ in locks:
        shift = sum(len(e["after"]) - len(e["before"]) for e in edits if e["end"] <= a)
        if s[a:b] != result.content[a + shift : b + shift]:
            raise ValueError("protected_slice")


def review_block(block: Block, observation, labels, *, target: Block | None = None):
    role, confidence, facts = observation
    s = block.content
    body = (
        block.type == "text"
        and role not in _NON_BODY
        and not labels
        and not _LAYOUT.search(s)
    )
    entry = {
        "evidence": block.evidence.model_dump(mode="json"),
        "original_content": s,
        "cleaned_content": s,
        "normalized_content": s,
        "role": role,
        "role_confidence": confidence,
        "role_evidence": facts,
        "labels": labels,
        "changes": [],
        "normalized_changes": [],
        "suggestions": [],
        "protections": [],
        "fallback": None,
    }
    events = []
    try:
        entry["formula_locations"] = []
        locks = _protected(block, entry["formula_locations"])
        entry["protections"] = [{"start": a, "end": b, "kind": k} for a, b, k in locks]
        for a, b, rule, after, score, view in sorted(_proposals(s, body)):
            hits = sorted({k for x, y, k in locks if x < b and y > a})
            if rule == "number_or_decimal":
                if block.type in {"doc_title", "paragraph_title"}:
                    rule = "section_number"
                elif block.type == "table":
                    rule = "table_number"
                elif hits:
                    rule = "protected_number"
                else:
                    rule = "ambiguous_decimal"
            events.append(
                {
                    "start": a,
                    "end": b,
                    "before": s[a:b],
                    "after": after,
                    "rule": rule,
                    "confidence": score,
                    "view": view,
                    "applied": bool(view and not hits),
                    "protected_by": hits,
                }
            )
        cleaned, edits = _render(s, events, "clean")
        normalized, norm_edits = _render(s, events, "normalized")
        if target is None:
            target = block.model_copy(deep=True)
        target.content = cleaned
        _verify(block, target, edits, locks)
        _verify(
            block, target.model_copy(update={"content": normalized}), norm_edits, locks
        )
        entry.update(
            cleaned_content=cleaned,
            normalized_content=normalized,
            changes=edits,
            normalized_changes=norm_edits,
        )
    except ValueError as exc:
        if target is not None:
            target.content = s
        entry["fallback"] = str(exc)
        for e in events:
            e["applied"] = False
    for e in events:
        if not e["applied"]:
            shift = sum(
                len(c["after"]) - len(c["before"])
                for c in entry["changes"]
                if c["end"] <= e["start"]
            )
            entry["suggestions"].append(
                dict(e, result_start=e["start"] + shift, result_end=e["end"] + shift)
            )
    return entry


def process_v2(doc: Document):
    from .text_cleaner import _labels

    result = doc.model_copy(deep=True)
    observations = roles(doc)
    entries = []
    for page in result.pages:
        for b in page.blocks:
            key = page.page_idx, b.evidence.block_idx
            original = doc.pages[key[0]].blocks[key[1]]
            entry = review_block(
                original, observations[key], _labels(original), target=b
            )
            if entry["fallback"]:
                page.blocks[key[1]] = original.model_copy(deep=True)
            entries.append(entry)
    return result, {
        "schema_version": doc.schema_version,
        "cleaner_version": "v2",
        "document_sha256": doc.document_sha256,
        "result_sha256": doc.result_sha256,
        "entries": entries,
    }
