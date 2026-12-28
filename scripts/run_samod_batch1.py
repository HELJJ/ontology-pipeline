"""CLI runner for SAMOD Batch 1 minimal ontology build, 3-pillar tests, and 8546 payload export.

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
)
from src.ontology.samod_batch1.tests_runner import run_all_samod_tests
from src.ontology.samod_batch1.workbench_adapter import (
    build_workbench_8546_payload,
    validate_workbench_8546_payload,
)


def run_pipeline(out_dir: Path = DEFAULT_OUT_DIR) -> dict:
    bundle = build_samod_batch1(out_dir=out_dir, write_outputs=True)
    test_report = run_all_samod_tests(bundle)
    wb_payload = build_workbench_8546_payload(bundle, test_report["executed_queries"])
    wb_validation = validate_workbench_8546_payload(wb_payload)

    _atomic_write_json(out_dir / "validation" / "samod_validation_report.json", test_report)
    _atomic_write_json(out_dir / "workbench_8546" / "workbench_8546_payload.json", wb_payload)
    _atomic_write_json(out_dir / "workbench_8546" / "queries.json", wb_payload["queries_json"])
    _atomic_write_json(out_dir / "workbench_8546" / "contract_check.json", wb_validation)

    return {
        "out_dir": str(out_dir),
        "overall_passed": test_report["overall_passed"] and wb_validation["contract_valid"],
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
