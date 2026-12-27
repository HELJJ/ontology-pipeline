"""Run in the evaluator workspace only after receipt of an independent seal digest."""

import argparse
import csv
import hashlib
from pathlib import Path

from stage4.answer import digest, read, save, validate


def check(condition, message):
    if not condition:
        raise ValueError(message)


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def verify(directory, receipt, root):
    sealed = directory / "sealed.json"
    check(digest(sealed) == receipt, "seal mismatch")
    run = read(sealed)
    blind, raw = directory / "blind.json", directory / "raw.json"
    check(run["blind"] == digest(blind) and run["raw"] == digest(raw), "inputs")
    check(run["code"] == digest(Path(__file__).with_name("answer.py")), "validator")
    if run["prompt"] is not None:
        check(run["prompt"] == digest(Path(__file__).with_name("prompt.txt")), "prompt")
    manifest = root / "stage3/manifest.csv"
    sources = root / "stage3/sources.csv"
    check(
        digest(manifest)
        == "05ccbc6691af780e89672295c2f1489f6392d412752c22bffe074f2792f6d486",
        "manifest",
    )
    check(
        digest(sources)
        == "2a64a4aa648f88245bfe0ebd1341a576c7cb92edc5b38d2c3b60ddaa95e12ce8",
        "sources",
    )
    locations = {x["块ID"]: x for x in rows(sources)}
    hashes = {x["块ID"]: x["正文SHA256"] for x in rows(manifest)}
    packets = read(blind)
    original = read(raw)
    for p, a in zip(packets, original, strict=True):
        for b in p["top5"]:
            s = locations[b["id"]]
            check(
                (b["file"], b["location"], sha(b["text"]))
                == (s["文件名"], s["原件位置"], hashes[b["id"]]),
                "unverified block",
            )
        validate(p, a)
    check(original == run["answers"], "seal content")
    return packets, original


def sha(s):
    return hashlib.sha256(s.encode()).hexdigest()


def dev(root, packets, answers):
    from scripts.stage2_eval import DEV

    for name in ("原件标注.csv", "证据.csv"):
        check(
            sha((root / "stage1" / name).read_text(encoding="utf-8-sig")) == DEV[name],
            name,
        )
    gold = rows(root / "stage1/原件标注.csv")
    evidence = rows(root / "stage1/证据.csv")
    lookup = {
        u: x["块ID"]
        for x in rows(root / "stage3/manifest.csv")
        for u in x["单元序列"].split()
    }
    history = {
        x["题号"]: x for x in rows(root / "stage3/detail.csv") if x["版本"] == "E4"
    }
    for p, a, g in zip(packets, answers, gold, strict=True):
        check(p["question"] == g["问题"], "dev order")
        qid = g["题号"]
        groups = {}
        for x in evidence:
            if x["题号"] == qid:
                groups.setdefault(x["必需组"], set()).add(lookup.get(x["评测ID"]))
        check(groups and all(group - {None} for group in groups.values()), "evidence")
        top = [b["id"] for b in p["top5"]]
        cited = {r["id"] for c in a["claims"] for r in c["refs"]}
        full = all(group.intersection(top) for group in groups.values())
        expected = {
            "待审·场景未限定": "clarify",
            "未找到·仅有条件": "missing",
            "未找到·仅有个案": "missing",
        }.get(g["状态"], "answer" if full else "missing")
        yield {
            "id": qid,
            "expected": expected,
            "status": a["status"],
            "label": g["状态"],
            "replay": top == [v.split("/")[-1] for v in history[qid]["Top5"].split()],
            "top_full": full,
            "cited_full": all(group & cited for group in groups.values()),
            "literal_match": expected == "answer"
            and any(g["答案"] in c["claim"] for c in a["claims"]),
        }


def template(expected):
    return [
        {
            "expected": e,
            "fact": None,
            "complete": None,
            "trace": None,
            "reason": None,
            "note": "",
        }
        for e in expected
    ]


def summary(answers, judgments):
    metrics = {
        k: {"passed": 0, "pending": 0, "total": 0}
        for k in (
            "fact",
            "complete",
            "trace",
            "abstain",
            "missing",
            "clarify",
            "proper_reason",
            "false_refusal",
            "end_to_end",
        )
    }

    def add(key, score):
        m = metrics[key]
        m["total"] += 1
        m["pending"] += score is None
        m["passed"] += score is True

    for a, j in zip(answers, judgments, strict=True):
        e = j["expected"]
        check(e in ("answer", "missing", "clarify"), "expected")
        for k in ("fact", "complete", "trace", "reason"):
            check(j[k] is None or type(j[k]) is bool, k)
        responded = a["status"] == "answer"
        if responded:
            add("fact", j["fact"])
            add("trace", j["trace"])
        if e == "answer":
            add("false_refusal", not responded)
            add("complete", responded and j["complete"])
            scores = [responded, j["fact"], j["trace"], j["complete"]]
            add(
                "end_to_end",
                False if False in scores else None if None in scores else True,
            )
        else:
            add("abstain", not responded)
            add(e, a["status"] == e)
            add("proper_reason", a["status"] == e and j["reason"])
    return metrics


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("receipt")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--dev", action="store_true")
    group.add_argument("--key", type=Path)
    parser.add_argument("--review", type=Path)
    args = parser.parse_args()
    d = args.directory
    root = Path.cwd()
    packets, answers = verify(d, args.receipt, root)
    if args.dev:
        detail = list(dev(root, packets, answers))
        expected = [x["expected"] for x in detail]
        if not args.review:
            save(d / "detail.json", detail)
    else:
        key = read(args.key)
        check(
            [x["question"] for x in key] == [p["question"] for p in packets],
            "key order",
        )
        expected = [x["expected"] for x in key]
    form = {"receipt": args.receipt, "rows": template(expected)}
    for i, (item, packet) in enumerate(zip(form["rows"], packets, strict=True), 1):
        item.update(index=i, question_sha256=sha(packet["question"]))
    if args.review:
        filled = read(args.review)
        check(
            filled["receipt"] == args.receipt
            and all(
                x[k] == y[k]
                for x, y in zip(filled["rows"], form["rows"], strict=True)
                for k in ("expected", "index", "question_sha256")
            ),
            "review mismatch",
        )
        form = filled
    result = summary(answers, form["rows"])
    if not args.review:
        save(d / "review.json", form)
    print(result)
    save(
        d / ("reviewed.json" if args.review else "summary.json"),
        {"receipt": args.receipt, "metrics": result},
    )


if __name__ == "__main__":
    main()
