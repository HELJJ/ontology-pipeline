"""Checked decimal conversions. Range endpoints require an explicit review decision."""

import re
from decimal import Decimal

from .o2_seeds import OPS, UNITS
from .o3 import require


def check_rule(part, r):
    token = r["token"]
    if part == "unit_rules":
        dim, factor = UNITS[token]
        require(
            (
                dim == r["dimension"]
                or (token == "℃" and r["dimension"] == "temperature_delta")
            )
            and factor == r["factor"],
            "invalid dimension or scale",
        )
    else:
        op = r["operator"]
        require(
            (op == "asymmetric" and re.fullmatch(r"\+\d+，-\d+", token))
            or (token in OPS and OPS[token] == op),
            "invalid comparison",
        )
        if op == "range":
            require(
                all(type(r.get(k)) is bool for k in ("include_lower", "include_upper")),
                "unknown boundaries",
            )


def normalize(rule, unit, dimension, values):
    check_rule("value_normalization", rule)
    check_rule("unit_rules", unit)
    require(
        unit["scope"] == rule["scope"] and dimension == unit["dimension"],
        "incompatible quantity",
    )
    op = rule["operator"]
    require(isinstance(values, (list, tuple)), "invalid operands")
    require(len(values) == (2 if op in {"range", "asymmetric"} else 1), "wrong arity")
    require(
        all(re.fullmatch(r"[+-]?\d{1,12}(?:\.\d{1,9})?", str(v)) for v in values),
        "invalid decimal",
    )
    raw = [Decimal(str(v)) for v in values]
    scaled = [v * Decimal(unit["factor"]) for v in raw]
    low = high = scaled[0]
    left = right = True
    if op == "range":
        high = scaled[1]
        left, right = rule["include_lower"], rule["include_upper"]
    elif op in ("gt", "ge"):
        high = None
        left, right = op == "ge", False
    elif op in ("lt", "le"):
        low = None
        left, right = False, op == "le"
    elif op == "symmetric":
        low = -high
    elif op == "asymmetric":
        require(
            raw == list(map(Decimal, rule["token"].split("，"))), "tolerance mismatch"
        )
        high, low = scaled
    if low is not None and high is not None:
        require(low < high or (low == high and left and right), "empty interval")
    tolerance = op in ("asymmetric", "symmetric")
    require(not tolerance or dimension != "temperature", "use temperature_delta")

    def number(x):
        return None if x is None else format(x.normalize(), "f")

    return {
        "dimension": dimension,
        "lower": number(low),
        "upper": number(high),
        "include_lower": left,
        "include_upper": right,
        "tolerance": tolerance,
    }
