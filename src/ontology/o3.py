"""Shared deterministic O1/O2/O3 evidence gates. No CQ generation."""

import hashlib
import json
import re
import unicodedata


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def canonical(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False)


def digest(obj):
    return hashlib.sha256(canonical(obj).encode()).hexdigest()


def guard_batch(obj):
    """Reject before routing, retrieval, partial output or per-row recovery."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            guard_batch(k)
            guard_batch(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            guard_batch(v)
    elif isinstance(obj, str):
        token = re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", obj).casefold())
        require(
            not re.search(
                r"o0?9|blind|holdout|盲集|盲测|盲题|留出集|业务盲|测试集", token
            ),
            "forbidden evaluation label",
        )


def span_check(text, span, quote):
    a, b = span
    require(
        type(a) is type(b) is int
        and 0 <= a < b <= len(text)
        and text[a:b] == quote
        and quote.strip(),
        "unverified span",
    )
    return quote


def block_at(pages, loc):
    i, j = loc["page_idx"], loc["block_idx"]
    require(
        type(i) is type(j) is int
        and 0 <= i < len(pages)
        and pages[i]["page_idx"] == i
        and 0 <= j < len(pages[i]["blocks"])
        and loc["physical_page"] == i + 1
        and loc["block_path"] == f"/pages/{i}/blocks/{j}",
        "block mismatch",
    )
    block = pages[i]["blocks"][j]
    require(len(loc["bbox"]) == 4 and loc["bbox"] == block["bbox"], "bbox mismatch")
    return block


def clean(s):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", s).casefold())


def generic(*values):
    for s in values:
        require(isinstance(s, str) and s.strip(), "empty entity")
        # Strip only recognized standard designations, never a whole sentence.
        entity = re.sub(
            r"(?<![a-z0-9])(?:JTG|JGJ|GB|TB|DB\d{2})"
            r"(?:\s*/\s*T)?\s*(?:[A-Z]\s*)?\d{2,6}(?:/\d+)?"
            r"(?:[-—]\d{4})?(?![a-z0-9])",
            "",
            unicodedata.normalize("NFKC", s),
            flags=re.IGNORECASE,
        )
        entity = re.sub(r"标牌|告示牌|警示牌|指示牌|铭牌|路牌|标志牌", " ", entity)
        entity = re.sub(
            r"(?<![A-Za-z0-9])(?:X\d{1,2}DK\d+(?:\+\d+)?|P\d{1,2}l(?=含煤|地层))(?![A-Za-z0-9])",
            " ",
            entity,
        )
        # NFKC maps m²/m³ to m2/m3. Keep boundaries so CAT320, X2-900
        # or a brand followed by a nominal class cannot hide in the allowlist.
        require(
            not re.search(
                r"卡特彼勒|小松|三一重工|徐工|中联重科|沃尔沃|Caterpillar|Komatsu|C\d+型|[XP]\d+型",
                entity,
                re.IGNORECASE,
            ),
            "possible product instance",
        )
        entity = re.sub(
            r"(?<![A-Za-z])(?:mm|cm|km|m)[23](?![A-Za-z0-9])|"
            r"(?<![A-Za-z0-9.-])(?:(?:HRB|HPB|HRBF)(?:300|335|400|500|600)E?|C(?:[1-9]\d|100)|"
            r"(?:DK|K)\d+(?:\+\d+(?:\.\d+)?)?|[XP]\d{1,2}|50型)(?![A-Za-z0-9-])",
            " ",
            entity,
            flags=re.IGNORECASE,
        )
        require(
            not re.search(
                r"厂商|厂家|制造商|品牌|型号|公司|集团|牌|机械厂|[a-z]+[-./]?\d|"
                r"\d+[-./]?[a-z]*型|®|™",
                clean(entity),
            ),
            "possible product instance",
        )


def condition_key(binding, dictionary):
    """The dictionary is frozen O2 input. No hashing surface forms into concept IDs."""

    def resolve(kind, token):
        row = dictionary[kind][token]
        require(
            row["kind"] == kind
            and row["status"] == "approved"
            and row["level"] == "concept"
            and row["elem_id"].strip(),
            "unapproved term",
        )
        generic(row["label"], token)
        return row["elem_id"]

    pairs = sorted(
        {
            (resolve("dimension", a), resolve("value", b))
            for a, b in binding["conditions"]
        }
    )
    limits = sorted({resolve("qualifier", q) for q in binding["qualifiers"]})
    return [
        resolve("object", binding["subject"]),
        resolve("metric", binding["parameter_or_action"]),
        resolve("role", binding["value_role"]),
        pairs,
        limits,
    ]


def validate_dictionary(dictionary):
    identities = {}
    labels = {}
    for kind, terms in dictionary.items():
        for term, row in terms.items():
            identity = (kind, clean(row["label"]))
            generic(term, row["label"])
            require(
                term.strip()
                and row["kind"] == kind
                and row["status"] == "approved"
                and row["level"] == "concept"
                and labels.setdefault(identity, row["elem_id"]) == row["elem_id"]
                and labels.setdefault((kind, clean(term)), row["elem_id"])
                == row["elem_id"]
                and row["elem_id"].strip()
                and identities.setdefault(row["elem_id"], identity) == identity,
                "ambiguous O2 identity",
            )
    require(
        {"object", "metric", "role", "qualifier", "dimension", "value"}
        <= dictionary.keys(),
        "incomplete O2 dictionary",
    )


def table_audit(text, spans):
    """Keep physical cell positions. Never infer coverage of adjacent or merged cells."""
    cells = []
    for i, row in enumerate(
        re.finditer(
            r"<tr\b[^>]*>([\s\S]*?)</tr>|^[ \t]*\|(.+)\|[ \t]*$",
            text,
            re.IGNORECASE | re.MULTILINE,
        )
    ):
        html = row[1] is not None
        group = 1 if html else 2
        pattern = r"<t[dh]\b[^>]*>.*?</t[dh]>" if html else r"(?:^|(?<=\|))[^|]*"
        for j, cell in enumerate(
            re.finditer(pattern, row[group], re.IGNORECASE | re.DOTALL)
        ):
            a, b = (row.start(group) + x for x in cell.span())
            if a < b:
                cells.append(
                    {
                        "row": i,
                        "cell": j,
                        "span": [a, b],
                        "cited": any(lo < b and hi > a for lo, hi in spans),
                    }
                )
    return cells


def checked_anchors(source, span, quote):
    span_check(source["source_text"], span, quote)
    a, end = span
    anchors = [
        src
        for src in source["unit"]["sources"]
        if src["span"][0] < end and src["span"][1] > a
    ]
    cursor = a
    for lo, hi in sorted(src["span"] for src in anchors):
        # M6 joins adjacent blocks with a single newline. No arbitrary holes.
        require(
            lo <= cursor or (cursor > a and source["source_text"][cursor:lo] == "\n"),
            "gap between source spans",
        )
        cursor = max(cursor, hi)
    require(cursor >= end, "unmapped span")
    return anchors
