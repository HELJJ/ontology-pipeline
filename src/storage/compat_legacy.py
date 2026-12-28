"""Read only the frozen sync, including its SQLite backup, never live paths."""

import sqlite3
from contextlib import closing
from pathlib import Path

from .fs_utils import LEGACY, check, digest, read, rows, sha
from .naming import lineage, name

R = LEGACY / "repair_artifacts"
B = Path("data/m7-batch2")
T = Path("data/m7-batch3")
A = Path("data/m7-repair")


def sync():
    m = read(LEGACY / "sync_manifest.json")
    check(
        m["overall_status"] == "PASS"
        and m["target_root"] == str(LEGACY)
        and len(m["datasets"]) == 7
        and len(m["sqlite_snapshots"]) == 2,
        "sync",
    )
    hashes = {}
    timestamps = {}
    for p in LEGACY.rglob("*"):
        check(not p.is_symlink(), p)
        if p.is_file():
            timestamps[p] = p.stat().st_mtime_ns
            hashes[p] = sha(p)
    for d in m["datasets"]:
        base = LEGACY / d["name"]
        files = sorted(
            (p.relative_to(base).as_posix(), p.stat().st_size, h)
            for p, h in hashes.items()
            if p.is_relative_to(base)
        )
        root = digest("".join(f"{p}\t{n}\t{h}\n" for p, n, h in files).encode())
        check(
            d["status"] == "PASS"
            and len(files)
            == d["target_file_count"]
            == d["source_file_count"]
            == d["sha256_verified_files"]
            and sum(n for _, n, _ in files)
            == d["target_total_bytes"]
            == d["source_total_bytes"]
            and root == d["directory_merkle_sha256"],
            base,
        )
    tables = {}
    for d in m["sqlite_snapshots"]:
        p = Path(d["target_path"])
        check(hashes[p] == d["sha256"] and d["status"] == "PASS", p)
        with closing(
            sqlite3.connect(p.as_uri() + "?mode=ro&immutable=1", uri=True)
        ) as db:
            check(db.execute("pragma integrity_check").fetchall() == [("ok",)], p)
            db.row_factory = sqlite3.Row
            for t, n in d["source_table_counts"].items():
                check(
                    t.isidentifier()
                    and db.execute(f"select count(*) from {t}").fetchone()[0] == n,
                    t,
                )
                if t in (
                    "events",
                    "heads",
                    "assets",
                    "activations",
                    "active_results",
                    "candidates",
                ):
                    tables[t] = [
                        dict(x) for x in db.execute(f"select * from {t} order by 1,2")
                    ]
    return hashes, timestamps, tables


def plan(hashes):
    docs = {d["编号"]: d for d in rows(R / "regression/文档.csv")}
    duplicates = {d["编号"]: d for d in rows(R / "regression/重复核验.csv")}
    originals = {h: p for p, h in hashes.items() if p.parent == LEGACY / "kb_originals"}
    check(len(docs) == 135 and len(duplicates) == 14 and len(originals) == 156, "scope")
    for row in rows(B / "基线索引.csv"):
        n = row["编号"]
        d = docs[n]
        check(row["SHA256"] == d["SHA256"] and row["最终"] == d["原门禁"], n)
        d["base"] = LEGACY / (
            "night_20261221" if "night" in row["归档根"] else "trial_ad209/recheck"
        )
        if n in duplicates:
            x = duplicates[n]
            y = duplicates[d["主件"]]
            check(
                x["文件摘要"] == d["SHA256"]
                and x["主件"] == d["主件"]
                and x["逐页文本摘要"] == y["逐页文本摘要"],
                n,
            )
        else:
            check(n == d["主件"], n)
    for p in sorted((R / "docx").glob("docx-*/audit.json")):
        x = read(p)
        n = x["key"]
        docs[n] = dict(
            编号=n, 主件=n, 文件名=x["filename"], SHA256=x["source"], base=p.parent
        )
    manifests = {}
    used = set()
    for n, d in docs.items():
        if n != d["主件"]:
            continue
        if d.get("主号") and not d["题名或里程"]:
            cover = read(
                d["base"] / "m3" / d["SHA256"] / "raw/structured_content.json"
            )["pages"][0]
            d["题名或里程"] = next(
                (
                    b["content"]
                    for b in cover["blocks"]
                    if isinstance(b.get("content"), str)
                    and b["content"].endswith(("规程", "规范", "指南"))
                ),
                "",
            )
        key = name(d)
        if key.casefold() in used:
            key = key[:46] + "_" + d["SHA256"][:6]
        check(key.casefold() not in used, key)
        used.add(key.casefold())
        manifests[n] = dict(
            doc_id=key,
            title=d.get("题名或里程") or d["文件名"],
            code=(d.get("主号") or d.get("页眉", "")).replace("/", "-"),
            originals=[],
            supersedes=None,
            superseded_by=None,
        )
    lineage(manifests.values())
    for n, d in docs.items():
        s = d["SHA256"]
        m = manifests[d["主件"]]
        d["doc_id"] = m["doc_id"]
        d["file"] = originals[s]
        m["originals"].append(
            dict(
                source_sha256=s,
                filename=d["文件名"],
                number=n,
                is_primary=n == d["主件"],
                relation="primary" if n == d["主件"] else "duplicate_text_diff_hash",
            )
        )
    check(
        len(manifests) == 131 and len({d["SHA256"] for d in docs.values()}) == 138,
        "counts",
    )
    return docs, manifests
