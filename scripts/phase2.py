"""Commands for an isolated Phase 2 root. A successful write still needs publish."""

import argparse
import json
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

from src.storage.fs_utils import DATA, LOCK, ROOT, check, sha
from src.storage.intake import parse, stage
from src.storage.store import JsonlBackend


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    intake = commands.add_parser("ingest")
    intake.add_argument("original", type=Path)
    intake.add_argument("--code", default="")
    intake.add_argument("--supersedes")
    intake.add_argument(
        "--archive", type=Path, help="verified M3 SHA directory (PDF only)"
    )
    intake.add_argument("--comparison", type=Path, help="paired Docling and MinerU run")
    intake.add_argument("--expected", help="previous run required for a changed result")
    commands.add_parser("publish")
    commands.add_parser("reconcile")
    query = commands.add_parser("search")
    query.add_argument("text")
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps/workbench-api"))
    backend = JsonlBackend()
    if args.command == "search":
        from src.step1_ingest.path_b_rag.manifest_index import ManifestIndex

        print(
            json.dumps(ManifestIndex().search(backend, args.text), ensure_ascii=False)
        )
        return
    check(os.getenv("ONTOLOGY_DATA_ROOT") == str(ROOT), "specify isolated target")
    from src.storage.cutover import lease

    with lease(DATA), LOCK:
        check(not (DATA / "stopped.json").exists(), "maintenance fence")
        check(
            not (DATA / "phase3.json").exists() or args.command != "reconcile",
            "use phase3 sync",
        )
        if args.command == "ingest":
            key, path = stage(
                backend, args.original, code=args.code, supersedes=args.supersedes
            )
            source = sha(path)
            print("staged", key, source)
            if args.archive or path.suffix == ".docx":
                run = parse(
                    backend,
                    source,
                    archive=args.archive,
                    comparison=args.comparison,
                    expected=args.expected,
                )
                print(run["run_id"], run["status"], run["decision"], run["chunks"])
        elif args.command == "reconcile":
            from storage_bridge import reconcile

            path = Path(os.environ["WB_DB"]).resolve()
            check(
                path.is_relative_to(DATA) and (ROOT / "ledger.pending").exists(),
                "no pending workbench ledger",
            )
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
                db.execute("BEGIN")
                reconcile(db)
        else:
            backend.rebuild_indexes()


if __name__ == "__main__":
    main()
