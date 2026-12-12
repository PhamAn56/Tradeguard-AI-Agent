"""Deterministic normalisation helpers used by the checks."""

from __future__ import annotations

import re
import unicodedata
from decimal import Decimal, ROUND_HALF_UP
from difflib import SequenceMatcher
from typing import Optional

# --------------------------------------------------------------------------- #
# Units: alias -> (base unit, factor to base)
# --------------------------------------------------------------------------- #
_UNITS: dict[str, tuple[str, Decimal]] = {}


def _reg(base: str, factor: str, *aliases: str) -> None:
    for a in aliases:
        _UNITS[a] = (base, Decimal(factor))


_reg("PCS", "1", "PCS", "PC", "PIECE", "PIECES", "EA", "EACH", "UNIT", "UNITS", "CAI", "CHIEC")
_reg("PCS", "12", "DOZEN", "DZ", "DOZ")
_reg("SET", "1", "SET", "SETS", "BO")
_reg("PAIR", "1", "PAIR", "PAIRS", "PRS", "DOI")
_reg("KG", "1", "KG", "KGS", "KILOGRAM", "KILOGRAMS")
_reg("KG", "0.001", "G", "GR", "GRAM", "GRAMS")
_reg("KG", "1000", "MT", "TON", "TONNE", "TONNES")
_reg("M", "1", "M", "MTR", "MTRS", "METER", "METERS", "METRE", "METRES")
_reg("M", "0.9144", "YD", "YDS", "YARD", "YARDS")
_reg("CTN", "1", "CTN", "CTNS", "CARTON", "CARTONS", "THUNG")


def unit_base(unit: Optional[str]) -> Optional[tuple[str, Decimal]]:
    if unit is None:
        return None
    key = strip_accents(unit).upper().strip().rstrip(".")
    return _UNITS.get(key)


def convert_qty(qty: Decimal, from_unit: str, to_unit: str) -> Optional[Decimal]:
    """Convert qty between compatible units; None if incompatible/unknown."""
    a, b = unit_base(from_unit), unit_base(to_unit)
    if a is None or b is None or a[0] != b[0]:
        if a is None and b is None and from_unit.strip().upper() == to_unit.strip().upper():
            return qty  # unknown but identical label
        return None
    return qty * a[1] / b[1]


# --------------------------------------------------------------------------- #
# Text
# --------------------------------------------------------------------------- #
def strip_accents(s: str) -> str:
    s = s.replace("đ", "d").replace("Đ", "D")
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


# Only legal-form words are dropped. Country words (Vietnam, HK) are KEPT:
# "ABC Vietnam" and "ABC Hong Kong" are different payees.
_LEGAL_PHRASES = [
    "CONG TY CO PHAN", "CONG TY TNHH MOT THANH VIEN", "CONG TY TNHH", "CONG TY",
    "MOT THANH VIEN", "JOINT STOCK COMPANY", "JOINT STOCK", "CO LTD", "CO LIMITED", "COMPANY LIMITED",
]
_LEGAL_TOKENS = {
    "CO", "COMPANY", "LTD", "LIMITED", "LLC", "INC", "CORP", "CORPORATION", "JSC", "PLC",
    "TNHH", "MTV", "CP",
}


def norm_text(s: Optional[str]) -> str:
    if not s:
        return ""
    s = strip_accents(s).upper()
    s = re.sub(r"[^A-Z0-9]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def norm_entity(s: Optional[str]) -> str:
    """Normalise a legal entity / person name for comparison."""
    t = f" {norm_text(s)} "
    for p in _LEGAL_PHRASES:
        t = t.replace(f" {p} ", " ")
    tokens = [x for x in t.split() if x not in _LEGAL_TOKENS]
    return " ".join(tokens)


def name_similarity(a: Optional[str], b: Optional[str]) -> float:
    na, nb = norm_entity(a), norm_entity(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    ta, tb = set(na.split()), set(nb.split())
    jacc = len(ta & tb) / len(ta | tb)
    seq = SequenceMatcher(None, na, nb).ratio()
    return max(jacc, seq)


def norm_code(s: Optional[str]) -> str:
    """Codes / references / SKUs: case-insensitive, ignore separators."""
    return re.sub(r"[^A-Z0-9]", "", norm_text(s))


def norm_account(s: Optional[str]) -> str:
    return re.sub(r"[^A-Z0-9]", "", (s or "").upper())


def norm_swift(s: Optional[str]) -> str:
    """SWIFT/BIC: 8-char and 11-char 'XXX' branch forms are the same bank office."""
    c = norm_account(s)
    if len(c) == 11 and c.endswith("XXX"):
        c = c[:8]
    return c


def email_domain(addr: Optional[str]) -> Optional[str]:
    if not addr or "@" not in addr:
        return None
    return addr.rsplit("@", 1)[1].strip().lower()


# --------------------------------------------------------------------------- #
# Numbers
# --------------------------------------------------------------------------- #
CENT = Decimal("0.01")


def money(x: Decimal) -> Decimal:
    return x.quantize(CENT, rounding=ROUND_HALF_UP)


def within_pct(actual: Decimal, expected: Decimal, pct: Decimal) -> bool:
    if expected == 0:
        return actual == 0
    return abs(actual - expected) <= abs(expected) * pct / Decimal(100)


def dec_str(x: Decimal) -> str:
    """Plain string for display: 2200 not 2.2E+3, 5.95 not 5.9500."""
    s = format(x.normalize(), "f")
    return s
