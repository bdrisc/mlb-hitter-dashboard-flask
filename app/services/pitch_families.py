"""Single canonical, documented Statcast pitch-family classifier."""
from __future__ import annotations

FASTBALL = frozenset({"FF", "FA", "SI", "FT", "FC"})
BREAKING = frozenset({"SL", "ST", "CU", "KC", "CS", "SV"})
OFFSPEED = frozenset({"CH", "FS", "FO", "SC"})
PITCH_FAMILY_ORDER = ("Fastballs", "Breaking Balls", "Offspeed", "Other/Unknown")


def pitch_family(pitch_type: str | None) -> str:
    code = (pitch_type or "").strip().upper()
    if code in FASTBALL:
        return "Fastballs"
    if code in BREAKING:
        return "Breaking Balls"
    if code in OFFSPEED:
        return "Offspeed"
    return "Other/Unknown"


def family_mapping() -> dict[str, list[str]]:
    return {
        "Fastballs": sorted(FASTBALL), "Breaking Balls": sorted(BREAKING),
        "Offspeed": sorted(OFFSPEED), "Other/Unknown": [],
    }
