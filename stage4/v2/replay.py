"""Blind local replay. No access to labels, services or other questions."""

import argparse
import re
from pathlib import Path

from stage4.answer import digest, pairs, read, save
from stage4.v2 import contract
from stage4.v2.contract import (
    ATTRIBUTION,
    DEFINITION,
    GENERAL,
    TABLE_ROW,
    anchored,
    case_block,
    conditions,
    gaps,
    outcome,
    topics,
    verify,
)

HERE = Path(__file__).parent


def candidates(packet):
    q = packet["question"]
    definition = DEFINITION.search(q)
    terms = pairs(q)
    for block in packet["top5"]:
        text = block["text"]
        if definition:
            for entry in re.split(r"(?m)^\d+(?:\.\d+)+[ \t]*$", text):
                if (
                    re.match(re.escape(definition[1]) + r"(?:\s|$)", entry.strip())
                    and "。" in entry
                ):
                    yield 100, block, entry.strip(), []
            continue
        rows = TABLE_ROW.findall(text)
        for row in rows[1:]:
            score = len(terms & pairs(re.sub("<[^>]+>", "", row)))
            yield score, block, row, [rows[0]]
        lines = re.sub(
            r"<table\b.*?</table>", "", text, flags=re.DOTALL | re.IGNORECASE
        ).splitlines()
        for j, line in enumerate(lines):
            heading = next(
                (s for s in reversed(lines[:j]) if s.endswith(("：", ":"))), None
            )
            for sentence in re.findall(r"[^。]+。?", line):
                s = sentence.strip()
                if not s or s.endswith(("：", ":")):
                    continue
                score = len(terms & pairs(s))
                context = []
                if heading and s.startswith(("—", "-", "\\-")):
                    score += len((terms & pairs(heading)) - pairs(s))
                    context = [heading]
                if re.search(r"时机|何时|什么时候", q) and "时机" in s:
                    score += len(terms)
                yield score, block, s, context


def gap(topic, reason, state="missing"):
    return {"topic": topic, "state": state, "reason": reason}


def decide(packet):
    q = packet["question"]
    targets = topics(q) or [q]
    ranked = sorted(candidates(packet), key=lambda x: -x[0])

    def stop(reason, state="missing"):
        return [gap(t, reason, state) for t in targets]

    if re.search(r"(前置|上[一游]道?|前道)工序", q) and not any(
        re.search(r"前置工序|上道工序|前道工序|上一道工序", b["text"])
        for b in packet["top5"]
    ):
        return stop("缺少直接说明工序先后关系的依据，作业条件不能确定前置工序。")
    if (
        re.search(r"(检查|检测|核验)(什么|哪些)[？?]?$", q)
        and len({b["file"] for b in packet["top5"]}) > 1
    ):
        return stop(
            "请补充具体工序、施工对象及适用场景，以区分不同检查范围。", "clarify"
        )
    if not ranked or ranked[0][0] < 2:
        return stop("未找到直接对应所问对象和条件的完整段落。")
    _, block, s, context = ranked[0]
    if any(token not in s for token in conditions(q)):
        return stop("未在同一摘录中核实全部适用条件，请核对原件上下文。")
    case = case_block(block)
    if case and GENERAL.search(q):
        return stop("局部记录不能证明一般规律，缺少适用范围明确的总体或规范依据。")
    if case and ATTRIBUTION.search(q):
        return stop("不能从同类案例或合集文件名确认事件与主体的对应关系。")
    result = []
    for topic in targets:
        if len(targets) > 1 and not anchored(topic, s):
            result.append(gap(topic, f"当前摘录中缺少可单独核对的「{topic}」依据。"))
            continue
        refs = [{"id": block["id"], "quote": v} for v in [s, *context]]
        result.append(
            {
                "topic": topic,
                "state": "supported",
                "scope": "case" if case else "source",
                "quote": s,
                "refs": refs,
            }
        )
    if case:
        for wording, reason in dict(gaps(q, s)).items():
            if wording in targets:
                return stop(reason)
            result.append(gap(wording, reason))
    return result


def extract(packet):
    items = decide(packet)
    return {"items": items, "status": outcome(items)}


def code():
    return {
        p.name: digest(p)
        for p in (Path(__file__), Path(contract.__file__), HERE.parent / "answer.py")
    }


def seal(blind, dest, model=None, responses=None):
    packets = read(blind)
    dest.mkdir(parents=True, exist_ok=False)
    raw = dest / "raw.json"
    if responses is None:
        save(raw, [extract(p) for p in packets])
    else:
        # Collect unmodified per-question JSON objects by original packet digest.
        answers = []
        for i, packet in enumerate(packets, 1):
            single = responses / f"{i:04}.json"
            if read(single) != packet:
                raise ValueError("packet mismatch")
            answers.append(read(responses / (digest(single) + ".answer.json")))
        save(raw, answers)
    verified = [verify(p, a) for p, a in zip(packets, read(raw), strict=True)]
    sealed = dest / "sealed.json"
    save(
        sealed,
        {
            "blind": digest(blind),
            "raw": digest(raw),
            "model": model or "literal-guard-v2",
            "prompt": digest(HERE / "prompt.txt") if responses else None,
            "code": code(),
            "answers": verified,
        },
    )
    print(digest(sealed))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("blind", type=Path)
    parser.add_argument("dest", type=Path)
    parser.add_argument("--model")
    parser.add_argument("--responses", type=Path)
    args = parser.parse_args()
    if bool(args.model) != bool(args.responses):
        parser.error("--model and --responses must be paired")
    seal(**vars(args))
