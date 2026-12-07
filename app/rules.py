"""
Versioned, DB-backed rules engine. Three rule kinds:

  threshold — single reading crosses a limit
  dwell     — N consecutive readings inside a window all breach a limit
  news      — NEWS2 band worsens, or any single parameter hits 3

Returns AlertDrafts; the caller persists and broadcasts.
"""
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import ews
from .db import utcnow
from .models import Alert, NewsScore, Observation, Patient, Rule


@dataclass
class AlertDraft:
    rule_key: str
    kind: str
    code: str
    severity: str
    message: str
    value: float


def _matches(v: float, op: str, thr: float) -> bool:
    return v < thr if op == "lt" else v > thr


def _recent(db: Session, patient_id: str, code: str, since) -> list[Observation]:
    return list(db.scalars(
        select(Observation)
        .where(Observation.patient_id == patient_id,
               Observation.code == code,
               Observation.effective_time >= since)
        .order_by(Observation.effective_time)
    ).all())


def _dwell_satisfied(db: Session, patient_id: str, code: str,
                     op: str, thr: float, dwell_seconds: int) -> tuple[bool, float]:
    since = utcnow() - timedelta(seconds=dwell_seconds)
    rows = _recent(db, patient_id, code, since)
    if len(rows) < 3:                                     # require ≥3 samples
        return False, 0.0
    span = (rows[-1].effective_time - rows[0].effective_time).total_seconds()
    if span < dwell_seconds * 0.6:                        # insufficient coverage
        return False, 0.0
    if not all(_matches(r.value_num, op, thr) for r in rows):
        return False, 0.0
    return True, rows[-1].value_num


def _latest_panel(db: Session, patient_id: str, window_min: int = 10) -> dict:
    since = utcnow() - timedelta(minutes=window_min)
    rows = db.scalars(
        select(Observation).where(Observation.patient_id == patient_id,
                                  Observation.effective_time >= since)
    ).all()
    panel: dict[str, Observation] = {}
    for o in rows:
        cur = panel.get(o.code)
        if cur is None or o.effective_time > cur.effective_time:
            panel[o.code] = o
    return {k: v.value_num for k, v in panel.items()}


def _active_dupe(db: Session, patient_id: str, rule_key: str, cooldown_s: int) -> bool:
    since = utcnow() - timedelta(seconds=cooldown_s)
    return db.scalar(
        select(Alert).where(Alert.patient_id == patient_id,
                            Alert.rule_key == rule_key,
                            Alert.status.in_(["active", "acked"]),
                            Alert.created_at >= since).limit(1)
    ) is not None


def evaluate(db: Session, patient: Patient, new_obs: list[Observation],
             cooldown_s: int = 300) -> tuple[list[AlertDraft], ews.NewsResult | None]:
    rules = db.scalars(select(Rule).where(Rule.enabled.is_(True))).all()
    drafts: list[AlertDraft] = []

    # ── threshold & dwell on the incoming batch ──
    for rule in rules:
        if rule.kind not in ("threshold", "dwell"):
            continue
        hits = [o for o in new_obs if o.code == rule.code]
        if not hits:
            continue

        if rule.kind == "threshold":
            for o in hits:
                if _matches(o.value_num, rule.op, rule.threshold):
                    drafts.append(AlertDraft(
                        rule.key, "threshold", rule.code, rule.severity,
                        f"{rule.message} ({o.value_num:.1f} {o.unit})", o.value_num))
                    break
        else:
            ok, val = _dwell_satisfied(db, patient.id, rule.code, rule.op,
                                       rule.threshold, rule.dwell_seconds)
            if ok:
                drafts.append(AlertDraft(
                    rule.key, "dwell", rule.code, rule.severity,
                    f"{rule.message} (sustained {rule.dwell_seconds}s)", val))

    # ── NEWS2 ──
    panel = _latest_panel(db, patient.id)
    result = ews.compute(panel, on_oxygen=patient.on_oxygen, spo2_scale=patient.spo2_scale)

    prev = db.scalar(
        select(NewsScore).where(NewsScore.patient_id == patient.id)
        .order_by(NewsScore.computed_at.desc()).limit(1)
    )
    order = {"low": 0, "low-medium": 1, "medium": 2, "high": 3}
    worsened = prev is None or order[result.band] > order[prev.band]

    if worsened and result.band in ("medium", "high"):
        sev = "critical" if result.band == "high" else "warning"
        drafts.append(AlertDraft(
            f"news.{result.band}", "news", "", sev,
            f"NEWS2 {result.score} ({result.band}) — urgent review", float(result.score)))
    elif worsened and result.band == "low-medium":
        drafts.append(AlertDraft(
            "news.single-param-3", "news", "", "warning",
            f"NEWS2 {result.score} — single parameter scoring 3", float(result.score)))

    # ── suppress duplicates within the cooldown window ──
    unique: dict[str, AlertDraft] = {}
    for d in drafts:
        if not _active_dupe(db, patient.id, d.rule_key, cooldown_s):
            unique[d.rule_key] = d

    return list(unique.values()), result
