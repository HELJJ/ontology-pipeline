"""Local raster pass. Retain boxes, scores and source hashes."""

import hashlib
import json
from pathlib import Path

import pymupdf
from rapidocr_onnxruntime import RapidOCR

from scripts.m7_p0 import BASE, load
from scripts.m7_trial import PDF


def run():
    engine = RapidOCR(intra_op_num_threads=4, inter_op_num_threads=1, text_score=0.3)
    for r in reversed(load(BASE / "基线索引.csv")):
        n = r["编号"]
        if n not in ("3", "41"):
            continue
        out = Path("data/m7-repair-sandbox") / n
        out.mkdir(exist_ok=True)
        file = PDF[r["文件名"]]
        assert hashlib.sha256(file.read_bytes()).hexdigest() == r["SHA256"]
        with pymupdf.open(file) as doc:
            for i, p in enumerate(doc, 1):
                if i > 1 and p.get_text().strip():
                    continue
                pix = p.get_pixmap(dpi=180)
                buf = pix.tobytes()
                (out / f"{i}.png").write_bytes(buf)
                lines, _ = engine(buf)
                print(n, i, len(lines or []), flush=True)
                (out / f"{i}.json").write_text(
                    json.dumps(
                        {
                            "pdf": r["SHA256"],
                            "image": hashlib.sha256(buf).hexdigest(),
                            "size": [pix.width, pix.height],
                            "lines": lines or [],
                        },
                        ensure_ascii=False,
                    ),
                    encoding="utf8",
                )


if __name__ == "__main__":
    run()
