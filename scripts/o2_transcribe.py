"""Record a scoped conversation decision once, then freeze the exact reviewed set."""

import argparse
from pathlib import Path

from src.ontology.o2_transcript import transcribe
from src.ontology.o3 import canonical

if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for key in ("source", "snapshot", "batch", "previous", "out"):
        p.add_argument(key, type=Path)
    a = p.parse_args()
    print(canonical(transcribe(a.source, a.snapshot, a.batch, a.previous, a.out)))
