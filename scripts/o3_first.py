"""Build a pending, evidence-linked review subset from the four-source pilot."""

import argparse
import json
import re
from pathlib import Path

from src.ontology.o1_lite import read, write
from src.ontology.o2_seeds import feedback
from src.ontology.o2_values import normalize
from src.ontology.o3 import canonical, checked_anchors, digest, guard_batch, require
from src.ontology.o3_discovery import rows
from src.ontology.o3_lite import check_plan, evidence, identity, immutable


def one(items):
    (item,) = items
    return item


def cite(row, quote, offset=0):
    text = row["source_text"]
    a = text.index(quote, offset)
    span = [a, a + len(quote)]
    return {
        "unit_id": row["unit"]["id"],
        "document_sha256": row["document_sha256"],
        "result_sha256": row["result_sha256"],
        "heading": row["heading"],
        "quote": quote,
        "span": span,
        "anchors": checked_anchors(row, span, quote),
    }


def dependency(row, kind, value, quote, offset=0):
    c = cite(row, quote, offset)
    return {k: v for k, v in c.items() if k not in ("anchors", "heading")} | {
        "kind": kind,
        "value": value,
        "terms": [value],
    }


def parent_queue(units, book):
    for term in book["terms"]:
        if term["kind"] != "value" or term["parent_dimension_id"]:
            continue
        row = units[term["basis"][0]["unit_id"]]
        text = row["source_text"]
        header = one(re.findall(r"<tr>.*?数量/台</td></tr><tr>.*?</tr>", text))
        require(
            term["label"] in header and "单车道" in header and "双车道" in header,
            "unverified lane header",
        )
        yield {
            "elem_id": term["elem_id"],
            "value": term["label"],
            "scope": term["scope"],
            "status": "pending",
            "suggestion": "车道数（单车道/双车道）",
            "parent_dimension_id": None,
            "reason": "数量/台下的并列列头，类型另列。建议名由列头归纳，原文未给维度名，须裁定是否单洞口径及章节间能否共用。不得自动挂接类型。",
            "caption": text.split("<table")[0].strip().splitlines()[-1],
            "evidence": cite(row, header),
        }


def excluded_notes(snapshot, data):
    rows = [
        json.loads(x) for x in (snapshot / "exclusions.jsonl").read_bytes().splitlines()
    ]
    require(digest(rows) == data["exclusions_digest"], "exclusion drift")
    notes = []
    for r in rows:
        if r["reason"] != "table" or not r["excluded"]:
            continue
        for block, src in zip(r["blocks"], r["unit"]["sources"], strict=True):
            for field in ("footnotes", "notes"):
                for index, note in enumerate(block.get(field, [])):
                    notes.append(
                        {
                            "unit_id": r["unit_id"],
                            "source": src,
                            "caption": block["captions"],
                            "field": field,
                            "index": index,
                            "note": note,
                            "excluded": True,
                            "reason": r["details"],
                            "decision": "裁定是本表注释还是下一张表的引句，并核对双车道及三车道。边界未核定，不进模型或首批答案。",
                        }
                    )
    return notes


def pack(data, units, folder, out, registry_pin, snapshot):
    for name in ("review.json", "registry.json", "trial.jsonl"):
        immutable(folder / name)
    book = read(folder / "review.json")
    ids = read(folder / "registry.json")
    require(
        digest(ids) == registry_pin and book["snapshot_id"] == data["snapshot_id"],
        "stale pilot",
    )
    trial = [json.loads(x) for x in (folder / "trial.jsonl").read_bytes().splitlines()]
    guard_batch([trial, book])
    table = one(
        units[x["unit_id"]]
        for x in trial
        if "衬砌钢筋实测项目" in units[x["unit_id"]]["source_text"]
        and units[x["unit_id"]]["unit"]["role"] == "table"
    )
    uid = table["unit"]["id"]
    doc = table["document_sha256"]
    scope = one(
        x
        for x in units.values()
        if x["document_sha256"] == doc
        and x["unit"]["number"] == "1"
        and x["source_text"].startswith("本文件适用于")
    )
    text = table["source_text"]
    intro, caption = text.splitlines()[:2]
    physical = list(re.finditer("<tr>.*?</tr>", text))
    cells = dict(rows(text))
    require(
        [x["text"] for x in cells[0]]
        == ["序号", "检查项目", "规定值或允许偏差", "检查频率", "检查方法"],
        "unexpected columns",
    )
    require(
        "混凝土浇筑前" in intro
        and "见表3" in intro
        and all(not b.get("footnotes") and not b.get("notes") for b in table["blocks"]),
        "timing or notes need reinspection",
    )
    obj = "衬砌钢筋"
    if not any(
        t["kind"] == "object" and t["scope"] == table["scope"] and t["label"] == obj
        for t in book["terms"]
    ):
        feedback(data, book, ids, uid, "object", obj)
    selected = {}
    plans = []
    for i in (1, 6):
        matched = physical[i]
        cols = cells[i]
        serial, name, value, frequency, method = [x["text"] for x in cols]
        require(serial == str(i) and name.endswith("（mm）"), "changed measurement row")
        metric = name.removesuffix("（mm）")
        operator = "±" if value.startswith("±") else value
        values = [value[1:]] if operator == "±" else value.split("，")
        applicability = scope["source_text"].removeprefix("本文件").rstrip("。")
        timing = "混凝土浇筑前"
        role = cells[0][2]["text"]
        needs = []

        def select(part, kind, label, source, meaning, needs=needs):
            r = one(
                x
                for x in book[part]
                if x["scope"] == source["scope"]
                and x.get("kind") == kind
                and x.get("label", x.get("token")) == label
            )
            key = identity(r)
            needs.append(key)
            selected[key] = {
                "part": part,
                "item": r,
                "meaning": meaning,
                "evidence": cite(source, label),
            }
            return r

        select(
            "terms",
            "object",
            obj,
            table,
            "本表实测项目的对象，限衬砌钢筋安装质量检测。",
        )
        select(
            "terms",
            "metric",
            metric,
            table,
            "第二列检查项目，括号内为单位，不把检查频率并入指标。",
        )
        select(
            "terms",
            "role",
            role,
            table,
            "第三列读作相对规定值的允许偏差，不能解释成绝对厚度或间距。",
        )
        select(
            "terms", "qualifier", timing, table, "取同一单元表前引句，限定检测时机。"
        )
        select(
            "terms",
            "qualifier",
            applicability,
            scope,
            "第1章适用范围，需确认对第5.5节有效，不外推至其他文件。",
        )
        rule = select(
            "value_normalization",
            None,
            operator,
            table,
            "对称双侧公差，核定两端均包含。"
            if operator == "±"
            else "按上偏差、下偏差顺序，核定两端均包含。",
        )
        unit = select(
            "unit_rules",
            None,
            "mm",
            table,
            "检查项目括号内的毫米，长度量纲，换算因子 1。",
        )
        deps = [
            dependency(scope, "scope", applicability, scope["source_text"]),
            dependency(table, "qualifier", timing, intro),
            dependency(table, "context", obj, caption),
            dependency(table, "context", role, physical[0][0]),
        ]
        for c in cols[3:]:
            deps.append(
                dependency(table, "inspection", c["text"], c["text"], c["span"][0])
            )
        plan = {
            "id": digest([uid, matched.span()]),
            "status": "pending",
            "unit_id": uid,
            "source_version": table["result_sha256"],
            "document_sha256": doc,
            "span": list(matched.span()),
            "raw": matched[0],
            "dependencies": deps,
            "subject": obj,
            "parameter_or_action": metric,
            "value_role": role,
            "value": value,
            "quantity": {
                "operator": operator,
                "values": values,
                "unit": "mm",
                "dimension": "length",
                "normalized": normalize(rule, unit, "length", values),
            },
            "conditions": [],
            "condition_state": "unconditional",
            "scope": applicability,
            "scope_from": scope["unit"]["id"],
            "qualifiers": [applicability, timing],
            "qualifier_state": "specified",
            "exception": [],
            "modality": role,
            "inspection": [frequency, method],
            "requires": needs,
            "review_note": "请核定表前引句、范围、五列对应和单位。解析表注为空，须核原件是否遗漏表注、其他工况或例外。",
        }
        check_plan(plan, units)
        plans.append(plan)
    lanes = list(parent_queue(units, book))
    require(len(lanes) == 16, "changed lane inventory")
    notes = []
    for x in trial:
        row = units[x["unit_id"]]
        for src, block in zip(row["unit"]["sources"], row["blocks"], strict=True):
            if block["type"] == "table":
                notes.append(
                    {
                        "unit_id": x["unit_id"],
                        "source": src,
                        "caption": block["captions"],
                        "notes": block.get("notes", []),
                        "footnotes": block.get("footnotes", []),
                        "required": x["unit_id"] == uid,
                        "decision": "核对原件是否另有表注、备注列、续表或适用范围。空数组仅说明解析未提取，禁止视作无条件。",
                    }
                )
    optional = []
    for alias in book["aliases"]:
        row = units[alias["basis"][0]["unit_id"]]
        quote = one(
            line
            for line in row["source_text"].splitlines()
            if "以下简称" in line and alias["token"] in line
        )
        optional.append(
            {
                "item": alias,
                "evidence": cite(row, quote),
                "decision": "其他标准的局部简称。首批两行不依赖，保留人工，不与设备表其他名称自动合并。",
            }
        )
    out.mkdir(mode=0o700)
    write(out / "registry.json", ids)
    write(out / "review.json", book)
    write(out / "plans.json", plans)
    write(out / "minimum.json", selected)
    write(
        out / "decisions.json",
        {
            "snapshot_id": data["snapshot_id"],
            "registry_digest": digest(ids),
            "minimum_digest": digest(selected),
            "items": {
                key: {"status": "pending", "reviewer": "", "at": ""} for key in selected
            },
        },
    )
    write(out / "parents.jsonl", lanes, lines=True)
    write(out / "tables.jsonl", notes, lines=True)
    write(out / "excluded-notes.jsonl", excluded_notes(snapshot, data), lines=True)
    write(out / "aliases.json", optional)
    return {
        "registry_digest": digest(ids),
        "minimum": len(selected),
        "plans": len(plans),
        "parents": len(lanes),
        "table_blocks": len(notes),
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for path in ("snapshot", "pilot", "out"):
        p.add_argument(path, type=Path)
    p.add_argument("--snapshot-id", required=True)
    p.add_argument("--registry-digest", required=True)
    a = p.parse_args()
    print(
        canonical(
            pack(
                *evidence(a.snapshot, a.snapshot_id),
                a.pilot,
                a.out,
                a.registry_digest,
                a.snapshot,
            )
        )
    )
