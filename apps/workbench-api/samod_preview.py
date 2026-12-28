"""Read-only SAMOD snapshot. Never register a job or derive acceptance from validation."""
import json
from hashlib import sha256
from pathlib import Path

from src.ontology.release import Request, read_release, require

KEY = "a577af1a913fd8ec86ef78426920fb0f72848c068a23635ea8bb8a84ec8be602"
DIGEST = "82ef7b7ba864d30bb557e986240ae5fb716e30a5f5d0bb157fe58e8d986e0cb2"
import os
ROOT = Path(os.environ.get("WB_SAMOD", Path(__file__).with_name("samod_batch1")))


def snapshot(service, revisions=None):
    raw = (ROOT / "workbench_8546_payload.json").read_bytes().replace(b"\r\n", b"\n")
    require(sha256(raw).hexdigest() == DIGEST, "archive changed")
    data = json.loads(raw)
    request = Request.model_validate_json(json.dumps(dict(
        schema_version="1.0", config_digest=DIGEST, **data["build"]["request"]
    )))
    rev, = request.documents
    if revisions is not None:
        token = f"{rev.document_sha256}:{rev.result_sha256}:{rev.version}"
        require(revisions == [token], "stale or unapproved revision")
    # Snapshot IDs are offline aliases. Match the actual current released blocks.
    released = {
        (m.unit.text, s.physical_page, s.block, tuple(s.evidence.bbox)): m.unit_id
        for m in read_release(service.jobs.ledger, request, _preview=True)
        if {"cq", "rag"} <= set(m.purposes)
        for s in m.unit.sources
    }
    report = data["report"]
    for m in report["materials"]:
        s, = m["unit"]["sources"]
        key = (m["unit"]["text"], s["physical_page"], s["block"], tuple(s["evidence"]["bbox"]))
        require(key in released, "release changed")
        m["released_unit_id"] = released[key]
        m["purposes"] = ["cq", "rag"]
    report["reports"]["blocked"] = "单文档试验版仅供核对，未获业务下载授权。"
    return data


def summary(service):
    try:
        return snapshot(service)["build"]
    except Exception:  # An unavailable experiment must not disable normal builds.
        return None


def download(service, name, *, accepted_digest=None):
    # No acceptance provider is connected on the live workbench.
    require(accepted_digest is not None and accepted_digest(KEY) == DIGEST, "unaccepted")
    report = snapshot(service)["report"]
    files = next(o["items"] for o in report["outputs"] if o["stage"] == "export")
    blobs = {}
    for row in files:
        blob = (ROOT / row["id"]).read_bytes()
        require(len(blob) == row["size"] and sha256(blob).hexdigest() == row["sha256"], "archive changed")
        blobs[row["id"]] = blob
    return blobs[name]
