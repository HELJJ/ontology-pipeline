"""Read-only, portable pilot evidence. Never a workbench release."""

import json
import re
from hashlib import sha256

from .o3 import block_at, canonical, digest, guard_batch, require
from .o3_evidence import chapter

PILOT = {
    "DB61-T-1770-2023_公路隧道二次衬砌施工质量控制指南": (
        "standard",
        55,
        "cc4aa4ac5046f7225314e9d6d65b7c16b2e4bb31057dd08fa4204b924551b79d",
    ),
    "DB62-T-4970-2024_公路隧道机械化施工技术指南": (
        "standard",
        109,
        "4e0839483c2a9df230ddf4dfcad362e7ee9e85ce66575b6a38ee4a401ce1e62a",
    ),
    "DOCX_钻爆法相关工序": (
        "procedure",
        26,
        "1b6a1e6debf4d9f7c6f824265af9a65e13e4c3d74bf299deba6ec3e5a8a4bb9f",
    ),
    "DOCX_钻爆法隧道施工二次衬砌典型事故案例": (
        "case",
        80,
        "63b9166cbf186303317849f89e86f29ca402e3f5eaaa6a7b62833f2e53c400e9",
    ),
}


def write(path, obj, *, lines=False):
    data = "".join(canonical(r) + "\n" for r in obj) if lines else canonical(obj)
    with path.open("xb") as f:
        f.write(data.encode())
    path.chmod(0o400)


def read(path):
    def unique(pairs):
        row = dict(pairs)
        require(len(row) == len(pairs), "duplicate JSON key")
        return row

    return json.loads(path.read_bytes(), object_pairs_hook=unique)


def export(root, out):
    rows, issues, docs = {}, [], {}
    for name, (role, count, doc) in PILOT.items():
        folder = root / "docs" / name
        current = folder / "current.json"
        rid = read(current)["run_id"]
        require(re.fullmatch("[a-z0-9]+", rid), "invalid run")
        run = folder / "runs" / rid
        meta = read(run / "run.json")
        result = meta["result_sha256"]
        require(
            meta["source_sha256"] == doc and meta["status"] == "verified",
            "wrong source",
        )

        def checked(key, run=run, meta=meta):
            data = (run / key).read_bytes()
            require(sha256(data).hexdigest() == meta["files"][key], "changed parse")
            return data

        pages = json.loads(checked("parsed/structured_content.json"))["pages"]
        before = len(rows)
        for line in checked("units.jsonl").splitlines():
            u = json.loads(line)
            uid = u["id"]
            ref = {
                "document_sha256": doc,
                "run_id": rid,
                "unit_id": uid,
                "order": u["order"],
            }
            if u["status"] != "ready" or u["role"] == "normative_reference":
                issue = dict(
                    **ref,
                    reason=u["role"],
                    status=u["status"],
                    details=u["review_reasons"],
                    excluded=True,
                )
                if u["role"] in {"table", "normative_reference"}:
                    issue["unit"] = u
                    issue["blocks"] = [
                        pages[s["evidence"]["page_idx"]]["blocks"][
                            s["evidence"]["block_idx"]
                        ]
                        for s in u["sources"]
                    ]
                issues.append(issue)
                continue
            require(
                uid not in rows and u["sources"] and u["text"].strip(), "invalid unit"
            )
            blocks = []
            for src in u["sources"]:
                ev = src["evidence"]
                require(
                    (ev["document_sha256"], ev["result_sha256"]) == (doc, result),
                    "foreign evidence",
                )
                block = block_at(
                    pages,
                    dict(
                        **ev,
                        physical_page=src["physical_page"],
                        block_path=src["block"],
                    ),
                )
                if block["type"] == "table":
                    require(
                        block["content"]
                        and all(
                            isinstance(block[k], list)
                            for k in ("captions", "footnotes")
                        ),
                        "table incomplete",
                    )
                blocks.append(block)
            headings = chapter(u, pages, doc, result)
            reasons = list(u["review_reasons"])
            if "heading_gap" in headings:
                reasons.append(headings["heading_gap"])
            if any(b["type"] == "image" for b in blocks):
                reasons.append("image_requires_source")
            if sum(b["type"] == "table" for b in blocks) > 1:
                reasons.append("verify_continuation")
            if reasons:
                issues.append(dict(**ref, reason=reasons, excluded=False))
            rows[uid] = dict(
                unit=u,
                blocks=blocks,
                **headings,
                scope={
                    "dataset": "modeling",
                    "document_sha256": doc,
                    "section_path": u["section_path"],
                    "role": role,
                    "unit_role": u["role"],
                },
            )
        require(
            len(rows) - before == count and rid == read(current)["run_id"],
            "pilot count or head changed",
        )
        docs[doc] = {
            "name": name,
            "role": role,
            "run_id": rid,
            "result_sha256": result,
            "ready": count,
            "authority": "unknown",
            "currency": "unknown",
            "effective_from": None,
            "effective_until": None,
        }
    data = {
        "schema": "o1-lite/1",
        "documents": docs,
        "units": rows,
        "exclusions_digest": digest(issues),
    }
    guard_batch(data)
    out.mkdir(mode=0o700)
    write(out / "exclusions.jsonl", issues, lines=True)
    write(out / "snapshot.json", dict(snapshot_id=digest(data), **data))
    return digest(data)


def load(folder):
    data = read(folder / "snapshot.json")
    key = data.pop("snapshot_id")
    issues = [
        json.loads(line)
        for line in (folder / "exclusions.jsonl").read_bytes().splitlines()
    ]
    require(
        key == digest(data) and digest(issues) == data["exclusions_digest"],
        "snapshot mismatch",
    )
    guard_batch(data)
    for name, (role, count, doc) in PILOT.items():
        d = data["documents"][doc]
        require(
            (d["name"], d["role"], d["ready"]) == (name, role, count), "foreign pilot"
        )
    require(len(data["documents"]) == 4 and len(data["units"]) == 270, "wrong corpus")
    for uid, r in data["units"].items():
        scope = r["scope"]
        u = r["unit"]
        d = data["documents"][scope["document_sha256"]]
        require(
            uid == u["id"]
            and u["status"] == "ready"
            and scope["role"] == d["role"]
            and scope["dataset"] == "modeling"
            and scope["section_path"] == u["section_path"]
            and scope["unit_role"] == u["role"],
            "invalid scope",
        )
    return dict(snapshot_id=key, **data)
