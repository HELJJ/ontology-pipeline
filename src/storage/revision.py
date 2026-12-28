"""Project review history onto a verified run, without mutating its artifacts."""

import json
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from src.step1_ingest.path_b_rag.chunker import SectionChunker, p0_chunks
from src.step1_ingest.path_b_rag.context import contexts
from src.step1_ingest.path_b_rag.contracts import RagChunk
from src.step1_ingest.processing.quality_gate import fingerprint

from .fs_utils import check, digest, encode, jsonl, put, read, sha
from .jsonl_backend import validate
from .policy import check_policy, inputs
from .review_projector import anchor


@dataclass
class Revision:
    status: str
    version: int
    key: str | None
    overlay: dict
    foreign_change: bool

    @property
    def held(self):
        return self.foreign_change or self.status in {"in_review", "changes_requested"}


def revision(events, meta, structured):
    """A review or a historical job label alone cannot clear pending edits."""
    status = "pending"
    version = seq = 0
    overlay = {}
    key = None
    pages = None
    foreign_change = False
    for index, event in enumerate(events):
        inner = json.loads(event["event"])
        cmd = inner["command"]
        action = inner["action"]
        check(
            event["seq"] > seq
            and event["action"] == action
            and event["version"] == inner["version"]
            and event["batch"] == event["source_sha256"] + ":" + event["result_sha256"]
            and cmd["result_sha256"] == event["result_sha256"],
            "review envelope",
        )
        seq = event["seq"]
        if event["run_id"] != meta["run_id"]:
            if (
                action == "patch"
                or cmd.get("review") == "changes_requested"
                # Frozen approvals on 3/41 retain only their separately verified S4 scope.
                or event["seq"] > 26
            ):
                foreign_change = True
            continue
        check(
            event["source_sha256"] == meta["source_sha256"]
            and event["result_sha256"] == meta["result_sha256"]
            and cmd["base_version"] == version
            and event["version"] == version + int(action != "recompute"),
            "review chain",
        )
        version = event["version"]
        if action == "patch":
            if pages is None:
                pages = read(structured)["pages"]
            check(
                event["structured_sha256"] == sha(structured) and cmd["edits"],
                "patch source",
            )
            bindings = []
            before = []
            for edit in cmd["edits"]:
                block, field = edit["block_id"], edit["field"]
                bindings.append(anchor(block, pages))
                i, j = map(int, block.split("/")[2::2])
                fields = overlay.setdefault(block, {})
                old = fields.get(
                    field,
                    pages[i]["blocks"][j].get(
                        field, False if field == "excluded" else None
                    ),
                )
                before.append(dict(edit, value=old))
                if field == "structure" and edit["value"] is None:
                    fields.pop(field, None)
                    if not fields:
                        del overlay[block]
                else:
                    fields[field] = edit["value"]
            check(
                encode(bindings) == encode(event["bindings"])
                and encode(before) == encode(inner["before"]),
                "patch evidence",
            )
            status = "in_review"
        elif action == "review":
            requested = cmd["review"]
            allowed = (
                ("approved", "changes_requested")
                if status == "in_review"
                else ("in_review",)
            )
            check(requested in allowed, "review transition")
            status = requested
        else:
            check(
                action in {"waiver", "recompute", "revoke_waiver"},
                "unknown review action",
            )
        if action == "patch" or (action == "review" and status == "changes_requested"):
            key = digest(encode(meta) + jsonl(events[: index + 1]))
    return Revision(status, version, key, overlay, foreign_change)


def _workbench(doc, run, meta, overlay):
    """Use the actual overlay-aware workbench M4–M7 code in a private process."""
    source = meta["source_sha256"]
    original = doc / "original" / (source + ".pdf")
    check(
        sha(original) == source
        and sha(run / "parsed/_archive/result.zip") == meta["result_sha256"],
        "revision source",
    )
    check(
        all(
            field in {"content", "type", "level", "excluded", "structure"}
            for edits in overlay.values()
            for field in edits
        ),
        "unsupported overlay",
    )
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / source
        parsed = run / "parsed"
        raw = archive / "raw"
        raw.mkdir(parents=True)
        for name in ("record.json", "result.zip"):
            shutil.copyfile(parsed / "_archive" / name, archive / name)
        for name in ("structured_content.json", "middle_json.json"):
            shutil.copyfile(parsed / name, raw / name)
        if (parsed / "images").exists():
            shutil.copytree(parsed / "images", raw / "images")
        request = dict(
            source=source,
            result=meta["result_sha256"],
            original=str(original.resolve()),
            archive=str(archive),
            overlay=overlay,
        )
        proc = subprocess.run(
            [
                sys.executable,
                "-B",
                "-I",
                str(Path(__file__).with_name("revision_worker.py")),
            ],
            input=encode(request),
            capture_output=True,
            check=True,
            timeout=180,
        )
        return json.loads(proc.stdout)


def _strict(data):
    artifact = data["units"]
    report = data["report"]
    gate = report["gate"]
    info = contexts(artifact, data["structured"], gate)
    units = {u["id"]: u for u in artifact["units"]}
    singles = tuple(
        RagChunk(
            version="1.0",
            document_sha256=report["document_sha256"],
            result_sha256=report["result_sha256"],
            cleaner_mode=gate["cleaner_mode"],
            semantic_digest=gate["semantic_digest"],
            report_digest=fingerprint(report),
            decision="pass",
            units=(units[uid],),
            contexts=(info[uid],),
        )
        for uid in gate["purposes"]["rag"]["released"]
    )
    packer = SectionChunker(overlap_chars=0)
    packed = packer.chunk(singles)
    packer.audit(singles, packed)
    return [c.export() for c in packed]


def materialize(doc, meta, state, *, create=False):
    """Never accept a flag or a self-signed digest in place of actual recomputation."""
    if not state.key or state.foreign_change:
        return None
    path = doc / "revisions" / (state.key + ".json")
    if not create and not path.exists():
        return None
    check(meta["kind"] == "baseline" and meta["primary"], "unsupported revision source")
    manifest = read(doc / "manifest.json")
    run = doc / "runs" / meta["run_id"]
    check(sha(run / "run.json") == manifest["runs"][run.name], "run drift")
    data = _workbench(doc, run, meta, state.overlay)
    report = data["report"]
    artifact = data["units"]
    check(
        data["overlay"] == state.overlay
        and report["source_verified"]
        and report["status"] != "FAILED"
        and fingerprint(data["structured"]) == report["gate"]["document_digest"],
        "revision evidence",
    )
    decision = report["gate"]["purposes"]["rag"]["decision"]
    if decision == "pass":
        chunks = _strict(data)
    elif decision == "review":
        (origin,) = (
            o
            for o in manifest["originals"]
            if o["source_sha256"] == meta["source_sha256"]
        )
        pages, _ = inputs(
            doc / "original" / (meta["source_sha256"] + ".pdf"),
            run,
            meta["kind"],
            meta["source_sha256"],
        )
        chunks = [
            c.export() for c in p0_chunks(artifact, report, origin["filename"], pages)
        ]
    else:
        raise ValueError("revision not releasable")
    validate(meta, report, artifact, chunks)
    check_policy(doc, run, manifest, meta, artifact, report, chunks)
    excluded = {key for key, fields in state.overlay.items() if fields.get("excluded")}
    for chunk in chunks:
        for unit in chunk["units"]:
            check(
                unit["status"] == "ready"
                and not excluded.intersection(unit["section_path"])
                and all(src["block"] not in excluded for src in unit["sources"]),
                "excluded evidence",
            )
        for ctx in chunk["contexts"]:
            check(not excluded.intersection(ctx["document_blocks"]), "excluded context")
    bundle = dict(input_sha256=state.key, artifacts=data, chunks=chunks)
    content = encode(bundle)
    if create:
        put(path, content)
    check(path.read_bytes() == content, "recomputed bundle mismatch")
    return bundle
