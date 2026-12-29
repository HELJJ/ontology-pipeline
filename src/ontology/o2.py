"""Compile a review cut to an immutable O2 candidate, independent of group release."""

import json
import re
from datetime import datetime

from .o2_seeds import KINDS, PARTS, registration
from .o2_values import check_rule
from .o3 import canonical, digest, guard_batch, require, validate_dictionary


def time(value):
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    require(dt.tzinfo, "missing time zone")
    return dt


def review_digest(snapshot_id, record):
    review = record["review"]
    if "transcription" in review:
        return digest(
            [
                snapshot_id,
                {
                    **record,
                    "review": {k: v for k, v in review.items() if k != "digest"},
                },
            ]
        )
    return digest(
        [
            snapshot_id,
            {k: v for k, v in record.items() if k != "review"},
            review["reviewer"],
            review["at"],
        ]
    )


def reviewed(snapshot_id, row, cut):
    require(
        row["status"] in ("approved", "pending", "rejected", "ambiguous"),
        "unknown review state",
    )
    if row["status"] != "approved":
        return False
    decision = row["review"]
    require(
        decision["reviewer"].strip()
        and decision["digest"] == review_digest(snapshot_id, row),
        "review mismatch",
    )
    return time(decision["at"]) <= cut


def scopes(data):
    return {uid: digest(r["scope"]) for uid, r in data["units"].items()}


def freeze(data, book, registry, cutoff, *, previous=None):
    guard_batch(book)
    cut = time(cutoff)
    sid = data["snapshot_id"]
    require(
        digest({k: v for k, v in data.items() if k != "snapshot_id"}) == sid,
        "changed snapshot",
    )
    require(book["snapshot_id"] == sid, "stale review")
    require(
        all(
            type(book[k]) is int and book[k] > 0
            for k in ("registry_version", "rules_version")
        ),
        "missing versions",
    )
    terms = {r["elem_id"]: r for r in book["terms"]}
    require(
        len(terms) == len(book["terms"]) and terms and terms.keys() == registry.keys(),
        "duplicate or missing identity",
    )
    require(
        all(
            re.fullmatch("[0-9a-f]{12}4[0-9a-f]{3}[89ab][0-9a-f]{15}", k)
            and r["basis"]
            and registry[k] == registration(r)
            and r["kind"] in KINDS
            for k, r in terms.items()
        ),
        "invalid registration",
    )
    if previous is not None:
        verify(previous)
        require(previous["registry"].items() <= registry.items(), "registry rollback")
        require(
            book["registry_version"]
            >= previous["registry_version"] + (previous["registry"] != registry)
            and book["rules_version"] >= previous["rules_version"],
            "version rollback",
        )
    ready = {p: [] for p in PARTS}
    warnings = []
    for part in PARTS:
        seen = set()
        for row in book[part]:
            require(row["scope"]["dataset"] == "modeling", "foreign dataset")
            key = digest(row)
            require(key not in seen and row["basis"], "duplicate or missing evidence")
            seen.add(key)
            for ref in row["basis"]:
                src = data["units"][ref["unit_id"]]
                require(
                    src["scope"] == row["scope"]
                    and ref["quote"].strip()
                    and ref["quote"] in src["unit"]["text"],
                    "foreign or missing basis",
                )
            if part == "terms":
                require(row["label"].strip(), "missing term")
                parent = row["parent_dimension_id"]
                if parent is not None:
                    require(
                        row["kind"] == "value"
                        and terms[parent]["kind"] == "dimension"
                        and terms[parent]["scope"] == row["scope"],
                        "wrong parent",
                    )
            elif part == "aliases":
                require(
                    terms[row["elem_id"]]["scope"] == row["scope"]
                    and row["token"].strip(),
                    "alias scope mismatch",
                )
            elif part == "redirects":
                targets = row["targets"]
                require(
                    (row["action"] == "merge" and len(targets) == 1)
                    or (
                        row["action"] == "split"
                        and len(set(targets)) == len(targets) > 1
                    ),
                    "invalid redirect",
                )
                old = terms[row["elem_id"]]
                require(
                    old["scope"] == row["scope"]
                    and all(
                        terms[t]["kind"] == old["kind"]
                        and terms[t]["scope"] == old["scope"]
                        for t in targets
                    ),
                    "foreign redirect",
                )
            elif part == "unit_rules":
                check_rule(part, row)
            if reviewed(sid, row, cut):
                if part == "value_normalization":
                    check_rule(part, row)
                if part == "aliases" and row["relation"] not in ("exact", "variant"):
                    warnings.append(
                        {"part": part, "key": key, "reason": "manual_relation"}
                    )
                    continue
                ready[part].append(row)
            elif row["status"] != "rejected":
                warnings.append(
                    {
                        "part": part,
                        "key": key,
                        "elem_id": row.get("elem_id"),
                        "token": row.get("token"),
                        "unit_ids": [x["unit_id"] for x in row["basis"]],
                        "reason": row["status"]
                        if row["status"] != "approved"
                        else "after_cutoff",
                    }
                )
        ready[part].sort(key=canonical)
    dictionaries = _compile(ready, registry, book["required"], previous)
    payload = {
        "schema": "o2-candidate/1",
        "snapshot_id": sid,
        "cutoff": cutoff,
        "registry": registry,
        "registry_version": book["registry_version"],
        "rules_version": book["rules_version"],
        "approved": ready,
        "dictionaries": dictionaries,
        "unit_scopes": scopes(data),
        "sources": data["documents"],
        "required": sorted(set(book["required"])),
    }
    if previous and book["rules_version"] == previous["rules_version"]:
        require(
            all(
                ready[p] == previous["approved"][p]
                for p in ("value_normalization", "unit_rules")
            ),
            "rules changed without version",
        )
    return json.loads(
        canonical(dict(candidate_id="o2-" + digest(payload), **payload))
    ), sorted(warnings, key=canonical)


def _compile(ready, registry, required, previous=None):
    compiled = {r["elem_id"]: r for r in ready["terms"]}
    require(
        len(compiled) == len(ready["terms"])
        and all(registry[eid] == registration(r) for eid, r in compiled.items()),
        "duplicate or changed identity",
    )
    redirects = {r["elem_id"]: r for r in ready["redirects"]}
    require(len(redirects) == len(ready["redirects"]), "conflicting redirects")
    if previous:
        prior = {r["elem_id"]: r for r in previous["approved"]["redirects"]}
        require(prior.items() <= redirects.items(), "retired ID reused")
    visiting = set()
    done = set()

    def walk(eid):
        require(eid not in visiting, "redirect cycle")
        if eid in done:
            return
        if eid in redirects:
            visiting.add(eid)
            for target in redirects[eid]["targets"]:
                walk(target)
            visiting.remove(eid)
        else:
            require(eid in compiled, "unapproved redirect target")
        done.add(eid)

    for eid in redirects:
        walk(eid)
        compiled.pop(eid, None)
    for row in compiled.values():
        if row["kind"] == "value":
            require(
                row["parent_dimension_id"] in compiled
                and compiled[row["parent_dimension_id"]]["kind"] == "dimension"
                and compiled[row["parent_dimension_id"]]["scope"] == row["scope"],
                "missing active parent dimension",
            )
        else:
            require(row["parent_dimension_id"] is None, "unexpected parent")
    require(set(required) <= compiled.keys(), "missing required term")
    dictionaries = {}
    aliases = set()
    for row in [*compiled.values(), *ready["aliases"]]:
        eid = row["elem_id"]
        require(eid in compiled, "alias target not active")
        term = compiled[eid]
        if "token" in row:
            alias_key = (digest(row["scope"]), term["kind"], row["token"])
            require(alias_key not in aliases, "duplicate alias")
            aliases.add(alias_key)
            require(
                row["relation"] in ("exact", "variant")
                and row["scope"] == term["scope"],
                "manual alias",
            )
        entries = dictionaries.setdefault(
            digest(term["scope"]), {k: {} for k in KINDS}
        )[term["kind"]]
        token = row.get("token", term["label"])
        require(
            token not in entries or entries[token]["elem_id"] == eid, "alias conflict"
        )
        entries[token] = dict(**term, level="concept")
    for d in dictionaries.values():
        validate_dictionary(d)
    for part in ("value_normalization", "unit_rules"):
        keys = {
            (digest(r["scope"]), r["token"], r.get("dimension")) for r in ready[part]
        }
        require(len(keys) == len(ready[part]), "conflicting rule")
    return dictionaries


def verify(candidate):
    guard_batch(candidate)
    require(
        candidate["schema"] == "o2-candidate/1"
        and candidate["candidate_id"]
        == "o2-" + digest({k: v for k, v in candidate.items() if k != "candidate_id"}),
        "candidate mismatch",
    )
    cut = time(candidate["cutoff"])
    approved = candidate["approved"]
    for p in PARTS:
        for r in approved[p]:
            require(reviewed(candidate["snapshot_id"], r, cut), "unapproved row")
            if p in ("value_normalization", "unit_rules"):
                check_rule(p, r)
    require(
        candidate["dictionaries"]
        == _compile(approved, candidate["registry"], candidate["required"]),
        "dictionary drift",
    )


def resolve_id(candidate, eid):
    graph = {r["elem_id"]: r for r in candidate["approved"]["redirects"]}
    visited = set()
    while eid in graph:
        require(
            eid not in visited and graph[eid]["action"] == "merge",
            "manual split or cycle",
        )
        visited.add(eid)
        eid = graph[eid]["targets"][0]
    require(
        any(r["elem_id"] == eid for r in candidate["approved"]["terms"]),
        "inactive identity",
    )
    return eid


def diff(before, after):
    verify(before)
    verify(after)
    changes = []

    def index(c):
        rows = {}
        for part, items in c["approved"].items():
            for r in items:
                key = (
                    r["elem_id"]
                    if part in ("terms", "redirects")
                    else (digest(r["scope"]), r["token"], r.get("dimension"))
                )
                rows[canonical([part, key])] = r
        return rows

    a, b = index(before), index(after)
    for key in sorted(a.keys() | b.keys()):
        if a.get(key) == b.get(key):
            continue
        rows = [m[key] for m in (a, b) if key in m]
        part = json.loads(key)[0]
        status = (
            "breaking"
            if key not in b or part == "redirects"
            else "compatible"
            if key not in a and part in ("terms", "aliases")
            else "manual"
        )
        affected = {digest(r["scope"]) for r in rows}
        changes.append(
            {
                "key": key,
                "status": status,
                "elem_ids": sorted({r["elem_id"] for r in rows if "elem_id" in r}),
                "unit_ids": sorted(
                    {
                        uid
                        for c in (before, after)
                        for uid, scope in c["unit_scopes"].items()
                        if scope in affected
                    }
                ),
            }
        )
    for key in ("snapshot_id", "required", "unit_scopes", "sources"):
        if before[key] != after[key]:
            changes.append(
                {
                    "key": key,
                    "status": "manual",
                    "unit_ids": sorted(
                        before["unit_scopes"].keys() | after["unit_scopes"].keys()
                    ),
                }
            )
    old, new = before["registry"], after["registry"]
    for eid in sorted(old.keys() | new.keys()):
        if old.get(eid) != new.get(eid):
            changes.append(
                {
                    "key": "registry",
                    "elem_ids": [eid],
                    "unit_ids": [],
                    "status": "compatible" if eid not in old else "breaking",
                }
            )
    return changes
