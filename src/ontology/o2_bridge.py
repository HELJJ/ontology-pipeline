"""Scoped O3 lookup. Only the independently approved O3 group can select a candidate."""

import re

from .o2 import verify
from .o2_values import normalize
from .o3 import condition_key, digest, require, validate_dictionary


def validate_config(config):
    if "o2_candidate" not in config:
        require(
            "o2_candidate_id" not in config and "o1_snapshot_id" not in config,
            "incomplete candidate",
        )
        validate_dictionary(config["dictionary"])
        return
    candidate = config["o2_candidate"]
    verify(candidate)
    require(
        not any(
            "transcription" in r["review"]
            for part in candidate["approved"].values()
            for r in part
        ),
        "draft transcription has no formal group approval",
    )
    require(
        candidate["candidate_id"] == config["o2_candidate_id"]
        and candidate["snapshot_id"] == config["o1_snapshot_id"]
        and candidate["dictionaries"]
        and not config.get("dictionary"),
        "missing or mixed O2 approval",
    )
    require(
        config["config_set_version"] != candidate["candidate_id"]
        and all(
            config["versions"][k] == config["config_set_version"]
            for k in ("O2", "O3", "O4")
        ),
        "group lock required",
    )
    for doc, meta in candidate["sources"].items():
        require(
            config["sources"][doc]["result_sha256"] == meta["result_sha256"],
            "mixed O1 result",
        )


def binding_key(config, b, source):
    if "o2_candidate" not in config:
        return condition_key(b, config["dictionary"])
    c = config["o2_candidate"]
    doc = source["document_sha256"]
    unit = source["unit"]
    scope = {
        "dataset": "modeling",
        "document_sha256": doc,
        "section_path": unit["section_path"],
        "role": c["sources"][doc]["role"],
        "unit_role": unit["role"],
    }
    sid = digest(scope)
    require(
        unit["id"] == b["unit_id"]
        and c["unit_scopes"][unit["id"]] == sid
        and c["sources"][doc]["result_sha256"] == source["result_sha256"],
        "scope drift",
    )
    dictionary = c["dictionaries"][sid]
    # Explicit document scope may live in section 1. Never search other scopes
    # by label or silently project arbitrary evidence into the current chapter.
    if "scope_from" in b:
        uid = b["scope_from"]
        token = b["scope"]
        scoped = c["dictionaries"][c["unit_scopes"][uid]]["qualifier"][token]
        require(
            scoped["scope"]["document_sha256"] == doc
            and scoped["scope"]["role"] == scope["role"] == "standard"
            and scoped["scope"]["unit_role"] == "body"
            and token in b["qualifiers"]
            and token not in dictionary["qualifier"]
            and any(
                ref["unit_id"] == uid and token in ref["quote"]
                for ref in scoped["basis"]
            )
            and any(
                d["kind"] == "scope" and d["unit_id"] == uid and d["value"] == token
                for d in b["dependencies"]
            ),
            "unverified document scope",
        )
        dictionary = {
            **dictionary,
            "qualifier": {**dictionary["qualifier"], token: scoped},
        }
    require(
        b["condition_state"] == ("specified" if b["conditions"] else "unconditional")
        and b["qualifier_state"]
        == ("specified" if b["qualifiers"] else "unconditional"),
        "unknown applicability",
    )
    key = condition_key(b, dictionary)
    parents = {
        r["elem_id"]: r["parent_dimension_id"] for r in dictionary["value"].values()
    }
    require(
        all(parents[v] == d for d, v in key[3])
        and len({d for d, v in key[3]}) == len(key[3]),
        "ambiguous dimension",
    )
    exceptions = {dictionary["qualifier"][q]["elem_id"] for q in b["exception"]}
    require(exceptions <= set(key[4]), "unmapped exception")
    key[4] = [("except" if q in exceptions else "applies", q) for q in key[4]]
    if b.get("value") is not None and re.search(r"\d", str(b["value"])):
        require("quantity" in b, "missing numeric interpretation")
    if "quantity" in b:
        q = b["quantity"]

        def lookup(part, token, **fields):
            matches = [
                r
                for r in c["approved"][part]
                if r["scope"] == scope
                and r["token"] == token
                and fields.items() <= r.items()
            ]
            require(len(matches) == 1, "unresolved numeric rule")
            return matches[0]

        rule = lookup("value_normalization", q["operator"])
        unit_rule = lookup("unit_rules", q["unit"], dimension=q["dimension"])
        require(
            normalize(rule, unit_rule, q["dimension"], q["values"]) == q["normalized"],
            "quantity drift",
        )
    return key
