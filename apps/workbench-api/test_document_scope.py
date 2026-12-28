"""Document-specific views are always narrower than the source build."""

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from ontology_api import document_report, projection
from src.ontology.contracts import Citation, Release, Revision


def ref(letter):
    return Citation(
        release=Release(
            document_sha256=letter * 64,
            result_sha256="d" * 64,
            version=2,
            semantic_digest="e" * 64,
            report_digest="f" * 64,
            cleaner_mode="v2",
        ),
        unit_id="0" * 64,
    )


def test_projection_uses_full_revision_and_exact_group():
    docs = [
        Revision(document_sha256=c * 64, result_sha256="d" * 64, version=2)
        for c in "abc"
    ]
    state = SimpleNamespace(request=SimpleNamespace(documents=docs))
    service = SimpleNamespace(jobs=SimpleNamespace(status=lambda key: state))
    a, b, c = [f"{r.document_sha256}:{r.result_sha256}:2" for r in docs]
    assert projection(service, "key", [a]) == docs[0]
    assert projection(service, "key", [c, b, a]) is None
    for bad in [[a, b], [a, a], [a[:-1] + "3"], [a.replace("d", "e")], [""]]:
        with pytest.raises(HTTPException) as err:
            projection(service, "key", bad)
        assert err.value.status_code == 409


def test_shared_or_unresolved_evidence_and_whole_build_metadata_are_excluded():
    a, b = ref("a"), ref("b")
    materials = [SimpleNamespace(**dict(c), citation=c) for c in [a, b]]

    def row(key, *refs):
        return {"id": key, "evidence": [c.model_dump(mode="json") for c in refs]}

    old = a.model_copy(update={"release": a.release.model_copy(update={"version": 1})})
    terms = [row("one", a), row("other", b), row("mixed", a, b), row("old", old), row("none")]
    result = {
        "materials": materials,
        "outputs": [
            {"stage": "terms", "items": terms},
            {"stage": "cq", "items": [dict(row("q", a), term_ids=["one", "mixed"])]},
            {"stage": "tbox", "items": [dict(row("t", a), predicate="o4:sourceTerm", object="mixed")]},
            {"stage": "abox", "items": [row("x", b)]},
            {"stage": "validation", "items": [row("v", a)]},
            {"stage": "export", "items": [row("file", a)]},
        ],
        "reports": {"queries": ["joint answer"]},
    }
    view = document_report(result, a.release)
    assert view["projected"] and view["materials"] == materials[:1]
    terms_view, cq, tbox, abox = view["outputs"]
    assert terms_view["items"] == terms[:1]
    assert cq["items"][0]["term_ids"] == ["one"]
    assert not tbox["items"] and not abox["items"]
    assert "queries" not in view["reports"]
    assert result["outputs"][1]["items"][0]["term_ids"] == ["one", "mixed"]
