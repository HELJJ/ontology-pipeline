"""Local-only 135-document regression and isolated R2 trial."""

import hashlib
import json
import re
from collections import defaultdict
from pathlib import Path

import openpyxl
import pymupdf

from scripts.m7_inventory import read, rows, save
from scripts.m7_replay import CACHE
from src.step1_ingest.path_b_rag.chunker import trial_chunks
from src.step1_ingest.processing.partial_gate import assess

REVIEW = Path("E:/ontology 演示示例/outputs/b029f24b/复核版")
PDF = {p.name: p for p in Path("E:/ontology/知识库文档").rglob("*.pdf")}
OUT = CACHE.parent / "trial"
DEFECT = {"真实错识别", "清洗重构缺陷", "真实漏解析"}


def run():
    if not __debug__:
        raise RuntimeError("Regression requires assertions")
    OUT.mkdir(parents=True, exist_ok=True)
    book = openpyxl.load_workbook(REVIEW / "逐篇核查.xlsx", read_only=True)
    items = [
        t for t in book["逐项证据"].iter_rows(min_row=6, values_only=True) if t and t[1]
    ]
    mapped = {
        (t[1], t[2]): t
        for t in book["复核映射"].iter_rows(min_row=6, values_only=True)
        if t and t[1]
    }
    classes = {
        t[1]: t
        for t in book["互斥分类"].iter_rows(min_row=6, values_only=True)
        if t and t[1]
    }
    book.close()
    assert len(mapped) == 393 and len(classes) == len(rows) == 135
    defects = {t[1] for t in items if t[6] in DEFECT}
    assert (
        len(defects) == 34 and [t[1] for t in items if t[6] == "证据不足"] == [39] * 4
    )
    docs = []
    detail = []
    released = defaultdict(set)
    evidence = []
    for r in rows:
        n = int(r["编号"])
        sha = r["SHA256"]
        file = PDF[r["文件名"]]
        assert classes[n][17] == sha == hashlib.sha256(file.read_bytes()).hexdigest()
        assert (n in defects) == (classes[n][3] in ("仅确认真实缺陷", "两者并存"))
        report = read(CACHE / f"{n}.json")
        assert (
            report["document_sha256"] == sha
            and report["gate"]["purposes"]["rag"]["decision"] == r["最终"]
        )
        artifact = read(Path(r["归档根"]) / "v2/m6" / sha / "semantic_units.json")
        holds = set()
        if n in defects:
            holds.add("专项真实缺陷")
        if n == 39:
            holds.add("表83未决")
        with pymupdf.open(file) as pdf:
            pages = [p.get_text() for p in pdf]
        fatal, info, reasons = assess(file.name, artifact, report, pages, holds)
        if n == 1:
            assert "封面编号粘连或破损" in fatal
        if n == 9:
            assert "封面乱码" in fatal
        chunks = (
            trial_chunks(artifact, report, file.name, pages, holds) if not fatal else ()
        )
        with (OUT / f"{n}.jsonl").open("w", encoding="utf8") as f:
            for c in chunks:
                assert c.embed_text == c.text and not c.contexts and c.incomplete
                f.write(json.dumps(c.export(), ensure_ascii=False) + "\n")
                for u in c.units:
                    assert not reasons[u.id]
                    released[n].update(
                        (s.physical_page, s.evidence.block_idx) for s in u.sources
                    )
        for u in artifact["units"]:
            if u["id"] not in reasons:
                continue
            why = reasons[u["id"]]
            detail.append(
                [
                    n,
                    u["order"],
                    u["id"],
                    u["role"],
                    " ".join(
                        f"P{s['physical_page']}B{s['evidence']['block_idx']}"
                        for s in u["sources"]
                    ),
                    "、".join(why) or "准入",
                ]
            )
        k = sum(not v for v in reasons.values())
        assert k == sum(len(c.units) for c in chunks)
        docs.append(
            [
                n,
                file.name,
                sha,
                r["最终"],
                *info,
                "、".join(fatal) or "局部核验",
                len(reasons),
                k,
                len(chunks),
                sum(u.role == "table" for c in chunks for u in c.units),
            ]
        )
        if not fatal:
            print(n, docs[-1][-4:])
    for t in items:
        n = t[1]
        m = mapped.get((n, t[2]))
        if m:
            assert t[6] == m[6]
        if t[6] in DEFECT | {"证据不足"}:
            assert not released[n]
        points = {(int(p), int(b)) for p, b in re.findall(r"P(\d+)B(\d+)", t[5] or "")}
        hits = sorted(points & released[n])
        assert not hits, (n, t[2], t[4], hits)
        result = (
            "整篇零输出"
            if not released[n]
            else "未命中"
            if points and not hits
            else "无块锚点"
            if not points
            else "命中" + str(hits)
        )
        evidence.append([n, t[2], m[3] if m else "", t[4], t[5], t[6], t[10], result])
    assert sum(bool(x[2]) for x in evidence) == 393
    save("逐项回归", "编号 项号 根号 规则 位置 专项判定 风险 结果", evidence)
    save(
        "逐篇明细",
        "编号 文件名 SHA256 原门禁 封面编号 页眉编号 文件题名归一 整篇理由 范围 候选 切块 表格",
        docs,
    )
    save("单元判定", "编号 顺序 单元ID 角色 来源 判定", detail)
    print(len(items), len(detail), sum(d[-3] for d in docs), sum(d[-2] for d in docs))


if __name__ == "__main__":
    run()
