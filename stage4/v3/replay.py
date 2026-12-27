"""One offline, deterministic revision of the frozen v2 extractor."""

import argparse
import re
from pathlib import Path

from stage4.answer import digest, read, save
from stage4.v2 import contract, replay
from stage4.v2.contract import NORM, case_block, conditions, require, topics

BLIND = "b4331a6d19b6bcbe07c8791e62d6d610231282acffe67bb34e959a87a6b99d96"
ROLES = (("施工方", "施工单位"), ("建设方", "建设单位"), ("监理方", "监理单位"))
METHOD = re.compile(
    r"(?:采用|通过|利用|使用)[^。；，]{2,48}(?:方法|方式|手段)(?:进行)?(?:现场)?(?:检测|检查|检验|测试|测定)"
)
TIME = re.compile("何时|什么时候|什么时机|何种时机|具体时间")
PRINCIPLE = re.compile(r"(?:根据|依据|视).{2,36}(?:确定|决定|而定)")
NEG = re.compile(r"未(?:对|按|能|进行)|没有|并非|不曾")
HEADING = re.compile(r"^[（(][一二三四五六七八九十\d]+[）)][^。；，\n]{2,32}。")


def ref(block, quote):
    require(quote and quote in block["text"], "nonliteral")
    return {
        "id": block["id"],
        "quote": quote,
        "file": block["file"],
        "location": block["location"],
    }


def supported(q, b, s):
    return {
        "topic": q,
        "state": "supported",
        "scope": "case" if case_block(b) else "source",
        "quote": s,
        "refs": [ref(b, s)],
    }


def missing(q, reason):
    return {"status": "missing", "items": [replay.gap(q, reason)]}


def local_options(packet, source):
    """Select self-contained evidence, without assuming two excerpts refer to the same event."""
    for score, b, s, _ in sorted(replay.candidates(packet), key=lambda x: -x[0]):
        if (
            score >= 2
            and b["file"] == source["file"]
            and case_block(b) == case_block(source)
            and all(t in s for t in conditions(packet["question"]))
        ):
            yield b, s


def joint(q, b, s, parts):
    # Keep the operator and both operands together. Bind the closest line heading only.
    item = supported(q, b, s)
    item["relation"] = "joint_negative"
    item["operands"] = parts
    item["limit"] = "仅否定原句中的合取命题，不能推出各项从未实施或普遍义务。"
    lines = [line for line in b["text"].splitlines() if s in line]
    if len(lines) == 1 and (heading := HEADING.match(lines[0])):
        item["refs"].append(ref(b, heading[0]))
    elif case_block(b):
        return missing(q, "摘录未能在同一段落锁定主体，不能将联合结论归给具体单位。")
    return {"status": "answer", "items": [item]}


def extract(packet):
    q = packet["question"]
    old = contract.verify(packet, replay.extract(packet))
    claims = [i for i in old["items"] if i["state"] == "supported"]
    if not claims:
        return old
    first = claims[0]
    b = next(x for x in packet["top5"] if x["id"] == first["refs"][0]["id"])
    s = first["quote"]
    if (
        TIME.search(q)
        and PRINCIPLE.search(s)
        and not re.search(r"达到.+后|完成后|之前|之后|以内", s)
    ):
        return missing(
            q, "所引材料只给出判断原则，未明确具体触发状态或阈值，无法确定实际时点。"
        )
    parts = topics(q)
    if (
        len(parts) > 1
        and len(parts) == len(claims)
        and all(i["refs"] == first["refs"] for i in claims)
        and (neg := NEG.search(s))
        and all(t in s[neg.end() :].split("，")[0] for t in parts)
    ):
        return joint(q, b, s, parts)
    if len(claims) != 1 or first["scope"] != "case":
        return old
    role = next((group for group in ROLES if any(t in q for t in group)), None)
    if role and re.search(r"改动|变更|更改|调整|修改", q):
        for block, text in local_options(packet, b):
            actor = next((t for t in role if t in text), None)
            if actor and re.search(
                r"改为|变更为|换成|调整为|改成", text.split(actor, 1)[1]
            ):
                # Stop before a separate workmanship defect if the design comparison is explicit.
                end = re.search(
                    r"(?:未按|不符合)[^，。；]{0,12}设计[^，。；]*[，；]", text
                )
                excerpt = (
                    text[: end.end() - 1]
                    if end and actor in text[: end.start()]
                    else text
                )
                item = supported(q, block, excerpt)
                item["actor"] = actor
                item["limit"] = (
                    "只认本段明示的主体与设计变化，不延伸至其他案例或工艺缺陷。"
                )
                return {"status": "answer", "items": [item]}
        return old
    if re.search(r"(如何|怎样|何种方法).*(检测|检查|检验|测试|测定)", q):
        match = next(
            ((x, t) for x, t in local_options(packet, b) if METHOD.search(t)), None
        )
        if match is None:
            return missing(q, "仅有检查或检测义务，缺少明确的方法依据。")
        b, s = match
    if (
        NORM.search(q)
        and len(old["items"]) == 2
        and old["items"][1]["topic"] == NORM.search(q)[0]
    ):
        item = supported(q, b, s)
        item["limit"] = "仅为材料列明的措施，不证明已经实施，也不确认其普遍适用。"
        return {
            "status": "partial",
            "items": [item],
            "reservation": "缺少可确认通用效力的适用规范原件。",
        }
    return old


def code():
    return {**replay.code(), "v3/replay.py": digest(Path(__file__))}


def run(blind, dest):
    require(digest(blind) == BLIND, "frozen developer input only")
    packets = read(blind)
    answers = [extract(p) for p in packets]
    dest.mkdir(parents=True, exist_ok=False)
    raw = dest / "raw.json"
    save(raw, answers)
    sealed = dest / "sealed.json"
    save(
        sealed,
        {
            "blind": BLIND,
            "raw": digest(raw),
            "model": "literal-relations-v3",
            "code": code(),
        },
    )
    print(digest(sealed))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("blind", type=Path)
    parser.add_argument("dest", type=Path)
    run(**vars(parser.parse_args()))
