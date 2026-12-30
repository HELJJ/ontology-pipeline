"""Verify only expected per-question deltas against the pinned pre-fix guide."""

import sys
from hashlib import sha256
from pathlib import Path

from scripts.guide_rebind import lines, read, require, table

PRE = Path("/root/guide-rebind.fcyXwefW/frozen")
GROUPS = {
    "原待专家": {29, 65},
    "联动保护": {21, 55},
    "比较对象或等级": {9, 76, 196},
    "否定及方向分词": {31, 35, 68, 114, 141, 150, 154, 159, 174, 177},
    "拆分指标": {74, 90, 189},
    "端点待判": {95, 137, 145},
    "拆分并复核读法": {172, 176, 183},
}


def audit(out):
    for root in (PRE, out):
        require(
            sha256((root / "candidate.json").read_bytes()).hexdigest()
            == "0931a402f7937d3556fabf3ce17521599e260f291889d09a871e14c158173de8",
            "dictionary drift",
        )
    for name in (
        "ledger.json",
        "review.json",
        "registry.json",
        "逐键.csv",
        "未绑定.csv",
        "集外待核.csv",
    ):
        require((PRE / name).read_bytes() == (out / name).read_bytes(), name)

    def batch(root):
        folder = root / "isolated"
        manifest = folder / "o3_manifest.json"
        if root == PRE:
            require(
                sha256(manifest.read_bytes()).hexdigest()
                == "0246d0962a9e21d50a530bb1c3b562822a0edc087622fcb2f2d03190671b95c0",
                "pre-fix pin",
            )
        for name, h in read(manifest)["files"].items():
            require(sha256((folder / name).read_bytes()).hexdigest() == h, name)
        return lines(folder / "isolated_candidates.jsonl")

    before, after = batch(PRE), batch(out)
    require(len(before) == 136, "batch length")
    changes = []
    expected = {
        26: (-10, 10),
        30: (-10, 10),
        31: (-5, 5),
        32: (-20, 20),
        61: (-15, 15),
        73: (-5, 10),
        74: (-15, 15),
        83: (-10, 10),
    }
    for i, (a, b) in enumerate(zip(before, after, strict=True), 1):
        if i not in expected and i != 60:
            require(a == b, "unexpected delta")
            reason = "无变化"
        else:
            require(
                a == {**b, "issues": a["issues"], "normalized_quantity": None},
                "unexpected field",
            )
            require(
                "unknown_quantity_rule" in a["issues"]
                and set(b["issues"])
                == (set(a["issues"]) - {"unknown_quantity_rule"})
                | ({"wrong arity"} if i == 60 else set()),
                "gate drift",
            )
            q = b["normalized_quantity"]
            if i == 60:
                require(q is None, "two operands")
                reason = "仍阻断，双尺寸不能按单值处理"
            else:
                lo, hi = expected[i]
                require(
                    q
                    == {
                        "dimension": "length",
                        "lower": str(lo),
                        "upper": str(hi),
                        "include_lower": True,
                        "include_upper": True,
                        "tolerance": True,
                    },
                    "unexpected tolerance",
                )
                reason = "消除单位冲突"
        changes.append(
            {
                "题号": i,
                "结果": reason,
                "题目": a["question"],
                "答案": a["expected_answer"],
                "引文": a["quotes"],
                "修前量值": a["normalized_quantity"],
                "修后量值": b["normalized_quantity"],
                "修前阻断": a["issues"],
                "修后阻断": b["issues"],
                "题ID": b["cq_id"],
            }
        )
    table(out / "单位复验.csv", changes)
    groups = {n: g for g, ids in GROUPS.items() for n in ids}
    held = [x for x in read(out / "ledger.json") if x["落地"] == "暂扣"]
    require(len(held) == len(groups) == 26, "holds")
    table(out / "暂扣分类.csv", [{"分类": groups[x["序号"]], **x} for x in held])


if __name__ == "__main__":
    audit(Path(sys.argv[1]))
