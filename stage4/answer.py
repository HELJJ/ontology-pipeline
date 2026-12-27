"""Standalone offline answer handling. Only stdlib and blind inputs."""

import argparse
import hashlib
import json
import re
from pathlib import Path


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def save(path, data):
    with path.open("x", encoding="utf8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def pairs(s):
    s = re.sub(r"\W", "", s)
    return {s[i : i + 2] for i in range(len(s) - 1)}


def extract(packet):
    """Smoke baseline. Select one literal excerpt, never synthesize."""
    q = packet["question"]
    terms = pairs(q)
    best = 0
    choice = None
    for block in packet["top5"]:
        for line in block["text"].splitlines():
            for s in re.findall(r"[^。]+。?", line):
                s = s.strip()
                if not s:
                    continue
                score = len(terms & pairs(s))
                if score > best:
                    best = score
                    choice = {"claim": s, "refs": [{"id": block["id"], "quote": s}]}
    if best < 2:
        return {
            "status": "missing",
            "claims": [],
            "reason": f"未定位到足以回答「{q}」的直接原文。",
        }
    return {"status": "answer", "claims": [choice], "reason": ""}


def nonempty(s):
    return isinstance(s, str) and s.strip()


def validate(packet, answer):
    blocks = {b["id"]: b for b in packet["top5"]}
    if len(blocks) != 5 or len(packet["top5"]) != 5:
        raise ValueError("Top5")
    if (
        set(answer) != {"status", "claims", "reason"}
        or type(answer["claims"]) is not list
    ):
        raise ValueError("answer schema")
    if answer["status"] in ("missing", "clarify"):
        if answer["claims"] or not nonempty(answer["reason"]):
            raise ValueError("abstention")
        return
    if answer["status"] != "answer" or not answer["claims"] or answer["reason"] != "":
        raise ValueError("status")
    for c in answer["claims"]:
        if (
            set(c) != {"claim", "refs"}
            or not nonempty(c["claim"])
            or type(c["refs"]) is not list
            or not c["refs"]
        ):
            raise ValueError("claim")
        for r in c["refs"]:
            if (
                set(r) != {"id", "quote"}
                or r["id"] not in blocks
                or not nonempty(r["quote"])
            ):
                raise ValueError("reference")
            b = blocks[r["id"]]
            if r["quote"] not in b["text"]:
                raise ValueError("nonliteral quote")
            r.update(file=b["file"], location=b["location"])


def seal(blind, raw, output, model, prompt):
    packets, answers = read(blind), read(raw)
    if type(answers) is not list or not packets or not nonempty(model):
        raise ValueError("empty run")
    for i, (p, a) in enumerate(zip(packets, answers, strict=True), 1):
        try:
            validate(p, a)
        except (TypeError, KeyError, ValueError) as exc:
            raise ValueError(f"invalid row {i}: {exc}") from exc
    save(
        output,
        {
            "blind": digest(blind),
            "raw": digest(raw),
            "model": model,
            "prompt": digest(prompt) if prompt else None,
            "code": digest(Path(__file__)),
            "answers": answers,
        },
    )
    print(digest(output))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("blind", type=Path)
    parser.add_argument("raw", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--model")
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--prompt", type=Path)
    a = parser.parse_args()
    if a.model and a.prompt and not a.smoke:
        seal(a.blind, a.raw, a.output, a.model, a.prompt)
    elif a.smoke and not a.model and not a.prompt:
        save(a.raw, [extract(p) for p in read(a.blind)])
        seal(a.blind, a.raw, a.output, "literal-bigram-v1", None)
    else:
        parser.error("provide both model and prompt or opt in to --smoke")
