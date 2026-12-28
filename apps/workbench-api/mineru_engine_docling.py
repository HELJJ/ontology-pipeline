"""Read existing benchmark provenance only. Docling cannot produce M3 evidence."""

from pathlib import Path

from models import Block
from samples import check, docling_blocks, read


def comparison(run: Path, pdf: Path, archive: Path) -> list[list[Block]]:
    """Bind a legacy pair to a verified MinerU archive before displaying it."""
    from stream_hash import file_digest

    with pdf.open("rb") as source:
        check(file_digest(source, "sha256").hexdigest() == archive.name)
    for engine in ("mineru", "docling"):
        meta = read(run / engine / "meta.json")
        check(meta["status"] == "success" and meta["file_name"] == pdf.name)
    for name in ("middle_json.json", "structured_content.json"):
        check(read(run / "mineru" / name) == read(archive / "raw" / name))
    doc = read(run / "docling/output.json")
    check(doc["schema_name"] == "DoclingDocument")
    check(
        doc["origin"]["mimetype"] == "application/pdf"
        and doc["origin"]["filename"] == pdf.name
    )
    count = read(archive / "record.json")["page_count"]
    check(len(doc["pages"]) == count)
    pages = [[] for _ in range(count)]
    for i in range(1, count + 1):
        page = doc["pages"][str(i)]
        check(
            page["page_no"] == i
            and min(page["size"]["width"], page["size"]["height"]) > 0
        )
    seen = set()
    for n, block in docling_blocks(doc):
        check(1 <= n <= count and block.id not in seen and block.bbox is not None)
        seen.add(block.id)
        pages[n - 1].append(block)
    check(seen)
    return pages
