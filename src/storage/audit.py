from scripts.m7_p0 import anchors
from scripts.m7_repair_eval import probe_field
from scripts.m7_trial import DEFECT

from .compat_legacy import A, B
from .fs_utils import check, digest, lines, rows


def totals(metas):
    pdf = [m for m in metas if m["kind"] == "baseline"]
    docx = [m for m in metas if m["kind"] == "docx"]
    strict = [m for m in metas if m.get("decision") == "pass"]
    partial = [m for m in metas if m["chunks"] and m not in strict]

    def counts(ms):
        return [len(ms), sum(m["selected"] for m in ms), sum(m["chunks"] for m in ms)]

    result = dict(
        pdf=[len(pdf), sum(m["units"] for m in pdf), sum(m["ready"] for m in pdf)],
        docx=[len(docx), sum(m["scope"] for m in docx), *counts(docx)[1:]],
        strict=counts(strict),
        degraded_raw=counts(partial),
        degraded_logical=counts([m for m in partial if m["primary"]]),
    )
    check(
        result
        == dict(
            pdf=[135, 28233, 11978],
            docx=[3, 186, 132, 41],
            strict=[7, 345, 151],
            degraded_raw=[47, 1016, 435],
            degraded_logical=[45, 1013, 432],
        ),
        result,
    )
    return result


def leaks(positions, blocks):
    labels = rows(B / "逐项回归.csv")
    defects = [x for x in labels if x["专项判定"] in DEFECT]
    pending = [x for x in labels if x["专项判定"] == "证据不足"]
    known = {x["编号"] for x in defects}
    check(
        len(labels) == 6322
        and len(defects) == 242
        and len(known) == 34
        and {(x["编号"], x["项号"]) for x in pending}
        == {("39", i) for i in ("12", "57", "92", "203")},
        "labels",
    )
    check(blocks == set("43 92 101 122 145 148".split()), blocks)
    for n in known | blocks | set("3 8 11 41 44 39".split()):
        check(not positions["baseline", n], n, "baseline leak")
    for x in labels:
        n = x["编号"]
        if x["专项判定"] != "版面相符" or x["风险"] != "low":
            check(not (positions["repair", n] & anchors(x["位置"])), n, x["项号"])
    return dict(
        defect_documents=len(known),
        defects=len(defects),
        pending=len(pending),
        blocked=len(blocks),
        cover=5,
        leaks=0,
    )


def bm25(chunks):
    questions = rows(A / "复跑41题.csv")
    check(len(questions) == 41, "questions")
    pool = {(c["number"], u["id"]) for c in chunks for u in c["units"]}
    result = {}
    for field in ("text", "embed_text"):
        probe = probe_field(chunks, field)
        ranks = []
        same = coverage = 0
        for q in questions:
            target = q["来源"], q["目标ID"]
            coverage += target in pool
            hits = probe(q["问题"])
            ranks.append(
                next(
                    (
                        i
                        for i, (_, _, c) in enumerate(hits, 1)
                        if any((c["number"], u["id"]) == target for u in c["units"])
                    ),
                    0,
                )
            )
            same += any(c["number"] == q["来源"] for _, _, c in hits)
        result[field] = dict(
            coverage=coverage,
            top5=sum(bool(x) for x in ranks),
            same=same,
            mrr11=sum(1 / x for x in ranks[-11:] if x) / 11,
        )
    return result


def regression(root, expected):
    indexes = root / "indexes"
    for k, b in expected.items():
        check((indexes / k).read_bytes() == b, k)
    check({p.name for p in indexes.iterdir()} == set(expected), "unexpected indexes")
    registry = lines(indexes / "document_registry.jsonl")
    check(
        {x["number"] for x in registry if x["needs_recheck"]} == {"3", "41", "101"},
        "review drift",
    )
    chunks = lines(indexes / "chunk_manifest.jsonl")
    ontology = lines(indexes / "ontology_manifest.jsonl")
    check(
        len(chunks) == 583 and len({c["chunk_id"] for c in chunks}) == 583,
        "chunk count",
    )
    strict = {
        (c["chunk_id"], u["id"])
        for c in chunks
        if c["tier"] == "strict_pass"
        for u in c["units"]
    }
    check(
        len(ontology) == 313
        and len({x["unit_id"] for x in ontology}) == 313
        and all(
            not x["needs_recheck"]
            and x["source_format"] == "pdf"
            and x["tier"] == "strict_pass"
            and (x["chunk_id"], x["unit_id"]) in strict
            for x in ontology
        ),
        "ontology",
    )
    metrics = bm25(chunks)
    t = metrics["text"]
    return dict(
        index_sha256={k: digest(b) for k, b in expected.items()},
        index_counts={k: len(b.splitlines()) for k, b in expected.items()},
        bm25=metrics,
        bm25_pass=t["coverage"] >= 40
        and t["top5"] >= 38
        and t["same"] >= 39
        and round(t["mrr11"], 3) >= 0.450
        and round(metrics["embed_text"]["mrr11"], 3) >= 0.553,
        ontology_leaks=0,
    )
