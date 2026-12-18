"""Offline audit of the real benchmark outputs. Never contacts parser services."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.benchmark.adapters.base import compute_sha256
from src.benchmark.evaluator import evaluate_benchmark_run, load_engine_text


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def audit(out):
    inventory = read(out / "inventory.json")
    corpus = Path(inventory["summary"]["corpus_root"])
    by_name = {f["rel_path"]: f for f in inventory["files"]}
    actual = {
        p.relative_to(corpus).as_posix(): compute_sha256(p)
        for p in corpus.rglob("*")
        if p.is_file()
    }
    expected = {Path(k).as_posix(): v["sha256"] for k, v in by_name.items()}
    if actual != expected:
        raise ValueError("Inventory does not match current corpus")
    samples = read(out / "sample_manifest.json")
    runs = out / "runs"
    metrics = evaluate_benchmark_run(samples, corpus, runs)
    rows = []
    for s in samples:
        sid = s["id"]
        doc = by_name[s["file_name"]]
        for engine in ("mineru", "docling", "deepdoc", "native_office"):
            dest = runs / sid / engine
            meta = read(dest / "meta.json")
            if (
                meta["sample_id"] != sid
                or meta["engine"] != engine
                or meta["file_name"] != doc["name"]
            ):
                raise ValueError(dest)
            if meta["status"] == "success":
                if meta["extra"]["sha256"] != doc["sha256"]:
                    raise ValueError(f"Digest mismatch {dest}")
                if (
                    meta["reused_cache"]
                    and read(dest / "record.json")["sha256"] != doc["sha256"]
                ):
                    raise ValueError(f"Cache mismatch {dest}")
                for key, path in meta["artifacts"].items():
                    if (
                        Path(path).resolve() != (dest / key).resolve()
                        or not Path(path).is_file()
                    ):
                        raise ValueError(path)
                text = load_engine_text(meta)
                if (
                    len(text) != meta["char_count"]
                    or len("".join(text.split())) != meta["non_ws_char_count"]
                ):
                    raise ValueError(f"Length mismatch {dest}")
                meta["text_sha256"] = hashlib.sha256(text.encode()).hexdigest()
                if (
                    engine == "docling"
                    and read(dest / "output.json")
                    != read(dest / "response.json")["document"]["json_content"]
                ):
                    raise ValueError(f"JSON mismatch {dest}")
                if engine == "deepdoc":
                    meta["nonempty_tables"] = sum(
                        bool(item) for item in read(dest / "response.json")["tables"]
                    )
                n = doc["details"].get("page_count")
                meta["seconds_per_page"] = (
                    round(meta["elapsed_seconds"] / n, 4) if n else None
                )
            meta["metrics"] = metrics["samples"][sid]["engines"][engine]
            rows.append(meta)
    return {
        "inventory": inventory,
        "samples": samples,
        "health": read(out / "health.json"),
        "runs": rows,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, default=ROOT / "data" / "benchmark")
    out = parser.parse_args().out_dir
    result = audit(out)
    (out / "audit.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf8"
    )
    print(
        "Verified",
        len(result["inventory"]["files"]),
        "originals and",
        len(result["runs"]),
        "results",
    )
