"""Station identifiers shared by playlist and guide matching."""
from __future__ import annotations

import re
import unicodedata

from common import norm_key


# Match the entire number *before* folding separators (e.g. CCTV 1 50 FPS).
_CCTV = re.compile(
    r"^(?:[【\[「(][^】\]」)]*[】\]」)]\s*)*(?:cctv|央视|中央(?:电视台)?)[\s._-]*(\+|plus)?\s*0*(\d+)(.*)$",
    re.I,
)
_REGIONS = {
    "Europe": ("欧", "歐", "europe", "euo", "eur"),
    "America": ("美", "america", "ame"),
    "Asia": ("亚", "亞", "asia"),
}


def _cctv_variant(label: str) -> str | None:
    label = unicodedata.normalize("NFKC", label).split("@", 1)[0].strip()
    match = _CCTV.match(label)
    if not match:
        return None
    prefix, number, tail = match.groups()
    tail = norm_key(tail)
    if prefix:  # CCTV+ 1 / CCTV+ 2 are not CCTV-1 / CCTV-2.
        return "Plus" + number
    if tail.startswith(("+", "plus")) or (number == "5" and "体育赛事" in tail):
        return number + "Plus"
    if number in ("4", "8") and tail.startswith("k"):
        return number + "K"
    if number == "4":
        for region, markers in _REGIONS.items():
            if any(marker in tail for marker in markers):
                return "4" + region
    return number


def cctv_id(label: str, *hints: str) -> str | None:
    """The displayed number wins; only an unqualified 4 admits a regional hint."""
    variant = _cctv_variant(label)
    if not variant:
        return None
    if variant == "4":
        variant = "4Asia"
        for hint in hints:
            more = _cctv_variant(hint)
            if more in ("4Asia", "4Europe", "4America"):
                variant = more
                break
    return f"CCTV{variant}.cn"


_STATION_TOKENS = re.compile(r"\d+|\+|plus")


def fuzzy_compatible(a: str, b: str) -> bool:
    """Do not let containment or edit distance change a station number."""
    if a.startswith("cctv") or b.startswith("cctv"):
        if cctv_id(a) or cctv_id(b):
            return False  # numbered CCTV variants only match via exact identifiers
    return _STATION_TOKENS.findall(a) == _STATION_TOKENS.findall(b)
