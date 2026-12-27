"""Run with python -m scripts.m7_p0. Never write to archive or consult labels during selection."""

import csv
import hashlib
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

import pymupdf

from scripts import m7_replay, m7_trial
from scripts.m7_inventory import read
from src.step1_ingest.path_b_rag.chunker import p0_chunks
from src.step1_ingest.path_b_rag.contracts import TrialChunk
from src.step1_ingest.processing import p0_gate as p0
from src.step1_ingest.processing import partial_gate as old

OUT = Path("data/m7-batch3")
TMP = Path("data/m7-batch3-sandbox")
BASE = Path("data/m7-batch2")


def load(path):
    with path.open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def save(name, fields, items):
    with (OUT / (name + ".csv")).open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(fields.split())
        w.writerows(items)


def duplicates(rows):
    by = defaultdict(list)
    for r in rows:
        by[r["文件名"].replace(" (1)", "")].append(r)
    keep = {r["编号"]: r["编号"] for r in rows}
    records = []
    for name, rs in by.items():
        if len(rs) < 2:
            continue
        results = []
        for r in rs:
            file = m7_trial.PDF[r["文件名"]]
            assert hashlib.sha256(file.read_bytes()).hexdigest() == r["SHA256"]
            with pymupdf.open(file) as d:
                results.append(
                    (
                        [
                            hashlib.sha256(
                                p.get_pixmap(dpi=96, colorspace=pymupdf.csGRAY).samples
                            ).hexdigest()
                            for p in d
                        ],
                        [hashlib.sha256(p.get_text().encode()).hexdigest() for p in d],
                    )
                )
        assert (
            len(rs) == 2
            and results[0][1] == results[1][1]
            and rs[0]["SHA256"] != rs[1]["SHA256"]
        )
        for r, (a, b) in zip(rs, results):
            keep[r["编号"]] = next(x["编号"] for x in rs if x["文件名"] == name)
            records.append(
                [
                    r["编号"],
                    r["SHA256"],
                    len(a),
                    hashlib.sha256("".join(b).encode()).hexdigest(),
                    results[0][0] == results[1][0],
                    keep[r["编号"]],
                ]
            )
    assert len(records) == 14
    save("重复核验", "编号 文件摘要 页数 逐页文本摘要 逐页96dpi灰度一致 主件", records)
    return keep


def anchors(points):
    return {(int(p), int(b)) for p, b in re.findall(r"P(\d+)B(\d+)", points)}


def audit(snapshots, docs):
    labels = load(BASE / "逐项回归.csv")
    errors = [x for x in labels if x["专项判定"] in m7_trial.DEFECT]
    pending = [x for x in labels if x["专项判定"] == "证据不足"]
    known = {x["编号"] for x in errors}
    assert len(labels) == 6322 and len(errors) == 242 and len(known) == 34
    assert {(x["编号"], x["项号"]) for x in pending} == {
        ("39", j) for j in ("12", "57", "92", "203")
    }
    extra = {"3", "8", "11", "41", "44"}
    block = {d[0] for d in docs if d[3] == "block"}
    assert block == {"43", "92", "101", "122", "145", "148"}
    checks = []
    for n, category in [
        (n, k)
        for ns, k in [(known, "真实缺陷"), (extra, "新增封面"), (block, "原阻断")]
        for n in sorted(ns, key=int)
    ]:
        s = snapshots[n]
        checks.append(
            [n, category, *[len(x) for x in s], next(d[-1] for d in docs if d[0] == n)]
        )
        assert not any(s[1:]), checks[-1]
    details = []
    diagnostics = []
    signals = defaultdict(set)
    for n in known:
        report = read(TMP / "replay" / f"{n}.json")
        for group in report["gate"]["groups"]:
            for loc in group["locations"]:
                signals[n, loc["page_idx"] + 1, loc["block_idx"]].add(group["family"])
    for x in labels:
        n = x["编号"]
        pts = anchors(x["位置"])
        hits = [len(pts & v) for v in snapshots[n]]
        assert not any(hits[1:]), (x, hits)
        details.append([*list(x.values())[:-1], len(pts), *hits])
        if x["专项判定"] in m7_trial.DEFECT | {"证据不足"}:
            assert pts
            direct = sorted({f for p, b in pts for f in signals[n, p, b]})
            diagnostics.append(
                [
                    n,
                    x["项号"],
                    x["专项判定"],
                    x["位置"],
                    "、".join(direct) or "无同位风险组",
                    next(d[-1] for d in docs if d[0] == n),
                    hits[0],
                    hits[-1],
                ]
            )
    save(
        "反例定位",
        "编号 项号 专项判定 位置 同位M7组 整篇防线 裸跑命中 S4命中",
        diagnostics,
    )
    save("整篇反例", "编号 类型 二批裸跑块位 防线 S1 S2 S3 S4 整篇判定", checks)
    save(
        "逐项测漏",
        "编号 项号 根号 规则 位置 专项判定 风险 块位数 二批裸跑命中 防线 S1 S2 S3 S4",
        details,
    )


def run(rebuild=True):
    if not __debug__:
        raise RuntimeError("Assertions required")
    rows = load(BASE / "基线索引.csv")
    assert len(rows) == 135
    OUT.mkdir(exist_ok=True)
    TMP.mkdir(exist_ok=True)
    keep = duplicates(rows)
    m7_replay.CACHE = TMP / "replay"
    m7_replay.CACHE.mkdir(exist_ok=True)
    docs = []
    units = []
    chunks = []
    snapshots = {}
    for r in rows:
        n = r["编号"]
        name = r["文件名"]
        sha = r["SHA256"]
        if rebuild:
            m7_replay.replay(r)
        report = read(m7_replay.CACHE / f"{n}.json")
        assert report == read(Path("data/m7-batch2-sandbox/replay") / f"{n}.json")
        a = read(Path(r["归档根"]) / "v2/m6" / sha / "semantic_units.json")
        file = m7_trial.PDF[name]
        assert (
            hashlib.sha256(file.read_bytes()).hexdigest()
            == sha
            == report["document_sha256"]
        )
        with pymupdf.open(file) as pdf:
            pages = [p.get_text() for p in pdf]
        us = a["units"]
        kind = p0.genre(name, us)
        _, _, bare = old.assess(name, a, report, pages, set())
        guard = p0.safeguards(us, report["gate"]["groups"], list(map(old.fold, pages)))
        stages = [bare, {k: sorted(set(v) | guard) for k, v in bare.items()}]
        for stage in range(1, 5):
            fatal, info, reasons = p0.assess(name, a, report, pages, stage)
            stages.append(reasons)
        try:
            packed = p0_chunks(a, report, name, pages)
        except PermissionError as exc:
            if not fatal or exc.args[0] != fatal:
                raise
            packed = []
        assert [u.id for c in packed for u in c.units] == [
            k for k, v in reasons.items() if not v
        ]
        snapshots[n] = [set() for _ in stages]
        for u in us:
            uid = u["id"]
            if uid not in reasons:
                continue
            pos = " ".join(
                f"P{s['physical_page']}B{s['evidence']['block_idx']}"
                for s in u["sources"]
            )
            for j, stage_map in enumerate(stages):
                if not stage_map[uid]:
                    snapshots[n][j].update(anchors(pos))
            units.append(
                [
                    n,
                    u["order"],
                    uid,
                    u["role"],
                    pos,
                    *[int(not m[uid]) for m in stages],
                    "、".join(reasons[uid]) or "准入",
                ]
            )
        with (TMP / f"r2-{n}.jsonl").open("w", encoding="utf8") as f:
            for c in packed:
                assert not c.contexts and c.incomplete and c.embed_text == c.text
                assert all(v.order == u.order + 1 for u, v in zip(c.units, c.units[1:]))
                f.write(json.dumps(c.export(), ensure_ascii=False) + "\n")
                chunks.append(
                    [
                        n,
                        c.chunk_id,
                        c.report_digest,
                        c.policy_digest,
                        " ".join(u.id for u in c.units),
                    ]
                )
        for line in (TMP / f"r2-{n}.jsonl").read_text(encoding="utf8").splitlines():
            raw = json.loads(line)
            assert (
                TrialChunk.model_validate(
                    {k: raw[k] for k in TrialChunk.model_fields}
                ).export()
                == raw
            )
        docs.append(
            [
                n,
                name,
                sha,
                r["最终"],
                kind,
                keep[n],
                *info,
                len(reasons),
                *[sum(not x for x in m.values()) for m in stages],
                len(packed),
                "、".join(fatal) or "局部核验",
            ]
        )
    audit(snapshots, docs)
    baseline = {
        (r["编号"], r["单元ID"]): r["判定"] for r in load(BASE / "单元判定.csv")
    }
    assert len(units) == len(baseline) == 13650
    review = {d[0] for d in docs if d[3] == "review"}
    rules = defaultdict(Counter)

    def tags(s):
        return {re.sub(r"#\d+$", "", t) for t in s.split("、")}

    for row in units:
        n, _, uid = row[:3]
        prev = baseline[n, uid]
        if n in review:
            b, c = tags(prev), tags(row[-1])
            for key in b | c:
                rules[key].update([int(key in b) * 2 + int(key in c)])
                if "准入" in c - b and key in b:
                    rules[key]["gain"] += 1
                if "准入" in b - c and key in c:
                    rules[key]["loss"] += 1
        row.insert(5, int(prev == "准入"))
    save(
        "规则变化",
        "规则 二批 三批 新增命中 解除命中 净增 关联转入 关联转出",
        [
            [k, v[2] + v[3], v[1] + v[3], v[1], v[2], v[1] - v[2], v["gain"], v["loss"]]
            for k, v in sorted(rules.items())
        ],
    )
    save(
        "文档",
        "编号 文件名 SHA256 原门禁 体裁 主件 主号 页眉 题名或里程 范围 裸跑 防线 S1 S2 S3 S4 切块 整篇判定",
        docs,
    )
    save("单元", "编号 顺序 单元ID 角色 来源 二批 裸跑 防线 S1 S2 S3 S4 判定", units)
    save("切块", "编号 切块ID 报告摘要 策略摘要 单元序列", chunks)
    for j in range(5, 12):
        print(j, sum(u[j] for u in units), len({u[0] for u in units if u[j]}))
    print("chunks", len(chunks))


if __name__ == "__main__":
    run()
