"""Run with python -m scripts.m7_p2. Never write to archive or consult labels during selection."""

import csv
import hashlib
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

import pymupdf

from scripts import m7_replay, m7_trial
from scripts.m7_inventory import read
from src.step1_ingest.path_b_rag.chunker import p2_chunks
from src.step1_ingest.path_b_rag.contracts import TrialChunk
from src.step1_ingest.processing import p1_gate as p1
from src.step1_ingest.processing import p2_gate as p2
from src.step1_ingest.processing import p2_ocr
from src.step1_ingest.processing.partial_gate import identity, page
from src.step1_ingest.processing.semantic_units import READABLE

BASE = Path("data/m7-batch2")
P0_DIR = Path("data/m7-batch3")
P1_DIR = Path("data/m7-batch3/p1")
OUT = Path("data/m7-batch3/p2")
TMP = Path("data/m7-batch3-sandbox/p2")
OCR_CACHE = TMP / "ocr"
REPLAY = Path("data/m7-batch2-sandbox/replay")


def load(path: Path):
    with path.open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def save(name: str, fields: str, items):
    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT / (name + ".csv")).open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(fields.split())
        w.writerows(items)


def anchors(points: str):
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
        assert not any(s), ("ZERO-LEAKAGE VIOLATION", checks[-1])

    details = []
    diagnostics = []
    signals = defaultdict(set)
    for n in known:
        report = read(REPLAY / f"{n}.json")
        for group in report["gate"]["groups"]:
            for loc in group["locations"]:
                signals[n, loc["page_idx"] + 1, loc["block_idx"]].add(group["family"])

    for x in labels:
        n = x["编号"]
        pts = anchors(x["位置"])
        hits = [len(pts & v) for v in snapshots[n]]
        if (
            x["专项判定"] in m7_trial.DEFECT | {"证据不足", "源文档问题"}
            or n in known | extra | block
        ):
            assert not any(hits), ("DEFECT ZERO-LEAKAGE VIOLATION", x, hits)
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

    digested_hits = Counter((d[5], d[3]) for d in details if d[-1] > 0)
    print(
        "Non-defect audit-item hits in P2-SCAN (category, rule):", dict(digested_hits)
    )
    save(
        "反例定位",
        "编号 项号 专项判定 位置 同位M7组 整篇防线 P1命中 P2命中",
        diagnostics,
    )
    save(
        "整篇反例",
        "编号 类型 P1 P2-EN1 P2-EN2 P2-SCAN 整篇判定",
        checks,
    )
    save(
        "逐项测漏",
        "编号 项号 根号 规则 位置 专项判定 风险 块位数 P1 P2-EN1 P2-EN2 P2-SCAN",
        details,
    )


def run(rebuild=False):
    if not __debug__:
        raise RuntimeError("Assertions required")
    rows = load(BASE / "基线索引.csv")
    assert len(rows) == 135
    OUT.mkdir(parents=True, exist_ok=True)
    TMP.mkdir(parents=True, exist_ok=True)
    OCR_CACHE.mkdir(parents=True, exist_ok=True)

    dup_rows = load(P0_DIR / "重复核验.csv")
    keep = {r["编号"]: r["编号"] for r in rows}
    for d in dup_rows:
        keep[d["编号"]] = d["主件"]

    if rebuild or not (REPLAY / "148.json").exists():
        m7_replay.CACHE = REPLAY
        REPLAY.mkdir(parents=True, exist_ok=True)
        for r in rows:
            m7_replay.replay(r)

    p1_unit_map = {
        (r["编号"], r["单元ID"]): r["判定"] for r in load(P1_DIR / "单元.csv")
    }
    p0_unit_map = {
        (r["编号"], r["单元ID"]): r["判定"] for r in load(P0_DIR / "单元.csv")
    }
    b2_unit_map = {
        (r["编号"], r["单元ID"]): r["判定"] for r in load(BASE / "单元判定.csv")
    }

    docs = []
    units = []
    chunks = []
    list_group_rows = []
    scan_ocr_rows = []
    ocr_lines = []
    by_page = []
    locations = []
    snapshots = {}

    for r in rows:
        n = r["编号"]
        name = r["文件名"]
        sha = r["SHA256"]
        report = read(REPLAY / f"{n}.json")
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
            evidence = (
                p2.local_evidence(pdf, us)
                if p2.is_english_paper(name, us, pages)
                else {}
            )
        kind = p2.genre_p2(name, us, pages)

        # OCR every pure standard with a resolved identity, including order failures.
        ocr_doc = None
        if p2.is_pure_scan(pages):
            cache_path = OCR_CACHE / f"{n}.json"
            base_kind = p1.genre(name, us, allow_accident_report=True)
            id_errs, id_info = identity(name, us)
            if base_kind == "标准" and not id_errs:
                ocr_doc = p2_ocr.run_dual_engine_ocr(
                    file,
                    sha256=sha,
                    doc_id=n,
                    filename=name,
                    dpi=300,
                    cache_path=cache_path,
                )
            # Record scan-level dual-engine diagnostic summary
            cover_ok, cover_note = p2_ocr.verify_scan_cover(
                id_info, [u for u in us if page(u) == 1], ocr_doc, sha
            )
            flow_scan = [u for u in us if u["role"] in READABLE]
            both_cnt = r_only = w_only = neither_cnt = incompatible = 0
            if ocr_doc:
                for pg in ocr_doc["pages"]:
                    for engine in ("rapidocr", "winrt"):
                        for line_no, ln in enumerate(pg[engine]["lines"], 1):
                            ocr_lines.append(
                                [
                                    n,
                                    pg["page"],
                                    engine,
                                    line_no,
                                    json.dumps(ln["bbox"]),
                                    hashlib.sha256(ln["text"].encode()).hexdigest(),
                                ]
                            )
                    by_page.append(
                        [
                            n,
                            sha,
                            pg["page"],
                            pg["dpi"],
                            pg["width"],
                            pg["height"],
                            *[len(pg[k]["lines"]) for k in ("rapidocr", "winrt")],
                            hashlib.sha256(
                                json.dumps(pg, sort_keys=True).encode()
                            ).hexdigest(),
                        ]
                    )
                for u in flow_scan:
                    ok_u, _err_u, prov = p2_ocr.verify_scan_unit_bbox(
                        u, ocr_doc, id_info
                    )
                    locations.append(
                        [
                            n,
                            page(u),
                            u["order"],
                            u["id"],
                            json.dumps([s["evidence"]["bbox"] for s in u["sources"]]),
                            int(ok_u),
                            _err_u,
                            json.dumps(prov),
                        ]
                    )
                    if ok_u:
                        both_cnt += 1
                    elif not prov or not prov.get("header_ok"):
                        incompatible += 1
                    elif prov.get("rapidocr_match"):
                        r_only += 1
                    elif prov.get("winrt_match"):
                        w_only += 1
                    else:
                        neither_cnt += 1
            scan_ocr_rows.append(
                [
                    n,
                    name,
                    base_kind,
                    len(pages),
                    len(flow_scan),
                    int(bool(ocr_doc)),
                    int(cover_ok),
                    cover_note,
                    both_cnt,
                    r_only,
                    w_only,
                    neither_cnt,
                    incompatible,
                    "、".join(sorted(id_errs)) or "无",
                    int(p1.order_risk(us, patent=False, horizontal_bands=True)),
                ]
            )

        stages = []
        fatal = []
        info = ("", "", "")
        reasons = {}
        atomic_groups = []
        for st in p2.STAGES:
            fatal, info, reasons, atomic_groups = p2.assess_with_groups(
                name, a, report, pages, stage=st, ocr_doc=ocr_doc, evidence=evidence
            )
            stages.append(reasons)

        # Verify exact P1 parity on stage 0.
        for uid, p1_res in stages[0].items():
            assert (not p1_res) == (p1_unit_map[n, uid] == "准入"), (
                f"P1 parity mismatch on doc {n} unit {uid}"
            )

        try:
            packed = p2_chunks(
                a,
                report,
                name,
                pages,
                stage="P2-SCAN",
                ocr_doc=ocr_doc,
                evidence=evidence,
            )
        except PermissionError as exc:
            if not fatal or exc.args[0] != fatal:
                raise
            packed = []
        assert [u.id for c in packed for u in c.units] == [
            k for k, v in reasons.items() if not v
        ]

        uid_to_chunk = {u.id: c.chunk_id for c in packed for u in c.units}
        umap = {u["id"]: u for u in us}
        for g_idx, grp in enumerate(atomic_groups, 1):
            cids = {uid_to_chunk[uid] for uid in grp}
            assert len(cids) == 1
            list_group_rows.append(
                [
                    n,
                    kind,
                    g_idx,
                    len(grp),
                    next(iter(cids)),
                    " ".join(str(umap[uid]["order"]) for uid in grp),
                    umap[grp[0]]["text"].replace("\n", " ")[:80],
                ]
            )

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
                    int(b2_unit_map[n, uid] == "准入"),
                    int(p0_unit_map[n, uid] == "准入"),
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
                        len(c.units),
                        sum(u.role == "table" for u in c.units),
                        " ".join(u.id for u in c.units),
                    ]
                )
        for line in (TMP / f"r2-{n}.jsonl").read_text(encoding="utf8").splitlines():
            raw_obj = json.loads(line)
            assert (
                TrialChunk.model_validate(
                    {k: raw_obj[k] for k in TrialChunk.model_fields}
                ).export()
                == raw_obj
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
                len(atomic_groups),
                sum(u.role == "table" for c in packed for u in c.units),
                "、".join(fatal) or "局部核验",
            ]
        )

    audit(snapshots, docs)
    save("扫描行框", "编号 页 引擎 行号 归一化坐标 文本摘要", ocr_lines)
    save("扫描逐页", "编号 SHA256 页 DPI 宽 高 Rapid行 WinRT行 页证据摘要", by_page)
    save("扫描坐标", "编号 页 顺序 ID 原框 一致 原因 核验", locations)
    assert len(units) == 13650

    review = {d[0] for d in docs if d[3] == "review"}
    rules = defaultdict(Counter)

    def tags(s: str):
        return {re.sub(r"#\d+$", "", t) for t in s.split("、")}

    for row in units:
        n, _, uid = row[:3]
        if n not in review:
            continue
        prev = p1_unit_map[n, uid]
        b, c = tags(prev), tags(row[-1])
        for key in b | c:
            rules[key].update([int(key in b) * 2 + int(key in c)])
            if "准入" in c - b and key in b:
                rules[key]["gain"] += 1
            if "准入" in b - c and key in c:
                rules[key]["loss"] += 1

    save(
        "规则变化",
        "规则 P1 P2 新增命中 解除命中 净增 关联转入 关联转出",
        [
            [k, v[2] + v[3], v[1] + v[3], v[1], v[2], v[1] - v[2], v["gain"], v["loss"]]
            for k, v in sorted(rules.items())
        ],
    )
    save(
        "文档",
        "编号 文件名 SHA256 原门禁 体裁 主件 主号 页眉 题名或里程 范围 P1 P2-EN1 P2-EN2 P2-SCAN 切块 列表组 表格 整篇判定",
        docs,
    )
    save(
        "单元",
        "编号 顺序 单元ID 角色 来源 二批 P0 P1 P2-EN1 P2-EN2 P2-SCAN 判定",
        units,
    )
    save("切块", "编号 切块ID 报告摘要 策略摘要 单元数 表格数 单元序列", chunks)
    save("列表组", "编号 体裁 组号 单元数 切块ID 顺序序列 引导句摘要", list_group_rows)
    save(
        "纯扫描双引擎核验",
        "编号 文件名 原体裁 页数 范围单元 双引擎执行 封面互证 封面说明 双引擎坐标一致 仅引擎1一致 仅引擎2一致 双引擎均未一致 页号或定位不足 MinerU身份缺陷 阅读顺序异常",
        scan_ocr_rows,
    )

    stage_names = ["二批", "P0", *p2.STAGES]
    print("=== Stage-by-stage RAW (122 review docs, 12,192 units) ===")
    for idx, label in enumerate(stage_names):
        col = 5 + idx
        u_cnt = sum(row[col] for row in units if row[0] in review)
        d_cnt = len({row[0] for row in units if row[0] in review and row[col]})
        print(
            f"  {label:8s}: {d_cnt:2d} docs / {u_cnt:4d} units ({u_cnt / 12192 * 100:5.2f}%), still_quar={12192 - u_cnt}"
        )

    logical_review = {d[0] for d in docs if d[3] == "review" and d[0] == d[5]}
    logical_total_units = sum(d[9] for d in docs if d[0] in logical_review)
    print(
        f"\n=== Stage-by-stage LOGICAL DEDUP ({len(logical_review)} review docs, {logical_total_units} units) ==="
    )
    for idx, label in enumerate(stage_names):
        col = 5 + idx
        u_cnt = sum(row[col] for row in units if row[0] in logical_review)
        d_cnt = len({row[0] for row in units if row[0] in logical_review and row[col]})
        print(
            f"  {label:8s}: {d_cnt:2d} docs / {u_cnt:4d} units ({u_cnt / logical_total_units * 100:5.2f}%), still_quar={logical_total_units - u_cnt}"
        )

    logical_chunks = [c for c in chunks if c[0] in logical_review]
    print(f"\nFinal P2-SCAN chunks: raw={len(chunks)}, logical={len(logical_chunks)}")
    print(
        f"Final P2-SCAN list groups: raw={len(list_group_rows)}, logical={sum(1 for r in list_group_rows if r[0] in logical_review)}"
    )


if __name__ == "__main__":
    run()
