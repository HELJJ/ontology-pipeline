"""Offline helper for the workbench's original local revision engine."""

import json
import sys
from pathlib import Path
from types import SimpleNamespace


def main():
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "apps/workbench-api"))
    from rebuild import rebuild

    job = json.load(sys.stdin.buffer)
    summary = SimpleNamespace(id=job["source"], result_sha256=job["result"])
    sample = (summary, Path(job["original"]))
    result = rebuild(sample, job["overlay"], Path(job["archive"]))
    sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False).encode())


if __name__ == "__main__":
    main()
