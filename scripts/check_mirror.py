"""Real ledger, builds, SAMOD, and document endpoints on the isolated server."""

import os
import sys
from pathlib import Path

from src.storage.fs_utils import DATA


def configure(wb):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps/workbench-api"))
    from src.storage.cutover import ledger_path

    os.environ.update(
        WB_DB=str(ledger_path(wb.parent)),
        WB_HOME=str(wb / "storage"),
        WB_BENCH=str(wb / "bench"),
        WB_TRIALS=str(wb / "trials"),
        WB_SAMOD=str(wb / "apps/workbench-api/samod_batch1"),
    )


def run():
    import samod_preview
    from fastapi.testclient import TestClient
    from main import app

    from src.storage.runtime import mode

    with TestClient(app) as client:

        def get(path):
            response = client.get("/api/v1/" + path)
            print(
                mode(),
                path[:40],
                response.status_code,
                len(response.content),
                response.text[:100] if response.status_code != 200 else "",
            )
            response.raise_for_status()
            return response.json()

        docs = get("documents")
        assert docs["total"] == 8
        builds = get("ontology/builds")
        for b in builds["builds"]:
            key = b["build_id"]
            report = get("ontology/builds/" + key + "/report")
            print(key[:8], len(report["materials"]))
        rev = builds["experiment"]["request"]["documents"][0]
        token = "{document_sha256}:{result_sha256}:{version}".format(**rev)
        samod = get(
            "ontology/builds/" + samod_preview.KEY + "/report?revision=" + token
        )
        assert len(samod["reports"]["queries"]) == 5
        print("SAMOD", len(samod["reports"]["queries"]))
        for item in docs["items"]:
            key = item["id"]
            assert get("documents/" + key) == item
            assert (
                client.get("/api/v1/documents/" + key + "/pdf").content[:4] == b"%PDF"
            )
        if mode() != "legacy":
            assert get("retrieval?q=钻机")


if __name__ == "__main__":
    configure(DATA / "wb")
    run()
