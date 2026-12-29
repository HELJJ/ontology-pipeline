"""Replay isolated experiment. Screening is mechanical and never grants approval."""

import json
import re
import sys
from collections import Counter
from hashlib import sha256
from pathlib import Path

from scripts.o3_blind import MODEL, PIN, PROMPT, batches, exclude, save
from src.ontology.o3 import require
from src.ontology.o3_lite import evidence


def numbers(text):
    return set(re.findall(r"[±+−-]?\d+(?:\.\d+)?%?", text))


def inspect_item(item, texts):
    if not isinstance(item, dict) or not all(
        isinstance(item.get(k), str) and item[k].strip() for k in ("question", "answer")
    ):
        return ["shape"]
    refs = item.get("evidence")
    if not isinstance(refs, list) or not refs:
        return ["missing"]
    quotes = []
    flags = set()
    for ref in refs:
        if (
            not isinstance(ref, dict)
            or not isinstance(ref.get("id"), str)
            or ref["id"] not in texts
        ):
            flags.add("foreign")
            continue
        quote = ref.get("quote")
        if not isinstance(quote, str) or not quote.strip():
            flags.add("empty")
            continue
        quotes.append(quote)
        text = texts[ref["id"]]
        if quote not in text:
            parts = [p.strip() for p in quote.split("|")]
            if (
                len(parts) > 1
                and all(parts)
                and any("</td><td>".join(parts) in tr for tr in text.split("</tr>"))
            ):
                flags.add("joined_cells")
            else:
                flags.add("quote")
    if numbers(item["answer"]) - numbers(" ".join(quotes)):
        flags.add("numeric")
    return sorted(flags)


def audit(folder, raw):
    _, units = evidence(folder, PIN)
    manifest = json.loads((raw / "manifest.json").read_bytes())
    require(
        manifest
        == {
            p.name: sha256(p.read_bytes()).hexdigest()
            for p in raw.iterdir()
            if p.name != "manifest.json"
        },
        "archive changed",
    )
    jobs = list(batches(units))
    status = json.loads((raw / "status.json").read_bytes())
    require(len(status) == len(jobs), "aborted experiment")
    require(
        json.loads((raw / "excluded.json").read_bytes())
        == {k: exclude(r) for k, r in units.items() if exclude(r)},
        "admission mismatch",
    )
    seen = {}
    rows, failed, usage = [], {}, Counter()
    for i, group in enumerate(jobs):
        req = json.loads((raw / f"{i:03}.request").read_bytes())
        require(
            req["messages"]
            == [
                {"role": "system", "content": PROMPT},
                {"role": "user", "content": json.dumps(group, ensure_ascii=False)},
            ]
            and req["model"] == MODEL
            and req["temperature"] == 0
            and req["max_tokens"] == 8192
            and req["thinking"] == {"type": "disabled"}
            and req["response_format"] == {"type": "json_object"},
            "request drift",
        )
        if status[i] != 200:
            failed[i] = status[i]
            continue
        try:
            result = json.loads((raw / f"{i:03}.raw").read_bytes())
            choice = result["choices"][0]
            if (
                result["model"] != MODEL
                or choice["finish_reason"] != "stop"
                or choice["message"].get("refusal")
            ):
                raise ValueError
            items = json.loads(choice["message"]["content"])["items"]
            if not isinstance(items, list) or len(items) > 8:
                raise ValueError
        except (TypeError, ValueError, KeyError, IndexError):
            failed[i] = "invalid"
            continue
        usage.update({k: v for k, v in result["usage"].items() if isinstance(v, int)})
        texts = {x["id"]: x["text"] for x in group}
        for j, item in enumerate(items):
            key = f"{i:03}.{j + 1}"
            flags = inspect_item(item, texts)
            dup = None
            if "shape" not in flags:
                norm = re.sub(r"[\W_]+", "", item["question"]).casefold()
                dup = seen.get(norm)
                seen.setdefault(norm, key)
            rows.append(
                {
                    "key": key,
                    "doc": group[0]["title"],
                    "item": item,
                    "flags": flags,
                    "duplicate_of": dup,
                }
            )
    return {"failed": failed, "usage": dict(usage), "rows": rows}


if __name__ == "__main__":
    result = audit(Path(sys.argv[1]), Path(sys.argv[2]))
    save(Path(sys.argv[3]), result)
    print(result["failed"], result["usage"], len(result["rows"]))
