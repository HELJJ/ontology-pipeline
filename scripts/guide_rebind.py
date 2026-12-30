"""Single-guide AI decision import and isolated, cache-only O3 validation on 230."""

import csv
import json
import os
import sys
from collections import Counter
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

from src.ontology.o2 import freeze, review_digest, verify
from src.ontology.o3 import canonical, digest, require
from src.ontology.o3_lite import replay as replay_candidate
from src.ontology.o3_model import CQ, REG, Model, inputs
from src.ontology.o3_pipeline import _validate_run
from src.ontology.o3_repair import repair
from src.ontology.o3_verify import physical

ROOT = Path("/root/o3-codex-69f4")
H = Path("/root/light137-e1329.sAvhlWBT/handoff")
OLD = Path("/root/guide-o5.4MGdZl9E/final/isolated")
AT = "2026-12-30T02:17:00+00:00"  # fixed batch cutoff
PINS = {
    "修订明细.jsonl": "2d5e74a939327610a019937824dc429e89e4c0acc5233c8a44184e26c4be667b",
    "新版明细.jsonl": "08c7c05a076846409fa145f6921d56cad6a988437886ec9e0304f28a91146991",
    "两项补丁.jsonl": "12d90debd824e757e69d75316776da8d59ad89e74e4c168ee7becb60c2a23b44",
    "候选暂存.json": "a45734ef3bc6aa5f88de45aab5db45f2bce7f0d0850bb93346ff35eb00f5654f",
    "核验结果.json": "3a1d3e7836e6cd819ce459bbb5443d24b4eb64740f9b4b25432b5e3026c706fb",
}


def read(p):
    return json.loads(Path(p).read_bytes())


def lines(p):
    return list(map(json.loads, Path(p).read_bytes().splitlines()))


def save(p, x):
    p.write_text(canonical(x), encoding="utf8")


def table(p, rows):
    with p.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        for r in rows:
            w.writerow(
                {
                    k: canonical(v) if isinstance(v, (dict, list)) else v
                    for k, v in r.items()
                }
            )


def source():
    for p, h in PINS.items():
        require(sha256(Path(p).read_bytes()).hexdigest() == h, p)
    rows = lines("修订明细.jsonl")
    for i, p in zip([29, 65], lines("两项补丁.jsonl"), strict=True):
        require(
            rows[i - 1] == p["detail_before"]
            and p["after"]["emit_numeric_rule"] is False,
            "overlay",
        )
        rows[i - 1] = p["detail_after"]
    require(
        rows == lines("新版明细.jsonl") and len({x["审核键"] for x in rows}) == 200,
        "key drift",
    )
    return rows


HOLD = {
    21: "29同域连接符，禁回退",
    55: "65同域频率标记，禁回退",
    74: "须拆两指标并另登记",
    90: "须分纵横轴另登记",
    189: "合并目标74须拆分",
    154: "多个比较方向需分行",
    159: "多个比较方向需分行",
    9: "相对强度耐久性，禁裸数值",
    31: "宜大于与不宜大于子串冲突",
    35: "宜小于与否定比较不能用裸词",
    76: "等级不能裸数值比较",
    196: "同76等级下限",
    172: "两行公差语义不同",
    174: "正反方向须分行",
    176: "逆序和多种量纲须拆分",
    177: "正反方向须分行",
    183: "需绝对值且与172同约束",
}


def compile_book(old, u, out):
    data = read(H / "evidence/snapshot.json")
    b = read(H / "recorded/review.json")
    b["rules_version"] += 1
    rows = source()
    bykey = {x["审核键"]: x for x in rows}
    index = {digest(r): r for part in old["approved"] for r in b[part]}
    terms = {r["elem_id"]: r for r in b["terms"]}
    labels = {
        8: "不低于",
        11: "宜大于",
        16: "宜小于",
        17: "宜不少于",
        47: "宜不少于",
        71: "应不低于",
        102: "不小于",
        192: "应不低于",
    }

    def accept(r, x):
        r.update(
            status="approved",
            review={
                "reviewer": "AI代审·用户授权批量应用（仅隔离试算，非逐项人工）",
                "at": AT,
                "transcription": {
                    "key": x["审核键"],
                    "source": PINS["新版明细.jsonl"],
                    "decision": x["建议"],
                    "meaning": x["规范名或建议值"],
                    "conditions": x["理由与适用条件"],
                    "target": x["合并目标ID"],
                    "independently_signed": False,
                },
            },
        )
        r["review"]["digest"] = review_digest(data["snapshot_id"], r)
        return digest(r)

    for x in sorted(
        rows, key=lambda x: 2 if x["序号"] == 108 else int(x["建议"] == "合并")
    ):
        n = x["序号"]
        k = x["审核键"]
        r = index[k]
        uid = x["证据单元"]
        s = u[uid]["source_text"]
        token = x["原词"]
        action = x["建议"]
        require(
            r["status"] == "pending"
            and r.get("elem_id", "") == x["元素ID"]
            and token == r.get("label", r.get("token"))
            and uid in [a["unit_id"] for a in r["basis"]]
            and all(s[i:j] == token for i, j in json.loads(x["命中跨度"])),
            "source drift",
        )
        require(
            r["scope"] == u[uid]["scope"]
            and all(ref["unit_id"] in u for ref in r["basis"]),
            "outside guide",
        )
        x.update(落地="暂扣", 说明="", 编译摘要="", 有效名="", 有效ID="")
        if action == "剔除":
            r["status"] = "rejected"
            x["落地"] = "剔除"
            continue
        if (
            n in HOLD
            or n in (29, 65, 68, 114, 141, 150)
            or r.get("operator") == "range"
        ):
            x["说明"] = HOLD.get(
                n,
                "待专家裁定，禁回退"
                if n in (29, 65)
                else "端点仅建议，未明确"
                if r.get("operator") == "range"
                else "轻量OPS无修正后的完整否定词，禁反向",
            )
            continue
        x["落地"] = "编译"
        if "label" in r:
            target = None
            if action == "修订":
                r["label"] = labels.get(n, x["规范名或建议值"])
            if action == "合并":
                ref = x["合并目标ID"]
                t = index[ref] if ref in bykey else terms[ref]
                require(
                    t["status"] == "approved" and t["kind"] == r["kind"], "bad target"
                )
                target = t if r["scope"] == t["scope"] else None
                if n == 108:
                    target = index[rows[110]["审核键"]]
                if target:
                    require(
                        target["scope"] == r["scope"]
                        and target["status"] == "approved",
                        "scope",
                    )
                    red = {
                        "scope": r["scope"],
                        "basis": r["basis"],
                        "elem_id": r["elem_id"],
                        "targets": [target["elem_id"]],
                        "action": "merge",
                    }
                    b["redirects"].append(red)
                    x["编译摘要"] = accept(red, x)
                    r["status"] = "rejected"
                    x.update(
                        落地="同域合并",
                        有效名=target["label"],
                        有效ID=target["elem_id"],
                    )
                    if token != target["label"]:
                        alias = {
                            "scope": r["scope"],
                            "basis": r["basis"],
                            "elem_id": target["elem_id"],
                            "token": token,
                            "relation": "variant",
                        }
                        b["aliases"].append(alias)
                        x["编译摘要"] += " " + accept(alias, x)
                    continue
                r["label"] = labels.get(n, t["label"])
                x.update(
                    落地="跨域同义", 说明="复用规范名，保留本域ID和依据，不继承规则"
                )
            x.update(有效名=r["label"], 有效ID=r["elem_id"])
        else:
            if action == "合并":
                t = index[x["合并目标ID"]]
                require(
                    t["status"] == "approved"
                    and t["token"] == token
                    and t["operator"] == r["operator"],
                    "rule target",
                )
                x["落地"] = "跨域同义"
            x["有效名"] = token
        x["编译摘要"] = accept(r, x)
    c, w = freeze(data, b, old["registry"], AT, previous=old)
    verify(c)
    for part, v in old["approved"].items():
        require(all(r in c["approved"][part] for r in v), "lost original")
    for n in (29, 65):
        x = rows[n - 1]
        scope = index[x["审核键"]]["scope"]
        require(
            not any(
                r["scope"] == scope
                and (r["token"] in x["原词"] or x["原词"] in r["token"])
                for r in c["approved"]["value_normalization"]
            ),
            "fallback",
        )
        require(
            all(
                all(x["原词"] not in key for key in m)
                for m in c["dictionaries"][digest(scope)].values()
            ),
            "role fallback",
        )
    for p, v in [
        ("candidate", c),
        ("review", b),
        ("registry", old["registry"]),
        ("pending", w),
        ("ledger", rows),
        ("pins", PINS),
    ]:
        save(out / (p + ".json"), v)
    table(out / "逐键.csv", rows)

    for name in ("candidate", "registry", "review"):
        (out / (name + ".json")).chmod(0o400)
    replay_candidate(data, out, out / "candidate.json", REG)
    print(
        c["candidate_id"],
        Counter((x["建议"], x["落地"]) for x in rows),
        {k: len(v) for k, v in c["approved"].items()},
    )
    return c


def compare(out, c):
    groups = {
        "证据": {
            "ambiguous quote",
            "fuzzy",
            "numbering_only",
            "unsupported number",
            "upstream_blocked",
        },
        "语义": {
            "unsupported modality",
            "missing_prerequisite",
            "unsupported_factor",
            "unknown_conditions",
        },
        "量规": {
            "unknown_quantity_rule",
            "wrong arity",
            "unsupported unit or operator",
            "unsupported quantity",
        },
    }

    def flags(q):
        issues = set(q["issues"])
        missing = [b for b in q["elem_bindings"] if not b["elem_id"]]
        require(
            not (
                issues
                - set.union(*groups.values())
                - {"unbound_" + b["kind"] for b in missing}
            ),
            "unclassified",
        )
        return dict(
            缺词=int(any(b["token"] for b in missing)),
            空槽=int(any(not b["token"] for b in missing)),
            **{k: int(bool(issues & v)) for k, v in groups.items()},
        )

    summary = {}
    detail = []
    miss = []
    counts = Counter()
    for i, (a, b) in enumerate(
        zip(
            *(
                lines(out / p / "isolated_candidates.jsonl")
                for p in ("old", "isolated")
            ),
            strict=True,
        ),
        1,
    ):
        require(
            all(
                a[k] == b[k]
                for k in [
                    *CQ.model_fields,
                    "provenance",
                    "verbatim_quotes",
                    "dependency_checks",
                ]
            ),
            "proposal drift",
        )
        if i in (22, 35):
            require(b["normalized_quantity"] is None, "held quantity")
        row = {
            "题号": i,
            "问题": b["question"],
            "缓存答案": b["expected_answer"],
            "旧ID": a["cq_id"],
            "新ID": b["cq_id"],
            "单元": b["provenance"]["unit_id"],
            "原文": b["quotes"],
            "锚点": b["verbatim_quotes"],
            "既往确认": "同主题独立题，未继承" if i in (30, 33) else "",
            "人工通过": 0,
            "发布": 0,
        }
        for prefix, q in [("旧", a), ("新", b)]:
            f = flags(q)
            for name, v in f.items():
                row[prefix + name] = v
            row[prefix + "组合"] = "+".join(k for k, v in f.items() if v) or "通过"
            row[prefix + "程序通过"] = int(not q["issues"])
            row[prefix + "阻断"] = q["issues"]
            row[prefix + "绑定"] = q["elem_bindings"]
            row[prefix + "归一"] = q["normalized_quantity"]
            for z in q["elem_bindings"]:
                if not z["elem_id"]:
                    counts[prefix + ("缺词" if z["token"] else "空槽")] += 1
                    if prefix == "新":
                        miss.append(
                            {
                                "题号": i,
                                "类别": z["kind"],
                                "原词": z["token"],
                                "类型": "缺词" if z["token"] else "空槽",
                                "作用域": c["unit_scopes"][row["单元"]],
                                "证据单元": row["单元"],
                                "问题": b["question"],
                            }
                        )
        row["消除项数"] = len(set(a["issues"]) - set(b["issues"]))
        row["增加项数"] = len(set(b["issues"]) - set(a["issues"]))
        row["减少阻断"] = sorted(set(a["issues"]) - set(b["issues"]))
        row["新增阻断"] = sorted(set(b["issues"]) - set(a["issues"]))
        detail.append(row)
    require(len(detail) == 136, "wrong total")
    table(out / "逐题.csv", detail)
    table(out / "未绑定.csv", miss)
    by = {}
    for x in miss:
        if x["原词"]:
            by.setdefault((x["类别"], x["原词"], x["作用域"]), []).append(x["题号"])
    table(
        out / "集外待核.csv",
        [
            {"类别": k, "原词": t, "作用域": s, "次数": len(ids), "题号": ids}
            for (k, t, s), ids in sorted(by.items(), key=lambda kv: -len(kv[1]))
        ],
    )
    for p in ["旧", "新"]:
        summary[p] = {k: sum(x[p + k] for x in detail) for k in [*f, "程序通过"]}
        summary[p]["组合"] = Counter(x[p + "组合"] for x in detail)
        summary[p]["证据且语义"] = sum(x[p + "证据"] * x[p + "语义"] for x in detail)
        summary[p]["任一未绑定"] = sum(
            bool(x[p + "缺词"] or x[p + "空槽"]) for x in detail
        )
    summary.update(
        槽数=counts,
        缺词作用域组=len(by),
        改善题=sum(bool(x["减少阻断"]) for x in detail),
        新增题=sum(bool(x["新增阻断"]) for x in detail),
    )
    save(out / "summary.json", summary)
    print(summary)


def check_cache(cache):
    require(
        cache != Path("/root/o3-fix-81aa/cache-v21")
        and digest(
            {p.name: sha256(p.read_bytes()).hexdigest() for p in cache.iterdir()}
        )
        == "6437e9e4f1b001638db1c627c3aee46dfd86af8a5acce335ccc319b74727e42c",
        "use exact cache copy",
    )


def main():
    os.umask(0o077)
    require(
        os.readlink("/proc/self/ns/net") != os.readlink("/proc/1/ns/net"),
        "run under unshare -n",
    )
    out = Path(sys.argv[1]).absolute()
    out.mkdir()
    old, u = inputs(H, False)
    c = compile_book(old, u, out)
    media = physical(u)
    cache = Path("cache").resolve()
    check_cache(cache)
    m = Model(cache, "", old, u)
    proposals, errors = repair(m, u, old, ROOT)
    require(len(proposals) == 136 and not errors, "cache drift")
    _validate_run(
        m,
        old,
        u,
        media,
        None,
        out / "old",
        out / "private-old",
        [],
        ROOT,
        proposals,
        errors,
    )
    pin = "8083b632a4552e5d9544d1a41141b21a5299a8f26764f6319a3ff3eede778f88"
    for folder in [OLD, out / "old"]:
        require(
            sha256((folder / "o3_manifest.json").read_bytes()).hexdigest() == pin,
            "baseline drift",
        )
    require(all(e["hit"] for e in m.calls), "cache miss")
    # Only old context can look up recopy receipts. No new prompt or cache key.
    m = Model(cache, "", old, u)
    again, errors = repair(m, u, old, ROOT)
    require(not errors and again == proposals, "proposal drift")
    replay = SimpleNamespace(
        o2=digest(c),
        prior_count=m.prior_count,
        prior_copies=m.prior_copies,
        cache=cache,
        request=m.request,
        calls=m.calls,
    )
    stats = _validate_run(
        replay,
        c,
        u,
        media,
        None,
        out / "isolated",
        out / "private",
        [],
        ROOT,
        proposals,
        errors,
    )
    require(
        all(e["hit"] for e in m.calls) and not stats["failed_batches"], "cache miss"
    )
    save(
        out / "lineage.json",
        {
            "generation_candidate": old["candidate_id"],
            "validation_candidate": c["candidate_id"],
            "baseline_manifest": pin,
            "history": str(ROOT),
            "fresh_requests": 0,
        },
    )
    check_cache(cache)
    compare(out, c)


if __name__ == "__main__":
    main()
