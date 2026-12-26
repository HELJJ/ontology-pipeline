"""Publish one reviewed MinerU archive at a time."""

import argparse
import hashlib
import json
import re
import stat
import tempfile
import zipfile
import zlib
from pathlib import Path

LIMIT = 256 * 1024**2
TEXT = {"middle_json.json", "structured_content.json", "markdown.md"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def check_path(path, directory=False):
    info = path.lstat()
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    require(
        kind(info.st_mode)
        and not getattr(info, "st_file_attributes", 0)
        & stat.FILE_ATTRIBUTE_REPARSE_POINT,
        f"Unsafe path: {path}",
    )
    return info.st_size


def transfer(source, target, size):
    """Bound reads by the declared size and consume to EOF for ZipExtFile CRC."""
    digest = hashlib.sha256()
    with target.open("xb") as out:
        while block := source.read(min(1024**2, size + 1)):
            size -= len(block)
            require(size >= 0, f"Too large: {target.name}")
            digest.update(block)
            out.write(block)
    require(size == 0, f"Truncated: {target.name}")
    return digest.hexdigest()


def read_record(folder):
    data = json.loads((folder / "record.json").read_text("utf8"))
    require(
        data["sha256"] == folder.name and data["parse_status"] == "success",
        "M2 identity or status mismatch",
    )
    for key in ("size_bytes", "page_count"):
        require(type(data[key]) is int and 0 < data[key] <= LIMIT, f"Invalid {key}")
    for key in ("task_id", "file_id"):
        require(isinstance(data[key], str) and data[key].strip(), f"Missing {key}")
    level = data["preflight_level"]
    require(
        level == "PASS"
        or (level == "WARNING" and data["recovery"]["verified"] is True),
        "Unverified preflight",
    )
    return data


def validate_member(item):
    name = item.orig_filename
    parts = name.removesuffix("/").split("/")
    require(
        name == item.filename
        and len(parts) <= 16
        and all(
            re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*", part)
            and not part.endswith(".")
            and not re.fullmatch(
                r"CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9]", part.split(".")[0], re.IGNORECASE
            )
            for part in parts
        ),
        f"Unsafe ZIP name: {name!r}",
    )
    mode = stat.S_IFMT(item.external_attr >> 16)
    require(
        mode in (0, stat.S_IFDIR if item.is_dir() else stat.S_IFREG)
        and not item.flag_bits & 1
        and not item.external_attr & 0x400
        and item.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED),
        f"Unsupported member: {name}",
    )
    if item.is_dir():
        require(
            parts[0] == "images" and item.file_size == 0, f"Invalid directory: {name}"
        )
    else:
        require(
            0 < item.file_size <= LIMIT
            and (
                name in TEXT or (name.startswith("images/") and name.endswith(".webp"))
            ),
            f"Invalid file or size: {name}",
        )


def extract(folder, files):
    raw = folder / "raw"
    (raw / "images").mkdir(parents=True)
    with zipfile.ZipFile(folder / "result.zip") as archive:
        entries = archive.infolist()
        require(
            len(entries) <= 10000 and sum(i.file_size for i in entries) <= 4 * LIMIT,
            "ZIP expansion limit exceeded",
        )
        names = {}
        explicit = set()
        for item in entries:
            validate_member(item)
            name = item.filename.rstrip("/")
            require(name.lower() not in explicit, f"Duplicate: {name}")
            explicit.add(name.lower())
            require(names.setdefault(name.lower(), name) == name, "Case mismatch")
            target = raw / name
            for parent in target.relative_to(raw).parents:
                key = parent.as_posix()
                require(
                    names.setdefault(key.lower(), key) == key, "Directory case mismatch"
                )
            with archive.open(item) as stream:
                if item.is_dir():
                    require(not stream.read(1), "Nonempty directory")
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    digest = transfer(stream, target, item.file_size)
                    files["raw/" + name] = {
                        "size_bytes": item.file_size,
                        "sha256": digest,
                        "crc32": f"{item.CRC:08x}",
                    }
    return raw


def references(node):
    if isinstance(node, dict):
        for key, value in node.items():
            if key in ("image_path", "image_source"):
                yield value
            else:
                yield from references(value)
    elif isinstance(node, list):
        for value in node:
            yield from references(value)


def document_links(raw):
    """Only permit text links attested by both JSON views. Never follow URLs."""
    middle, structured = [
        json.loads((raw / name).read_bytes())
        for name in ("middle_json.json", "structured_content.json")
    ]
    for mp, sp in zip(middle["pages"], structured["pages"], strict=True):
        for m, s in zip(mp.get("blocks", []), sp["blocks"], strict=True):
            if (
                m["type"] not in {"text", "ref_text", "page_footnote"}
                or s["type"] != m["type"]
            ):
                continue
            for part in m["content"]:
                if part["type"] != "hyperlink":
                    continue
                url = part["url"]
                require(
                    re.fullmatch(r"https?://[a-zA-Z0-9.-]+/[a-zA-Z0-9._/()-]*", url)
                    or (
                        m["type"] == "page_footnote"
                        and re.fullmatch(r"mailto:[a-zA-Z0-9._+-]+@[a-zA-Z0-9.-]+", url)
                    ),
                    "Invalid document hyperlink",
                )
                label = "".join(item["content"] for item in part["content"])
                require(
                    label and "[" not in label and "]" not in label,
                    "Invalid hyperlink label",
                )
                if url.startswith("mailto:"):
                    require(url == "mailto:" + label, "Email label mismatch")
                url = url.replace("(", "%28").replace(")", "%29")
                token = f"[{label}]({url})"
                require(token in s["content"], "Hyperlink mismatch")
                yield token


def verify_content(raw, pages, files):
    images = {key[4:] for key in files if key.startswith("raw/images/")}
    links = {}
    for name in sorted(TEXT):
        text = (raw / name).read_text("utf8")
        require(text.strip(), f"Empty {name}")
        if name == "markdown.md":
            if re.search(r"\]\((?:https?://|mailto:)", text):
                for token in document_links(raw):
                    text, count = re.subn(
                        r"(?<!!)" + re.escape(token), "", text, count=1
                    )
                    require(count == 1, "Unmatched Markdown text link")
            targets = re.findall(r"\]\(([^)\n]*)\)", text)
            require(
                len(targets) == text.count("](") and set(targets) <= images,
                "Unresolved Markdown target",
            )
        else:
            doc = json.loads(text)
            meta = doc["metadata"]
            require(
                meta["producer"]["name"] == "mineru"
                and meta["file_suffix"] == "pdf"
                and meta["document"]["page_count"] == pages
                and doc["is_full_document"] is True
                and len(doc["pages"]) == pages
                and all(page["page_idx"] == i for i, page in enumerate(doc["pages"])),
                f"Source or page mismatch: {name}",
            )
            targets = list(references(doc))
            require(set(targets) == images, f"Image inventory mismatch: {name}")
        links[name] = targets
    return links


def inventory(root):
    check_path(root, True)
    for path in root.iterdir():
        if path.is_dir():
            yield path.name + "/"
            for child in inventory(path):
                yield path.name + "/" + child
        else:
            check_path(path)
            yield path.name


def compare(old, new):
    # Downstream modules own siblings such as normalized/. Never traverse them.
    check_path(old, True)
    expected = {"manifest.json", "record.json", "result.zip"}
    for name in expected:
        check_path(old / name)
    raw = set(inventory(new / "raw"))
    require(set(inventory(old / "raw")) == raw, "Existing inventory conflicts")
    expected.update("raw/" + name for name in raw)
    for name in expected:
        if not name.endswith("/"):
            with (old / name).open("rb") as a, (new / name).open("rb") as b:
                while True:
                    block = b.read(1024**2)
                    require(
                        a.read(1024**2) == block, f"Existing bytes conflict: {name}"
                    )
                    if not block:
                        break


def reviewed_digest(review, record, zip_size):
    """Match the M2 review's provenance table by digest, never by column order."""
    rows = {}
    for line in review.read_text("utf8").splitlines():
        if line.startswith("|"):
            label, *cells = line.strip("|").split("|")
            rows.setdefault(label, cells)
    sha = record["sha256"]
    columns = [
        i for i, cell in enumerate(rows["原件 SHA-256"]) if cell.startswith(f"[{sha}](")
    ]
    require(len(columns) == 1, "Missing or ambiguous source in review")
    col = columns[0]
    require(
        rows["原件字节数、物理页、M1"][col]
        == f"{record['size_bytes']:,} · {record['page_count']} · {record['preflight_level']}"
        and rows["任务 / 文件 ID"][col] == f"{record['task_id']} / {record['file_id']}"
        and rows["ZIP 字节数、解析模式"][col].startswith(f"{zip_size:,} · "),
        "Review provenance mismatch",
    )
    return rows["ZIP SHA-256"][col]


def publish(source, output, zip_sha256, review=None):
    check_path(source, True)
    require(
        re.fullmatch("[0-9a-f]{64}", source.name), "Expected SHA256 input directory"
    )
    output = output.resolve()
    require(not output.is_relative_to(source.resolve()), "Output inside source")
    output.mkdir(parents=True, exist_ok=True)
    dest = output / source.name
    with tempfile.TemporaryDirectory(dir=output, prefix=".m3-") as tmp:
        stage = Path(tmp) / source.name
        stage.mkdir()
        files = {}
        for name, limit in (("record.json", 1024**2), ("result.zip", LIMIT)):
            size = check_path(source / name)
            require(0 < size <= limit, f"Invalid size: {name}")
            with (source / name).open("rb") as stream:
                digest = transfer(stream, stage / name, size)
            files[name] = {"size_bytes": size, "sha256": digest}
        record = read_record(stage)
        if review:
            zip_sha256 = reviewed_digest(
                review, record, files["result.zip"]["size_bytes"]
            )
        require(files["result.zip"]["sha256"] == zip_sha256, "ZIP SHA256 mismatch")
        raw = extract(stage, files)
        for name in TEXT:
            size = check_path(source / name)
            require(
                size == files["raw/" + name]["size_bytes"]
                and (source / name).read_bytes() == (raw / name).read_bytes(),
                f"M2 loose file mismatch: {name}",
            )
        links = verify_content(raw, record["page_count"], files)
        manifest = {"version": 1, "source": record, "files": files, "references": links}
        (stage / "manifest.json").write_bytes(
            (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
        )
        if dest.exists() or dest.is_symlink():
            compare(dest, stage)
            status = "unchanged"
        else:
            stage.rename(dest)
            status = "published"
        return {
            "doc_dir": str(dest),
            "status": status,
            "files": len(files),
            "references": {name: len(items) for name, items in links.items()},
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="M2 directory named by PDF SHA256")
    trust = parser.add_mutually_exclusive_group(required=True)
    trust.add_argument("--review", type=Path, help="M2-review.md provenance table")
    trust.add_argument(
        "--zip-sha256", help="Independently verified ZIP digest for this PDF"
    )
    parser.add_argument("--output", type=Path, required=True, help="M3 collection root")
    args = parser.parse_args()
    try:
        print(
            json.dumps(publish(args.source, args.output, args.zip_sha256, args.review))
        )
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        RuntimeError,
        zipfile.BadZipFile,
        EOFError,
        zlib.error,
    ) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
