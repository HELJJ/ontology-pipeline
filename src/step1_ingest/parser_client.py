"""MinerU 4.4.6 Tasks API. Run with python -m src.step1_ingest.parser_client."""

import argparse
import hashlib
import io
import json
import math
import os
import re
import tempfile
import threading
import time
import zipfile
import zlib
from pathlib import Path

import httpx
import yaml
from dotenv import dotenv_values

from .parsers.pdf.preflight import preflight

_ROOT = Path(__file__).resolve().parents[2]
_PREFLIGHT = threading.Lock()
_MAX = 256 * 1024 * 1024
_ACTIVE = {"waiting-file", "pending", "running"}
_FAILED = {"failed", "canceled", "partial"}


class ParseError(Exception):
    """Safe to display without response bodies, URLs or credentials."""


def inspect(path: Path) -> dict:
    if not path.is_file() or path.suffix.lower() != ".pdf":
        raise ParseError("Expected a single PDF file")
    with _PREFLIGHT:  # PyMuPDF shares its warning buffer across threads.
        report = preflight([path])
    if report["source_errors"] or len(report["documents"]) != 1:
        raise ParseError("BLOCKED: cannot verify source")
    doc = report["documents"][0]
    if doc["preflight_status"] != "success" or doc["preflight_level"] not in {
        "PASS",
        "WARNING",
    }:
        raise ParseError(f"BLOCKED: {doc['access_status']} ({doc['preflight_status']})")
    return {
        k: doc[k]
        for k in ("sha256", "size_bytes", "page_count", "preflight_level", "recovery")
    }


def _identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,160}", value):
        raise ParseError("Invalid task/file ID")
    return value


def _validate(folder, count):
    # Never extract paths supplied by the archive. Keep the ZIP for referenced assets.
    with zipfile.ZipFile(folder / "result.zip") as archive:
        names = archive.namelist()
        if (
            len(names) != len(set(names))
            or sum(i.file_size for i in archive.infolist()) > 4 * _MAX
        ):
            raise ParseError("Invalid or oversized ZIP")
        counts = None
        for name in ("markdown.md", "middle_json.json", "structured_content.json"):
            if name not in names or archive.getinfo(name).file_size > _MAX:
                raise ParseError(f"Missing or oversized {name}")
            raw = archive.read(name)
            text = raw.decode("utf-8")
            if name.endswith(".md"):
                if not text.strip():
                    raise ParseError("Empty Markdown")
            else:
                pages = json.loads(text)["pages"]
                # MinerU omits blocks in middle only on empty pages. Require
                # an explicit matching empty array in the structured view.
                if not isinstance(pages, list) or len(pages) != count:
                    raise ParseError(f"Page mismatch in {name}")
                lengths = []
                for i, page in enumerate(pages):
                    if (
                        not isinstance(page, dict)
                        or type(page.get("page_idx")) is not int
                        or page["page_idx"] != i
                    ):
                        raise ParseError(f"Page mismatch in {name}")
                    if name == "middle_json.json" and set(page) == {"page_idx"}:
                        lengths.append(0)
                    elif isinstance(page.get("blocks"), list):
                        lengths.append(len(page["blocks"]))
                    else:
                        raise ParseError(f"Invalid blocks in {name}")
                if not any(lengths):
                    raise ParseError(f"No blocks in {name}")
                if counts is not None and counts != lengths:
                    raise ParseError("Block counts differ between views")
                counts = lengths
            (folder / name).write_bytes(raw)


class _Session:
    def __init__(self, client, timeout, retries):
        self.client = client
        self.deadline = time.monotonic() + timeout
        self.retries = retries

    def remaining(self):
        left = self.deadline - time.monotonic()
        if left <= 0:
            raise ParseError("MinerU timeout")
        return left

    def request(self, method, path, *, target=None, **kwargs):
        retries = self.retries if method == "GET" else 0
        for attempt in range(retries + 1):
            try:
                with self.client.stream(
                    method, path, timeout=self.remaining(), **kwargs
                ) as response:
                    code = response.status_code
                    if response.is_success:
                        if method == "PUT":
                            return
                        limit = _MAX if target else 1024**2
                        with target.open("wb") if target else io.BytesIO() as out:
                            for chunk in response.iter_bytes(65536):
                                self.remaining()
                                if out.tell() + len(chunk) > limit:
                                    raise ParseError("Response too large")
                                out.write(chunk)
                            if target:
                                return
                            out.seek(0)
                            return json.load(out)
                    if code not in {408, 429, 500, 502, 503, 504} or attempt == retries:
                        raise ParseError(f"{method} HTTP {code}")
            except httpx.TransportError as exc:
                if attempt == retries:
                    raise ParseError(f"{method} {type(exc).__name__}") from None
            time.sleep(min(2**attempt, self.remaining()))

    def link(self, url, path):
        if not isinstance(url, str) or url != str(self.client.base_url.join(path)):
            raise ParseError("Unexpected MinerU transfer URL")
        return path

    def run(self, path, doc, pending, folder, resume_only):
        digest = doc["sha256"]
        if pending.exists():
            if not pending.stat().st_size:
                raise ParseError(
                    "Submission outcome unknown. Check 230 before retrying."
                )
            state = json.loads(pending.read_text("utf-8"))
            if state["server"] != str(self.client.base_url):
                raise ParseError("Pending task belongs to another server")
        else:
            if resume_only:
                raise ParseError("No pending task for this digest")
            payload = {
                "tier": "standard",
                "ocr_mode": "auto",
                "output_formats": ["default"],
                "files": [
                    {
                        "file_name": path.name,
                        "bytes": doc["size_bytes"],
                        "sha256sum": digest,
                    }
                ],
            }
            # Reserve before POST. An ambiguous timeout must never trigger a second POST.
            pending.touch(exist_ok=False)
            created = self.request("POST", "/v1/tasks", json=payload)
            (item,) = created["files"]
            if item["file_name"] != path.name:
                raise ParseError("Unexpected input name")
            state = {
                "server": str(self.client.base_url),
                "task_id": _identifier(created["task_id"]),
                "file_id": _identifier(item["file_id"]),
                "name": path.name,
            }
            pending.write_text(json.dumps(state), encoding="utf-8")
        task = _identifier(state["task_id"])
        file = _identifier(state["file_id"])
        endpoint = f"/v1/tasks/{task}"
        uploaded = False
        interval = 1.0
        while True:
            result = self.request("GET", endpoint)
            (item,) = result["files"]
            if (
                result["task_id"] != task
                or item["file_id"] != file
                or item["file_name"] != state["name"]
                or item["bytes"] != doc["size_bytes"]
                or result["output_formats"] != ["default"]
            ):
                raise ParseError("Task identity mismatch")
            status, stage = result["status"], item["status"]
            if status == stage == "completed":
                link = self.link(item["result_url"], f"/v1/files/{file}/content")
                self.request("GET", link, target=folder / "result.zip")
                _validate(folder, doc["page_count"])
                return dict(doc, task_id=task, file_id=file, parse_status="success")
            if status in _FAILED or stage in _FAILED:
                reason = status if status in _FAILED else stage
                raise ParseError(f"Task {task} failed ({reason})")
            if status not in _ACTIVE or stage not in _ACTIVE | {"completed"}:
                raise ParseError("Invalid task state")
            if stage == "waiting-file" and not uploaded and item.get("upload"):
                if resume_only:
                    raise ParseError(f"Task {task} still requires upload")
                upload = item["upload"]
                link = self.link(upload["url"], f"{endpoint}/uploads/{file}")
                if httpx.Headers(upload["headers"]) != httpx.Headers(
                    {"Content-Type": "application/octet-stream"}
                ):
                    raise ParseError("Unexpected upload headers")
                with path.open("rb") as source:
                    data = source.read(_MAX + 1)
                if hashlib.sha256(data).hexdigest() != digest:
                    raise ParseError("Source changed after preflight")
                self.request("PUT", link, headers=upload["headers"], content=data)
                del data
                uploaded = True
            time.sleep(min(interval, self.remaining()))
            interval = min(interval * 1.25, 5)


class MinerUClient:
    def __init__(self):
        config = yaml.safe_load((_ROOT / "configs/settings.yaml").read_text("utf-8"))[
            "parser"
        ]
        env = {**dotenv_values(_ROOT / ".env", interpolate=False), **os.environ}
        url = config["mineru_url"]
        if url == "${PARSER_MINERU_URL}":
            url = env.get("PARSER_MINERU_URL") or ""
        self.url = url.removesuffix("/")
        self.timeout = float(config["timeout_seconds"])
        self.retries = int(config["get_retries"])
        limit = int(config["max_concurrency"])
        if (
            not math.isfinite(self.timeout)
            or self.timeout <= 0
            or not 0 <= self.retries <= 5
            or not 1 <= limit <= 16
        ):
            raise ParseError("Invalid MinerU limits")
        self.slots = threading.BoundedSemaphore(limit)

    def parse(
        self,
        path: Path,
        *,
        resume_only: bool = False,
        expected_sha256: str | None = None,
        output_root: Path | None = None,
    ):
        with self.slots:
            doc = inspect(path)
            if expected_sha256 is not None and doc["sha256"] != expected_sha256:
                raise ParseError("Source outside approved SHA256 list")
            if self.url != "http://10.13.14.230:5002":
                raise ParseError(
                    "Set PARSER_MINERU_URL to the verified 230 MinerU origin"
                )
            if doc["size_bytes"] > _MAX:
                raise ParseError("PDF exceeds 256 MiB")
            root = output_root or _ROOT / "data/parsed/mineru"
            if root.resolve() != root:
                raise ParseError("Refusing redirected output directory")
            root.mkdir(parents=True, exist_ok=True)
            dest = root / doc["sha256"]
            pending = dest.with_suffix(".pending")
            lock = dest.with_suffix(".lock")
            try:
                lock.touch(exist_ok=False)
            except FileExistsError:
                raise ParseError("Document locked") from None
            try:
                if dest.exists() or dest.is_symlink():
                    raise ParseError("Result already exists")
                if pending.is_symlink():
                    raise ParseError("Invalid pending state path")
                with (
                    tempfile.TemporaryDirectory(dir=root) as tmp,
                    httpx.Client(
                        base_url=self.url, trust_env=False, follow_redirects=False
                    ) as client,
                ):
                    folder = Path(tmp)
                    record = _Session(client, self.timeout, self.retries).run(
                        path, doc, pending, folder, resume_only
                    )
                    (folder / "record.json").write_text(
                        json.dumps(record, ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )
                    folder.rename(dest)
                    pending.unlink()
                    return record
            finally:
                lock.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--resume-only",
        action="store_true",
        help="Query and download an existing task using GET only",
    )
    mode.add_argument(
        "--check-only",
        action="store_true",
        help="Run M1 locally without network access",
    )
    args = parser.parse_args()
    try:
        result = (
            inspect(args.pdf)
            if args.check_only
            else MinerUClient().parse(args.pdf, resume_only=args.resume_only)
        )
    except ParseError as exc:
        parser.exit(1, f"{exc}\n")
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        httpx.HTTPError,
        httpx.InvalidURL,
        yaml.YAMLError,
        zipfile.BadZipFile,
        RuntimeError,
        zlib.error,
        EOFError,
        OverflowError,
    ) as exc:
        parser.exit(
            2, f"Configuration, pending state or result error ({type(exc).__name__})\n"
        )
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
