"""Offline derived parses only. Never publish these as vendor results."""

import hashlib
import json
import re
import shutil
import zipfile
from pathlib import Path

import pymupdf

from scripts.m7_p0 import BASE, load, p0, p0_chunks, read
from scripts.m7_trial import PDF
from src.step1_ingest.processing.quality_gate import (
    analyze,
    check_gate,
    clean_with_log,
    normalize,
    project,
)

B = Path("data/m7-repair-sandbox")
OUT = Path("data/m7-repair")


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def dump(p, d):
    p.write_text(json.dumps(d, ensure_ascii=False), encoding="utf8")


def derive(r):
    n, sha = r["编号"], r["SHA256"]
    src = Path(r["归档根"]) / "m3" / sha
    work = B / n
    dest = work / sha
    raw = dest / "raw"
    raw.mkdir(exist_ok=True, parents=True)
    assert digest(PDF[r["文件名"]]) == sha == digest(src / "original.pdf")
    original = normalize(src)
    assert (
        original.result_sha256
        == read(Path("data/m7-batch3-sandbox/replay") / (n + ".json"))["result_sha256"]
    )
    shutil.copyfile(src / "original.pdf", dest / "original.pdf")
    record = read(src / "record.json")
    record.update(task_id="offline-derived", file_id=sha)
    dump(dest / "record.json", record)
    files = ["middle_json.json", "structured_content.json"]
    middle, view = [read(src / "raw" / f) for f in files]
    audit = {"parent": original.result_sha256, "source": sha, "edits": []}
    cover = read(work / "1.json")
    assert cover["pdf"] == sha and digest(work / "1.png") == cover["image"]
    audit["cover"] = cover["image"]
    ((points, text, score),) = [
        line
        for line in cover["lines"]
        if line[1].endswith("地方标准") and line[2] > 0.95
    ]
    w, h = cover["size"]
    xs, ys = zip(*points)
    box = [min(xs) / w, min(ys) / h, max(xs) / w, max(ys) / h]
    for d in [middle, view]:
        d["metadata"]["producer"]["version"] += "+offline.rapidocr1.4.4"
        d["extensions"]["offline_parent"] = original.result_sha256
    for i, (mp, sp) in enumerate(zip(middle["pages"], view["pages"], strict=True)):
        ms, ss = mp.get("blocks", []), sp["blocks"]
        for j, (m, s) in enumerate(zip(ms, ss, strict=True)):
            if (
                i == 0
                and s["content"].replace(" ", "").endswith("标准")
                and box[1] < s["bbox"][3]
                and box[3] > s["bbox"][1]
            ):
                audit["edits"].append([i + 1, j, s["content"], text, score, box])
                s["content"] = text
                m["content"] = [{"type": "text", "content": text}]
                m["bbox"] = s["bbox"] = box
            if s["type"] == "table" and s["content"].strip().startswith("|"):
                (body,) = [
                    v["content"] for v in m["content"] if v["type"] == "table_body"
                ]
                assert body.startswith("<table")
                audit["edits"].append([i + 1, j, "render original HTML"])
                s["content"] = body
        # A rotated appendix with a misplaced introductory sentence before its title.
        for j, s in enumerate(ss):
            if (
                s["type"] == "paragraph_title"
                and re.fullmatch(r"附录\s*[A-Z]", s["content"])
                and j
                and ss[j - 1]["type"] == "text"
                and ss[j - 1]["bbox"][1] > s["bbox"][3]
            ):
                k = j
                while (
                    k < len(ss)
                    and ss[k]["type"] in {"text", "paragraph_title"}
                    and ss[k]["bbox"][3] < ss[j - 1]["bbox"][1]
                ):
                    k += 1
                audit["edits"].append([i + 1, j - 1, "move before", k])
                for blocks in [ms, ss]:
                    blocks.insert(k - 1, blocks.pop(j - 1))
    with (
        zipfile.ZipFile(src / "result.zip") as old,
        zipfile.ZipFile(dest / "result.zip", "w") as new,
    ):
        for name in sorted(old.namelist()):
            if name.endswith("/") or name == "markdown.md":
                continue
            assert name in files or re.fullmatch(r"images/[\w.-]+", name)
            data = old.read(name)
            if name in files:
                data = json.dumps(
                    [middle, view][files.index(name)], ensure_ascii=False
                ).encode()
            (raw / name).parent.mkdir(exist_ok=True)
            (raw / name).write_bytes(data)
            new.writestr(
                zipfile.ZipInfo(name), data, compress_type=zipfile.ZIP_DEFLATED
            )
    audit["derived"] = digest(dest / "result.zip")
    dump(work / "audit.json", audit)
    return dest


def run():
    for r in reversed(load(BASE / "基线索引.csv")):
        n = r["编号"]
        if n not in ["3", "41"]:
            continue
        root = derive(r)
        work = root.parent
        doc = normalize(root)
        dump(work / "m4.json", doc.model_dump(mode="json"))
        cleaned, log = clean_with_log(doc, "v2")
        dump(work / "m5.json", log)
        structured, review = analyze(cleaned)
        a = project(structured, review)
        a["cleaner_mode"] = "v2"
        dump(work / "structured.json", structured.model_dump(mode="json"))
        dump(work / "semantic_units.json", a)
        report = check_gate(structured, root, a)
        dump(work / "m7.json", report)
        assert report["source_verified"]
        print(
            n,
            report["status"],
            [
                (k, v["decision"], v["reasons"])
                for k, v in report["gate"]["purposes"].items()
            ],
        )
        with pymupdf.open(root / "original.pdf") as doc:
            pages = []
            for p in doc:
                text = p.get_text()
                if not text.strip():
                    path = work / f"{p.number + 1}.json"
                    if not path.exists():
                        raise FileNotFoundError(path)
                    result = read(path)
                    assert (
                        result["pdf"] == r["SHA256"]
                        and result["image"]
                        == hashlib.sha256(p.get_pixmap(dpi=180).tobytes()).hexdigest()
                    )
                    text = "\n".join(x[1] for x in result["lines"] if x[2] > 0.85)
                pages.append(text)
            fatal, info, why = p0.assess(r["文件名"], a, report, pages)
            try:
                cs = p0_chunks(a, report, r["文件名"], pages)
            except PermissionError as exc:
                assert fatal and exc.args[0] == fatal
                cs = []
            assert [u.id for c in cs for u in c.units] == [
                k for k, v in why.items() if not v
            ]
            dump(
                work / "selection.json",
                {"fatal": sorted(fatal), "info": info, "why": why},
            )
            dump(work / "trial.json", [c.export() for c in cs])
            print(n, fatal, info, len(cs), sum(len(c.units) for c in cs))


if __name__ == "__main__":
    run()
