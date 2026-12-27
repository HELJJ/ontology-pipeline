"""Offline, document-version aware Stage 1 regression. No index or service writes."""

import csv
import hashlib
from collections import Counter, defaultdict
from pathlib import Path

from scripts import m7_p0_search as bm
from scripts import m7_p2 as p2
from scripts.m7_repair import (
    BASE,
    DOCX_TARGETS,
    LIB,
    PDF,
    B,
    digest,
    load,
    ooxml_paragraphs,
    read,
)
from scripts.m7_repair_audit import lines
from scripts.m7_repair_eval import _validate_trial_chunks
from scripts.m7_trial import DEFECT

OUT = Path("stage1")
VERSIONS = ("P2", "fix", "整合")


def save(name, headers, rows):
    with (OUT / (name + ".csv")).open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(headers.split())
        w.writerows(rows)


def ids(chunks):
    return {u["id"] for c in chunks for u in c["units"]}


def positions(u):
    return " ".join(
        f"P{s['physical_page']}B{s['evidence']['block_idx']}" for s in u["sources"]
    )


def audit(pools, docs, extra):
    # Regression labels enter only after all pools are frozen.
    checks = load(p2.OUT / "整篇反例.csv")
    labels = load(p2.OUT / "逐项测漏.csv")
    assert Counter(x["类型"] for x in checks) == {
        "真实缺陷": 34,
        "新增封面": 5,
        "原阻断": 6,
    }
    errors = [x for x in labels if x["专项判定"] in DEFECT]
    pending = [x for x in labels if x["专项判定"] == "证据不足"]
    assert (
        len(labels) == 6322
        and len(errors) == 242
        and len({x["编号"] for x in errors}) == 34
    )
    assert {(x["编号"], x["项号"]) for x in pending} == {
        ("39", i) for i in ("12", "57", "92", "203")
    }
    assert {x["编号"] for x in errors} == {
        x["编号"] for x in checks if x["类型"] == "真实缺陷"
    }
    assert {x["编号"] for x in checks if x["类型"] == "新增封面"} == {
        "3",
        "8",
        "11",
        "41",
        "44",
    }
    actual = []
    for pool in pools:
        assert all(not pool[x["编号"]] for x in checks)
        actual.append(
            {
                n: {
                    pt
                    for c in cs
                    for u in c["units"]
                    for pt in p2.anchors(positions(u))
                }
                for n, cs in pool.items()
            }
        )
    regression = []
    for x in errors + pending:
        n = x["编号"]
        anchors = p2.anchors(x["位置"])
        hits = [len(a[n] & anchors) for a in actual]
        assert anchors and not any(hits)
        regression.append([n, x["项号"], x["专项判定"], x["位置"], *hits])
    save("零误放", "编号 项号 判定 位置 P2 fix原路 整合原路", regression)
    for n in ("3", "41"):
        pos = {
            pt for c in extra[n] for u in c["units"] for pt in p2.anchors(positions(u))
        }
        assert not any(page in {1, 28} for page, _ in pos)
        for x in labels:
            if x["编号"] == n and pos & p2.anchors(x["位置"]):
                assert x["专项判定"] == "版面相符" and x["风险"] == "low"
    assert not any(u["role"] == "table" for c in extra["3"] for u in c["units"])
    assert all(
        not pool[n]
        for pool in pools
        for n, d in docs.items()
        if d["原门禁"] != "review"
    )


def build():
    docs = {d["编号"]: d for d in load(p2.OUT / "文档.csv")}
    assert len(docs) == 135 and len({d["主件"] for d in docs.values()}) == 128
    strict = []
    pack = bm.SectionChunker(overlap_chars=0)
    original = {}
    raw = [{}, {}, {}]
    reasons = defaultdict(dict)
    p0 = {r["单元ID"] for r in load(p2.OUT.parent / "单元.csv") if r["S4"] == "1"}
    tight = {r["单元ID"] for r in load(B / "regression/单元.csv") if r["S4"] == "1"}
    assert tight <= p0 and len(p0 - tight) == 6
    for x in load(p2.OUT / "单元.csv"):
        reasons[x["编号"]][x["单元ID"]] = x["判定"]
    delta = []
    for r in load(BASE / "基线索引.csv"):
        n, h, root = r["编号"], r["SHA256"], Path(r["归档根"])
        assert digest(PDF[r["文件名"]]) == docs[n]["SHA256"] == h
        path = root / "v2/m6" / h
        if r["最终"] == "pass":
            doc = bm.load_chunks(
                path, p2.REPLAY / (n + ".json"), doc_dir=root / "m3" / h
            )
            cs = pack.chunk(doc)
            pack.audit(doc, cs)
            strict.extend(c.export() for c in cs)
        original[n] = {
            u["order"]: u for u in read(path / "semantic_units.json")["units"]
        }
        a = raw[0][n] = lines(p2.TMP / f"r2-{n}.jsonl")
        b = raw[1][n] = lines(B / "rebuild" / f"r2-{n}.jsonl")
        _validate_trial_chunks(a + b, h)
        assert all(
            u["id"] == original[n][u["order"]]["id"]
            and u["text"] == original[n][u["order"]]["text"]
            for c in a + b
            for u in c["units"]
        )
        assert ids(a) == {k for k, v in reasons[n].items() if v == "准入"}
        # Apply the independently replayed tightening delta atomically, never split a list.
        raw[2][n] = []
        for c in a:
            if ids([c]) & (p0 - tight):
                for u in c["units"]:
                    reason = "图表依赖" if u["id"] in p0 - tight else "同块保守隔离"
                    reasons[n][u["id"]] = reason
                    delta.append(
                        [n, u["order"], positions(u), u["id"], c["chunk_id"], reason]
                    )
            else:
                raw[2][n].append(c)
    assert ids(c for cs in raw[1].values() for c in cs) == tight
    assert {c["chunk_id"] for cs in raw[0].values() for c in cs} == {
        x["切块ID"] for x in load(p2.OUT / "切块.csv")
    }
    assert (len(strict), len(ids(strict))) == (151, 345)
    save("原路收紧", "编号 顺序 页块 单元ID P2块ID 处置", delta)
    duplicates = load(B / "regression/重复核验.csv")
    assert len(duplicates) == 14 and len({x["主件"] for x in duplicates}) == 7
    pairs = []
    for x in duplicates:
        n = x["编号"]
        assert docs[n]["主件"] == x["主件"]
        pairs.append(
            [*x.values(), len(reasons[n]), len(ids(raw[2][n])), len(raw[2][n])]
        )
    save("副本", "编号 文件摘要 页数 逐页文本摘要 灰度相同 主件 范围 单元 块", pairs)
    selected = dict(original)
    extra = {}
    for n, name in [
        ("3", docs["3"]["文件名"]),
        ("41", docs["41"]["文件名"]),
        *DOCX_TARGETS,
    ]:
        w = B / n if n.isdigit() else B / "docx" / n
        h = digest(PDF[name] if n.isdigit() else LIB / name)
        audit_record = read(w / "audit.json")
        assert h == audit_record["source"]
        trial = extra[n] = read(w / "trial.json")
        _validate_trial_chunks(trial, h)
        report = read(w / "m7.json")
        assert report["gate"]["purposes"]["cq"]["decision"] != "pass"
        assert all(c["result_sha256"] == audit_record["derived"] for c in trial)
        us = selected[n] = {
            u["order"]: u for u in read(w / "semantic_units.json")["units"]
        }
        why = read(w / "selection.json")["why"]
        assert ids(trial) == {k for k, v in why.items() if not v}
        assert not any(pool.get(n) for pool in raw)
        if n.isdigit():
            assert len(reasons[n]) == len(why) and docs[n]["SHA256"] == h
        else:
            ps = ooxml_paragraphs(LIB / name)
            assert all(
                ps[u["sources"][0]["evidence"]["block_idx"]].strip()
                == u["text"].strip()
                for u in us.values()
                if u["id"] in why
            )
        reasons[n] = {k: "、".join(v) for k, v in why.items()}
    audit(raw, docs, extra)
    for n, name in DOCX_TARGETS:
        docs[n] = {
            "主件": n,
            "文件名": name,
            "体裁": "工序" if n.endswith("proc") else "事故案例",
            "原门禁": "DOCX试验",
            "SHA256": digest(LIB / name),
        }
    # Reconstruct frozen BM25 inputs using checked text and the baseline tie-break IDs.
    fixed = defaultdict(list)
    bridge = {}
    for x in load(OUT / "fix锚点.csv"):
        n = x["编号"]
        c = extra[n][len(fixed[n])]
        assert hashlib.sha256(c["text"].encode()).hexdigest() == x["文本SHA256"]
        assert [u["order"] for u in c["units"]] == list(map(int, x["顺序"].split()))
        us = []
        for uid, u in zip(x["旧ID"].split(), c["units"], strict=True):
            bridge[u["id"]] = uid
            us.append({"id": uid})
        fixed[n].append(
            {
                "document_sha256": c["document_sha256"],
                "chunk_id": x["块ID"],
                "text": c["text"],
                "units": us,
            }
        )
    assert {
        (n, c["chunk_id"], u["id"])
        for n, cs in fixed.items()
        for c in cs
        for u in c["units"]
    } == {
        (r["编号"], r["块ID"], r["单元ID"])
        for r in load(Path("data/m7-repair/新增试切.csv"))
    }
    pools = [raw[0], raw[1] | fixed, raw[2] | extra]
    stats = []
    corpora = []
    for version, pool in zip(VERSIONS, pools, strict=True):
        for logical in (False, True):
            chosen = [
                cs
                for n, cs in pool.items()
                if cs and (not logical or n == docs[n]["主件"])
            ]
            chunks = [c for cs in chosen for c in cs]
            stats.append(
                [
                    version,
                    "主件" if logical else "原始",
                    len(chosen),
                    len(ids(chunks)),
                    len(chunks),
                ]
            )
            if logical:
                corpora.append(strict + chunks)
    save("规模", "版本 范围 试切篇 单元 块", stats)
    save(
        "试切清单",
        "编号 主件 来源 块ID 策略 单元序列",
        [
            [
                n,
                docs[n]["主件"],
                "派生" if n in extra else "P2",
                c["chunk_id"],
                c["policy_digest"],
                " ".join(u["id"] for u in c["units"]),
            ]
            for n, cs in pools[2].items()
            for c in cs
        ],
    )
    return docs, original, selected, reasons, corpora, pools[2], strict, bridge


def coverage(groups, found):
    return sum(bool(g & found) for g in groups)


def rank(groups, hits):
    seen = set()
    first = complete = 0
    for i, c in enumerate(hits, 1):
        seen.update(ids([c]))
        count = coverage(groups, seen)
        if count and not first:
            first = i
        if count == len(groups):
            complete = i
            break
    return first, complete, coverage(groups, seen)


def evaluate(docs, original, selected, reasons, corpora, merged, strict, bridge):
    gold = load(OUT / "原件标注.csv")
    assert len({q["问题"] for q in gold}) == len(gold) == 41
    assert sum(bool(q["既有ID"]) for q in gold) == 11
    related = defaultdict(list)
    evidence = []
    resolved = []
    for q in gold:
        n = q["文档"]
        related[n].append(q["题号"])
        groups = []
        for j, part in enumerate(q["顺序"].split("+"), 1):
            group = set()
            for k in map(int, part.split("|")):
                u = selected[n][k]
                old = original.get(n, {}).get(k)
                if old:
                    assert positions(old) == positions(u)
                    group.add(old["id"])
                group.add(u["id"])
                if u["id"] in bridge:
                    group.add(bridge[u["id"]])
                if q["既有ID"]:
                    assert q["既有ID"] == u["id"] or (
                        n == "107"
                        and "未对每次爆破作业进行单独的爆破技术设计和施工组织设计"
                        in u["text"]
                    )
                loc = (
                    positions(u)
                    if old
                    else "OOXML段(0起)" + str(u["sources"][0]["evidence"]["block_idx"])
                )
                evidence.append(
                    [
                        q["题号"],
                        q["问题"],
                        q["答案"],
                        q["状态"],
                        n,
                        docs[n]["文件名"],
                        docs[n]["SHA256"],
                        q["表条"],
                        j,
                        k,
                        loc,
                        bridge.get(u["id"], ""),
                        old["id"] if old else "",
                        u["id"],
                        u["sources"][0]["evidence"]["result_sha256"],
                    ]
                )
            groups.append(group)
        resolved.append((q, groups))
    save(
        "证据",
        "题号 问题 答案 状态 编号 文件名 SHA256 表条 必需组 顺序 页块或段 fix派生ID 原ID 评测ID 解析SHA256",
        evidence,
    )
    methods = [bm.probe(c) for c in corpora]
    available = [ids(c) for c in corpora]
    names = {v["SHA256"]: n for n, v in docs.items()}
    scores = []
    for q, groups in resolved:
        row = [q["题号"], q["问题"], q["状态"]]
        for method, units in zip(methods, available, strict=True):
            hits = [c for _, _, c in method(q["问题"])]
            first, complete, count = rank(groups, hits)
            n = q["文档"]
            issue = "完整" if complete else "检索"
            if coverage(groups, units) < len(groups):
                if n not in original and units is available[0]:
                    issue = "解析未接入"
                elif (
                    all(g & reasons[n].keys() for g in groups)
                    and all(any(not reasons[n].get(k, 1) for k in g) for g in groups)
                    and units is not available[0]
                ):
                    issue = "切片"
                else:
                    issue = "隔离"
            if q["状态"].startswith("未找到"):
                issue = "语料未找到一般结论，仅列相关段"
            row += [
                " ".join(
                    names[c["document_sha256"]] + "/" + c["chunk_id"] for c in hits
                ),
                first,
                complete,
                count / len(groups),
                issue,
            ]
        for i in (4, 9):
            row.append(
                " ".join(
                    t
                    for t, d in [
                        ("首证", (row[14] or 6) > (row[i] or 6)),
                        ("全证", (row[15] or 6) > (row[i + 1] or 6)),
                        ("覆盖", row[16] < row[i + 2]),
                    ]
                    if d
                )
            )
        scores.append(row)
    save(
        "逐题",
        "题号 问题 状态 "
        + " ".join(
            v + t for v in VERSIONS for t in ["Top5", "首证", "全证", "完整率", "诊断"]
        )
        + " 对P2退化 对fix退化",
        scores,
    )
    for baseline, field, idx in [
        (p2.OUT / "本地检索.csv", "P2Top5", 3),
        (Path("data/m7-repair/复跑41题.csv"), "修复Top5", 8),
    ]:
        for prior, current in zip(load(baseline), scores, strict=True):
            assert prior["问题"] == current[1] and prior[field] == current[idx], (
                current[0]
            )
    blind = []
    for x in load(OUT / "留出题.csv"):
        n = x["编号"]
        u = original[n][int(x["顺序"])]
        row = [*x.values(), positions(u), u["id"]]
        for method, units in zip(methods, available, strict=True):
            hits = [c for _, _, c in method(x["问题"])]
            row.extend(
                [
                    int(u["id"] in units),
                    rank([{u["id"]}], hits)[0],
                    " ".join(
                        names[c["document_sha256"]] + "/" + c["chunk_id"] for c in hits
                    ),
                ]
            )
        blind.append(row)
    save(
        "独立留出",
        "编号 顺序 问题 原文依据 页块 单元ID "
        + " ".join(v + t for v in VERSIONS for t in ["入池", "排名", "Top5"]),
        blind,
    )
    summary = []

    def masked(keep):
        rows = []
        for q, r in zip(gold, scores, strict=True):
            copy = r.copy()
            if not keep(q):
                for i in (4, 9, 14):
                    copy[i : i + 3] = [0, 0, 0]
            rows.append(copy)
        return rows

    valid = masked(lambda q: q["状态"] in ("初稿", "原件核验"))
    old = masked(
        lambda q: (
            q["既有ID"]
            == selected[q["文档"]][int(q["顺序"].split("|")[0].split("+")[0])]["id"]
        )
    )
    for label, subset in [
        ("全41待审未找到计零", valid),
        ("O9旧ID", old[30:]),
        ("全题含相关段", scores),
        ("可判", [r for r in scores if r[2] in ("初稿", "原件核验")]),
        ("初稿全部", scores[:30]),
        ("O9", scores[30:]),
        ("跨题源新增", scores[15:30]),
    ]:
        for v, i in zip(VERSIONS, (4, 9, 14), strict=True):
            size = len(subset)
            summary.append(
                [
                    label,
                    v,
                    size,
                    *[sum(bool(r[j]) for r in subset) for j in (i, i + 1)],
                    *[
                        round(sum(1 / r[j] for r in subset if r[j]) / size, 5)
                        for j in (i, i + 1)
                    ],
                    round(sum(r[i + 2] for r in subset) / size, 5),
                ]
            )
    save("指标", "分组 版本 题数 首证Top5 全证Top5 MRR5 全证MRR5 平均完整率", summary)
    ledger = []
    by_reason = defaultdict(list)
    isolated = []
    for n, d in docs.items():
        used = ids(merged.get(n, [])) | ids(strict)
        counts = Counter(v for k, v in reasons[n].items() if k not in used)
        assert all(counts)
        for u in selected[n].values():
            uid = u["id"]
            if uid in reasons[n] and uid not in used:
                isolated.append(
                    [
                        n,
                        d["体裁"],
                        d["主件"],
                        u["order"],
                        positions(u),
                        uid,
                        reasons[n][uid],
                        " ".join(related[n]),
                    ]
                )
        qs = related[n]
        ledger.append(
            [
                n,
                d["文件名"],
                d["体裁"],
                d["主件"],
                d["原门禁"],
                len(reasons[n]),
                len(reasons[n]) - counts.total(),
                counts.total(),
                len(qs),
                " ".join(qs),
                "；".join(f"{s}×{m}" for s, m in counts.most_common()),
            ]
        )
        for s, m in counts.items():
            by_reason[d["体裁"], s].append((n, m, len(qs)))
    save("隔离单元", "编号 体裁 主件 顺序 页块 单元ID 原因 文档关联题", isolated)
    save(
        "隔离台账",
        "编号 文件名 体裁 主件 门禁 范围 使用 隔离 文档关联题数 题号 互斥原因组合",
        ledger,
    )
    save(
        "原因统计",
        "体裁 原因组合 篇数 单元 文档关联题数 编号",
        [
            [
                g,
                s,
                len(a),
                sum(x[1] for x in a),
                sum(x[2] for x in a),
                " ".join(x[0] for x in a),
            ]
            for (g, s), a in sorted(by_reason.items())
        ],
    )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    evaluate(*build())
