"""Prepare blind E4 packets. Run only in the retrieval workspace."""

import argparse
import json
from pathlib import Path

from scripts import stage2_eval as ev
from scripts.stage2_models import Models
from scripts.stage2_tei import request


def require(ok, message):
    if not ok:
        raise ValueError(message)


def frozen(extra):
    if not __debug__:
        raise RuntimeError("Stage 2 requires assertions")
    base = Path("stage3")
    manifest, sources = base / "manifest.csv", base / "sources.csv"
    require(
        ev.digest(manifest)
        == "05ccbc6691af780e89672295c2f1489f6392d412752c22bffe074f2792f6d486",
        "manifest",
    )
    require(
        ev.digest(sources)
        == "2a64a4aa648f88245bfe0ebd1341a576c7cb92edc5b38d2c3b60ddaa95e12ce8",
        "sources",
    )
    chunks = ev.corpus() + json.loads(extra.read_text(encoding="utf8"))
    rows = [
        [
            c["kind"],
            c["n"],
            c["source"],
            c["chunk_id"],
            ev.sha(c["text"]),
            ev.sha(c["rich"]),
            " ".join(u["id"] for u in c["units"]),
        ]
        for c in chunks
    ]
    require(
        len(chunks) == len({c["chunk_id"] for c in chunks}) == 1078
        and sorted(rows) == sorted(list(x.values()) for x in ev.load(manifest)),
        "corpus mismatch",
    )
    loc = {x["块ID"]: x for x in ev.load(sources)}
    for c in chunks:
        s = loc[c["chunk_id"]]
        require(
            (c["name"], c["source"], c["n"]) == (s["文件名"], s["SHA256"], s["编号"]),
            "source mismatch",
        )
    return chunks, loc


def run(extra, dest, questions):
    if questions:
        qs = json.loads(questions.read_text(encoding="utf-8-sig"))
    else:
        file = "原件标注.csv"
        path = ev.OUT / file
        require(
            ev.sha(path.read_text(encoding="utf-8-sig")) == ev.DEV[file], "dev version"
        )
        qs = [q["问题"] for q in ev.load(path)]
        require(len(qs) == 41, "dev count")
    require(
        type(qs) is list and qs and all(isinstance(q, str) and q.strip() for q in qs),
        "expected array of question strings",
    )
    dest.mkdir(parents=True, exist_ok=False)
    cs, loc = frozen(extra)
    ids = [request(op)["model_id"] for op in ("embed", "rerank")]
    require(
        ids == ["/data/BAAI/bge-m3", "/data/BAAI/bge-reranker-v2-m3"],
        "unexpected models",
    )
    model = Models()
    index = {c["chunk_id"]: c for c in cs}
    lexical, dense = ev.lexical(cs, "rich"), model.build(cs)
    packets = []
    for q in qs:
        top = model.rerank(q, ev.rrf(lexical(q), dense(q)), index)
        require(len(set(top)) == 5, "incomplete E4")
        packets.append(
            {
                "question": q,
                "top5": [
                    {
                        "id": i,
                        "file": loc[i]["文件名"],
                        "location": loc[i]["原件位置"],
                        "text": index[i]["text"],
                    }
                    for i in top
                ],
            }
        )
    out = dest / "blind.json"
    out.write_text(json.dumps(packets, ensure_ascii=False), encoding="utf8")
    print(ids, len(qs), ev.digest(out))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("extra", type=Path)
    p.add_argument("dest", type=Path)
    p.add_argument("--questions", type=Path)
    run(**vars(p.parse_args()))
