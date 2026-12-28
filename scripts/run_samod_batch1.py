"""CLI runner for SAMOD Batch 1 minimal ontology build, 3-pillar tests, and 8546 payload export.

Formal outputs (`compiled/ontology.{ttl,owl,jsonld}`, `ir/`, `o4/`, `tbox/`, `abox/`,
`validation/`, `workbench_8546/`) are published ONLY after all three SAMOD test pillars
and the 8546 contract check pass. Failed runs never create or overwrite formal RDF exports;
their diagnostic payloads are isolated under `<out_dir>/failed_diagnostics/`.

Usage:
    python -X utf8 -m scripts.run_samod_batch1
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from src.ontology.samod_batch1.builder import (
    DEFAULT_OUT_DIR,
    _atomic_write_json,
    build_samod_batch1,
    write_samod_bundle_outputs,
)
from src.ontology.samod_batch1.tests_runner import run_all_samod_tests
from src.ontology.samod_batch1.workbench_adapter import (
    build_workbench_8546_payload,
    validate_workbench_8546_payload,
)


def run_pipeline(out_dir: Path = DEFAULT_OUT_DIR) -> dict:
    out_dir = Path(out_dir)
    # 1) Build in-memory first; NEVER write formal compiled exports before validation passes.
    bundle = build_samod_batch1(out_dir=None, write_outputs=False)
    test_report = run_all_samod_tests(bundle)
    wb_payload = build_workbench_8546_payload(bundle, test_report)
    wb_validation = validate_workbench_8546_payload(wb_payload)

    overall_passed = bool(test_report["overall_passed"]) and bool(wb_validation["contract_valid"])
    if overall_passed:
        write_samod_bundle_outputs(bundle, out_dir)
        _atomic_write_json(out_dir / "validation" / "samod_validation_report.json", test_report)
        _atomic_write_json(out_dir / "workbench_8546" / "workbench_8546_payload.json", wb_payload)
        _atomic_write_json(out_dir / "workbench_8546" / "queries.json", wb_payload["queries_json"])
        _atomic_write_json(out_dir / "workbench_8546" / "contract_check.json", wb_validation)
        diagnostics_dir = None
    else:
        # Isolate failure diagnostics; preserve any existing formal outputs untouched.
        diag = out_dir / "failed_diagnostics"
        _atomic_write_json(diag / "samod_validation_report.json", test_report)
        _atomic_write_json(diag / "workbench_8546_payload.json", wb_payload)
        _atomic_write_json(diag / "queries.json", wb_payload["queries_json"])
        _atomic_write_json(diag / "contract_check.json", wb_validation)
        diagnostics_dir = str(diag)

    return {
        "out_dir": str(out_dir),
        "overall_passed": overall_passed,
        "formal_published": overall_passed,
        "diagnostics_dir": diagnostics_dir,
        "cq_pass_ratio": test_report["cq_pass_ratio"],
        "model_test": {
            "passed": test_report["suites"]["model_test"]["passed"],
            "passed_checks": test_report["suites"]["model_test"]["passed_checks"],
            "total_checks": test_report["suites"]["model_test"]["total_checks"],
        },
        "data_test": {
            "passed": test_report["suites"]["data_test"]["passed"],
            "passed_checks": test_report["suites"]["data_test"]["passed_checks"],
            "total_checks": test_report["suites"]["data_test"]["total_checks"],
        },
        "query_test": {
            "passed": test_report["suites"]["query_test"]["passed"],
            "passed_checks": test_report["suites"]["query_test"]["passed_checks"],
            "total_checks": test_report["suites"]["query_test"]["total_checks"],
        },
        "workbench_8546": wb_validation,
        "triple_count": bundle.triple_count,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run SAMOD Batch 1 E2E build and verification.")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    args = parser.parse_args()
    summary = run_pipeline(args.out_dir)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if not summary["overall_passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
