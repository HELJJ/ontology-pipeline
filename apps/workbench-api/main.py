import json
from pathlib import Path

from fastapi import APIRouter, FastAPI, Header, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse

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

app = FastAPI(title="解析审核工作台", version="1.0.0")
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
    if document_id not in docs:
        raise HTTPException(404, "文档不存在")
    return docs[document_id]


@api.get("/documents")
def queue(
    q: str = "",
    review: Review | None = None,
    offset: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
) -> Queue:
    items = [
        s
        for s, *_ in docs.values()
        if q.casefold() in s.name.casefold() and review in (None, s.review)
    ]
    return Queue(total=len(items), items=items[offset : offset + limit])


@api.get(route)
def detail(document_id: str) -> Summary:
    return get(document_id)[0]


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
    pages = get(document_id)[2]
    if not 1 <= physical_page <= len(pages):
        raise HTTPException(404, "无此物理页")
    return pages[physical_page - 1]


@api.get(route + "/issues")
def issues(document_id: str) -> list[Issue]:
    return get(document_id)[3]


@api.get(route + "/audit")
def audit(document_id: str) -> list[Event]:
    get(document_id)
    return []


errors = {409: {"model": Conflict}, 501: {"description": "W0 只读，未启用写入与调度"}}


def readonly(document_id, command):
    version = get(document_id)[0].version
    if command.base_version != version:
        return JSONResponse(
            Conflict(code="version_conflict", current_version=version).model_dump(), 409
        )
    raise HTTPException(501, "W0 只读")


@api.post(route + "/patches", response_model=Revision, responses=errors)
def patch(document_id: str, body: Patch):
    return readonly(document_id, body)


@api.post(route + "/review", response_model=Revision, responses=errors)
def review(document_id: str, body: Transition):
    return readonly(document_id, body)


@api.post(route + "/recompute", status_code=202, response_model=Job, responses=errors)
def recompute(document_id: str, body: Command):
    return readonly(document_id, body)


@api.get(route + "/jobs/{job_id}", response_model=Job)
def job(document_id: str, job_id: str):
    get(document_id)
    raise HTTPException(404, "任务不存在")


app.include_router(api)

if __name__ == "__main__":
    Path("openapi.json").write_text(
        json.dumps(app.openapi(), ensure_ascii=False, indent=2) + "\n", encoding="utf8"
    )
