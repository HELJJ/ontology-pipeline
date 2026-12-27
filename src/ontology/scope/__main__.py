import json
from argparse import ArgumentParser
from datetime import datetime
from pathlib import Path

from .review_bridge import run


def main():
    parser = ArgumentParser(description="O2 four-document trial drafts only")
    parser.add_argument("cache", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--version", default="v0.1")
    parser.add_argument("--as-of", type=datetime.fromisoformat)
    args = parser.parse_args()
    print(
        json.dumps(
            run(args.cache, args.out, args.version, args.as_of),
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
