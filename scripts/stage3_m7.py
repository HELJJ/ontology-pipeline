"""Isolated offline supplement. The raw pipeline and its decisions remain immutable."""

import argparse
import hashlib
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pymupdf

from scripts import m7_p2 as raw
from scripts.m7_repair import PDF, digest, load, p0, read
from scripts.stage2_corpus import context, sha
from src.step1_ingest.processing import quality_gate as gate
from src.step1_ingest.processing.partial_gate import CODE, fold, identity, page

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
    try:
        root = ET.fromstring(html)
    except ET.ParseError:
        return False
    if any(
        (e.tail or "").strip() or (e.tag != "td" and (e.text or "").strip())
        for e in root.iter()
    ):
        return False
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
            if not re.fullmatch(r"[1-9]\d{0,2}", td.get("rowspan", "1")):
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
    root = work / r["SHA256"]
    assert digest(root / "original.pdf") == r["SHA256"]
    doc, review = gate.analyze(gate.clean_with_log(gate.normalize(root), "v2")[0])
    assert gate.project(doc, review)["units"] == us
    fresh = gate.check_gate(doc, root, a)
    assert (
        fresh["source_verified"]
        and fresh["gate"]["semantic_digest"] == report["gate"]["semantic_digest"]
    )
    pages = []
    for pg in pdf:
        text = pg.get_text()
        if not text.strip():
            rec = read(work / f"{pg.number + 1}.json")
            assert (
                rec["pdf"] == r["SHA256"]
                and rec["image"]
                == hashlib.sha256(pg.get_pixmap(dpi=180).tobytes()).hexdigest()
            )
            text = "\n".join(line[1] for line in rec["lines"] if line[2] > 0.85)
        pages.append(text)
    fatal, _, why = p0.assess(r["文件名"], a, fresh, pages)
    if (
        fatal
        or read(work / "selection.json")["fatal"]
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
        if any(
            set(why[x["id"]])
            - {"M6未就绪", "boundary", "原页文本未互证", "表格待逐格核验", "邻块待核"}
            for x in (u, v)
        ):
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


def title_match(stem, title):
    return stem == title or (
        len(title) >= 12
        and re.fullmatch(r"[\u4e00-\u9fff]+", stem)
        and any(stem == title[:i] + title[i + 1 :] for i in range(1, len(title) - 1))
    )


def corroborate(name, units, pages):
    # Require an exact cover/body pair, then prove any spurious header is
    # an appendix title in the PDF, below the real running standard code.
    titles = [
        fold(u["text"])
        for u in units
        if page(u) == 1
        and u["role"] == "heading"
        and title_match(Path(name).stem, fold(u["text"]))
    ]
    if len(titles) != 1:
        return
    title = titles[0]
    if not any(
        page(u) > 1
        and u["role"] == "heading"
        and fold(u["text"]) == title
        and title in fold(pages[page(u) - 1])
        for u in units
    ):
        return
    errors, (code, _, _) = identity(name, units)
    if errors - {"文件名与封面题名未互证", "正文题名未互证", "页眉题名待核"}:
        return
    for pg in pages[1:]:
        if not pg.strip() or fold(pg.strip().splitlines()[0]) != code:
            return
    if set(CODE.findall(fold(pages[0]))) != {code}:
        return
    for u in units:
        src = u["sources"][0]
        t = fold(u["text"])
        if page(u) > 1 and src["type"] == "header" and t != code:
            if not src["evidence"]["bbox"] or src["evidence"]["bbox"][1] < 0.13:
                return
            pattern = r"附录[A-Z]\((?:规范性|资料性)\)" + re.escape(t)
            if not (
                re.fullmatch(r"附录[A-Z]|\((?:规范性|资料性)\)", t)
                or re.search(pattern, fold(pages[page(u) - 1]))
            ):
                return
    return title


def scoped_terms(artifact, pages):
    names = set()
    for u in artifact["units"]:
        if "ambiguous_term" not in u["review_reasons"]:
            continue
        lines = u["text"].splitlines()
        if (
            u["role"] != "term"
            or len(lines) != 3
            or len(u["sources"]) != 3
            or len({s["physical_page"] for s in u["sources"]}) != 1
            or not re.fullmatch(r"\d+(?:\.\d+)+", lines[0])
            or not re.fullmatch(r"[\u4e00-\u9fff]{2,16}", lines[1])
            or not re.fullmatch(r"[^。]{10,}。", lines[2])
            or compact(u["text"]) not in compact(pages[page(u) - 1])
            or lines[1] in names
        ):
            return
        names.add(lines[1])
        u["term"] = {"names": [lines[1]], "definition": lines[2]}
        u["review_reasons"].remove("ambiguous_term")
        if not u["review_reasons"]:
            u["status"] = "ready"  # Still excluded by role from supplemental selection.
    return names


def conflicting_term(t, names, body):
    # Two-character term at a phrase boundary vs. a one-character
    # variant in the same clause with identical attested following text.
    for name in names:
        if len(name) == 2 and name in t:
            for suffix in re.findall(
                r"[，；。]" + name[0] + "[^" + name[1] + r"]([\u4e00-\u9fff]{3})", t
            ):
                if name + suffix in body:
                    return True
    return False


def physical(t):
    return compact(t).replace("～", "~")


def volume(t):
    return re.sub(
        r"\$(\d+)\\mathrm\{m\}\^\{3\}\\sim\s*(\d+)\\mathrm\{m\}\^\{3\}\$",
        r"\1 m³～\2 m³",
        t,
    )


def single_table(u, pg, blocks):
    if [s["type"] for s in u["sources"]] != ["text", "table"]:
        return
    source = u["sources"][-1]
    parts = blocks[source["evidence"]["block_idx"]]["content"]
    if [p["type"] for p in parts] != ["table_caption", "table_body", "table_footnote"]:
        return
    cap, body, foot = parts
    if len(cap["content"]) != 1 or len(foot["content"]) != 1:
        return
    title = cap["content"][0]["content"]
    tail = foot["content"][0]["content"]
    rows = grid(pg, source)
    if not verify_rows(body["content"], rows) or not all(all(row) for row in rows):
        return
    lines = u["text"].splitlines()
    if len(lines) != len(rows) + 4 or not re.fullmatch(r"\|[ |\-]+\|", lines[3]):
        return
    if [
        [compact(x) for x in line.strip("|").split("|")]
        for line in [lines[2], *lines[4:-1]]
    ] != rows:
        return
    m = re.search(r"表\s*(\d+)", lines[0])
    if (
        not m
        or not re.match(r"表\s*" + m[1] + r"\D", title)
        or lines[1] != title
        or compact(lines[-1]) != compact(tail)
    ):
        return
    if not re.match(r"\d+(?:\.\d+)+\s", tail):
        return
    if compact(lines[0] + title + "".join(map("".join, rows)) + tail) not in compact(
        pg.get_text()
    ):
        return
    # The supposed footnote is the next clause. Do not index that fragment.
    return "\n".join(lines[:-1])


def on_page(pg, u, text):
    for source in u["sources"]:
        box = source["evidence"]["bbox"]
        rect = pymupdf.Rect(
            *(a * b for a, b in zip(box, [pg.rect.width, pg.rect.height] * 2))
        )
        a, b = source["span"]
        part = volume(text[a:b])
        if not part.strip() or physical(part).replace("³", "3") not in physical(
            pg.get_textbox(rect + (-5, -5, 5, 5))
        ):
            return False
    return True


def repaired(base, art, pdf, report):
    high = {g["family"] for g in report["gate"]["groups"] if g["risk"] == "high"}
    if (
        high != {"ambiguous_term"}
        or not report["source_verified"]
        or p0.order_risk(art["units"])
    ):
        return
    pages = [pg.get_text() for pg in pdf]
    title = corroborate(base["文件名"], art["units"], pages)
    if not title:
        return
    src = Path(base["归档根"]) / "m3" / base["SHA256"]
    original = gate.normalize(src)
    cleaned, log = gate.clean_with_log(original, "v2")
    doc, review = gate.analyze(cleaned)
    derived = gate.project(doc, review)
    derived["cleaner_mode"] = "v2"
    assert (
        gate.fingerprint(derived)
        == gate.fingerprint(art)
        == report["gate"]["semantic_digest"]
    )
    names = scoped_terms(derived, pages)
    if not names:
        return
    checks = gate.inspect_units(doc, derived, report, original, log, review=review)
    if checks["purposes"]["rag"]["decision"] != "review":
        return
    checks["semantic_digest"] = gate.fingerprint(derived)
    fatal, _, why = p0.assess(title + ".pdf", derived, dict(report, gate=checks), pages)
    if set(fatal) - {"页眉题名待核"}:
        return
    body = compact("\n".join(pages))
    middle = read(src / "raw/middle_json.json")
    for u in art["units"]:
        if u["role"] not in ("clause", "table") or not re.fullmatch(
            r"\d+(?:\.\d+){2,}", u["number"] or ""
        ):
            continue
        reasons = set(why[u["id"]]) - set(fatal)
        pg = pdf[page(u) - 1]
        text = u["text"]
        if u["role"] == "table":
            if reasons - {"表格待逐格核验", "原页文本未互证"}:
                continue
            t = single_table(u, pg, middle["pages"][page(u) - 1]["blocks"])
            if t:
                yield u, u, "表体边界", t
            continue
        t = volume(text)
        if reasons - {"原页文本未互证", "异常文字", "引导或依赖上下文"}:
            continue
        if "异常文字" in reasons and t == text:
            continue
        if "引导或依赖上下文" in reasons and "以下" not in t:
            continue
        if re.search(
            r"附录|如图|见表|上述|前述|下列|如下|[\\$<>|]", t
        ) or conflicting_term(t, names, body):
            continue
        spans = [
            s
            for b in pg.get_text("dict")["blocks"]
            for line in b.get("lines", [])
            for s in line["spans"]
        ]
        seen = ""
        for j, s in enumerate(spans):
            prev = spans[j - 1]
            raised = (
                j
                and prev["text"].endswith("m")
                and s["text"] == "3"
                and s["size"] < prev["size"] * 0.8
                and s["origin"][1] < prev["origin"][1] - 2
            )
            seen += "³" if raised else s["text"]
        if physical(t) not in physical(seen) or not on_page(pg, u, text):
            continue
        if "以下" in t:
            if not re.search(r"以下(要求|规定|准备工作)[:：]\na\)", t):
                continue
            labels = re.findall(r"(?m)^([a-z])\)", t)
            if (
                not labels
                or labels != list("abcdefghijklmnopqrstuvwxyz"[: len(labels)])
                or not t.endswith("。")
            ):
                continue
        rule = "体积范围" if t != text else "完整分项" if "以下" in text else "独立条款"
        yield u, u, rule, t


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
            r["headings"] = {
                u["section"]: u["text"]
                for u in art["units"]
                if u["role"] == "heading"
                and not u["review_reasons"]
                and len(u["text"]) <= 100
                and compact(u["text"]) in compact(pdf[page(u) - 1].get_text())
            }
            if r["原门禁"] == "block":
                report = read(root / "replay" / (r["编号"] + ".json"))
                for x in repaired(base, art, pdf, report):
                    yield r, x
            if r["编号"] in derived:
                for x in tables(base, art, pdf):
                    yield r, x


def supplement(root):
    result = []
    for r, (item, old, rule, text) in candidates(root):
        name = r["文件名"]
        key = sha("|".join(["offline-v1", rule, item["id"], text]))
        unit = dict(item, text=text)
        if text != item["text"]:
            unit["id"] = sha("projection|" + key)
            unit["sources"] = []
            for source in item["sources"]:
                a, b = source["span"]
                start = len(volume(item["text"][:a]))
                end = min(len(text), len(volume(item["text"][:b])))
                assert 0 <= start < end <= len(text)
                unit["sources"].append(dict(source, span=[start, end]))
            unit["source_text"] = text
        prefix = context(name, [unit], r["headings"])
        result.append(
            {
                "n": r["编号"],
                "name": name,
                "source": r["SHA256"],
                "kind": rule,
                "chunk_id": key,
                "units": [unit],
                "input_id": item["id"],
                "input_sha": sha(item["text"]),
                "text": text,
                "rich": text + "\n" + prefix,
                "prefix": prefix,
                "parent": old["id"],
            }
        )
    return result


def audit(root):
    cs = supplement(root)
    # Compare outputs only after blind selection. Git may convert CRLF.
    for name in ("文档", "单元", "反例定位", "整篇反例", "逐项测漏"):
        file = name + ".csv"
        assert load(root / "raw" / file) == load(Path("data/m7-batch3/p2") / file), name
    holds = {x["单元ID"] for x in load(Path("stage1/隔离单元.csv"))}
    for c in cs:
        (u,) = c["units"]
        assert c["input_id"] in holds
        assert all(
            s["evidence"]["document_sha256"] == c["source"] for s in u["sources"]
        )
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
