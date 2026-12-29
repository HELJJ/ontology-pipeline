"""O1 operator commands. Only verify runs outside the Windows workbench."""

import argparse
import json
import sys
from pathlib import Path

from src.ontology.o1_snapshot import build, consume, sha
from src.ontology.o3 import guard_batch, require


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    verify = sub.add_parser("verify")
    verify.add_argument("source")
    verify.add_argument("directory", type=Path)
    for action in ("derive", "register", "status", "decide", "publish"):
        p = sub.add_parser(action)
        p.add_argument("source")
        if action in ("register", "derive"):
            p.add_argument("run")
        if action in ("decide", "publish"):
            p.add_argument("--token", required=True)
        if action == "decide":
            p.add_argument("unit")
            p.add_argument(
                "decision",
                choices=["identity", "reanchor", "confirm", "reject", "revoke"],
            )
            p.add_argument("--old-unit")
            p.add_argument("--reason", required=True)
    a = parser.parse_args()
    if a.action == "verify":
        try:
            result = consume(a.directory, a.source)
        except (
            ValueError,
            OSError,
            KeyError,
            TypeError,
            RuntimeError,
            IndexError,
        ) as exc:
            parser.error(f"snapshot rejected: {exc}")
        print(result["snapshot_id"], len(result["units"]))
        return
    from src.ontology.o1 import append, capture, install, log, project
    from src.ontology.o1_windows import authorize, stage
    from src.ontology.o3_boundary import workbench
    from src.storage.fs_utils import LOCK, ROOT
    from src.storage.o1_repair import register
    from src.storage.publication import snapshot
    from src.storage.store import JsonlBackend

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps/workbench-api"))
    from ledger import Ledger

    dbpath = ROOT / "operations/workbench.sqlite"
    actor = authorize(a.action, ROOT, a.source)
    before = workbench(ROOT, dbpath)
    require(not before["issues"], "unavailable workbench")
    ledger = Ledger(dbpath)
    ledger.project_storage = True
    store = JsonlBackend()
    with ledger.transaction() as db, LOCK:
        require(workbench(ROOT, dbpath) == before, "workbench changed")
        snapshot(ROOT)
        key = store.resolve_doc_id(source_sha256=a.source)
        require(key, "unknown source")
        guard_batch(key)
        doc = store.doc(key)
        if a.action == "derive":
            from src.storage.o1_derive import derive
            from src.storage.publication import invalidate

            require(
                store.get_run(key, a.run)["source_sha256"] == a.source,
                "source mismatch",
            )
            invalidate(ROOT)
            print(derive(doc, a.run))
            return
        if a.action == "register":
            require(
                store.get_run(key, a.run)["source_sha256"] == a.source,
                "source mismatch",
            )
            install(db)
            if store.get_run(key, a.run)["kind"] == "baseline":
                from src.ontology.o1 import active
                from src.storage.o1_repair import verify_run

                meta, _ = verify_run(doc, a.run)
                active(db, a.source, meta["result_sha256"])
                print(meta["result_sha256"])
            else:
                print(register(db, doc, a.run, ROOT / "operations/o1-archives"))
            return
        ctx = capture(db, doc)
        require(ctx["cut"]["source"] == a.source, "wrong source")
        events = log(db, a.source)
        view = project(ctx, events)
        if a.action == "status":
            print(
                json.dumps(
                    {
                        "cut": ctx["cut"],
                        "token": view["token"],
                        "admitted": len(view["units"]),
                        "exclusions": view["exclusions"],
                        "reanchor": ctx["prior"],
                    },
                    ensure_ascii=False,
                )
            )
        elif a.action == "decide":
            append(db, ctx, actor, a.decision, a.unit, a.reason, a.token, a.old_unit)
            print(project(ctx, log(db, a.source))["token"])
        else:
            require(view["token"] == a.token, "stale release")
            sid, files = build(doc, ctx, view, actor)

            def recheck():
                require(workbench(ROOT, dbpath) == before, "publication changed")
                snapshot(ROOT)
                require(
                    capture(db, doc) == ctx and log(db, a.source) == events,
                    "review cut changed",
                )
                authorize("publish", ROOT, a.source)

            stage(ROOT / "operations/o1-releases", sid, files, recheck)
            print(
                json.dumps(
                    {
                        "source": a.source,
                        "result": ctx["cut"]["result"],
                        "token": a.token,
                        "publisher": actor,
                        "snapshot_id": sid,
                        "manifest_sha256": sha(files["manifest.json"]),
                    },
                    sort_keys=True,
                    separators=(",", ":"),
                )
            )


if __name__ == "__main__":
    main()
