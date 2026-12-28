"""Offline development replay. Selection only sees one packet at a time."""

import argparse
import re
from pathlib import Path

from stage4.answer import digest, read, save
from stage4.v2.contract import case_block, require
from stage4.v3 import replay as prior

PURPOSE = re.compile(
    r"^([^，。？]{2,24}?)(?:在|有何|起什么|有什么|的).*(?:作用|用途|功能)[？?]?$"
)
PROCEDURE = re.compile(
    r"^([^，。？]{2,24}?)(?:如何|怎样)(?:利用|使用|采用|借助)(.{2,24}?)(?:施工|作业|操作)[？?]?$"
)
SUMMARY = re.compile(r"(?:主要|总体|基本|核心).{0,40}(?:作用|用途|功能|用于|负责)")
POSITION = re.compile(r"(?:就位|定位|安装).*(?:检查|核验|复核)")
LIST_INTRO = re.compile(r"[，,](?:满足|符合|并符合)(?:以下|下列)要求[:：]$")
USAGE = re.compile(r"利用|采用|使用|借助")


def excerpts(packet):
    for block in packet["top5"]:
        if case_block(block):
            continue
        for line in block["text"].splitlines():
            if "<table" in line:
                continue
            for s in re.findall(r"[^。]+。?", line):
                if s.strip():
                    yield block, s.strip()


def entry(topic, block, text, relation, limit):
    item = prior.supported(topic, block, text)
    item.update(relation=relation, limit=limit)
    return item


def principle(packet, old):
    # Only restore a directly cited principle that the prior timing gate withheld.
    candidate = prior.contract.verify(packet, prior.replay.extract(packet))
    if candidate["status"] == "answer" and len(candidate["items"]) == 1:
        item = candidate["items"][0]
        if item["scope"] == "source" and prior.PRINCIPLE.search(item["quote"]):
            item["relation"] = "decision_principle"
            return {
                "status": "partial",
                "items": [item],
                "reservation": old["items"][0]["reason"],
            }
    return old


def purpose(packet, old, subject):
    original = old["items"][0]
    if subject not in original["quote"] or SUMMARY.search(original["quote"]):
        return old
    for b, s in excerpts(packet):
        clause = s.split("：", 1)[-1].strip()
        if (
            clause.startswith(subject)
            and SUMMARY.search(clause[len(subject) :])
            and s.endswith("。")
        ):
            overview = entry(
                subject,
                b,
                s,
                "overall_role",
                "按本条所述工序理解，不能外推为所有场景的要求。",
            )
            original.update(
                relation="specific_role",
                limit="以下分类仅按本引文所述的结构与工法理解。",
            )
            return {"status": "answer", "items": [overview, original]}
    return old


def procedure(packet, old, subject, tool):
    equipment = old["items"][0]
    if not all(t in equipment["quote"] for t in (subject, tool)):
        return old
    setup = steps = None
    for b, s in excerpts(packet):
        if tool not in s:
            continue
        if (
            setup is None
            and b["file"] == equipment["refs"][0]["file"]
            and POSITION.search(s)
        ):
            setup = entry(
                tool,
                b,
                LIST_INTRO.sub("", s),
                "setup",
                "仅列同一来源的就位和检查内容，其他分项要求见原条款。",
            )
        label, sep, body = s.partition("：")
        if (
            steps is None
            and sep
            and label.strip() == subject
            and USAGE.search(body)
            and body.count("，") >= 2
            and s.endswith("。")
        ):
            steps = entry(
                subject,
                b,
                s,
                "workflow",
                "仅列本工序材料所述做法，保留原文的条件限制。",
            )
    if not steps and not setup:
        return old
    equipment.update(relation="equipment", limit="设备要求限于所引规范的适用范围。")
    items = [x for x in (steps, equipment, setup) if x]
    if steps and setup:
        return {"status": "answer", "items": items}
    return {
        "status": "partial",
        "items": items,
        "reservation": "未找到直接的工序步骤。"
        if not steps
        else "缺少同一来源的就位检查依据。",
    }


def extract(packet):
    old = prior.extract(packet)
    q = packet["question"]
    if old["status"] == "missing" and prior.TIME.search(q):
        return principle(packet, old)
    if (
        old["status"] != "answer"
        or len(old["items"]) != 1
        or old["items"][0]["scope"] != "source"
    ):
        return old
    if match := PURPOSE.match(q):
        return purpose(packet, old, match[1])
    if match := PROCEDURE.match(q):
        return procedure(packet, old, *match.groups())
    return old


def code():
    return {**prior.code(), "v4/replay.py": digest(Path(__file__))}


def run(blind, dest):
    require(digest(blind) == prior.BLIND, "frozen developer input only")
    answers = [extract(p) for p in read(blind)]
    dest.mkdir(parents=True, exist_ok=False)
    raw = dest / "raw.json"
    save(raw, answers)
    sealed = dest / "sealed.json"
    save(
        sealed,
        {
            "blind": prior.BLIND,
            "raw": digest(raw),
            "model": "literal-context-v4",
            "code": code(),
        },
    )
    print(digest(sealed))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("blind", type=Path)
    parser.add_argument("dest", type=Path)
    run(**vars(parser.parse_args()))
