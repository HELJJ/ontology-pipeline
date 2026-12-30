"""Whole unit boundaries for O3 answers and anchored quotes."""

import pytest

from src.ontology.o3_pipeline import _has_unit


@pytest.mark.parametrize(
    "text", ["10mm", "10 mm以内", "（mm）", "１０㎜", "5 mm，后续"]
)
def test_mm_not_m(text):
    assert _has_unit(text, "mm")
    assert not _has_unit(text, "m")


@pytest.mark.parametrize(
    "text",
    [
        "mm",
        "cm",
        "dm",
        "km",
        "μm",
        "m²",
        "m3",
        "m ^ 2",
        "m⁻¹",
        "m/s",
        "N · m",
        "kg/m",
        "m × m",
        "m·s",
        "m³/h",
        "m s",
        "MPa",
        "mPa",
        "M",
        "m_1",
    ],
)
def test_not_simple_metre(text):
    assert not _has_unit(text, "m")


def test_true_units():
    assert _has_unit("2.0 m以内", "m")
    assert _has_unit("100MPa", "MPa")
    assert not _has_unit("100mPa", "MPa")
    assert _has_unit("5 ℃", "℃")
    assert _has_unit("5％", "%")
    assert not _has_unit("12m³/h", "h")
