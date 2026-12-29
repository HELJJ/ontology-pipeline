"""Offline evidence only. No ledger, approval or publication writes."""

import argparse
import csv
import json
import re
import shutil
import tempfile
from collections import defaultdict
from html import escape
from pathlib import Path

import pymupdf

from src.ontology.o1_rules import relations, signature
from src.ontology.o3 import guard_batch
from src.step1_ingest.processing.quality_gate import eligible_waiver_units
from src.storage.fs_utils import check, digest, encode, lines, read, sha
from src.storage.o1_derive import derive
from src.storage.o1_repair import verify_run


def anchor(u):
    return tuple(
        (s["physical_page"], tuple(s["evidence"]["bbox"])) for s in u["sources"]
    )


def detail(run, units):
    middle = read(run / "parsed/middle_json.json")["pages"]
    raw = read(run / "parsed/structured_content.json")["pages"]

    def block(path):
        i, j = map(int, path.split("/")[2::2])
        return raw[i]["blocks"][j]

    result = {}
    for u in units:
        source = []
        for s in u["sources"]:
            e = s["evidence"]
            (b,) = [
                b for b in middle[e["page_idx"]]["blocks"] if b["bbox"] == e["bbox"]
            ]
            check(
                b["index"] == e["index"] and e["page_idx"] + 1 == s["physical_page"],
                "anchor mismatch",
            )
            source.append(block(s["block"]))
        result[u["id"]] = {
            "unit": u,
            "blocks": source,
            "chapter": [block(p) for p in u["section_path"]],
        }
    return result


def build(doc, csv_path, out, run):
    guard_batch(doc.name)
    rid = run
    meta, new = verify_run(doc, rid)
    parent, old = verify_run(doc, meta["parent_run_id"])
    check(
        meta.get("glyph_policy") == "unique-pdf-v1"
        and meta.get("ontology_only")
        and new["report"]["gate"]["purposes"]["cq"]["decision"] == "pass",
        "checked candidate required",
    )
    events = lines(doc / "reviews.jsonl")
    check(
        [e["seq"] for e in events] == list(range(17, 22))
        and all(e["run_id"] == parent["run_id"] for e in events)
        and events[-1]["action"] == "waiver"
        and "cq" in json.loads(events[-1]["event"])["command"]["purposes"]
        and sha(doc / "reviews.jsonl") == read(doc / "manifest.json")["reviews_sha256"],
        "guide history",
    )
    original = doc / "original" / (meta["source_sha256"] + ".pdf")
    with csv_path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    prior = old["units"]["units"]
    ids = eligible_waiver_units(prior, old["report"]["gate"]["purposes"]["cq"]["scope"])
    check(
        len(rows) == len(ids) == 55 and set(ids) == {x["旧ID"] for x in rows},
        "waiver coverage",
    )
    before = detail(
        doc / "runs" / parent["run_id"], [u for u in prior if u["id"] in ids]
    )
    lookup = defaultdict(list)
    for u in new["units"]["units"]:
        lookup[anchor(u)].append(u)
    intermediate, _ = verify_run(doc, meta["previous_repair"])
    check(intermediate["source_sha256"] == meta["source_sha256"], "version family")
    intermediate_units = {
        u["id"]: u
        for u in lines(doc / "runs" / meta["previous_repair"] / "units.jsonl")
    }
    with tempfile.TemporaryDirectory() as tmp:
        isolated = Path(tmp).resolve() / doc.name
        shutil.copytree(doc, isolated, ignore=shutil.ignore_patterns("revisions"))
        previous = derive(isolated, meta["previous_repair"], glyphs=False)
        prev_meta, prev = verify_run(isolated, previous)
    parsed = doc / "runs" / rid / "parsed"
    deps = relations(
        new["units"],
        read(parsed / "structured_content.json"),
        read(parsed / "middle_json.json"),
    )
    differences = []
    for a, b in zip(prev["units"]["units"], new["units"]["units"], strict=True):
        check(anchor(a) == anchor(b), "changed anchors")
        if a["source_text"] != b["source_text"]:
            differences.append(b["order"])
    check(differences == [68], "unexpected source changes")
    mapped = []
    for row in rows:
        a = before[row["旧ID"]]
        (u,) = lookup[anchor(a["unit"])]
        check(
            anchor(intermediate_units[row["新ID"]]) == anchor(u),
            "previous version mapping",
        )
        mapped.append(u)
    check(len({u["id"] for u in mapped}) == 55, "ambiguous remap")
    extras = [
        u
        for u in new["units"]["units"]
        if u["id"] not in {v["id"] for v in mapped}
        and (
            u["order"] in (32, 33, 34, 35, 53, 78, 105, 112, 113, 114, 133)
            or u["id"] in new["report"]["gate"]["purposes"]["cq"]["scope"]
        )
    ]
    after = detail(doc / "runs" / rid, mapped + extras)
    out.mkdir(exist_ok=False)
    shutil.copyfile(
        Path(__file__).resolve().parents[1] / "docs/o1-guide.md", out / "README.md"
    )
    shutil.copyfile(original, out / "original.pdf")
    with pymupdf.open(original) as pdf:
        for i in [5, 6, 7, 8, 10, 11, 13, 14]:
            pdf[i].get_pixmap(dpi=144).save(out / f"p{i + 1}.png")

    def render_tables(blocks):
        # Preserve raw markup in the evidence panel. Allow only grid markup here.
        result = []
        for block in blocks:
            if block["type"] != "table":
                continue
            result.extend(
                "<p>" + escape(c["content"]) + "</p>" for c in block.get("captions", [])
            )
            for token in re.split(r"(<[^>]*>)", block["content"]):
                allowed = re.fullmatch(
                    r'</?(?:table|tbody|thead|tr|td|th)(?: (?:colspan|rowspan)="[1-9][0-9]?")*>',
                    token,
                )
                result.append(token if allowed else escape(token))
            result.extend(
                "<p>" + escape(c["content"]) + "</p>"
                for c in block.get("footnotes", [])
            )
        return "".join(result)

    def pane(d):
        u = d["unit"]
        return (
            f"<b>{u['order']} · {u['role']}</b><code>{u['id']}</code>"
            + " ".join(
                f'<a href="original.pdf#page={i}">原件 p{i} {box}</a>'
                for i, box in anchor(u)
            )
            + "<p>"
            + escape(" / ".join(b["content"] for b in d["chapter"]))
            + "</p>"
            + render_tables(d["blocks"])
            + "<details open><summary>单元原文</summary><pre>"
            + escape(u["source_text"])
            + "</pre></details>"
            + "<details><summary>完整表块、题注、注脚与定位</summary><pre>"
            + escape(json.dumps(d, ensure_ascii=False, indent=2))
            + "</pre></details>"
        )

    html = [
        """<!doctype html><meta charset="utf-8"><title>指南逐项复核</title>
<style>table{border-collapse:collapse;width:100%;font-size:14px;overflow-wrap:anywhere}td,th{border:1px solid #689;padding:.35em}summary{cursor:pointer}body{font:16px/1.6 system-ui;margin:3%;color:#173645}section{display:grid;grid-template-columns:1fr 1fr;gap:1em}article{min-width:0;background:#eef5f7;padding:1em}pre,code{white-space:pre-wrap;overflow-wrap:anywhere;display:block}h2{border-top:2px solid teal}a{margin-right:1em}</style>
<h1>指南 · 历史豁免复核 55 项</h1>
左为历史，右为当前。17–20 为整篇审核，21 为豁免。全部待审，普通批准可继承 0。<a href="#extra">另列问题</a>
<p>核对标准号、效力、范围、条文条件例外、引用、章节及阅读顺序。表格须查题注、列头、合并格、单位、比较符、所有列、续表和注脚。点击页码核原件。审核须用授权工作台逐项执行，见<a href='README.md'>操作说明</a>。本体机器门禁已过，仍须授权选版、核身份及逐项复核。</p>""",
        escape(
            str((meta["source_sha256"], parent["result_sha256"], meta["result_sha256"]))
        ),
    ]
    html.append(
        "<h2>候选 "
        + rid
        + " · 待审</h2><p>对上次候选 "
        + previous
        + "，144 项 ID 全部更新，只有第 68 项原文字形变化。<a href='p7.png'>核第 7 页表 2 第 3 行引号和第 6 行全角点</a>。<a href='diff.json'>版本对照</a></p>"
    )
    html.append(
        "<details><summary>原审核事件及依据</summary><pre>"
        + escape(
            json.dumps(
                [json.loads(e["event"]) for e in events], ensure_ascii=False, indent=2
            )
        )
        + "</pre></details>"
    )
    report = []
    for row, u in zip(rows, mapped, strict=True):
        a, b = before[row["旧ID"]], after[u["id"]]
        diff = (
            "原文变化"
            if a["unit"]["source_text"] != u["source_text"]
            else "底层块变化"
            if a["blocks"] != b["blocks"]
            else "所比字段同"
        )
        if a["chapter"] != b["chapter"]:
            diff += " · 章节变化"
        report.append(
            {
                "old": a["unit"]["id"],
                "previous_candidate": prev["units"]["units"][u["order"]]["id"],
                "previous_repair": row["新ID"],
                "current": u["id"],
                "order": u["order"],
                "difference": diff,
                "anchor": anchor(u),
                "status": "pending",
                "original_event": 21,
            }
        )
        html.append(
            f'<h2 id="u{u["order"]}">{u["order"]}　{diff} · 待复核</h2><section><article>{pane(a)}</article><article>{pane(b)}</article></section>'
        )
        if u["id"] in deps:
            d = deps[u["id"]]
            html.append(
                "<p>依赖待核　"
                + " · ".join(
                    f'<a href="#u{v["order"]}">{v["order"]} {escape(v["text"][:45])}</a>'
                    for v in d["targets"]
                )
                + "</p><code>"
                + signature(d)
                + "</code>"
            )
    html.append(
        """<h1 id="extra">另列问题</h1>旧修复版 133 / 136 合为新 133　表 10。物理 <a href="p14.png">14</a>、<a href="p15.png">15</a> 页，7.5 引句接主表 1–6，续表 7–8，五列同名。第 2 项前三列各跨两行，尺量和地质雷达须分开核。第 3 项已按原件恢复“目测：”全角冒号。未发现独立表注。接续与引句机器检查已过，须单独人审。32–35 仅核引用版本和适用性。112、113 为已隔离图块，113 含图例注释，114 只有图 4/5 题注。<a href='p12.png'>核原件第 12 页</a>，核实图例归属和 7.2.3 依赖。孤立题注不能作条文。"""
    )
    html.append(
        "<p>52、75、104 分别引用图 1、2、3。111 未直接指图，不得按相邻位置断定图 4/5 的归属。49、60、97、101 须联审 32 的版本规则及对应标准，后两项还须查附录 D。外标未核准，不可直接确认。</p>"
    )
    for u in extras:
        html.append(
            f'<h2 id="u{u["order"]}">单独复核 · {u["order"]}</h2>'
            + pane(after[u["id"]])
        )
        if u["role"] == "image":
            n = u["sources"][0]["physical_page"]
            html.append(
                f'<details><summary>查看第 {n} 页图与上下文</summary><img width="100%" src="p{n}.png"></details>'
            )
    audit = read(parsed / "_intermediate/audit.json")
    (out / "diff.json").write_bytes(
        encode(
            {
                "previous": prev_meta["result_sha256"],
                "current": meta["result_sha256"],
                "changed_text": differences,
                "audit": audit,
                "versions": [
                    {
                        "order": u["order"],
                        "before": u["id"],
                        "after": v["id"],
                        "anchor": anchor(v),
                        "before_text": u["source_text"]
                        if v["order"] in differences
                        else None,
                        "after_text": v["source_text"]
                        if v["order"] in differences
                        else None,
                    }
                    for u, v in zip(
                        prev["units"]["units"], new["units"]["units"], strict=True
                    )
                ],
            }
        )
    )
    (out / "index.html").write_text("".join(html), encoding="utf8")
    (out / "review.json").write_bytes(
        encode(
            {
                "source": meta["source_sha256"],
                "result": meta["result_sha256"],
                "parent": parent["result_sha256"],
                "mapping": report,
                "schema": "o1.preflight.2",
                "run": rid,
                "previous_candidate": previous,
                "parent_run": parent["run_id"],
                "previous_repair_run": intermediate["run_id"],
                "history_sha256": sha(doc / "reviews.jsonl"),
                "historical_version": events[-1]["version"],
                "current_review_version": None,
                "active_verified": False,
                "events": [{**e, "decoded": json.loads(e["event"])} for e in events],
                "audit": audit,
                "dependencies": {
                    uid: {**d, "digest": signature(d)} for uid, d in deps.items()
                },
                "extras": [
                    {
                        "order": u["order"],
                        "id": u["id"],
                        "anchor": anchor(u),
                        "status": "pending" if u["order"] == 133 else "evidence_only",
                    }
                    for u in extras
                ],
                "units": [
                    {
                        "order": u["order"],
                        "id": u["id"],
                        "role": u["role"],
                        "status": u["status"],
                        "anchor": anchor(u),
                    }
                    for u in new["units"]["units"]
                ],
                "gate": new["report"]["gate"],
                "gate_sha256": digest(encode(new["report"])),
            }
        )
    )
    print(
        len(mapped),
        sum(len(anchor(u)) for u in mapped),
        [u["order"] for u in extras],
        new["report"]["gate"]["purposes"]["cq"]["decision"],
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for name in ("doc", "csv_path", "out"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--run", required=True)
    build(**vars(parser.parse_args()))
