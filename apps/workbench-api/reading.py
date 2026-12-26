"""Read-only, document-scoped views of verified MinerU output and original PDFs."""

import json
from hashlib import sha256
from io import BytesIO
from threading import Lock
from zipfile import BadZipFile, ZipFile

import pymupdf
from fastapi import HTTPException, Response

from models import Block, Model, Version
from samples import source_dir


class ReadingBlock(Model):
    original: Block
    revised: Block | None
    captions: list[str]
    footnotes: list[str]
    image: bool


class Reading(Model):
    version: Version
    pages: list[list[ReadingBlock]]


def archive(sample, root=None):
    summary = sample[0]
    try:
        data = (
            (root or source_dir(summary.id, summary.result_sha256)) / "result.zip"
        ).read_bytes()
        if sha256(data).hexdigest() != summary.result_sha256:
            raise ValueError()
        return ZipFile(BytesIO(data))
    except (OSError, BadZipFile, ValueError) as exc:
        raise HTTPException(503, "MinerU 归档不可读或摘要不一致") from exc


def reading(sample, state, root=None):
    with archive(sample, root) as z:
        raw = json.loads(z.read("structured_content.json"))["pages"]
        available = set(z.namelist())
    pages = []
    for p, source in zip(sample[2], raw, strict=True):
        original = [b for b in p.blocks if b.source == "mineru"]
        current = [b for b in state.page(p).blocks if b.source == "mineru"]
        pages.append(
            [
                ReadingBlock(
                    original=b,
                    revised=c if c != b else None,
                    captions=[x["content"] for x in item.get("captions", [])],
                    footnotes=[x["content"] for x in item.get("footnotes", [])],
                    image=item.get("image_source") in available,
                )
                for b, c, item in zip(
                    original, current, source.get("blocks", []), strict=True
                )
            ]
        )
    return Reading(version=state.summary.version, pages=pages)


def illustration(sample, physical_page, block_index, root=None):
    # Only use a numeric position in the verified archive. Never resolve a user path.
    with archive(sample, root) as z:
        pages = json.loads(z.read("structured_content.json"))["pages"]
        if 1 <= physical_page <= len(pages):
            blocks = pages[physical_page - 1].get("blocks", [])
            if 0 <= block_index < len(blocks):
                name = blocks[block_index].get("image_source", "")
                if name and name.endswith(".webp") and name in z.namelist():
                    return Response(z.read(name), media_type="image/webp")
    raise HTTPException(404, "此块没有解析图片")


# MuPDF's Python bindings must not render concurrently in different threads.
_render_lock = Lock()


def raster(sample, physical_page):
    if not 1 <= physical_page <= len(sample[2]):
        raise HTTPException(404, "无此物理页")
    try:
        data = sample[1].read_bytes()
        if sha256(data).hexdigest() != sample[0].id:
            raise HTTPException(409, "PDF 原件摘要已改变")
        with _render_lock, pymupdf.open(stream=data, filetype="pdf") as pdf:
            page = pdf[physical_page - 1]
            scale = min(2.5, 2400 / max(page.rect.width, page.rect.height))
            png = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale)).tobytes("png")
        return Response(png, media_type="image/png")
    except (OSError, RuntimeError, ValueError) as exc:
        raise HTTPException(503, "原件不可读或本机绘制失败") from exc
