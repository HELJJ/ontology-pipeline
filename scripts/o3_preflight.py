"""Read-only Phase 3 O3 binding check. A successful preflight never grants release."""
import argparse
import json
from pathlib import Path

from src.ontology.o3_boundary import workbench


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--ledger", type=Path)
    args = parser.parse_args()
    result = workbench(args.root, args.ledger)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 2 if result["issues"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
