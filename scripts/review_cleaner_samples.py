"""Offline M5 block review over real MinerU benchmark packages, including Office."""

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path
from zipfile import ZipFile

from src.common.schemas import Block, Evidence
from src.step1_ingest.parsers.pdf.normalizer import _fragments, _verified_read
from src.step1_ingest.processing.cleaner_v2 import review_block
from src.step1_ingest.processing.text_cleaner import _labels


def blocks(folder, source):
    archive = folder / "result.zip"
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    with ZipFile(archive) as z:
        middle, rendered = [
            json.loads(_verified_read(folder, z, name))
            for name in ("middle_json.json", "structured_content.json")
        ]
    for mp, sp in zip(middle["pages"], rendered["pages"], strict=True):
        if mp["page_idx"] != sp["page_idx"]:
            raise ValueError("page mismatch")
        for j, (m, s) in enumerate(
            zip(mp.get("blocks", []), sp["blocks"], strict=True)
        ):
            if any(m.get(k) != s.get(k) for k in ("type", "bbox")):
                raise ValueError("block mismatch")
            ev = Evidence(
                document_sha256=source,
                result_sha256=digest,
                page_idx=mp["page_idx"],
                block_idx=j,
                index=m.get("index"),
                bbox=m.get("bbox"),
            )
            formulas = []
            if m["type"] == "equation" and isinstance(m["content"], str):
                if m["content"] != s["content"]:
                    raise ValueError("display formula mismatch")
                fragments = []
            else:
                fragments = _fragments(m["content"], ev, formulas)
            # Office lacks page geometry. Keep original nullable evidence and
            # project only fields available in the common block schema.
            yield Block(
                evidence=ev,
                fragments=fragments,
                formulas=formulas,
                **{k: v for k, v in s.items() if k in Block.model_fields},
            )


def samples(benchmark, seen):
    inventory = json.loads((benchmark / "inventory.json").read_bytes())
    sources = {f["name"]: f["sha256"] for f in inventory["files"]}
    seen = set(seen)
    for folder in sorted((benchmark / "runs").glob("*/mineru")):
        meta = json.loads((folder / "meta.json").read_bytes())
        source = sources[meta["file_name"]]
        if source in seen or meta["status"] != "success":
            continue
        seen.add(source)
        yield meta["sample_id"], blocks(folder, source)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("benchmark", type=Path)
    parser.add_argument("m3", type=Path)
    args = parser.parse_args()
    seen = {p.parent.parent.name for p in args.m3.glob("*/normalized/document.json")}
    for name, items in samples(args.benchmark, seen):
        counts = Counter()
        for b in items:
            e = review_block(b, (b.type, None, {}), _labels(b))
            counts["blocks"] += 1
            counts["formulas"] += len(b.formulas)
            counts["root_equations"] += int(b.type == "equation")
            counts["suggestions"] += len(e["suggestions"])
            counts.update(c["rule"] for c in e["normalized_changes"])
            if e["fallback"]:
                counts[e["fallback"]] += 1
            if e["fallback"]:
                print(b.evidence.page_idx, b.evidence.block_idx, e["fallback"])
            for c in e["normalized_changes"]:
                a, z = c["start"], c["result_start"]
                print(
                    b.evidence.page_idx,
                    b.evidence.block_idx,
                    c["rule"],
                    repr(b.content[max(0, a - 12) : a + 12]),
                    repr(e["normalized_content"][max(0, z - 12) : z + 12]),
                )
        print(name, dict(counts))


if __name__ == "__main__":
    main()
