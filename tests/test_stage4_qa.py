"""Opt-in contract tests using only an existing developer run."""

import os
from pathlib import Path

import pytest

from stage4.answer import digest, read, save, seal, validate
from stage4.exchange import exchange
from stage4.review import dev, summary, template, verify


@pytest.fixture
def run():
    if not os.getenv("STAGE4_DEV"):
        pytest.skip("set STAGE4_DEV to the sealed 41-question developer smoke run")
    path = Path(os.environ["STAGE4_DEV"])
    assert (
        digest(path / "blind.json")
        == "b4331a6d19b6bcbe07c8791e62d6d610231282acffe67bb34e959a87a6b99d96"
    )
    return path


def test_replay(run):
    receipt = read(Path("stage4/summary.json"))["receipt"]
    packets, answers = verify(run, receipt, Path.cwd())
    detail = list(dev(Path.cwd(), packets, answers))
    assert detail == read(Path("stage4/dev.json"))
    assert (
        summary(answers, template([d["expected"] for d in detail]))
        == read(Path("stage4/summary.json"))["metrics"]
    )


def test_roundtrip(run, tmp_path):
    blind = tmp_path / "blind.json"
    blind.write_bytes((run / "blind.json").read_bytes())
    folder = tmp_path / "one"
    exchange(blind, folder)
    raw = tmp_path / "raw.json"
    for i, answer in enumerate(read(run / "raw.json"), 1):
        packet = folder / f"{i:04}.json"
        save(folder / (digest(packet) + ".answer.json"), answer)
    exchange(blind, folder, raw)
    assert digest(raw) == digest(run / "raw.json")
    sealed = tmp_path / "sealed.json"
    prompt = Path("stage4/prompt.txt")
    seal(blind, raw, sealed, "literal-bigram-v1 transport test", prompt)
    receipt = digest(sealed)
    verify(tmp_path, receipt, Path.cwd())
    with pytest.raises(FileExistsError):
        seal(blind, raw, sealed, "literal-bigram-v1 transport test", prompt)
    with pytest.raises(ValueError, match="seal mismatch"):
        verify(tmp_path, digest(raw), Path.cwd())
    raw.write_bytes(raw.read_bytes() + b" ")
    with pytest.raises(ValueError, match="inputs"):
        verify(tmp_path, receipt, Path.cwd())


@pytest.mark.parametrize("field", ["id", "quote", "reason", "refs", "extra"])
def test_reject(run, field):
    p = read(run / "blind.json")[0]
    a = read(run / "raw.json")[0]
    claim = a["claims"][0]
    if field in ("id", "quote"):
        claim["refs"][0][field] += p["question"]
    elif field == "refs":
        claim[field] = []
    else:
        a[field] = p["question"]
    with pytest.raises(ValueError):
        validate(p, a)


def test_review(run):
    answers = read(run / "raw.json")
    form = template([d["expected"] for d in read(Path("stage4/dev.json"))])
    for row in form:
        row.update(fact=True, trace=True, complete=True)
    result = summary(answers, form)
    assert result["end_to_end"] == {"passed": 36, "pending": 0, "total": 37}
    assert result["false_refusal"]["passed"] == 1
    form[0]["fact"] = 1
    with pytest.raises(ValueError):
        summary(answers, form)
