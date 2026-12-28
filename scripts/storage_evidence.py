"""Read-only comparison of the retained trial with the isolated repair."""

import json
from collections import Counter

from src.storage.fs_utils import (
    BACKUP,
    LEGACY,
    LOCK,
    ROOT,
    check,
    digest,
    encode,
    lines,
    read,
    sha,
)
from src.storage.heads import replay
from src.storage.publication import snapshot


def compare(before, after):
    count = 0
    for src in before.rglob("*"):
        if src.is_file():
            dst = after / src.relative_to(before)
            check(
                dst.is_file()
                and not dst.samefile(src)
                and not dst.is_symlink()
                and dst.stat().st_nlink == 1
                and sha(src) == sha(dst),
                "trial difference",
                src,
            )
            count += 1
    return count


def evidence():
    source = LEGACY.parent
    result = {
        "original_trial_files": compare(source / "ontology-data", ROOT),
        "original_backup_files": compare(source / "backups/storage-phase01", BACKUP),
    }
    runs = {}
    for p in ROOT.glob("docs/*/runs/*/run.json"):
        meta = read(p)
        archive = LEGACY / meta["copies"]["parsed/_archive/record.json"]
        runs[meta["source_sha256"], meta["result_sha256"]] = meta, archive.parent
    states = replay(read(ROOT / "ledger.json"), runs)
    result["verified_heads"] = {}
    for key, state in states.items():
        meta, _ = runs[tuple(key.split(":"))]
        sm = state["summary"]
        waiver = sm["waiver"] or {}
        result["verified_heads"][meta["number"]] = {
            "state_sha256": digest(encode(state)),
            "version": sm["version"],
            "gate_version": sm["gate_version"],
            "quality": sm["quality"],
            "review": sm["review"],
            "issues": len(state["issues"]),
            "printed": len(state["printed"]),
            "overlay": len(state["overlay"]),
            "waiver": {k: len(v) for k, v in waiver.get("released", {}).items()},
        }
    data = snapshot(ROOT)
    result["generation"] = read(ROOT / "publication.json")
    result["rows"] = {k: len(b.splitlines()) for k, b in data.items()}
    result["tiers"] = Counter(
        json.loads(row)["tier"] for row in data["chunk_manifest.jsonl"].splitlines()
    )
    result["needs_recheck"] = sorted(
        row["number"]
        for row in lines(ROOT / "indexes/document_registry.jsonl")
        if row["needs_recheck"]
    )
    return result


if __name__ == "__main__":
    with LOCK:
        print(json.dumps(evidence(), ensure_ascii=False, indent=2, sort_keys=True))
