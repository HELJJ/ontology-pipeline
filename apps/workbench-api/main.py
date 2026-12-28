import asyncio
import json
import os
import shutil
import sqlite3
import tempfile
from contextlib import asynccontextmanager
from functools import wraps
from pathlib import Path

from asset_store import MAX_BATCH_BYTES, RESERVE_BYTES, AssetStore
from fastapi import (
    APIRouter,
    BackgroundTasks,
    FastAPI,
    Header,
    HTTPException,
    Query,
    Response,
)
from fastapi.responses import FileResponse, JSONResponse
from ledger import Ledger
from mineru_engine import MinerUEngine
from models import (
    Command,
    Conflict,
    Event,
    Issue,
    Job,
    Page,
    Patch,
    Queue,
    Review,
    Revision,
    RevokeWaiver,
    Summary,
    Transition,
    WaiverCommand,
)
from ontology_api import Workbench
from ontology_api import router as ontology_router
from parse_scheduler import ParseScheduler
from preparation import PreparationQueue
from reading import Reading, illustration, raster, reading
from samples import load
from upload import router as upload_router
from version_store import VersionStore


@asynccontextmanager
async def lifespan(app):
    home = Path(
        os.getenv("WB_HOME", Path(__file__).resolve().parents[2] / "data/workbench")
    )
    path = Path(os.getenv("WB_DB", home / "ledger.sqlite3"))
    if not path.is_absolute() or not home.is_absolute():
        raise ValueError("WB_HOME and WB_DB must be absolute")
    from contextlib import nullcontext

    guard = nullcontext()
    if not os.getenv("ONTOLOGY_DATA_ROOT") and (
        os.getenv("WB_PHASE3_ROOT")
        or (path.parent.parent / "phase3.json").exists()
        or (path.parent.parent / "stopped.json").exists()
    ):
        raise ValueError("missing storage binding")
    if os.getenv("ONTOLOGY_DATA_ROOT"):
        from src.storage.cutover import service

        guard = service(path, home)
    with guard:
        async with running(app, home, path):
            yield


@asynccontextmanager
async def running(app, home, path):
    app.state.storage = (
        path.with_suffix(".files")
        if os.getenv("WB_DB") and not os.getenv("WB_HOME")
        else home
    )
    from src.storage.runtime import mode

    if mode() != "legacy":
        from src.storage.fs_utils import DATA, check

        check(
            path.resolve().is_relative_to(DATA)
            and app.state.storage.resolve().is_relative_to(DATA),
            "outside isolated mirror",
        )
    app.state.ledger = Ledger(path)
    from storage_bridge import bind_ledger

    bind_ledger(app.state.ledger)
    app.state.reviews = app.state.ledger.register(docs)
    app.state.ledger.recover()
    state = app.state
    state.storage.mkdir(parents=True, exist_ok=True)
    state.upload_lock = asyncio.Lock()
    state.assets = AssetStore(state.ledger, state.storage)
    state.engine = MinerUEngine(state.storage)
    state.versions = VersionStore(state.ledger, state.storage, state.reviews)
    # Keep paired evidence available when restarting on a different active digest.
    state.versions.registered.update(docs)
    state.preparation = PreparationQueue(state.ledger, state.versions)
    state.versions.restore()
    state.tasks = ParseScheduler(
        state.ledger, state.storage, state.assets, state.engine
    )
    state.ontology = getattr(state, "ontology_factory", Workbench)(
        state.storage / "ontology", path
    )
    state.tasks.on_publish = state.preparation.wake.set
    try:
        state.preparation.start()
        state.tasks.recover()
        yield
    finally:
        state.ontology.close()
        state.tasks.close()
        state.preparation.close()


app = FastAPI(title="解析审核工作台", version="2.0.0", lifespan=lifespan)


@app.exception_handler(sqlite3.OperationalError)
async def ledger_failure(request, exc):
    code = getattr(exc, "sqlite_errorcode", None)
    busy = (
        (code & 255) in (5, 6)
        if code is not None
        else str(exc) in ("database is locked", "database table is locked")
    )
    if not busy:
        raise exc
    return JSONResponse(
        {"detail": "Database busy. Check receipt before resubmitting."},
        503,
        headers={"Retry-After": "1"},
    )


docs = load()
api = APIRouter(
    prefix="/api/v1", responses={404: {"description": "文档、页或任务不存在"}}
)


@app.middleware("http")
async def private_responses(request, call_next):
    if request.method == "POST" and request.url.path.rstrip("/") == "/api/v1/batches":
        # Multipart spools before the endpoint runs. Reserve space for both copies.
        length = request.headers.get("content-length", "")
        if not length.isdecimal() or len(length) > 12:
            return JSONResponse({"detail": "需要明确上传长度"}, 411)
        size = int(length)
        if size > MAX_BATCH_BYTES + (1 << 20):
            return JSONResponse({"detail": "超过批次大小限制"}, 413)
        async with app.state.upload_lock:
            for path in (tempfile.gettempdir(), app.state.storage):
                if shutil.disk_usage(path).free < 2 * size + RESERVE_BYTES:
                    return JSONResponse({"detail": "上传暂存空间不足"}, 413)
            response = await call_next(request)
    else:
        response = await call_next(request)
    # Never echo rejected fields from stale clients in validation errors.
    if response.status_code == 422 and request.url.path.startswith(
        ("/api/v1/ontology/deepseek", "/api/v1/ontology/plans")
    ):
        response = JSONResponse({"detail": "本体构建请求参数无效"}, 422)
    response.headers["Cache-Control"] = "private, no-store"
    return response


route = "/documents/{document_id}"


def snapshot(fn):
    @wraps(fn)
    def read(*args, **kwargs):
        with app.state.versions.lock:
            return fn(*args, **kwargs)

    return read


def get(document_id: str):
    with app.state.versions.lock:
        sample = app.state.reviews.get(document_id)
    if sample is None:
        raise HTTPException(404, "文档不存在")
    return sample


@api.get("/retrieval", include_in_schema=False)
def retrieval(q: str = Query(min_length=1, max_length=256), field: str = "text"):
    from src.storage.runtime import mode, search

    if mode() == "legacy":
        raise HTTPException(404)
    try:
        return search(q, field)
    except (ValueError, OSError, KeyError):
        raise HTTPException(409, "索引未发布或校验失败") from None


@api.get("/documents")
def queue(
    q: str = "",
    review: Review | None = None,
    offset: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
) -> Queue:
    lock = app.state.versions.lock
    if not lock.acquire(timeout=1.5):
        raise HTTPException(503, "Review snapshot busy", headers={"Retry-After": "1"})
    try:
        summaries = app.state.ledger.summaries(tuple(app.state.reviews.values()))
    finally:
        lock.release()
    items = [
        s
        for s in map(_visible_summary, summaries)
        if q.casefold() in s.name.casefold() and review in (None, s.review)
    ]
    return Queue(total=len(items), items=items[offset : offset + limit])


@api.get(route)
@snapshot
def detail(document_id: str) -> Summary:
    return _visible_summary(app.state.ledger.state(get(document_id)).summary)


def _visible_summary(summary: Summary) -> Summary:
    stale = summary.gate_version != summary.version
    for purpose in (summary.gate.terms, summary.gate.rag, summary.gate.cq):
        if stale or summary.quality == "FAILED" or purpose.decision != "pass":
            purpose.released = []
    if summary.waiver is not None and (
        stale
        or summary.waiver.version != summary.version
        or summary.waiver.gate_version != summary.gate_version
        or summary.waiver.result_sha256 != summary.result_sha256
    ):
        summary.waiver = None
    return summary


pdf_type = {
    "content": {"application/pdf": {"schema": {"type": "string", "format": "binary"}}}
}


@api.get(
    route + "/pdf",
    response_class=FileResponse,
    responses={200: pdf_type, 206: pdf_type, 416: {"description": "Range 越界"}},
)
def pdf(document_id: str, range_header: str | None = Header(None, alias="Range")):
    return FileResponse(
        get(document_id)[1],
        media_type="application/pdf",
        headers={"Cache-Control": "private, no-store", "Content-Disposition": "inline"},
    )


@api.get(route + "/pages/{physical_page}")
def page(document_id: str, physical_page: int) -> Page:
    sample = get(document_id)
    pages = sample[2]
    if not 1 <= physical_page <= len(pages):
        raise HTTPException(404, "无此物理页")
    return app.state.ledger.state(sample).page(pages[physical_page - 1])


@api.get(route + "/preview")
def preview(document_id: str) -> Reading:
    sample = get(document_id)
    return reading(
        sample, app.state.ledger.state(sample), app.state.ledger.archive(sample)
    )


@api.get(
    route + "/pages/{physical_page}/images/{block_index}",
    response_class=Response,
    responses={200: {"content": {"image/webp": {}}}},
)
def image(document_id: str, physical_page: int, block_index: int):
    sample = get(document_id)
    return illustration(
        sample, physical_page, block_index, app.state.ledger.archive(sample)
    )


@api.get(
    route + "/pages/{physical_page}/raster",
    response_class=Response,
    responses={200: {"content": {"image/png": {}}}},
)
def fallback(document_id: str, physical_page: int):
    return raster(get(document_id), physical_page)


@api.get(route + "/issues")
def issues(document_id: str) -> list[Issue]:
    state = app.state.ledger.state(get(document_id))
    return [
        issue.model_copy(update={"id": f"{state.summary.gate_version}:{i}"})
        for i, issue in enumerate(state.issues)
    ]


@api.get(route + "/audit")
def audit(document_id: str) -> list[Event]:
    return app.state.ledger.audit(get(document_id))


errors = {409: {"model": Conflict}}


@snapshot
def submit(document_id, command):
    if document_id not in app.state.reviews:
        with app.state.ledger.transaction() as db:
            active = db.execute(
                """SELECT coalesce(json_extract(h.state, '$.summary.version'), 0)
                   FROM active_results r LEFT JOIN heads h
                   ON h.batch=r.document_id || ':' || r.result_sha256
                   WHERE r.document_id=?""",
                (document_id,),
            ).fetchone()
            if active:
                return JSONResponse(
                    Conflict(
                        code="version_conflict", current_version=active[0]
                    ).model_dump(),
                    409,
                )
    try:
        return app.state.ledger.submit(get(document_id), command)
    except HTTPException as exc:
        if exc.status_code != 409:
            raise
        return JSONResponse(
            Conflict(code="version_conflict", current_version=exc.detail).model_dump(),
            409,
        )


@api.post(route + "/patches", response_model=Revision, responses=errors)
def patch(document_id: str, body: Patch):
    return submit(document_id, body)


@api.post(route + "/review", response_model=Revision, responses=errors)
def review(document_id: str, body: Transition):
    return submit(document_id, body)


@api.post(route + "/waiver", response_model=Revision, responses=errors)
def waiver(document_id: str, body: WaiverCommand):
    return submit(document_id, body)


@api.post(route + "/waiver/revoke", response_model=Revision, responses=errors)
def revoke_waiver(document_id: str, body: RevokeWaiver):
    return submit(document_id, body)


@api.post(route + "/recompute", status_code=202, response_model=Job, responses=errors)
@snapshot
def recompute(document_id: str, body: Command, tasks: BackgroundTasks):
    result = submit(document_id, body)
    if isinstance(result, Job):
        tasks.add_task(app.state.ledger.run, get(document_id), result.id)
    return result


@api.get(route + "/jobs/{job_id}", response_model=Job)
def job(document_id: str, job_id: str):
    return app.state.ledger.job(get(document_id), job_id)


app.include_router(api)
app.include_router(upload_router)
app.include_router(ontology_router)

if __name__ == "__main__":
    Path("openapi.json").write_text(
        json.dumps(app.openapi(), ensure_ascii=False, indent=2) + "\n", encoding="utf8"
    )
