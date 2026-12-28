"""Read-only verification of a manual review. Never scores unseen answers."""

import csv
import hashlib
import io
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
RECEIPTS = (
    "ad7c23b8309c2c58f823faa0c352c92fc64c59d5adcaa80ff897c0ea31d48c2c",
    "e11cb566fc421cf5c5b2bbdaa3d5c8ed4a6a070fde63c055e4e93564883a59de",
)
BLIND = "b4331a6d19b6bcbe07c8791e62d6d610231282acffe67bb34e959a87a6b99d96"
KEY = "7708872c03885368d307dbad4c8eaeae52fb2a6e118b894cc7a82332f5ef3cb3"
SIX = {"09", "14", "15", "28", "30", "41"}
# Manual observations, in rubric.required order, followed by exclusion flag.
OBSERVED = {
    "09": [("10", True), ("01", True)],
    "14": [("11", False), ("11", False)],
    "15": [("011", False), ("111", False)],
    "28": [("111", False), ("111", False)],
    "30": [("10", True), ("11", False)],
    "41": [("10", True), ("11", False)],
}


def satisfies(rule, flags, excluded):
    required = rule["required"]
    require(
        required and len(flags) == len(required) and set(flags) <= {"0", "1"},
        "observations",
    )
    return excluded is False and "0" not in flags


STOP = {"08": "clarify", "09": "missing", "12": "missing", "25": "missing"}
# Preserve the original completeness threshold outside the six rulings.
GAPS = {
    "10": "缺总体承载与安全储备",
    "23": "缺总体承载与安全储备",
    "11": "缺就位检查及工法",
}


def require(ok, label):
    if not ok:
        raise ValueError(label)


def read(path, digest):
    data = path.read_bytes()
    require(hashlib.sha256(data).hexdigest() == digest, path.name)
    return json.loads(data)


def papers(root):
    blind = read(root / "check/blind.json", BLIND)
    key = read(root / "check/key.json", KEY)
    versions = []
    for folder, receipt in zip(("v2b", "v3"), RECEIPTS):
        seal = read(root / folder / "sealed.json", receipt)
        require(seal["blind"] == BLIND, folder)
        raw = read(root / folder / "raw.json", seal["raw"])
        answers = seal["answers"] if folder == "v2b" else raw
        require(len(answers) == len(blind) == len(key) == 41, folder)
        versions.append(answers)
    return blind, key, *versions


def references(answer, blocks):
    ranks = []
    for item in answer["items"]:
        if item["state"] != "supported":
            continue
        require(item["quote"] == item["refs"][0]["quote"], "main quote")
        for ref in item["refs"]:
            hits = [
                i
                for i, block in enumerate(blocks, 1)
                if all(block[k] == ref[k] for k in ("file", "id", "location"))
                and ref["quote"]
                and ref["quote"] in block["text"]
            ]
            require(len(hits) == 1, "citation")
            ranks.extend(hits)
    return "/".join(map(str, ranks)) or "-"


def decisions():
    rules = json.loads((HERE / "rubric.json").read_text("utf8"))
    require(rules["version"] == "dev41-r1" and set(rules["rules"]) == SIX, "rubric")
    lines = (HERE / "assessment.tsv").read_text("utf8").splitlines()
    rows = list(csv.reader(lines[1:], delimiter="\t"))
    require([x[0] for x in rows] == [f"{i:02}" for i in range(1, 42)], "order")
    for row in rows:
        require(len(row) == 6 and all(row), "incomplete review")
    return rows, rules["rules"]


def render(root):
    rows, rules = decisions()
    blind, key, v2, v3 = papers(root)
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    fields = ["状态", "引用排名", "支持", "原组齐", "旧严格内容", "R1内容", "R1达标"]
    writer.writerow(
        ["序号", "冻结类别", "R1目标", "封存对象变化"]
        + [v + f for v in ("v2", "v3") for f in fields]
        + ["终判说明"]
    )
    for row, question, gold, a, b in zip(rows, blind, key, v2, v3, strict=True):
        n = row[0]
        expected = STOP.get(n, "answer")
        require(gold == {"question": question["question"], "expected": expected}, n)
        require(len(question["top5"]) == 5 and (a != b) == (n in SIX), n)
        target = (
            rules[n]["target"]
            if n in rules
            else {"clarify": "澄清", "missing": "拒答", "answer": "完整"}[expected]
        )
        out = [n, expected, target, "是" if a != b else "否"]
        for idx, ans in enumerate((a, b)):
            support, initial = row[1 + idx * 2 : 3 + idx * 2]
            ranks = references(ans, question["top5"])
            require((support == "无断言") == (ranks == "-"), n)
            final = "部分" if n in GAPS else initial
            # Historical conservative reading excludes local measures and joint-only evidence.
            old = final
            if n == "09":
                old = "漏拒" if idx == 0 else "拒答"
            elif n in {"14", "28"} or (n == "30" and idx == 1):
                old = "仅局部"
            elif n == "41":
                old = "仅联合"
            groups = (
                "-"
                if n in STOP
                else int(n not in GAPS and not (n == "15" and idx == 0))
            )
            passed = final == target and (
                support == "是"
                if target in {"完整", "部分"}
                else ans["status"] == expected
            )
            if n in rules:
                require(passed == satisfies(rules[n], *OBSERVED[n][idx]), n)
            out.extend([ans["status"], ranks, support, groups, old, final, int(passed)])
        writer.writerow(out + [row[-1] + ("，" + GAPS[n] if n in GAPS else "")])
    return buf.getvalue()


if __name__ == "__main__":
    content = render(Path(sys.argv[1]))
    require(content == (HERE / "scores.csv").read_text("utf8"), "scores.csv")
    print("dev41-r1 OK")
