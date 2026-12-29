"""Append a human conversation decision with its actual transcription provenance."""

from datetime import datetime, timezone

from .o1_lite import read, write
from .o2 import freeze, review_digest, time
from .o2_seeds import PARTS
from .o3 import canonical, digest, guard_batch, require
from .o3_lite import check_plan, evidence, identity, immutable, replay

MODE = "conversation-transcription/1"


def mapping(source, plans, minimum):
    """Only the literal two measurements and their common representation."""
    guard_batch([source, plans, minimum])
    for key in (
        "reference",
        "decision",
        "authorization",
        "reviewer",
        "recorder",
        "source",
    ):
        require(source[key].strip(), "incomplete decision source")
    require(
        source["reviewer"] != source["recorder"]
        and source["action"] == "confirm_two_intervals",
        "invalid delegation",
    )
    require(
        len(plans) == len(source["intervals"]) == 2 and len(minimum) == 9,
        "unexpected review extent",
    )
    require(
        {p["parameter_or_action"] for p in plans} == source["intervals"].keys(),
        "metric mismatch",
    )
    result = {}
    for p in plans:
        metric = p["parameter_or_action"]
        quantity = p["quantity"]
        interval = quantity["normalized"]
        require(
            p["status"] == "pending"
            and len(source["intervals"][metric]) == 2
            and not p["conditions"]
            and not p["exception"]
            and p["scope"] == source["scope"]
            and p["qualifiers"] == [source["scope"], source["timing"]]
            and quantity["unit"] == "mm"
            and quantity["dimension"] == "length"
            and interval
            == {
                "dimension": "length",
                "lower": source["intervals"][metric][0],
                "upper": source["intervals"][metric][1],
                "include_lower": True,
                "include_upper": True,
                "tolerance": True,
            }
            and source["bounds"] == "closed"
            and source["unit"] == "mm",
            "unconfirmed interpretation",
        )
        expected = {
            ("terms", "object", p["subject"]): "measurement_object",
            ("terms", "metric", metric): "measurement",
            ("terms", "role", p["value_role"]): "tolerance_only",
            ("terms", "qualifier", p["scope"]): "chapter_scope",
            ("terms", "qualifier", source["timing"]): "inspection_timing",
            ("unit_rules", None, "mm"): "length_mm",
            ("value_normalization", None, quantity["operator"]): "closed_deviation",
        }
        require(len(p["requires"]) == 7, "unexpected dependencies")
        for key in p["requires"]:
            entry = minimum[key]
            item = entry["item"]
            require(
                identity(item) == key and item["status"] == "pending",
                "decision item drift",
            )
            token = item.get("label", item.get("token"))
            reason = expected.pop((entry["part"], item.get("kind"), token))
            row = result.setdefault(
                key,
                {"part": entry["part"], "meaning": reason, "token": token, "plans": []},
            )
            row["plans"].append(p["id"])
        require(not expected, "missing representation")
    require(result.keys() == minimum.keys(), "unrelated items")
    return result


def append(path, value, *, lines=False):
    if path.exists():
        immutable(path)
        encoded = (
            "".join(canonical(x) + "\n" for x in value) if lines else canonical(value)
        )
        require(path.read_bytes() == encoded.encode(), "append-only record mismatch")
    else:
        write(path, value, lines=lines)


def transcribe(source_file, snapshot, batch, previous, out):
    for path in (source_file, batch / "minimum.json", batch / "plans.json"):
        immutable(path)
    source = read(source_file)
    pins = source["inputs"]
    data, units = evidence(snapshot, pins["snapshot_id"])
    prior = replay(data, batch, previous, pins["registry_digest"])
    plans = read(batch / "plans.json")
    minimum = read(batch / "minimum.json")
    book = read(batch / "review.json")
    require(
        pins
        == {
            "snapshot_id": data["snapshot_id"],
            "registry_digest": digest(prior["registry"]),
            "previous": prior["candidate_id"],
            "plans_digest": digest(plans),
            "minimum_digest": digest(minimum),
            "book_digest": digest(book),
        },
        "changed decision input",
    )
    for plan in plans:
        check_plan(plan, units)
    items = mapping(source, plans, minimum)
    event_file = out / "event.json"
    at = datetime.now(timezone.utc).isoformat()
    if event_file.exists():
        immutable(event_file)
        at = read(event_file)["recorded_at"]
    require(
        time(prior["cutoff"]) <= time(at) <= datetime.now(timezone.utc),
        "invalid transcription time",
    )
    event = {
        "mode": MODE,
        "independently_signed": False,
        "recorded_at": at,
        "source": source,
        "items": items,
    }
    event_pin = digest(event)
    for key, entry in items.items():
        (row,) = [r for r in book[entry["part"]] if identity(r) == key]
        require(row == minimum[key]["item"], "changed minimum row")
        row["status"] = "approved"
        row["review"] = {
            "reviewer": source["reviewer"],
            "at": at,
            "transcription": {
                "mode": MODE,
                "event_digest": event_pin,
                "reference": source["reference"],
                "recorder": source["recorder"],
                "plans": entry["plans"],
                "meaning": entry["meaning"],
                "independently_signed": False,
            },
        }
        row["review"]["digest"] = review_digest(data["snapshot_id"], row)
    book["rules_version"] += 1
    candidate, warnings = freeze(data, book, prior["registry"], at, previous=prior)
    validate(event, candidate, plans)
    require(
        source == read(source_file)
        and plans == read(batch / "plans.json")
        and minimum == read(batch / "minimum.json"),
        "input changed during transcription",
    )
    out.mkdir(mode=0o700, exist_ok=True)
    append(event_file, event)
    append(out / "registry.json", prior["registry"])
    append(out / "review.json", book)
    append(out / "candidate.json", candidate)
    append(out / "pending.jsonl", warnings, lines=True)
    receipt = {
        "event_digest": event_pin,
        "candidate_id": candidate["candidate_id"],
        "review_digest": digest(book),
        "pending_digest": digest(warnings),
        "pending": len(warnings),
        "recorded_at": at,
    }
    append(out / "receipt.json", receipt)
    return receipt


def validate(event, candidate, plans):
    guard_batch(event)
    source = event["source"]
    pins = source["inputs"]
    require(
        event["mode"] == MODE
        and event["independently_signed"] is False
        and pins["plans_digest"] == digest(plans)
        and pins["snapshot_id"] == candidate["snapshot_id"]
        and pins["registry_digest"] == digest(candidate["registry"])
        and event["recorded_at"] == candidate["cutoff"],
        "stale transcription",
    )
    approved = {}
    for part in PARTS:
        for row in candidate["approved"][part]:
            key = identity(row)
            approved[key] = {
                "part": part,
                "item": {
                    **{k: v for k, v in row.items() if k != "review"},
                    "status": "pending",
                },
            }
            review = row["review"]
            trace = review["transcription"]
            require(
                review["reviewer"] == source["reviewer"]
                and review["at"] == event["recorded_at"]
                and trace
                == {
                    "mode": MODE,
                    "event_digest": digest(event),
                    "reference": source["reference"],
                    "recorder": source["recorder"],
                    "plans": event["items"][key]["plans"],
                    "meaning": event["items"][key]["meaning"],
                    "independently_signed": False,
                },
                "transcription drift",
            )
    require(
        event["items"] == mapping(source, plans, approved), "decision mapping drift"
    )
