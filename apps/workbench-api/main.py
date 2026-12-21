import json
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Response, APIRouter, BackgroundTasks, FastAPI, Header, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse

from ledger import Ledger
from upload import router as upload_router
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
    Summary,
    Transition,
)
from samples import load
from reading import Reading, illustration, raster, reading


@asynccontextmanager
async def lifespan(app):
    home = Path(os.getenv("WB_HOME", Path(__file__).resolve().parents[2] / "data/workbench"))
    path = Path(os.getenv("WB_DB", home / "ledger.sqlite3"))
    if not path.is_absolute() or not home.is_absolute():
        raise ValueError("WB_HOME and WB_DB must be absolute")
    app.state.storage = home if os.getenv("WB_HOME") else path.with_suffix(".files")
    app.state.ledger = Ledger(path)
    app.state.reviews = app.state.ledger.register(docs)
    app.state.ledger.recover()
    yield


app = FastAPI(title="解析审核工作台", version="2.0.0", lifespan=lifespan)
docs = load()
api = APIRouter(
    prefix="/api/v1", responses={404: {"description": "文档、页或任务不存在"}}
)


@app.middleware("http")
async def private_responses(request, call_next):
    response = await call_next(request)
    response.headers["Cache-Control"] = "private, no-store"
    return response


route = "/documents/{document_id}"


def get(document_id: str):
    sample = app.state.reviews.get(document_id)
    if sample is None:
        raise HTTPException(404, "文档不存在")
    return sample


@api.get("/documents")
def queue(
    q: str = "",
    review: Review | None = None,
    offset: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
) -> Queue:
    items = [
        s
        for s in map(detail, app.state.reviews.copy())
        if q.casefold() in s.name.casefold() and review in (None, s.review)
    ]
    return Queue(total=len(items), items=items[offset : offset + limit])


@api.get(route)
def detail(document_id: str) -> Summary:
    summary = app.state.ledger.state(get(document_id)).summary
    stale = summary.gate_version != summary.version
    for purpose in (summary.gate.terms, summary.gate.rag, summary.gate.cq):
        if stale or summary.quality == "FAILED" or purpose.decision != "pass":
            purpose.released = []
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
    return reading(sample, app.state.ledger.state(sample))


@api.get(route + "/pages/{physical_page}/images/{block_index}", response_class=Response,
         responses={200: {"content": {"image/webp": {}}}})
def image(document_id: str, physical_page: int, block_index: int):
    return illustration(get(document_id), physical_page, block_index)


@api.get(route + "/pages/{physical_page}/raster", response_class=Response,
         responses={200: {"content": {"image/png": {}}}})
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


errors = {409: {"model": Conflict}, 501: {"description": "W0 只读，未启用写入与调度"}}


def submit(document_id, command):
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


@api.post(route + "/recompute", status_code=202, response_model=Job, responses=errors)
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

if __name__ == "__main__":
    Path("openapi.json").write_text(
        json.dumps(app.openapi(), ensure_ascii=False, indent=2) + "\n", encoding="utf8"
    )
