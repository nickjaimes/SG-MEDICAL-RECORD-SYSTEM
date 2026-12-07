from datetime import timedelta
from uuid import uuid4

from app.db import SessionLocal, utcnow
from app.models import Observation, Patient, Rule
from app.rules import evaluate


def make_patient(db):
    # Unique id + MRN per call: the tests share one database file, so the
    # paste's fixed "p1" / "X1" collided on the second test's commit.
    tag = uuid4().hex[:8]
    p = Patient(id=f"p-{tag}", mrn=f"X-{tag}", name="Test", dob="1990-01-01",
                sex="M", ward="W", on_oxygen=False, spo2_scale=1)
    db.add(p); db.commit(); return p


def make_obs(db, patient_id, code, value, minutes_ago=0):
    # Unique sample_uuid per call: the column is unique, and the paste's
    # f"{code}-{value}-{minutes_ago}" repeats across the cooldown test's
    # two evaluations of the same reading.
    o = Observation(sample_uuid=str(uuid4()), patient_id=patient_id,
                    device_id="d1", code=code, display=code, value_num=value,
                    unit="", effective_time=utcnow() - timedelta(minutes=minutes_ago))
    db.add(o); db.commit(); return o


def test_threshold_fires():
    db = SessionLocal()
    p = make_patient(db)
    db.add(Rule(key="t.spo2", kind="threshold", code="2708-6", op="lt",
                threshold=90, severity="critical", message="low", enabled=True))
    db.commit()
    o = make_obs(db, p.id, "2708-6", 88)
    drafts, _ = evaluate(db, p, [o], cooldown_s=0)
    assert any(d.rule_key == "t.spo2" for d in drafts)


def test_dwell_requires_sustained_breach():
    db = SessionLocal()
    p = make_patient(db)
    db.add(Rule(key="d.spo2", kind="dwell", code="2708-6", op="lt",
                threshold=90, dwell_seconds=180, severity="critical",
                message="sustained", enabled=True))
    db.commit()
    for m in (4, 3, 2, 1):
        make_obs(db, p.id, "2708-6", 87, minutes_ago=m)
    o = make_obs(db, p.id, "2708-6", 88)
    drafts, _ = evaluate(db, p, [o], cooldown_s=0)
    assert any(d.rule_key == "d.spo2" for d in drafts)


def test_cooldown_suppresses_duplicate():
    db = SessionLocal()
    p = make_patient(db)
    db.add(Rule(key="t.spo2", kind="threshold", code="2708-6", op="lt",
                threshold=90, severity="critical", message="low", enabled=True))
    db.commit()
    first, _ = evaluate(db, p, [make_obs(db, p.id, "2708-6", 85)], cooldown_s=0)
    for d in first:
        from app.models import Alert
        db.add(Alert(patient_id=p.id, rule_key=d.rule_key, kind=d.kind,
                     code=d.code, severity=d.severity, message=d.message,
                     value_num=d.value))
    db.commit()
    second, _ = evaluate(db, p, [make_obs(db, p.id, "2708-6", 85, minutes_ago=0)],
                         cooldown_s=300)
    assert not any(d.rule_key == "t.spo2" for d in second)
