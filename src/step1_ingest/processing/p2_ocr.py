"""Offline independent dual-engine OCR runner & bbox verifier for pure-scan PDFs.

Uses two mutually independent local offline OCR engines distinct from upstream MinerU:
  1. RapidOCR (PP-OCRv4 ONNX via rapidocr_onnxruntime)
  2. Windows native WinRT OCR (Windows.Media.Ocr.OcrEngine, zh-Hans-CN)

Never synthesizes or simulates OCR output; fails closed when either engine is
unavailable, disagrees, or lacks bbox overlap.
"""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import pymupdf

WINRT_PS_SCRIPT = r"""
param([string]$ImgDir)
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Globalization.Language, Windows.Globalization, ContentType=WindowsRuntime]
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($WinRtTask, $ResultType) {
    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
    $netTask = $asTask.Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    $netTask.Result
}
$lang = [Windows.Globalization.Language]::new("zh-Hans-CN")
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
if ($null -eq $engine) {
    Write-Error "WinRT zh-Hans-CN OCR engine unavailable"
    exit 2
}
$out = @{}
foreach ($f in (Get-ChildItem -Path $ImgDir -Filter "*.png" | Sort-Object Name)) {
    $file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($f.FullName)) ([Windows.Storage.StorageFile])
    $stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
    $decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $w = [double]$decoder.PixelWidth
    $h = [double]$decoder.PixelHeight
    $bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
    $res = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
    $lines = @()
    foreach ($ln in $res.Lines) {
        $minX = 1e9; $minY = 1e9; $maxX = 0.0; $maxY = 0.0
        foreach ($wd in $ln.Words) {
            $r = $wd.BoundingRect
            if ($r.X -lt $minX) { $minX = $r.X }
            if ($r.Y -lt $minY) { $minY = $r.Y }
            if (($r.X + $r.Width) -gt $maxX) { $maxX = $r.X + $r.Width }
            if (($r.Y + $r.Height) -gt $maxY) { $maxY = $r.Y + $r.Height }
        }
        if ($maxX -gt $minX -and $maxY -gt $minY) {
            $lines += @{
                text = $ln.Text
                bbox = @([math]::Round($minX/$w, 4), [math]::Round($minY/$h, 4), [math]::Round($maxX/$w, 4), [math]::Round($maxY/$h, 4))
            }
        }
    }
    $out[$f.BaseName] = @{ text = $res.Text; width = $w; height = $h; lines = $lines }
    $stream.Dispose()
}
$out | ConvertTo-Json -Depth 6 -Compress
"""

_RAPID_SINGLETON: Any = None


def _ensure_rapidocr():
    global _RAPID_SINGLETON
    if _RAPID_SINGLETON is not None:
        return _RAPID_SINGLETON
    from rapidocr_onnxruntime import RapidOCR

    _RAPID_SINGLETON = RapidOCR()
    return _RAPID_SINGLETON


def ocr_canonical_text(text: str) -> str:
    """Lossless OCR canonicalization preserving digits/Chinese characters.

    Only normalizes OCR middle-dot between digits ('8·3·1' -> '8.3.1') and
    standard-code year dash ('3360.1一2023' -> '3360.1-2023').
    """
    from .p1_gate import canonical_verify_text

    c = canonical_verify_text(text)
    c = re.sub(r"(?<=\d)[·•](?=\d)", ".", c)
    c = re.sub(r"(?<=\d)一(?=(?:19|20)\d\d)", "-", c)
    return c


def box_containment(
    unit_box: list[float], line_box: list[float], pad: float = 0.025
) -> float:
    """Fraction of `line_box` area falling inside padded `unit_box`."""
    ax0, ay0, ax1, ay1 = (
        unit_box[0] - pad,
        unit_box[1] - pad,
        unit_box[2] + pad,
        unit_box[3] + pad,
    )
    bx0, by0, bx1, by1 = line_box
    ix = max(0.0, min(ax1, bx1) - max(ax0, bx0))
    iy = max(0.0, min(ay1, by1) - max(ay0, by0))
    area = max(1e-9, (bx1 - bx0) * (by1 - by0))
    return (ix * iy) / area


def union_bbox(sources: list[dict]) -> list[float] | None:
    boxes = [
        s["evidence"]["bbox"] for s in sources if s.get("evidence", {}).get("bbox")
    ]
    if (
        len(boxes) != len(sources)
        or not boxes
        or any(not (0 <= b[0] < b[2] <= 1 and 0 <= b[1] < b[3] <= 1) for b in boxes)
    ):
        return None
    return [
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    ]


def run_dual_engine_ocr(
    pdf_path: Path,
    *,
    sha256: str,
    doc_id: str | int,
    filename: str,
    dpi: int = 300,
    cache_path: Path | None = None,
) -> dict[str, Any]:
    """Run independent RapidOCR + Windows WinRT OCR on every page of a scanned PDF."""
    import hashlib

    if hashlib.sha256(pdf_path.read_bytes()).hexdigest() != sha256:
        raise ValueError("PDF digest mismatch")
    with pymupdf.open(pdf_path) as pdf:
        count = len(pdf)
    if cache_path and cache_path.is_file():
        cached = json.loads(cache_path.read_text(encoding="utf-8"))
        if (
            cached.get("sha256") == sha256
            and cached.get("dpi") == dpi
            and len(cached.get("pages", [])) == count
            and all(p["page"] == i for i, p in enumerate(cached["pages"], 1))
            and all("rapidocr" in p and "winrt" in p for p in cached["pages"])
        ):
            return cached

    rapid = _ensure_rapidocr()
    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        ps_path = td_path / "winrt_ocr.ps1"
        ps_path.write_text(WINRT_PS_SCRIPT, encoding="utf-8")
        page_meta: list[tuple[int, str, int, int, Path]] = []
        with pymupdf.open(pdf_path) as pdf:
            for idx in range(len(pdf)):
                pix = pdf[idx].get_pixmap(dpi=dpi)
                key = f"p{idx + 1:03d}"
                img_path = td_path / f"{key}.png"
                pix.save(str(img_path))
                page_meta.append((idx + 1, key, pix.width, pix.height, img_path))

        proc = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(ps_path),
                str(td_path),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        winrt_all = json.loads(proc.stdout)

        pages_out = []
        for pno, key, width, height, img_path in page_meta:
            res, _ = rapid(str(img_path))
            rapid_lines = []
            if res:
                for box, txt, score in res:
                    xs = [pt[0] / width for pt in box]
                    ys = [pt[1] / height for pt in box]
                    rapid_lines.append(
                        {
                            "text": txt,
                            "score": round(float(score), 4),
                            "bbox": [
                                round(min(xs), 4),
                                round(min(ys), 4),
                                round(max(xs), 4),
                                round(max(ys), 4),
                            ],
                        }
                    )
            wobj = winrt_all[key]
            pages_out.append(
                {
                    "page": pno,
                    "dpi": dpi,
                    "width": width,
                    "height": height,
                    "rapidocr": {
                        "text": "\n".join(x["text"] for x in rapid_lines),
                        "lines": rapid_lines,
                    },
                    "winrt": {"text": wobj["text"], "lines": wobj["lines"]},
                }
            )

    record = {
        "doc_id": str(doc_id),
        "filename": filename,
        "sha256": sha256,
        "engines": ["rapidocr_onnxruntime", "winrt_zh_Hans_CN"],
        "dpi": dpi,
        "pages": pages_out,
    }
    if cache_path:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(
            json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    return record


def verify_scan_cover(
    info: tuple[str, str, str],
    cover_units: list[dict],
    ocr_doc: dict[str, Any] | None,
    expected_sha256: str,
) -> tuple[bool, str]:
    """Require exact agreement on code, category and title."""
    if not ocr_doc or ocr_doc.get("sha256") != expected_sha256:
        return False, "缺少独立双引擎OCR核验"
    pages = ocr_doc.get("pages") or []
    if not pages:
        return False, "缺少独立双引擎OCR核验"
    p1 = pages[0]
    if "rapidocr" not in p1 or "winrt" not in p1:
        return False, "双引擎OCR不完整"

    r_front = ocr_canonical_text(p1["rapidocr"].get("text", ""))
    w_front = ocr_canonical_text(p1["winrt"].get("text", ""))
    code = ocr_canonical_text(info[0])
    title = ocr_canonical_text(info[2])
    if not code or not title:
        return False, "封面编号或题名缺失"
    if code not in r_front or code not in w_front:
        return False, "双引擎封面编号未互证"
    if title not in r_front:
        return False, "引擎1封面题名未互证"

    # Verify standard category line (e.g. 中华人民共和国铁道行业标准 / 国家标准 / 地方标准).
    cat_lines = [
        ocr_canonical_text(u["text"])
        for u in cover_units
        if re.search(r"(?:行业标准|国家标准|地方标准|团体标准)", u["text"])
    ]
    for cat in cat_lines:
        if cat not in r_front or cat not in w_front:
            return False, "双引擎封面标准类别未互证"

    if not cat_lines:
        return False, "标准类别缺失"
    if title not in w_front:
        return False, "引擎2封面题名未互证"
    return True, "双引擎编号、题名及类别完全一致"


def verify_scan_unit_bbox(
    unit: dict,
    ocr_doc: dict[str, Any],
    info: tuple[str, str, str],
) -> tuple[bool, str, dict[str, Any]]:
    """Require exact text + bbox corroboration from BOTH independent OCR engines."""
    pages = ocr_doc.get("pages") or []
    src_pages = {s["physical_page"] for s in unit["sources"]}
    if len(src_pages) != 1:
        return False, "跨页单元未核验", {}
    pno = next(iter(src_pages))
    if not 1 <= pno <= len(pages):
        return False, "页码越界", {}
    pg = pages[pno - 1]
    ub = union_bbox(unit["sources"])
    if not ub:
        return False, "缺少坐标溯源", {}

    ct = ocr_canonical_text(unit["text"])
    if not ct:
        return False, "空文本", {}

    # Running header code corroboration on non-cover pages when standard carries running header.
    code = ocr_canonical_text(info[0])
    header_ok = True
    if info[1] and code:
        r_page = ocr_canonical_text(pg["rapidocr"].get("text", ""))
        w_page = ocr_canonical_text(pg["winrt"].get("text", ""))
        if code not in r_page or code not in w_page:
            header_ok = False

    r_lines = [
        ln
        for ln in pg["rapidocr"].get("lines", [])
        if ln.get("bbox") and box_containment(ub, ln["bbox"]) >= 0.45
    ]
    w_lines = [
        ln
        for ln in pg["winrt"].get("lines", [])
        if ln.get("bbox") and box_containment(ub, ln["bbox"]) >= 0.45
    ]
    r_local = ocr_canonical_text("".join(ln["text"] for ln in r_lines))
    w_local = ocr_canonical_text("".join(ln["text"] for ln in w_lines))

    in_r = ct in r_local
    in_w = ct in w_local
    prov = {
        "page": pno,
        "unit_bbox": [round(v, 4) for v in ub],
        "rapidocr_indices": [
            i for i, l in enumerate(pg["rapidocr"]["lines"], 1) if l in r_lines
        ],
        "winrt_indices": [
            i for i, l in enumerate(pg["winrt"]["lines"], 1) if l in w_lines
        ],
        "header_ok": header_ok,
        "rapidocr_lines": len(r_lines),
        "winrt_lines": len(w_lines),
        "rapidocr_match": in_r,
        "winrt_match": in_w,
    }
    if not header_ok:
        return False, "双引擎原页编号未互证", prov
    if in_r and in_w:
        return True, "", prov
    if not in_r and not in_w:
        return False, "双引擎OCR坐标文本均未互证", prov
    if not in_r:
        return False, "双引擎OCR冲突(引擎1未互证)", prov
    return False, "双引擎OCR冲突(引擎2未互证)", prov
