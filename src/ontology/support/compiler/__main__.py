import argparse

from ..ir import JsonlRepository
from . import compile_ttl


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("root")
    parser.add_argument("--version", required=True)
    parser.add_argument("--build-id", required=True)
    parser.add_argument("--include-draft-preview", action="store_true")
    args = parser.parse_args()
    repo = JsonlRepository(args.root)
    with repo.lock:
        scope, sk, rules = (
            repo.current_config(k) for k in ("scope", "skeleton", "extraction_rules")
        )
        if (
            sk.scope_digest != scope.config_digest
            or rules.skeleton_digest != sk.config_digest
        ):
            parser.error("config chain mismatch")
        if not args.include_draft_preview and any(
            c.review_status == "draft" for c in (scope, sk, rules)
        ):
            parser.error("draft configuration")
        print(
            compile_ttl(
                repo,
                project_slug=scope.project_slug,
                skeleton_digest=sk.config_digest,
                rules_digest=rules.config_digest,
                **vars(args),
            )
        )


if __name__ == "__main__":
    main()
