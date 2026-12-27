"""Real developer packets only. No remote retrieval or model calls."""

import os
from pathlib import Path

import pytest

from stage4.answer import digest, read, save
from stage4.exchange import exchange
from stage4.v2.compare import BLIND, compare
from stage4.v2.contract import GENERAL, case_block, conditions, topics, verify
from stage4.v2.replay import HERE, extract, seal


@pytest.fixture
def base():
    if "STAGE4_DEV" not in os.environ:
        pytest.skip("set STAGE4_DEV to the original developer baseline directory")
    d = Path(os.environ["STAGE4_DEV"])
    assert digest(d / "blind.json") == BLIND
    return d


@pytest.fixture
def records(base):
    return [(p, extract(p)) for p in read(base / "blind.json")]


def test_sealed_comparison(base, tmp_path):
    d = tmp_path / "run"
    seal(base / "blind.json", d)
    expected = read(HERE / "metrics.json")
    assert compare(base, d, expected["receipt"]) == expected
    with pytest.raises(FileExistsError):
        seal(base / "blind.json", d)
    with pytest.raises(ValueError, match="receipt"):
        compare(base, d, expected["baseline"])
    raw = d / "raw.json"
    raw.write_bytes(raw.read_bytes() + b" ")
    with pytest.raises(ValueError, match="integrity"):
        compare(base, d, expected["receipt"])


def test_packet_roundtrip(base, tmp_path, records):
    d = tmp_path / "external"
    folder = tmp_path / "single"
    exchange(base / "blind.json", folder)
    for i, (_, a) in enumerate(records, 1):
        save(folder / (digest(folder / f"{i:04}.json") + ".answer.json"), a)
    seal(base / "blind.json", d, "offline transport only", folder)
    assert read(d / "sealed.json")["prompt"] == digest(HERE / "prompt.txt")
    assert (
        compare(base, d, digest(d / "sealed.json"))["after"]
        == read(HERE / "metrics.json")["after"]
    )


def test_omitted_parallel(records):
    p, a = next((p, a) for p, a in records if topics(p["question"]))
    a["items"].pop()
    with pytest.raises(ValueError, match="omitted topic"):
        verify(p, a)


def test_table_header(records):
    p, a = next(
        (p, a) for p, a in records if a["items"][0].get("quote", "").startswith("<tr")
    )
    a["items"][0]["refs"].pop()
    with pytest.raises(ValueError, match="table context"):
        verify(p, a)


def test_case_role(records):
    p, a = next(
        (p, a)
        for p, a in records
        if a["status"] == "partial" and "主体" in a["items"][-1]["reason"]
    )
    a["items"].pop()
    a["status"] = "answer"
    with pytest.raises(ValueError, match="case gap"):
        verify(p, a)


def test_no_extrapolation(records):
    p, a = next(
        (p, a)
        for p, a in records
        if GENERAL.search(p["question"]) and case_block(p["top5"][0])
    )
    assert a["status"] == "missing"
    b = p["top5"][0]
    quote = b["text"]
    item = {
        "topic": p["question"],
        "state": "supported",
        "scope": "case",
        "quote": quote,
        "refs": [{"id": b["id"], "quote": quote}],
    }
    with pytest.raises(ValueError, match="case extrapolation"):
        verify(p, {"items": [item], "status": "answer"})


@pytest.mark.parametrize("error", ["scope", "join", "condition", "claim", "status"])
def test_broken_claim(records, error):
    p, a = next(
        (p, a)
        for p, a in records
        if a["status"] == "partial" and conditions(p["question"])
    )
    item = a["items"][0]
    if error == "scope":
        item["scope"] = "source"
    elif error == "join":
        other = next(b for b in p["top5"] if b["id"] != item["refs"][0]["id"])
        item["refs"].append({"id": other["id"], "quote": other["text"]})
    elif error == "claim":
        item["quote"] += p["question"]
    elif error == "condition":
        item["quote"] = item["quote"].split(conditions(p["question"])[0])[0]
    else:
        a["status"] = "answer"
    with pytest.raises(ValueError):
        verify(p, a)
