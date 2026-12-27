"""Offline 41-question dev benchmark, with opt-in model calls."""

import argparse
import csv
import math
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean, median
from time import perf_counter

from scripts.stage1_eval import positions, rank
from scripts.stage2_corpus import LIB, OUT, B, bm, corpus, digest, load, repair, sha

DEST = Path("stage2")
DEV = {
    "原件标注.csv": "ca35ef88c5f449aca3de366b8fa2c7a4ef1411bb973c2fbcc2da94a0efb9a6d9",
    "证据.csv": "3545a406e1cc95065be1b6dc49c35af320e1347cbe04c803fb78702a017e4b8a",
    "逐题.csv": "1ad689177dd0ddde9016408297548319d4f525052b36b8fd31c60cb043b08a3c",
}


def save(name, header, rows):
    with (DEST / (name + ".csv")).open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(header.split())
        w.writerows(rows)


def lexical(cs, field):
    ts = [bm.grams(c[field]) for c in cs]
    avg = mean(t.total() for t in ts)
    df = Counter(w for t in ts for w in t)

    def search(q):
        query = bm.grams(q)
        hits = []
        for c, t in zip(cs, ts, strict=True):
            k = 1.2 * (0.25 + 0.75 * t.total() / avg)
            score = sum(
                math.log(1 + (len(cs) - df[w] + 0.5) / (df[w] + 0.5))
                * t[w]
                * 2.2
                / (t[w] + k)
                for w in query
                if t[w]
            )
            if score > 0:
                hits.append((score, c["chunk_id"]))
        return [i for _, i in sorted(hits, reverse=True)]

    return search


def rrf(*branches):
    scores = Counter()
    for ids in branches:
        for j, i in enumerate(ids[:20], 1):
            scores[i] += 1 / (60 + j)
    return sorted(scores, key=lambda i: (scores[i], i), reverse=True)[:20]


def measured(fn, *args):
    t = perf_counter()
    result = fn(*args)
    return result, (perf_counter() - t) * 1000


def questions(cs):
    ev = defaultdict(lambda: defaultdict(dict))
    lookup = {u["id"]: (c, u) for c in cs for u in c["units"]}
    audit = []
    for x in load(OUT / "证据.csv"):
        i = x["评测ID"]
        if i in lookup:
            c, u = lookup[i]
            assert (c["source"], c["n"], u["order"]) == (
                x["SHA256"],
                x["编号"],
                int(x["顺序"]),
            )
        if x["编号"].startswith("docx"):
            source = LIB / x["文件名"]
            assert digest(source) == x["SHA256"]
            u = next(
                u
                for u in repair.read(B / "docx" / x["编号"] / "semantic_units.json")[
                    "units"
                ]
                if u["order"] == int(x["顺序"])
            )
            k = u["sources"][0]["evidence"]["block_idx"]
            assert x["页块或段"] == "OOXML段(0起)" + str(k)
            assert repair.ooxml_paragraphs(source)[k].strip() == u["text"].strip()
        else:
            assert i in lookup and positions(u) == x["页块或段"]
        audit.append(
            [
                x["题号"],
                x["编号"],
                x["必需组"],
                x["顺序"],
                x["页块或段"],
                x["表条"],
                sha(u["text"]),
                lookup[i][0]["chunk_id"] if i in lookup else "隔离",
            ]
        )
        ev[x["题号"]][int(x["必需组"])][x["顺序"]] = i
    save("audit", "题号 编号 组 顺序 位置 表条 证据文本SHA256 块ID", audit)
    qs = load(OUT / "原件标注.csv")
    assert len(ev) == len(qs) == len({q["问题"] for q in qs}) == 41
    for q in qs:
        parts = q["顺序"].split("+")
        groups = ev[q["题号"]]
        assert [set(p.split("|")) for p in parts] == [
            set(groups[k]) for k in sorted(groups)
        ]
        gold = [set(g.values()) for g in groups.values()]
        assert all(g & lookup.keys() for g in gold)
        yield q, gold


def summary(rows):
    return [
        len(rows),
        sum(bool(x[0]) for x in rows),
        sum(bool(x[1]) for x in rows),
        *[round(mean(1 / x[k] if x[k] else 0 for x in rows), 6) for k in (0, 1)],
        round(mean(x[2] for x in rows), 6),
    ]


def save_details(details):
    save(
        "detail",
        "版本 题号 状态 首证 全证 完整率 相关首证 相关全证 相关完整率 相关返回首20内首证 ms Top5 后15 RR5 全证RR5",
        (
            [*row, *(round(1 / int(k), 9) if int(k) else 0 for k in row[3:5])]
            for row in details
        ),
    )


def run(models=None):
    if not __debug__:
        raise RuntimeError("Enable checks")
    for file, expected in DEV.items():
        assert sha((OUT / file).read_text(encoding="utf-8-sig")) == expected, file
    cs = corpus()
    save(
        "sources",
        "块ID 编号 文件名 SHA256 原件位置",
        (
            [
                c["chunk_id"],
                c["n"],
                c["name"],
                c["source"],
                " / ".join(
                    positions(u)
                    if c["n"].isdigit()
                    else "OOXML段(0起)" + str(u["sources"][0]["evidence"]["block_idx"])
                    for u in c["units"]
                ),
            ]
            for c in cs
        ),
    )
    index = {c["chunk_id"]: c for c in cs}
    save(
        "manifest",
        "来源 编号 SHA256 块ID 正文SHA256 E1SHA256 单元序列",
        (
            [
                c["kind"],
                c["n"],
                c["source"],
                i,
                sha(c["text"]),
                sha(c["rich"]),
                " ".join(u["id"] for u in c["units"]),
            ]
            for i, c in sorted(index.items())
        ),
    )
    assert (
        digest(DEST / "manifest.csv")
        == "69572cf80f3b38ca2d5f3af786d251edc6172d289f9b981d66acfbd847b41f49"
    )
    methods = [lexical(cs, f) for f in ("text", "rich")]
    baseline = {x["题号"]: x for x in load(OUT / "逐题.csv")}
    results = defaultdict(list)
    details = []
    if models:
        dense, ms = measured(models.build, cs)
        print("Index ms", ms)
    for q, groups in questions(cs):
        key = q["题号"]
        query = q["问题"]
        runs = [measured(search, query) for search in methods]
        if models:
            runs.append(measured(dense, query))
            pool, t = measured(rrf, runs[1][0], runs[2][0])
            runs.append((pool, t + runs[1][1] + runs[2][1]))
            final, t = measured(models.rerank, query, pool, index)
            runs.append((final, t + runs[3][1]))
        for j, (hits, ms) in enumerate(runs):
            name = f"E{j}"
            top = [index[i] for i in hits[:5]]
            labels = " ".join(c["n"] + "/" + c["chunk_id"] for c in top)
            f, a, k = rank(groups, top)
            raw = (f, a, k / len(groups))
            if j == 0:
                assert labels == baseline[key]["整合Top5"], key
            valid = q["状态"] in ("初稿", "原件核验")
            score = raw if valid else (0, 0, 0)
            results[name].append((score, ms, raw, valid))
            pos = next(
                (
                    r
                    for r, i in enumerate(hits[:20], 1)
                    if any(u["id"] in g for u in index[i]["units"] for g in groups)
                ),
                0,
            )
            details.append(
                [
                    name,
                    key,
                    q["状态"],
                    *score,
                    *raw,
                    pos,
                    round(ms, 4),
                    labels,
                    " ".join(hits[5:20]),
                ]
            )
    rows = []
    for name, data in results.items():
        times = sorted(x[1] for x in data)
        for label, subset in [
            ("主", [x[0] for x in data]),
            ("可判", [x[0] for x in data if x[3]]),
            ("相关段", [x[2] for x in data]),
        ]:
            rows.append(
                [
                    name,
                    label,
                    *summary(subset),
                    round(median(times), 4),
                    round(times[math.ceil(0.95 * len(times)) - 1], 4),
                ]
            )
            print(rows[-1])
    assert rows[0][2:6] == [41, 36, 36, 0.697967]
    save_details(details)
    save(
        "metrics",
        "版本 口径 题数 首证命中 全证命中 MRR5 全证MRR5 完整率 全41P50ms 全41P95ms",
        rows,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--models", action="store_true")
    args = parser.parse_args()
    DEST = B / ("stage2-models" if args.models else "stage2-lexical")
    DEST.mkdir(parents=True, exist_ok=True)
    print("Output", DEST)
    if args.models:
        from scripts.stage2_models import Models

        run(Models())
    else:
        run()
