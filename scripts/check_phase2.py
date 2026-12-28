"""Real increment and parsed result replay, private temporary corpus only."""

import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from src.storage.audit import bm25
from src.storage.fs_utils import DATA, sha
from src.storage.intake import parse, stage
from src.storage.store import JsonlBackend

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps/workbench-api"))


def main():
    frozen = JsonlBackend()
    wb = DATA / "wb"
    with TemporaryDirectory(dir=DATA) as tmp:
        store = JsonlBackend(Path(tmp) / "root", Path(tmp) / "backup")
        (store.root / "docs").mkdir(parents=True)
        old = None
        for i, k in enumerate(("c4", "4b")):
            archive = next((wb / "trials/acceptance/m3").glob(k + "*"))
            source = archive.name
            pdf = next(
                p for p in (wb / "trials/acceptance/pdf").iterdir() if sha(p) == source
            )
            key, _ = stage(
                store, pdf, code="TEST-20" + str(20 + i), supersedes=old if i else None
            )
            assert stage(store, pdf, "alias.pdf")[0] == key
            compare = next((wb / "bench/runs").glob("S03*")) if not i else None
            m = parse(store, source, archive=archive, comparison=compare)
            assert parse(store, source, archive=archive, comparison=compare) == m
            assert len(store.list_runs(key)) == 1
            if i:
                assert store.get_manifest(old)["superseded_by"] == key
            else:
                assert "comparison/docling.json" in m["files"]
            old = key
            print("MinerU replay", source[:8], m["decision"], m["units"], m["chunks"])
        for n in ["docx-proc", "docx-drain", "docx-lining"]:
            key = frozen.resolve_doc_id(legacy_index=n)
            o = frozen.get_manifest(key)["originals"][0]
            original = frozen.get_original_path(key, o["source_sha256"])
            stage(store, original, o["filename"])
            m = parse(store, sha(original))
            print("OOXML", n, m["decision"], m["units"], m["chunks"])
        store.rebuild_indexes()
        assert len(list(store.iter_document_registry())) == 5
        assert all(c["source_format"] == "pdf" for c in store.iter_ontology_manifest())
        print("new chunks", len(list(store.iter_chunk_manifest())))
    from src.step1_ingest.path_b_rag.manifest_index import ManifestIndex, probe_field
    from src.storage.compat_legacy import A
    from src.storage.fs_utils import rows

    chunks = list(frozen.iter_chunk_manifest())
    result = bm25(chunks)
    print("frozen", result)
    assert len(chunks) == 583 and len(list(frozen.iter_ontology_manifest())) == 313
    assert result["text"] == {"coverage": 40, "top5": 38, "same": 39, "mrr11": 0.45}
    index = ManifestIndex()
    for field in ("text", "embed_text"):
        expected = probe_field(chunks, field)
        for row in rows(A / "复跑41题.csv"):
            q = row["问题"]
            assert index.search(frozen, q, field) == [
                {"score": s, "chunk": c} for s, _, c in expected(q)
            ]
        print("indexed", field, 41)


if __name__ == "__main__":
    main()
