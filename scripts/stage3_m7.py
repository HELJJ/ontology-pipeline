"""Isolated offline supplement. The raw pipeline and its decisions remain immutable."""

import argparse
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pymupdf

from scripts import m7_p2 as raw
from scripts.m7_repair import PDF, digest, load, p0, read
from scripts.stage2_corpus import context, sha
from src.step1_ingest.processing.partial_gate import identity, page

OLD = Path("../rag-stage1-integration/data/m7-repair-sandbox")


def compact(t):
    return re.sub(r"\s+", "", t).replace(":", "：")


def grid(pg, source):
    box = source["evidence"]["bbox"]
    rect = pymupdf.Rect(
        *(x * y for x, y in zip(box, [pg.rect.width, pg.rect.height] * 2))
    )
    hits = [
        t
        for t in pg.find_tables().tables
        if all(abs(x - y) < 6 for x, y in zip(t.bbox, rect))
    ]
    if len(hits) == 1:
        return [
            [compact(c) if c is not None else None for c in row]
            for row in hits[0].extract()
        ]


def verify_rows(html, rows):
    """Require physical alignment including vertically merged cells."""
    if not rows or len(rows) < 2 or not all(rows[0]):
        return False
    root = ET.fromstring(html)
    if (
        root.tag != "table"
        or len(root) != 1
        or root[0].tag != "tbody"
        or len(root[0]) != len(rows)
    ):
        return False
    remaining = [0] * len(rows[0])
    for tr, row in zip(root[0], rows):
        if tr.tag != "tr" or len(row) != len(remaining):
            return False
        cells = iter(tr)
        for j, value in enumerate(row):
            if remaining[j]:
                if value is not None:
                    return False
                remaining[j] -= 1
                continue
            td = next(cells, None)
            if (
                td is None
                or td.tag != "td"
                or len(td)
                or set(td.attrib) - {"rowspan"}
                or not value
                or compact(td.text or "") != value
            ):
                return False
            remaining[j] = int(td.get("rowspan", "1")) - 1
            if remaining[j] < 0:
                return False
        if next(cells, None) is not None:
            return False
    return not any(remaining)


def pair(pdf, first, second, heading):
    m = re.fullmatch(r"(.+见表(\d+)。)表\2(.+)", compact(first["text"].split("<")[0]))
    if not m or compact(second["text"].split("<")[0]) != f"表{m[2]}（续）":
        return False
    if (
        page(second) != page(first) + 1
        or heading["role"] != "heading"
        or page(heading) != page(first)
    ):
        return False
    if [s["type"] for u in (first, second) for s in u["sources"]] != [
        "text",
        "table",
        "table",
    ]:
        return False
    count = 0
    headers = None
    for u in (first, second):
        pg = pdf[page(u) - 1]
        caption, sep, body = u["text"].partition("<")
        prefix = heading["text"] if u is first else ""
        if not sep or compact(prefix + caption) not in compact(pg.get_text()):
            return False
        rows = grid(pg, u["sources"][-1])
        if not verify_rows(sep + body, rows) or rows[0][0] != "序号":
            return False
        if headers and rows[0] != headers:
            return False
        headers = rows[0]
        for row in rows[1:]:
            if row[0] is not None:
                count += 1
                if row[0] != str(count):
                    return False
    return True


def anchors(u):
    return [
        (s["physical_page"], s["evidence"]["block_idx"], s["evidence"]["bbox"])
        for s in u["sources"]
    ]


def tables(r, original, pdf):
    work = OLD / r["编号"]
    a = read(work / "semantic_units.json")
    audit = read(work / "audit.json")
    report = read(work / "m7.json")
    us = a["units"]
    assert audit["source"] == a["document_sha256"] == r["SHA256"]
    assert audit["parent"] == original["result_sha256"]
    assert (
        report["result_sha256"]
        == a["result_sha256"]
        == audit["derived"]
        == digest(work / r["SHA256"] / "result.zip")
    )
    if (
        read(work / "selection.json")["fatal"]
        or report["gate"]["purposes"]["rag"]["decision"] != "review"
        or identity(r["文件名"], us)[0]
        or p0.order_risk(us)
    ):
        return
    body = read(Path(r["归档根"]) / "m3" / r["SHA256"] / "raw/middle_json.json")
    for i, u in enumerate(us):
        if (
            u["role"] != "table"
            or u["review_reasons"] != ["unresolved_boundary"]
            or i < 1
        ):
            continue
        v = next((x for x in us[i + 1 :] if x["role"] != "metadata"), None)
        if (
            not v
            or v["role"] != "table"
            or set(v["review_reasons"])
            != {"unresolved_boundary", "unverified_continued_table"}
        ):
            continue
        after = next((x for x in us[v["order"] + 1 :] if x["role"] != "metadata"), None)
        if after and (after["role"] != "heading" or page(after) <= page(v)):
            continue
        if not pair(pdf, u, v, us[i - 1]):
            continue
        for item in (u, v):
            old = original["units"][item["order"]]
            assert anchors(old) == anchors(item)
            p, b, _ = anchors(item)[-1]
            (html,) = [
                t["content"]
                for t in body["pages"][p - 1]["blocks"][b]["content"]
                if t["type"] == "table_body"
            ]
            assert item["text"].endswith(html)
            assert item["id"] == sha(
                "|".join(
                    [
                        r["SHA256"],
                        audit["derived"],
                        *[s["block"] for s in item["sources"]],
                    ]
                )
            )
            yield item, old, "跨页逐格互证", item["text"]


def candidates(root):
    derived = {
        x["编号"] for x in load(Path("stage1/试切清单.csv")) if x["来源"] == "派生"
    }
    rows = load(root / "raw/文档.csv")
    assert len(rows) == 135
    for r in rows:
        if r["体裁"] != "标准" or r["主件"] != r["编号"]:
            continue
        base = next(
            x for x in load(raw.BASE / "基线索引.csv") if x["编号"] == r["编号"]
        )
        h = r["SHA256"]
        art = read(Path(base["归档根"]) / "v2/m6" / h / "semantic_units.json")
        assert h == digest(PDF[r["文件名"]]) == art["document_sha256"]
        with pymupdf.open(PDF[r["文件名"]]) as pdf:
            if r["编号"] in derived:
                for x in tables(base, art, pdf):
                    yield r, x


def supplement(root):
    result = []
    for r, (item, old, rule, text) in candidates(root):
        name = r["文件名"]
        key = sha("|".join(["offline-v1", rule, item["id"], text]))
        prefix = context(name, [dict(item, text=text)], {})
        result.append(
            {
                "n": r["编号"],
                "name": name,
                "source": r["SHA256"],
                "kind": rule,
                "chunk_id": key,
                "units": [dict(item, text=text)],
                "text": text,
                "rich": text + "\n" + prefix,
                "prefix": prefix,
                "parent": old["id"],
            }
        )
    return result


def audit(root):
    cs = supplement(root)
    holds = {x["单元ID"] for x in load(Path("stage1/隔离单元.csv"))}
    for c in cs:
        (u,) = c["units"]
        assert u["id"] in holds or c["parent"] in holds
        for x in load(raw.BASE / "逐项回归.csv"):
            if x["编号"] == c["n"] and x["专项判定"] in raw.m7_trial.DEFECT | {
                "证据不足",
                "源文档问题",
            }:
                assert not raw.anchors(x["位置"]) & {(p, b) for p, b, _ in anchors(u)}
        print(c["n"], u["order"], c["kind"], c["text"][:22])
    (root / "new.json").write_text(json.dumps(cs, ensure_ascii=False), encoding="utf8")
    return cs


def replay(root, ocr):
    root.mkdir(parents=True, exist_ok=False)
    raw.OUT = root / "raw"
    raw.REPLAY = root / "replay"
    raw.TMP = root / "tmp"
    raw.OCR_CACHE = root / "ocr"
    from shutil import copytree

    copytree(ocr, raw.OCR_CACHE)
    raw.run(rebuild=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("--ocr", type=Path)
    args = parser.parse_args()
    if not __debug__:
        raise RuntimeError("Assertions required")
    if args.ocr:
        replay(args.root, args.ocr)
    audit(args.root)
