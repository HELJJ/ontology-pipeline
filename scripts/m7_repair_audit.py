"""Read only frozen pilot files and compare original bytes, QC and CQ spans."""

import csv
import json
import re
import sqlite3
import zipfile
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree as ET

from scripts.m7_p0 import OUT as OLD
from scripts.m7_p0_search import fold
from scripts.m7_repair import BASE, DOCX_TARGETS, LIB, OUT, B, digest, load, read

P = Path("../pearlside/runs/evidence_pipeline")
D = Path("../dagon/data/o2-trial")


def lines(path):
    return [json.loads(s) for s in path.read_bytes().splitlines()]


def save(name, fields, rows):
    with (OUT / (name + ".csv")).open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(fields.split())
        w.writerows(rows)


def o2():
    docs = read(P / "evidence_five/documents.json")
    pilot = D / "ir/evidence.jsonl"
    manifest = read(D / "ir/manifest.json")
    assert digest(pilot) == manifest["files"]["evidence.jsonl"]["sha256"]
    ev = {x["unit_id"]: x for x in lines(pilot)}
    routes = {x["unit_id"]: x for x in lines(D / "routes.jsonl")}
    assert len(ev) == 737 and routes.keys() == ev.keys()
    assert set(read(D / "index.json")["read_documents"]) == {
        x["document_id"] for x in docs[:4]
    }
    source = {x["unit_id"]: x for x in lines(P / "evidence_five/units.jsonl")}
    rows = []
    db = sqlite3.connect(
        "file:C:/OntologyWorkbench/wb-upload/demo.sqlite?mode=ro", uri=True
    )
    for d in docs:
        sha, res = d["document_id"], d["result_sha256"]
        assert digest(next(LIB.rglob(d["name"]))) == sha
        qc = "无M7"
        if "archive" in d:
            path = Path(d["archive"])
            assert (
                digest(path / "result.zip") == res
                and digest(path / "original.pdf") == sha
            )
            result, state = db.execute(
                "SELECT result_sha256,state FROM active_results JOIN candidates USING(document_id,result_sha256) JOIN heads ON batch=document_id||':'||result_sha256 WHERE document_id=?",
                (sha,),
            ).fetchone()
            s = json.loads(state)["summary"]
            assert (
                result == res
                and s["quality"] == d["M7"]
                and s["version"] == d["version"]
            )
            qc = (
                " ".join(k + "=" + v["decision"] for k, v in s["gate"].items())
                + " "
                + str(s["issue_count"])
                + "项 "
                + s["review"]
            )
        else:
            assert digest(P / "raw" / (sha + ".json")) == res
        us = [u for u, x in ev.items() if x["document_sha256"] == sha]
        for uid in us:
            x = ev[uid]
            assert [sha, res] in manifest["documents"]
            assert x["result_sha256"] == res and x["release_version"] == d.get(
                "version"
            )
            assert (
                x["m7_status"] == (d["M7"] or "UNCHECKED")
                and x["source_text"] == source[uid]["text"]
            )
            assert (
                routes[uid]["evidence_id"] == x["id"]
                and routes[uid]["document_sha256"] == sha
            )
        routed = sum(bool(routes[u]["rules"]) for u in us)
        if us:
            c = read(D / "coverage.json")[sha]
            assert c["routed"] == routed and c["units"] == len(us)
        rows.append(
            [
                d["name"],
                sha,
                res,
                d.get("version", "未记录"),
                d["M7"] or "UNCHECKED",
                qc,
                len(us),
                len(us) - routed,
                routed,
                c["eligibility"] if us else "非四份输入",
            ]
        )
    db.close()
    assert sum(x[-2] for x in rows) == 680
    assert all(
        bool(v["rules"]) == (v["selection"] != "excluded") for v in routes.values()
    )
    save(
        "O2路由映射",
        "文档前缀 单元ID 证据ID 选择 路由",
        [
            [
                x["document_sha256"][:8],
                uid,
                x["id"],
                routes[uid]["selection"],
                " ".join(routes[uid]["rules"]),
            ]
            for uid, x in ev.items()
        ],
    )
    save(
        "输入核验",
        "文档 原件SHA256 解析SHA256 版本 M7 质检记录 输入 排除 路由 范围",
        rows,
    )
    save(
        "快照摘要",
        "路径 SHA256",
        [
            (str(p), digest(p))
            for p in [
                D / "index.json",
                D / "coverage.json",
                D / "routes.jsonl",
                pilot,
                D / "ir/manifest.json",
                *[
                    P / n / f
                    for n in ["evidence", "evidence_five"]
                    for f in [
                        "documents.json",
                        "units.jsonl",
                        "statements.jsonl",
                        "cqs.json",
                    ]
                ],
            ]
        ],
    )


def refs():
    seen = set()
    for name in ["evidence", "evidence_five"]:
        ss = {x["statement_id"]: x for x in lines(P / name / "statements.jsonl")}
        us = {x["unit_id"]: x for x in lines(P / name / "units.jsonl")}
        ds = {x["doc"]: x for x in read(P / name / "documents.json")}
        for q in read(P / name / "cqs.json")["cqs"]:
            if q["question"] in seen:
                continue
            seen.add(q["question"])
            (ref,) = q["evidence_ref"]
            s = ss[ref]
            u = us[s["unit_id"]]
            assert s["quote"] in u["text"] and u["doc"] == q["doc"]
            yield name + "/" + q["cq_id"], ds[u["doc"]], u, s


def key(t):
    return re.sub(r"[，,。；;、:：\-•|]|<[^>]+>", "", fold(t))


def audit_docx():
    db = sqlite3.connect(
        "file:C:/OntologyWorkbench/wb-upload/demo.sqlite?mode=ro", uri=True
    )
    sqlite_shas = {r[0] for r in db.execute("SELECT document_id FROM assets").fetchall()}
    db.close()
    rows = []
    for dkey, filename in DOCX_TARGETS:
        work = B / "docx" / dkey
        audit = read(work / "audit.json")
        m7 = read(work / "m7.json")
        sel = read(work / "selection.json")
        trial = read(work / "trial.json")
        sha = audit["source"]
        assert sha not in sqlite_shas
        docling_path = P / "raw" / f"{sha}.json"
        docling_sha = digest(docling_path) if docling_path.exists() else ""
        purposes = " ".join(
            f"{k}={v['decision']}" for k, v in m7["gate"]["purposes"].items()
        )
        rows.append(
            [
                dkey,
                filename,
                sha,
                audit["derived"],
                docling_sha,
                audit["core"].get("revision", ""),
                audit["core"].get("modified", ""),
                audit["paragraph_count"],
                audit["block_count"],
                audit["callout_blocks"],
                m7["status"],
                purposes,
                len(sel["why"]),
                sum(not v for v in sel["why"].values()),
                len(trial),
                "无工作台记录，以原件OOXML建档并补齐M7/R2",
            ]
        )
    save(
        "DOCX核验",
        "标识 文件名 原件SHA256 派生SHA256 Docling缓存SHA256 修订号 修改时间 段落数 块数 文本框段数 M7状态 用途门禁 范围单元 准入单元 切块 说明",
        rows,
    )


def trace():
    rows = []
    counts = Counter(d["name"] for _, d, _, _ in refs())
    baseline = load(BASE / "基线索引.csv")
    old = {x["编号"]: x["整篇判定"] for x in load(OLD / "文档.csv")}
    docx_by_name = {fname: dkey for dkey, fname in DOCX_TARGETS}
    for src, d, u, s in refs():
        sha = d["document_id"]
        q = key(s["quote"])
        if d["name"].endswith(".docx"):
            file = next(LIB.rglob(d["name"]))
            with zipfile.ZipFile(file) as z:
                doc = ET.fromstring(z.read("word/document.xml"))
            paras = [
                "".join(t.text or "" for t in p.findall(".//{*}t"))
                for p in doc.findall(".//{*}p")
            ]
            (pos,) = [i for i, t in enumerate(paras, 1) if q in key(t)]
            loc = (
                f"OOXML段{pos} "
                + u["evidence"][0]["docling"]
                + " "
                + "/".join(u["section_path"])
            )
            assert sha not in {x["SHA256"] for x in baseline}
            cause = "扩展Docling已有原文，135份PDF范围外，无M7"
            prior = "不适用"
            work = B / "docx" / docx_by_name[d["name"]]
            a = read(work / "semantic_units.json")["units"]
            (v,) = [v for v in a if q in key(v["text"])]
            uid = v["id"]
            result = "、".join(read(work / "selection.json")["why"][uid]) or "试切"
            priority = "中"
        else:
            (r,) = [x for x in baseline if x["SHA256"] == sha]
            n = r["编号"]
            cause = old[n]
            a = read(B / n / "semantic_units.json")["units"]
            (v,) = [v for v in a if q in key(v["text"])]
            uid = v["id"]
            orig = read(Path(r["归档根"]) / "v2/m6" / sha / "semantic_units.json")[
                "units"
            ]
            prior = (
                " ".join(x["id"] for x in orig if q in key(x["text"])) or "整引文未匹配"
            )
            page, block = map(int, re.findall(r"\d+", u["evidence"][0]["middle_json"]))
            label = re.search(r"表\s*\d+|^\d+(?:\.\d+)+", v["text"])[0]
            loc = f"P{page + 1}B{block} {label} " + "/".join(u["section_path"])
            result = "、".join(read(B / n / "selection.json")["why"][uid]) or "试切"
            priority = "高"
        rows.append(
            [
                src,
                d["name"],
                counts[d["name"]],
                loc,
                s["statement_id"],
                u["unit_id"],
                prior,
                cause,
                uid,
                result,
                priority,
            ]
        )
    assert len(rows) == 30
    save(
        "逐题追溯",
        "题号 文档 文档影响题数 页条或段 引文 扩展单元 三批隔离ID 三批阻断 修复单元 修复后判定 优先级",
        rows,
    )
    save(
        "待修复文档",
        "题号 文档 影响题数 页条或段 阻断原因 剩余工作 优先级",
        [[x[0], *x[1:4], x[7], x[9], x[10]] for x in rows if x[10] == "高"],
    )
    save("待补资料", "题号 文档 影响题数 页条 缺失依据 优先级", [])
    save(
        "其他原因",
        "题号 文档 影响题数 位置 原因 剩余工作 优先级",
        [[x[0], *x[1:4], x[7], x[9], x[10]] for x in rows if x[10] == "中"],
    )


if __name__ == "__main__":
    o2()
    audit_docx()
    trace()
