import csv
import json
from pathlib import Path

manifest = Path("data/m7-batch1/逐篇门禁.csv")
if not manifest.exists():
    manifest = Path("data/m7-batch2/基线索引.csv")
with manifest.open(encoding="utf-8-sig") as source:
    rows = list(csv.DictReader(source))


def read(p):
    return json.loads(Path(p).read_text(encoding="utf8"))


def gate(r):
    folder = Path("data/m7-audit/final")
    if not folder.exists():
        folder = Path("data/m7-batch2-sandbox/replay")
    return read(folder / (r["编号"] + ".json"))["gate"]


def units(r):
    return read(Path(r["归档根"]) / "v2/m6" / r["SHA256"] / "semantic_units.json")[
        "units"
    ]


def inventory(r, g, us):
    scope = set(g["purposes"]["rag"]["scope"])
    bad = set()
    items = []
    for i in g["purposes"]["rag"]["groups"]:
        a = g["groups"][i]
        pages = {l["page_idx"] + 1 for l in a["locations"]}
        ids = set(a["unit_ids"]) & scope
        extent = (
            "组"
            if a["family"] in ("boundary", "unresolved_boundary") or len(ids) > 1
            else "单元"
        )
        if not ids:
            extent = "页" if pages else "无法定位"
            ids = (
                {
                    u["id"]
                    for u in us
                    if u["id"] in scope
                    and any(s["physical_page"] in pages for s in u["sources"])
                }
                if pages
                else scope
            )
        if a["family"] in ("reading_order", "identity"):
            extent = "全文"
            ids = scope
        bad.update(ids)
        items.append(
            (
                r["编号"],
                i,
                a["family"],
                extent,
                " ".join(map(str, sorted(pages))),
                len(ids),
            )
        )
    return (
        items,
        len(scope),
        sum(u["id"] in scope - bad and u["status"] == "ready" for u in us),
    )


def save(name, fields, values):
    with (Path("data/m7-batch2") / (name + ".csv")).open(
        "w", encoding="utf-8-sig", newline=""
    ) as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(fields.split())
        w.writerows(values)


if __name__ == "__main__":
    groups = []
    docs = []
    for r in rows:
        if r["最终"] != "review":
            continue
        items, n, k = inventory(r, gate(r), units(r))
        groups.extend(items)
        docs.append(
            [
                r["编号"],
                r["最终理由"],
                n,
                k,
                *[
                    sum(t[3] == label for t in items)
                    for label in ("单元", "组", "页", "全文", "无法定位")
                ],
            ]
        )
    save("初盘", "编号 原因 范围 初估 单元风险组 关联组 页 全文 无法定位", docs)
    save("初盘组", "编号 组号 规则 影响范围 物理页 直接影响单元", groups)
