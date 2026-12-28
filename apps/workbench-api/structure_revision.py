"""Replay explicit, document-local bindings. Never edit M4 or trust client text."""

import hashlib
import re
from itertools import pairwise

import pymupdf
from src.step1_ingest.processing.quality_checker import _report
from src.step1_ingest.processing.quality_gate import fingerprint
from src.step1_ingest.processing.semantic_units import _render, _view
from src.step1_ingest.processing.structure_builder import ref

from models import Binding
from reading import _render_lock


def require(ok):
    if not ok:
        raise ValueError("Unverified document structure binding")


def compact(s):
    return re.sub(r"\s+", "", s).replace(":", "：")


def verify_pdf(data, original, blocks, keys):
    require(hashlib.sha256(data).hexdigest() == original.document_sha256)
    proof = {}
    with _render_lock, pymupdf.open(stream=data, filetype="pdf") as pdf:
        require(len(pdf) == len(original.pages))
        for key in keys:
            b = blocks[key]
            ev = b.evidence
            page = pdf[ev.page_idx]
            x, y, z, t = ev.bbox
            w, h = page.rect.width, page.rect.height
            clip = pymupdf.Rect(x * w - 1, y * h - 1, z * w + 1, t * h + 1)
            text = page.get_text(clip=clip)
            require(compact(text) and compact(text) == compact(b.content))
            proof[key] = {
                "evidence": ev.model_dump(mode="json"),
                "pdf_text": text,
                "block_digest": fingerprint(b.model_dump(mode="json")),
            }
    return proof


def term_unit(keys, owners, blocks, pages, original):
    number, name, definition = [blocks[k].content.strip() for k in keys]
    require(
        re.fullmatch(r"\d+\.\d+", number)
        and re.fullmatch(r"[\u3400-\u9fff]{1,60}", name)
    )
    require(len(definition) > len(name) and definition.endswith("。"))
    first = owners[keys[0]]
    path = first["section_path"]
    parent = path[:-1] if first["role"] == "term" else path
    require(
        parent
        and re.fullmatch(
            re.escape(number.split(".")[0]) + r"术语(?:和|与|及)?定义",
            compact(blocks[parent[-1]].content),
        )
    )
    for k in keys:
        u = owners[k]
        require(
            u["role"] in {"body", "term"}
            and u["status"] != "excluded"
            and set(u["review_reasons"]) <= {"ambiguous_term", "unresolved_boundary"}
            and u["section_path"] in (parent, parent + [keys[0]])
            and blocks[k].type in {"text", "paragraph_title"}
        )
    text, sources = _render(keys, blocks, {})
    for src in sources:
        src["printed"] = pages[src["physical_page"] - 1]["printed"]
    uid = hashlib.sha256(
        "|".join([original.document_sha256, original.result_sha256, *keys]).encode()
    ).hexdigest()
    return {
        "role": "term",
        "section": keys[0],
        "section_path": parent + [keys[0]],
        "number": number,
        "id": uid,
        "text": _view(text),
        "source_text": text,
        "sources": sources,
        "term": {"names": [name], "definition": definition},
        "review_reasons": [],
        "status": "ready",
    }


def update_sections(review, blocks, replacements, edges):
    """Align derived section pointers with the bound units, preserving physical blocks."""
    sections = {s["block"]: s for s in review["sections"]}
    members = review["membership"]
    for key, unit in replacements.items():
        if unit["role"] == "metadata":
            members.pop(key, None)
            continue
        parent = sections[unit["section_path"][-2]]
        require(parent["region"] == "main" and parent["confidence"] != "low")
        for source in unit["sources"]:
            k = source["block"]
            require(members[k]["region"] == "main")
            members[k]["section"] = key
            if k in sections:
                require(sections[k]["confidence"] != "low")
                del sections[k]
        sections[key] = {
            "block": key,
            "region": "main",
            "parent": parent["block"],
            "level": parent["level"] + 1,
            "number": unit["number"],
            "source_level": blocks[key].level,
            "confidence": "high",
            "reasons": ["pdf_binding"],
        }
    require(all(not m["section"] or m["section"] in sections for m in members.values()))
    require(all(not s["parent"] or s["parent"] in sections for s in sections.values()))
    review["sections"] = [sections[k] for k in blocks if k in sections]
    for edge in review["continuations"]:
        if (edge["previous"], edge["current"]) in edges:
            edge.update(status="group", confidence="high", reasons=["pdf_binding"])


def revise(data, original, doc, units, report, bindings, review):
    """Only resolve the exact warning endpoints corroborated by the PDF and M6."""
    raw = {ref(b.evidence): b for p in original.pages for b in p.blocks}
    blocks = {ref(b.evidence): b for p in doc.pages for b in p.blocks}
    owners = {s["block"]: u for u in units["units"] for s in u["sources"]}
    body = [
        k for k, b in raw.items() if b.type not in {"header", "footer", "page_number"}
    ]
    resolved = set()
    replacements = {}
    used = set()
    edges = {}
    mappings = []
    require(bindings.keys() <= blocks.keys())
    # Stable block order makes a replay independent of JSON object ordering.
    for anchor in blocks:
        if anchor not in bindings:
            continue
        value = bindings[anchor]
        spec = Binding.model_validate(value)
        keys = [anchor, *spec.following]
        require(
            len(set(keys)) == len(keys)
            and not used.intersection(keys)
            and set(keys) <= raw.keys()
        )
        used.update(keys)
        b = raw[anchor]
        u = owners[anchor]
        p = b.evidence.page_idx
        refs = [s["block"] for k in keys for s in owners[k]["sources"]]
        require(list(dict.fromkeys(refs)) == keys)
        require(
            all(
                raw[k].content == blocks[k].content and raw[k].type == blocks[k].type
                for k in keys
            )
        )
        if spec.kind == "cover":
            require(
                len(keys) == 1
                and p == 0
                and b.type == "text"
                and u["role"] == "body"
                and not u["section_path"]
                and u["status"] == "ready"
            )
            require(
                re.fullmatch(
                    r"(?:[\u3400-\u9fff]{2,12}地方标准|DB\d{2,4}/T\d+[—-]\d{4})",
                    compact(b.content),
                )
            )
            require(
                any(
                    x.type == "doc_title" and x.evidence.bbox[1] > b.evidence.bbox[3]
                    for x in original.pages[0].blocks
                )
            )
            replacements[anchor] = dict(u, role="metadata", status="excluded")
        elif spec.kind == "folio":
            page = units["pages"][p]
            require(
                len(keys) == 1
                and b.type == "page_number"
                and u["role"] == "metadata"
                and u["status"] == "excluded"
            )
            require(
                b.content.isdecimal()
                and page["printed"] == b.content
                and len(page["candidates"]) == 1
                and page["candidates"][0]["block"] == anchor
            )
            require(
                b.evidence.bbox[1] > 0.9
                and all(
                    raw[k].evidence.bbox[3] < b.evidence.bbox[1]
                    for k in body
                    if raw[k].evidence.page_idx == p
                )
            )
            resolved.add(("interleaved_page_number", anchor))
        elif spec.kind == "term":
            require(
                len(keys) == 3
                and anchor in body
                and body[body.index(anchor) : body.index(anchor) + 3] == keys
            )
            require(
                raw[keys[1]].evidence.page_idx == p
                and raw[keys[2]].evidence.page_idx in (p, p + 1)
            )
            require(
                all(
                    raw[a].evidence.page_idx < raw[z].evidence.page_idx
                    or raw[a].evidence.bbox[3] <= raw[z].evidence.bbox[1]
                    for a, z in pairwise(keys)
                )
            )
            replacements[anchor] = term_unit(
                keys, owners, blocks, units["pages"], original
            )
            for left, right in pairwise(keys):
                edges[left, right] = {
                    "previous": left,
                    "current": right,
                    "kind": "term",
                    "confidence": "high",
                    "decision": "group",
                    "reasons": ["pdf_binding"],
                }
            if raw[keys[2]].evidence.page_idx != p:
                resolved.add(("open_boundary", *keys[1:]))
        else:
            require(
                len(keys) > 2
                and u["role"] == "clause"
                and u["status"] == "ready"
                and not u["review_reasons"]
            )
            require(
                [s["block"] for s in u["sources"]] == keys
                and anchor in body
                and body[body.index(anchor) : body.index(anchor) + len(keys)] == keys
            )
            require(
                compact(b.content).endswith("：")
                and b.content.startswith(u["number"] + " ")
                and raw[keys[1]].evidence.page_idx == p + 1
            )
            require(
                all(
                    raw[k].content.startswith(chr(97 + i) + ")")
                    and raw[k].evidence.page_idx == p + 1
                    for i, k in enumerate(keys[1:])
                )
            )
            require(
                raw[keys[-1]].content.endswith("。")
                and all(raw[k].content.endswith(("；", ";")) for k in keys[1:-1])
                and compact(u["text"]) == compact("".join(raw[k].content for k in keys))
            )
            resolved.add(("split_constraint", *keys[:2]))
        mappings.append(
            {
                "kind": spec.kind,
                "blocks": keys,
                "previous_units": list(dict.fromkeys(owners[k]["id"] for k in keys)),
                "unit": replacements.get(anchor, u)["id"],
            }
        )
    proof = verify_pdf(data, original, raw, sorted(used))
    term_keys = {key for pair in edges for key in pair}
    links = []
    for edge in units["relations"]:
        pair = edge["previous"], edge["current"]
        if pair in edges:
            require(
                edge["decision"] == "review"
                and edge["kind"] in {"page", "term"}
                and not edge.get("markers")
            )
        else:
            require(term_keys.isdisjoint(pair))
            links.append(edge)
    units["relations"] = links + list(edges.values())
    absorbed = {k for pair in edges for k in pair[1:]}
    output = []
    for unit in units["units"]:
        k = unit["sources"][0]["block"]
        if k not in absorbed:
            output.append(dict(replacements.get(k, unit), order=len(output)))
    units["units"] = output
    update_sections(review, blocks, replacements, edges)
    closed = []
    remaining = []
    for issue in report["issues"]:
        signature = (
            issue["code"],
            *(
                f"/pages/{e['page_idx']}/blocks/{e['block_idx']}"
                for e in issue["evidence"]
            ),
        )
        if (
            issue["severity"] == "WARNING"
            and signature in resolved
            and all(not e["subpath"] for e in issue["evidence"])
        ):
            closed.append(issue)
            resolved.remove(signature)
        else:
            remaining.append(issue)
    require(not resolved)
    audit = {
        "schema": 1,
        "document_sha256": original.document_sha256,
        "result_sha256": original.result_sha256,
        "bindings": mappings,
        "proof": proof,
        "resolved": closed,
    }
    return _report(doc, remaining, report["source_verified"]), audit
