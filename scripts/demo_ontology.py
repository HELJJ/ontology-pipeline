"""Read-only, loopback-only demo of an existing single-document build."""

import argparse
import sqlite3
import sys
from contextlib import asynccontextmanager, closing
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
import uvicorn
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from src.ontology.integration import Workbench

APP = Path(__file__).resolve().parents[1] / "apps"


def create(root, ledger, key):
    sys.path.insert(0, str(APP / "workbench-api"))
    from ontology_api import router

    if not (root / "builds.sqlite").is_file():
        raise ValueError("missing build database")

    @asynccontextmanager
    async def lifespan(app):
        with TemporaryDirectory() as tmp:
            uri = (root / "builds.sqlite").resolve().as_uri() + "?mode=ro"
            with (
                closing(sqlite3.connect(uri, uri=True)) as source,
                closing(sqlite3.connect(Path(tmp) / "builds.sqlite")) as target,
            ):
                source.backup(target)
                (entry,) = target.execute(
                    "SELECT id,json_extract(snapshot,'$.state.status') FROM builds"
                ).fetchall()
                if entry[0] != key or entry[1] in ("queued", "running"):
                    raise ValueError("different or active build")
            service = Workbench(Path(tmp), ledger)
            try:
                service.root = root
                (state,) = service.jobs.list_status()
                (revision,) = state.request.documents
                service.jobs.materials(key)
                app.state.ontology = service
                app.state.revision = revision
                yield
            finally:
                service.close()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    prefix = "/api/v1/ontology/builds"
    for route in router.routes:
        if "GET" in route.methods or route.path.endswith("/search"):
            app.router.routes.append(route)

    @app.middleware("http")
    async def protect(request: Request, next_handler):
        if request.method != "GET" and not (
            request.method == "POST" and request.url.path == f"{prefix}/{key}/search"
        ):
            return Response(status_code=405)
        response = await next_handler(request)
        response.headers["Cache-Control"] = "private, no-store"
        return response

    @app.get("/api/v1/documents")
    @app.get("/api/v1/documents/{path:path}")
    def documents(path: str = ""):
        rev = app.state.revision
        doc = rev.document_sha256
        if path and path.split("/")[0] != doc:
            raise HTTPException(404)
        parts = path.split("/")[1:]
        if (
            parts
            and parts not in (["issues"], ["preview"], ["pdf"])
            and not (
                len(parts) in (2, 3, 4)
                and parts[0] == "pages"
                and parts[1].isdecimal()
                and (
                    len(parts) == 2
                    or parts[2:] == ["raster"]
                    or len(parts) == 4
                    and parts[2] == "images"
                    and parts[3].isdecimal()
                )
            )
        ):
            raise HTTPException(404)
        base = f"http://127.0.0.1:8546/api/v1/documents/{doc}"
        with httpx.Client(
            trust_env=False, follow_redirects=False, timeout=20
        ) as client:
            summary = client.get(base).raise_for_status().json()
            if (
                summary["version"] != rev.version
                or summary["review"] != "approved"
                or summary["result_sha256"] != rev.result_sha256
            ):
                raise HTTPException(409)
            if not path:
                return {"items": [summary], "total": 1}
            if not parts:
                return summary
            res = client.get(base + "/" + "/".join(parts))
            return Response(
                res.content,
                status_code=res.status_code,
                media_type=res.headers.get("content-type"),
            )

    dist = APP / "workbench-web/dist"

    @app.get("/review/{doc}")
    @app.get("/ontology")
    @app.get("/rag")
    def shell():
        return FileResponse(dist / "index.html")

    app.mount("/", StaticFiles(directory=dist))
    return app


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("ledger", type=Path)
    parser.add_argument("key")
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args()
    if args.port == 8546:
        parser.error("choose an isolated port")
    uvicorn.run(
        create(args.root, args.ledger, args.key),
        host="127.0.0.1",
        port=args.port,
        access_log=False,
    )
