"""O1 operator commands. Only verify runs outside the Windows workbench."""

import argparse
import json
import sys
from pathlib import Path

from src.ontology.o1_snapshot import build, consume, encode, sha
from src.ontology.o3 import guard_batch, require


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    verify = sub.add_parser("verify")
    verify.add_argument("source")
    verify.add_argument("directory", type=Path)
    sub.add_parser("serve")
    for action in (
        "derive",
        "register",
        "status",
        "decide",
        "publish",
        "activate",
        "transition",
        "restore",
        "inherit",
        "sample",
        "resolve",
    ):
        p = sub.add_parser(action)
        p.add_argument("source")
        if action in ("register", "derive"):
            p.add_argument("run")
        if action in ("activate", "transition"):
            p.add_argument("result")
            p.add_argument("--version", type=int, required=True)
            p.add_argument("--reason", required=True)
            if action == "activate":
                p.add_argument("--base", required=True)
            else:
                p.add_argument(
                    "review", choices=["in_review", "approved", "changes_requested"]
                )
        if action == "status":
            p.add_argument("--history-only", action="store_true")
        if action == "resolve":
            p.add_argument("ref")
            p.add_argument("--mapping", required=True)
            p.add_argument("--reason", required=True)
        if action == "sample":
            p.add_argument("unit")
            p.add_argument("finding", choices=["pass", "fail"])
            p.add_argument("--reason", required=True)
        if action in ("decide", "publish", "inherit", "sample", "resolve"):
            p.add_argument("--token", required=True)
        if action == "decide":
            p.add_argument("unit")
            p.add_argument(
                "decision",
                choices=["identity", "reanchor", "confirm", "reject", "revoke"],
            )
            p.add_argument("--old-unit")
            p.add_argument("--evidence")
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
    from src.ontology.o1_pipe import listener, request, serve
    from src.ontology.o1_windows import authority

    sid, config = authority()
    if a.action != "serve":
        print(request(vars(a), config["service_sid"]))
        return
    require(sid == config["service_sid"], "only service account can listen")
    clients = [
        sid
        for roles in config["sources"].values()
        for users in roles.values()
        for sid in users
    ]
    with listener(sid, clients) as pipe:
        serve(pipe, dispatch)


def dispatch(payload, actor, privileged):
    require(not privileged, "administrators cannot act as reviewers")
    import io
    from contextlib import redirect_stdout

    require(
        isinstance(payload, dict)
        and payload.get("action")
        in (
            "derive",
            "register",
            "activate",
            "transition",
            "decide",
            "inherit",
            "sample",
            "resolve",
            "status",
            "publish",
            "restore",
        ),
        "unsupported operation",
    )
    with redirect_stdout(io.StringIO()) as out:
        execute(argparse.Namespace(**payload), actor)
    return out.getvalue().strip()


def execute(a, actor):
    from src.ontology.o1 import append, capture, install, log, project
    from src.ontology.o1_windows import authority, authorize, stage
    from src.ontology.o3_boundary import workbench
    from src.storage.fs_utils import LOCK, ROOT
    from src.storage.o1_repair import register
    from src.storage.publication import snapshot
    from src.storage.store import JsonlBackend

    api = str(Path(__file__).resolve().parents[1] / "apps/workbench-api")
    if api not in sys.path:
        sys.path.insert(0, api)
    from ledger import Ledger

    dbpath = ROOT / "operations/workbench.sqlite"
    actor = authorize(a.action, ROOT, a.source, actor)
    before = workbench(ROOT, dbpath)
    if a.action == "restore":
        import sqlite3
        from contextlib import closing

        from src.storage.o1_journal import restore

        require(
            not set(before["issues"])
            - {"publication_missing_or_incompatible", "workbench_not_ready"}
            and (ROOT.parent / "stopped.json").is_file(),
            "maintenance fence",
        )
        with (
            closing(sqlite3.connect(dbpath.as_uri() + "?mode=rw", uri=True)) as db,
            db,
            LOCK,
        ):
            db.execute("BEGIN IMMEDIATE")
            from src.ontology.o1_windows import role_check
            from src.storage.o1_journal import registrations

            config = authority()[1]
            for enrolled in registrations(ROOT.parent, mirror=True):
                role_check(config, "restore", enrolled, actor)
            restore(db, explicit=True)
        return
    require(not before["issues"], "unavailable workbench")
    ledger = Ledger(dbpath)
    ledger.project_storage = True
    ledger.o1_actor = actor
    store = JsonlBackend()
    if a.action in ("activate", "transition"):
        from models import Transition
        from upload import Activate
        from version_store import VersionStore

        versions = VersionStore(ledger, ROOT.parent / "wb/storage", {})
        with ledger.transaction() as db, LOCK:
            snapshot(ROOT)
            require(
                db.execute(
                    "SELECT 1 FROM o1_managed WHERE source=?", (a.source,)
                ).fetchone(),
                "register first",
            )
        fields = {
            "actor": actor,
            "reason": a.reason,
            "result_sha256": a.result,
            "base_version": a.version,
        }
        if a.action == "activate":
            result = versions.activate(
                a.source, Activate(**fields, base_result_sha256=a.base)
            )
        else:
            sample = versions._sample(versions._rows(a.source, a.result))
            require(sample is not None, "unprepared candidate")
            result = ledger.submit(sample, Transition(**fields, review=a.review))
        print(result.model_dump_json())
        return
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
            db.execute("INSERT OR IGNORE INTO o1_managed VALUES(?)", (a.source,))
            if store.get_run(key, a.run)["kind"] == "baseline":
                from src.ontology.o1 import active
                from src.storage.o1_repair import verify_run

                meta, _ = verify_run(doc, a.run)
                active(db, a.source, meta["result_sha256"])
                print(meta["result_sha256"])
            else:
                print(register(db, doc, a.run, ROOT / "operations/o1-archives"))
            return

        def snapshot_context():
            config = authority()[1]
            return capture(
                db,
                doc,
                config.get("references", {}).get(a.source, {}),
                sorted(config["sources"][a.source].get("resolve", [])),
            )

        require(
            db.execute(
                "SELECT 1 FROM o1_managed WHERE source=?", (a.source,)
            ).fetchone(),
            "managed source required",
        )
        if a.action == "status" and getattr(a, "history_only", False):
            from src.ontology.o1_rules import is_return
            from src.storage.fs_utils import lines

            history = lines(doc / "reviews.jsonl")
            require(
                all(e["source_sha256"] == a.source for e in history)
                and [(e["seq"], e["batch"], e["event"]) for e in history]
                == list(
                    map(
                        tuple,
                        db.execute(
                            "SELECT seq,batch,event FROM events WHERE substr(batch,1,65)=? ORDER BY seq",
                            (a.source + ":",),
                        ),
                    )
                ),
                "history drift",
            )
            print(
                json.dumps(
                    {
                        "history": history,
                        "returns": [e for e in history if is_return(e)],
                        "events": log(db, a.source),
                    },
                    ensure_ascii=False,
                )
            )
            return
        ctx = snapshot_context()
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
                        "dependencies": ctx["dependencies"],
                        "mandatory": sorted(ctx["mandatory"]),
                        "history": ctx["proof"]["history"],
                        "samples": view["samples"],
                        "suspended": view["suspended"],
                        "inheritance": view["inheritance"],
                        "events": events,
                        "returns": view["returns"],
                        "units": view["units"],
                        "exclusions": view["exclusions"],
                        "reanchor": ctx["prior"],
                    },
                    ensure_ascii=False,
                )
            )
        elif a.action in ("decide", "sample", "inherit", "resolve"):
            if a.action == "resolve":
                receipt = view["returns"][a.ref]["receipt"]
                require(a.mapping == receipt["mapping"], "wrong return mapping")
                append(
                    db,
                    ctx,
                    actor,
                    "resolve",
                    a.ref,
                    a.reason,
                    a.token,
                    evidence=receipt,
                )
            elif a.action == "decide":
                require(
                    a.decision
                    in ("confirm", "reject", "reanchor", "identity", "revoke"),
                    "wrong role",
                )
                evidence = json.loads(a.evidence) if a.evidence else None
                append(
                    db,
                    ctx,
                    actor,
                    a.decision,
                    a.unit,
                    a.reason,
                    a.token,
                    a.old_unit,
                    evidence,
                )
            elif a.action == "sample":
                append(
                    db,
                    ctx,
                    actor,
                    "sample",
                    a.unit,
                    a.reason,
                    a.token,
                    evidence=a.finding,
                )
            else:
                from src.ontology.o1_rules import token

                require(
                    a.token == view["token"] and view["inheritance"],
                    "no current inheritance plan",
                )
                for uid in sorted(view["inheritance"]):
                    event = append(
                        db,
                        ctx,
                        actor,
                        "inherit",
                        uid,
                        "automatic exact ordinary approval replay",
                        token(ctx, events),
                    )
                    events.append(event)
            print(project(ctx, log(db, a.source))["token"])
        else:
            require(view["token"] == a.token, "stale release")
            sid, files = build(doc, ctx, view, actor)

            def recheck():
                require(workbench(ROOT, dbpath) == before, "publication changed")
                snapshot(ROOT)
                require(
                    snapshot_context() == ctx and log(db, a.source) == events,
                    "review cut changed",
                )
                authorize("publish", ROOT, a.source, actor)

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
                        "o1_head": json.loads(files["manifest.json"])["o1_head"],
                        "references_sha256": sha(encode(ctx["proof"]["registry"])),
                        "resolvers_sha256": sha(encode(ctx["proof"]["resolvers"])),
                    },
                    sort_keys=True,
                    separators=(",", ":"),
                )
            )


if __name__ == "__main__":
    main()
