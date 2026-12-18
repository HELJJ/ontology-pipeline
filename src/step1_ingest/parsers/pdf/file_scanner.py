"""Discover local PDF sources without modifying the input tree."""

import hashlib
import os
import stat
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

CATEGORIES = ("corpus", "seed/spec", "seed/process", "seed/case")
DEFAULT_ROOTS = tuple(Path("data/raw") / name for name in CATEGORIES)


@dataclass(frozen=True)
class Source:
    path: Path
    category: str
    error: str | None = None


def category_for(path: Path) -> str:
    parts = [part.casefold() for part in path.parent.parts]
    for i in range(len(parts) - 1):
        if parts[i] == "raw":
            tail = parts[i + 1 :]
            for category in CATEGORIES:
                prefix = category.split("/")
                if tail[: len(prefix)] == prefix:
                    return category
    for i, part in enumerate(parts):
        if part == "corpus":
            return part
        if part == "seed" and i + 1 < len(parts):
            category = f"seed/{parts[i + 1]}"
            if category in CATEGORIES:
                return category
    return "external"


def _walk(path: Path, *, explicit: bool = False) -> Iterator[Source]:
    try:
        info = path.stat(follow_symlinks=explicit)
        if not explicit and (
            stat.S_ISLNK(info.st_mode)
            or getattr(info, "st_file_attributes", 0)
            & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            return
        if stat.S_ISDIR(info.st_mode):
            for child in path.iterdir():
                yield from _walk(child)
        elif path.suffix.lower() == ".pdf" and stat.S_ISREG(info.st_mode):
            yield Source(path, category_for(path))
        elif explicit or path.suffix.lower() == ".pdf":
            yield Source(
                path, category_for(path), "Expected an existing PDF or directory"
            )
    except OSError as exc:
        yield Source(path, category_for(path), str(exc))


def scan_files(paths: Iterable[Path] = DEFAULT_ROOTS) -> list[Source]:
    sources = {
        item.path: item
        for root in paths
        for item in _walk(Path(os.path.abspath(root)), explicit=True)
    }
    return sorted(sources.values(), key=lambda s: (str(s.path).casefold(), str(s.path)))


def fingerprint(path: Path) -> tuple[int, str, os.stat_result]:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        before = os.fstat(stream.fileno())
        while block := stream.read(1024 * 1024):
            digest.update(block)
    check_unchanged(path, before)
    return before.st_size, digest.hexdigest(), before


def check_unchanged(path: Path, before: os.stat_result) -> None:
    after = path.stat()
    if not os.path.samestat(before, after) or (before.st_size, before.st_mtime_ns) != (
        after.st_size,
        after.st_mtime_ns,
    ):
        raise OSError("Input changed during preflight")
