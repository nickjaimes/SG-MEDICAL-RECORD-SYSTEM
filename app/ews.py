"""
NEWS2 (Royal College of Physicians, 2017). Pure functions — no DB, fully testable.
"""
from dataclasses import dataclass, field, asdict

CODE = {
    "rr":    "9279-1",
    "spo2":  "2708-6",
    "sbp":   "8480-6",
    "pulse": "8867-4",
    "temp":  "8310-5",
}


def _rr(v: float) -> int:
    if v <= 8:  return 3
    if v <= 11: return 1
    if v <= 20: return 0
    if v <= 24: return 2
    return 3


def _spo2_scale1(v: float) -> int:
    if v <= 91: return 3
    if v <= 93: return 2
    if v <= 95: return 1
    return 0


def _spo2_scale2(v: float) -> int:
    """For patients on target range 88–92% (e.g. hypercapnic respiratory failure)."""
    if v <= 83: return 3
    if v <= 85: return 2
    if v <= 87: return 1
    if v <= 92: return 0
    if v <= 94: return 1
    if v <= 96: return 2
    return 3


def _sbp(v: float) -> int:
    if v <= 90:  return 3
    if v <= 100: return 2
    if v <= 110: return 1
    if v <= 219: return 0
    return 3


def _pulse(v: float) -> int:
    if v <= 40:  return 3
    if v <= 50:  return 1
    if v <= 90:  return 0
    if v <= 110: return 1
    if v <= 130: return 2
    return 3


def _temp(v: float) -> int:
    if v <= 35.0: return 3
    if v <= 36.0: return 1
    if v <= 38.0: return 0
    if v <= 39.0: return 1
    return 2


@dataclass
class NewsResult:
    score: int
    max_single: int
    band: str
    components: dict = field(default_factory=dict)
    missing: list = field(default_factory=list)

    def as_dict(self) -> dict:
        return asdict(self)


def compute(panel: dict, on_oxygen: bool, spo2_scale: int) -> NewsResult:
    """
    panel: {code: value}  — one current value per LOINC code
    Missing params score 0, and are listed in `missing` so callers can downgrade confidence.
    """
    parts: dict[str, int | None] = {}
    missing: list[str] = []

    def get(key: str):
        v = panel.get(CODE[key])
        if v is None:
            missing.append(key)
        return v

    rr   = get("rr");    parts["rr"]    = _rr(rr) if rr is not None else None
    spo2 = get("spo2");  parts["spo2"]  = (_spo2_scale1(spo2) if spo2_scale == 1
                                           else _spo2_scale2(spo2)) if spo2 is not None else None
    sbp  = get("sbp");   parts["sbp"]   = _sbp(sbp) if sbp is not None else None
    pulse = get("pulse");parts["pulse"] = _pulse(pulse) if pulse is not None else None
    temp = get("temp");  parts["temp"]  = _temp(temp) if temp is not None else None

    parts["o2"] = 2 if on_oxygen else 0
    parts["consciousness"] = 0              # ACVPU-A; the app has no way to detect CVPU

    present = [v for v in parts.values() if v is not None]
    total = sum(present)
    max_single = max(present) if present else 0

    if total >= 7:
        band = "high"
    elif total >= 5:
        band = "medium"
    elif max_single >= 3:
        band = "low-medium"
    else:
        band = "low"

    return NewsResult(score=total, max_single=max_single, band=band,
                      components=parts, missing=missing)
