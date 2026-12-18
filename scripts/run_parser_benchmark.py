"""Strictly serial multi-engine parser benchmark runner for E:\\ontology\\知识库文档."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.benchmark.adapters import (
    DeepDocAdapter,
    DoclingAdapter,
    MinerUAdapter,
    NativeOfficeAdapter,
)
from src.benchmark.adapters.base import compute_sha256
from src.benchmark.evaluator import evaluate_benchmark_run

DEFAULT_CORPUS = Path(r"E:\ontology\知识库文档")
DEFAULT_OUT = REPO_ROOT / "data" / "benchmark"
DEFAULT_MINERU_CACHE = (
    REPO_ROOT.parent / "feat-mineru-parser" / "data" / "parsed" / "mineru"
)

# Stratified representative sample set (9 real documents across all corpus types)
SAMPLES: list[dict[str, Any]] = [
    {
        "id": "S01_academic_mc_cached",
        "file_name": "超长隧洞钻爆法快速开挖施工关键技术研究_郭少军.pdf",
        "category": "multi_column_academic_pdf",
        "rationale": "双栏中文期刊论文（4页，数字文本，含尾页邻篇夹杂风险；且存在SHA-256完全一致的MinerU历史缓存可核验复用）",
    },
    {
        "id": "S02_academic_mc_table",
        "file_name": "地铁钻爆法隧道防排水选型双层次综合评价方法_雷刚.pdf",
        "category": "multi_column_academic_pdf_with_tables",
        "rationale": "双栏中文学术论文（6页，含多张评价表格、数学公式、MuPDF告警与52个PUA私有区字符）",
    },
    {
        "id": "S03_std_gb_pua",
        "file_name": "GB+21009-2007矿用炮孔钻机.pdf",
        "category": "national_standard_pdf_garbled_cmap",
        "rationale": "强制性国家标准（13页，存在严重字体CMap映射畸变与PUA字符、MuPDF xref告警及安全条款表格；含MinerU历史缓存）",
    },
    {
        "id": "S04_std_local_tables",
        "file_name": "公路隧道二次衬砌施工质量控制指南.pdf",
        "category": "local_standard_pdf_dense_tables",
        "rationale": "陕西地方标准DB61/T 1770—2023（16页，单栏规范，含10个表号、13个表段（含3段续表）与多层条款编号，且含空白页）",
    },
    {
        "id": "S05_scanned_std",
        "file_name": "铁路隧道防排水材料 第1部分：防水板和排水板.pdf",
        "category": "scanned_zero_text_standard_pdf",
        "rationale": "纯扫描图像型铁道行业标准（16页，文本层0字符，含指标表格与条款结构，检验OCR与表格还原能力）",
    },
    {
        "id": "S06_tech_report",
        "file_name": "南绕城济南隧道超前地质预报右洞（K32+755~K32+785)2026-01-31.pdf",
        "category": "single_column_engineering_report_pdf",
        "rationale": "工程现场单栏技术报告（12页，含封面、注意事项、签章页、目录、页眉页脚、地质雷达图与预报结论表）",
    },
    {
        "id": "S07_docx_rich_table",
        "file_name": "钻爆法隧道施工初期支护事故案例.docx",
        "category": "docx_headings_and_matrix_table",
        "rationale": "结构化Word事故案例库（149个非空段，47个outlineLvl多级标题，含10×6大型事故对比清单表格）",
    },
    {
        "id": "S08_docx_multi_tables",
        "file_name": "钻爆法隧道施工监控量测典型事故案例.docx",
        "category": "docx_headings_and_multi_tables",
        "rationale": "结构化Word典型事故案例（129个非空段，36个outlineLvl标题，含6个规范引用框表格与详细监测数据）",
    },
    {
        "id": "S09_xlsx_monitoring",
        "file_name": "变形状态监测数据.xlsx",
        "category": "xlsx_structured_monitoring_data",
        "rationale": "知识库内唯一Excel监测数据表（2个Sheet，16197行，验证各引擎对表格型结构化数据的支持边界）",
    },
]


def build_adapters(
    mineru_url: str,
    docling_url: str,
    deepdoc_url: str,
    mineru_cache: Path | None,
    timeout_seconds: float,
) -> dict[str, Any]:
    return {
        "mineru": MinerUAdapter(
            base_url=mineru_url,
            timeout_seconds=max(timeout_seconds, 900.0),
            reuse_cache_dir=mineru_cache,
        ),
        "docling": DoclingAdapter(
            base_url=docling_url,
            timeout_seconds=timeout_seconds,
        ),
        "deepdoc": DeepDocAdapter(
            base_url=deepdoc_url,
            timeout_seconds=timeout_seconds,
        ),
        "native_office": NativeOfficeAdapter(),
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run strictly serial multi-engine parser benchmark"
    )
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--mineru-url", default="http://10.13.14.230:5002")
    parser.add_argument("--docling-url", default="http://10.13.14.230:5001")
    parser.add_argument("--deepdoc-url", default="http://10.13.14.230:15023")
    parser.add_argument("--mineru-cache", type=Path, default=DEFAULT_MINERU_CACHE)
    parser.add_argument("--timeout", type=float, default=600.0)
    parser.add_argument("--only-samples", nargs="*", default=None)
    parser.add_argument("--only-engines", nargs="*", default=None)
    parser.add_argument("--skip-existing", action="store_true")
    parser.add_argument("--eval-only", action="store_true")
    args = parser.parse_args()

    if args.out_dir.resolve().is_relative_to(args.corpus.resolve()):
        parser.error("Output must be outside the read-only corpus")
    runs_dir = args.out_dir / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)

    selected_samples = [
        s for s in SAMPLES if not args.only_samples or s["id"] in args.only_samples
    ]
    adapters = build_adapters(
        args.mineru_url,
        args.docling_url,
        args.deepdoc_url,
        args.mineru_cache if args.mineru_cache.exists() else None,
        args.timeout,
    )
    engine_order = ["native_office", "mineru", "docling", "deepdoc"]
    if args.only_engines:
        engine_order = [e for e in engine_order if e in args.only_engines]

    # Persist sample manifest
    manifest_path = args.out_dir / "sample_manifest.json"
    manifest_path.write_text(
        json.dumps(SAMPLES, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    if not args.eval_only:
        import httpx

        health = {}
        with httpx.Client(
            trust_env=False, follow_redirects=False, timeout=90
        ) as client:
            for url in (
                args.mineru_url + "/v1/health",
                args.docling_url + "/health",
                args.docling_url + "/version",
                args.deepdoc_url + "/deepdoc/health",
            ):
                response = client.get(url)
                response.raise_for_status()
                health[url] = response.json()
                if not url.endswith("/version") and health[url].get("status") != "ok":
                    raise RuntimeError(str(health))
        (args.out_dir / "health.json").write_text(
            json.dumps(health, indent=2), encoding="utf8"
        )
        for sample in selected_samples:
            sid = sample["id"]
            fpath = args.corpus / sample["file_name"]
            if not fpath.exists():
                print(f"[ERROR] Missing sample file: {fpath}", flush=True)
                continue

            digest = compute_sha256(fpath)
            for eng in engine_order:
                out_dir = runs_dir / sid / eng
                meta_path = out_dir / "meta.json"
                if args.skip_existing and meta_path.exists():
                    prev = json.loads(meta_path.read_text(encoding="utf-8"))
                    if prev.get("extra", {}).get("sha256") != digest:
                        raise RuntimeError(
                            f"Input changed or missing digest: {sid}/{eng}. Use a fresh --out-dir."
                        )
                    if prev["status"] in ("success", "unsupported") and all(
                        Path(path).is_file()
                        for path in prev.get("artifacts", {}).values()
                    ):
                        print(f"[SKIP] {sid}/{eng}")
                        continue
                    print(
                        f"[RETRY] {sid} | {eng} -> {prev.get('status')} ({prev.get('elapsed_seconds')}s)",
                        flush=True,
                    )

                print(f"[RUN ] {sid} | {eng} | {fpath.name} ...", flush=True)
                adapter = adapters[eng]
                res = adapter.parse(sid, fpath, out_dir)
                res.extra["sha256"] = digest
                res.save_meta(meta_path)
                print(
                    f"[DONE] {sid} | {eng} -> status={res.status} elapsed={res.elapsed_seconds}s "
                    f"server={res.server_duration_seconds}s reused={res.reused_cache} "
                    f"chars={res.non_ws_char_count} tbls={res.table_count} hdgs={res.heading_count} "
                    f"err={res.error}",
                    flush=True,
                )
                if res.status == "timeout":
                    raise RuntimeError("Check remote queue before resuming")
                # Brief cooldown between remote service calls to ensure strictly serial execution
                if eng != "native_office":
                    time.sleep(1.5)

    eval_report = evaluate_benchmark_run(SAMPLES, args.corpus, runs_dir)
    eval_path = args.out_dir / "eval_metrics.json"
    eval_path.write_text(
        json.dumps(eval_report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"\nSaved evaluation metrics to {eval_path}", flush=True)


if __name__ == "__main__":
    main()
