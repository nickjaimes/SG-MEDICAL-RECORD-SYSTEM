import secrets
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import ews
from .config import get_settings
from .db import iso, utcnow
from .hub import hub
from .models import (Alert, AuditLog, Device, NewsScore, Observation,
                     Patient, Rule)
from .rules import evaluate
from .schemas import LoginRequest, RuleUpdate, VitalsBatch
from .security import (DEMO_USERS, can_access, get_db, hash_key, issue_token,
                       require_clinician, require_device)

settings = get_settings()
router = APIRouter()

VITAL_CODES = {
    "8867-4": ("Heart rate",            "beats/min",   20, 300),
    "2708-6": ("Oxygen saturation",     "%",           50, 100),
    "8480-6": ("Systolic BP",           "mmHg",        50, 300),
    "8462-4": ("Diastolic BP",          "mmHg",        20, 200),
    "8310-5": ("Body temperature",      "Cel",         30,  45),
    "9279-1": ("Respiratory rate",      "breaths/min",  4,  80),
    "9272-6": ("Activity steps (5min)", "steps",        0, 5000),
}


def audit(db: Session, actor: str, action: str, subject: str, detail: str = "") -> None:
    db.add(AuditLog(actor=actor, action=action, subject=subject, detail=detail))


def _load_patient(db: Session, patient_id: str, claims: dict) -> Patient:
    p = db.get(Patient, patient_id)
    if not p:
        raise HTTPException(404, "patient not found")
    if not can_access(claims, p.ward):
        raise HTTPException(403, "not authorised for this ward")
    return p


# ───────────── auth ─────────────
@router.post("/api/v1/auth/token")
def login(body: LoginRequest):
    rec = DEMO_USERS.get(body.username)
    if not rec or not secrets.compare_digest(rec["password"], body.password):
        raise HTTPException(401, "bad credentials")
    return {"access_token": issue_token(body.username), "token_type": "bearer",
            "role": rec["role"], "wards": rec["wards"]}


# ───────────── patients ─────────────
@router.get("/api/v1/patients")
def list_patients(claims: dict = Depends(require_clinician),
                  db: Session = Depends(get_db)):
    rows = db.scalars(select(Patient)).all()
    visible = [p for p in rows if can_access(claims, p.ward)]
    audit(db, claims["sub"], "read", "patient_list", f"{len(visible)} visible")
    db.commit()
    return [{"id": p.id, "mrn": p.mrn, "name": p.name, "ward": p.ward,
             "on_oxygen": p.on_oxygen, "spo2_scale": p.spo2_scale} for p in visible]


@router.get("/api/v1/patients/{patient_id}/vitals")
def get_vitals(patient_id: str, code: str = "", minutes: int = 60, limit: int = 500,
               claims: dict = Depends(require_clinician),
               db: Session = Depends(get_db)):
    _load_patient(db, patient_id, claims)
    since = utcnow() - timedelta(minutes=minutes)
    q = select(Observation).where(Observation.patient_id == patient_id,
                                  Observation.effective_time >= since)
    if code:
        q = q.where(Observation.code == code)
    rows = db.scalars(q.order_by(Observation.effective_time.desc()).limit(limit)).all()
    audit(db, claims["sub"], "read", f"patient:{patient_id}",
          f"vitals code={code or '*'} window={minutes}m")
    db.commit()
    return [{"code": o.code, "display": o.display, "value": o.value_num,
             "unit": o.unit, "quality": o.quality,
             "t": iso(o.effective_time)} for o in reversed(rows)]


@router.get("/api/v1/patients/{patient_id}/news")
def get_news(patient_id: str, limit: int = 60,
             claims: dict = Depends(require_clinician),
             db: Session = Depends(get_db)):
    _load_patient(db, patient_id, claims)
    rows = db.scalars(
        select(NewsScore).where(NewsScore.patient_id == patient_id)
        .order_by(NewsScore.computed_at.desc()).limit(limit)
    ).all()
    return [{"score": r.score, "band": r.band, "max_single": r.max_single,
             "t": iso(r.computed_at)} for r in reversed(rows)]


@router.get("/api/v1/patients/{patient_id}/alerts")
def get_alerts(patient_id: str, include_resolved: bool = False,
               claims: dict = Depends(require_clinician),
               db: Session = Depends(get_db)):
    _load_patient(db, patient_id, claims)
    q = select(Alert).where(Alert.patient_id == patient_id)
    if not include_resolved:
        q = q.where(Alert.status != "resolved")
    rows = db.scalars(q.order_by(Alert.created_at.desc()).limit(100)).all()
    return [{"id": a.id, "rule_key": a.rule_key, "kind": a.kind, "code": a.code,
             "severity": a.severity, "message": a.message, "value": a.value_num,
             "status": a.status, "escalated": a.escalated,
             "created_at": iso(a.created_at),
             "acked_by": a.acked_by} for a in rows]


# ───────────── alert lifecycle ─────────────
@router.post("/api/v1/alerts/{alert_id}/ack")
def ack_alert(alert_id: int, claims: dict = Depends(require_clinician),
              db: Session = Depends(get_db)):
    a = db.get(Alert, alert_id)
    if not a:
        raise HTTPException(404, "no such alert")
    _load_patient(db, a.patient_id, claims)
    if a.status in ("acked", "resolved"):
        return {"ok": True, "status": a.status}
    a.status, a.acked_at, a.acked_by = "acked", utcnow(), claims["sub"]
    audit(db, claims["sub"], "ack", f"alert:{alert_id}", a.message)
    db.commit()
    return {"ok": True, "status": "acked"}


@router.post("/api/v1/alerts/{alert_id}/resolve")
def resolve_alert(alert_id: int, claims: dict = Depends(require_clinician),
                  db: Session = Depends(get_db)):
    a = db.get(Alert, alert_id)
    if not a:
        raise HTTPException(404, "no such alert")
    _load_patient(db, a.patient_id, claims)
    a.status, a.resolved_at, a.resolved_by = "resolved", utcnow(), claims["sub"]
    audit(db, claims["sub"], "resolve", f"alert:{alert_id}", a.message)
    db.commit()
    return {"ok": True, "status": "resolved"}


# ───────────── rules ─────────────
@router.get("/api/v1/rules")
def list_rules(claims: dict = Depends(require_clinician), db: Session = Depends(get_db)):
    rows = db.scalars(select(Rule)).all()
    return [{"key": r.key, "kind": r.kind, "code": r.code, "op": r.op,
             "threshold": r.threshold, "dwell_seconds": r.dwell_seconds,
             "severity": r.severity, "message": r.message,
             "enabled": r.enabled, "version": r.version} for r in rows]


@router.patch("/api/v1/rules/{key}")
def update_rule(key: str, body: RuleUpdate,
                claims: dict = Depends(require_clinician),
                db: Session = Depends(get_db)):
    if claims.get("role") not in ("clinician", "admin"):
        raise HTTPException(403, "clinician or admin required")
    r = db.scalar(select(Rule).where(Rule.key == key))
    if not r:
        raise HTTPException(404, "no such rule")
    for field, value in body.model_dump(exclude_none=True).items():
        setattr(r, field, value)
    r.version += 1
    audit(db, claims["sub"], "rule_update", key, f"v{r.version}")
    db.commit()
    return {"ok": True, "version": r.version}


# ───────────── ingest ─────────────
@router.post("/api/v1/devices/{device_id}/vitals")
async def ingest(device_id: str, batch: VitalsBatch,
                 device: Device = Depends(require_device),
                 db: Session = Depends(get_db)):
    if device.id != device_id:
        raise HTTPException(403, "credential/device mismatch")
    patient = db.get(Patient, device.patient_id)
    if not patient:
        raise HTTPException(409, "device not linked to a patient")

    # idempotency — reject any uuid we've already stored
    uuids = [s.sample_uuid for s in batch.samples if s.sample_uuid]
    seen = set()
    if uuids:
        seen = set(db.scalars(
            select(Observation.sample_uuid).where(Observation.sample_uuid.in_(uuids))
        ).all())

    accepted, rejected, dupes = [], [], []
    for s in batch.samples:
        if s.sample_uuid and s.sample_uuid in seen:
            dupes.append(s.sample_uuid)
            continue
        spec = VITAL_CODES.get(s.code)
        if not spec:
            rejected.append({"code": s.code, "reason": "unknown LOINC code"})
            continue
        display, unit, lo, hi = spec
        if not (lo <= s.value <= hi):
            rejected.append({"code": s.code, "reason": f"implausible {lo}–{hi}"})
            continue
        eff = (s.effective_time.astimezone(timezone.utc).replace(tzinfo=None)
               if s.effective_time.tzinfo else s.effective_time)
        obs = Observation(
            sample_uuid=s.sample_uuid or str(uuid.uuid4()),
            patient_id=patient.id, device_id=device.id,
            code=s.code, display=display, value_num=s.value,
            unit=s.unit or unit, quality=s.quality, effective_time=eff,
        )
        db.add(obs)
        accepted.append(obs)
    db.commit()

    drafts, news_result = evaluate(db, patient, accepted,
                                   cooldown_s=settings.alert_cooldown_s)

    persisted: list[Alert] = []
    for d in drafts:
        a = Alert(patient_id=patient.id, rule_key=d.rule_key, kind=d.kind,
                  code=d.code, severity=d.severity, message=d.message,
                  value_num=d.value)
        db.add(a)
        persisted.append(a)

    if news_result is not None:
        import json
        db.add(NewsScore(patient_id=patient.id, score=news_result.score,
                         max_single=news_result.max_single,
                         band=news_result.band,
                         components=json.dumps(news_result.components)))
    db.commit()

    for o in accepted:
        await hub.broadcast({
            "type": "observation", "patient_id": patient.id,
            "code": o.code, "display": o.display, "value": o.value_num,
            "unit": o.unit, "t": iso(o.effective_time),
        })
    if news_result:
        await hub.broadcast({
            "type": "news", "patient_id": patient.id,
            "score": news_result.score, "band": news_result.band,
            "max_single": news_result.max_single,
        })
    for a in persisted:
        await hub.broadcast({
            "type": "alert", "id": a.id, "patient_id": a.patient_id,
            "severity": a.severity, "message": a.message,
            "status": "active", "created_at": iso(a.created_at),
        })

    return {"accepted": len(accepted), "rejected": rejected,
            "duplicates": len(dupes), "alerts": len(persisted),
            "news": news_result.as_dict() if news_result else None}


# ───────────── FHIR R4 façade ─────────────
fhir = APIRouter(prefix="/fhir")


@fhir.get("/metadata")
def capability():
    return {
        "resourceType": "CapabilityStatement",
        "status": "active",
        "date": iso(utcnow())[:19] + "Z",
        "kind": "instance",
        "software": {"name": "SG Medical Record System"},
        "fhirVersion": "4.0.1",
        "format": ["json"],
        "rest": [{"mode": "server", "resource": [
            {"type": "Patient", "interaction": [{"code": "read"}]},
            {"type": "Observation",
             "interaction": [{"code": "read"}, {"code": "search-type"}]},
        ]}],
    }


@fhir.get("/Patient/{patient_id}")
def fhir_patient(patient_id: str, claims: dict = Depends(require_clinician),
                 db: Session = Depends(get_db)):
    p = _load_patient(db, patient_id, claims)
    return {
        "resourceType": "Patient",
        "id": p.id,
        "identifier": [{"system": "urn:sg:mrn", "value": p.mrn}],
        "name": [{"text": p.name}],
        "gender": {"M": "male", "F": "female"}.get(p.sex, "unknown"),
        "birthDate": p.dob,
    }


@fhir.get("/Observation")
def fhir_observation(patient: str, code: str = "", minutes: int = 60,
                     claims: dict = Depends(require_clinician),
                     db: Session = Depends(get_db)):
    _load_patient(db, patient, claims)
    since = utcnow() - timedelta(minutes=minutes)
    q = select(Observation).where(Observation.patient_id == patient,
                                  Observation.effective_time >= since)
    if code:
        q = q.where(Observation.code == code)
    rows = db.scalars(q.order_by(Observation.effective_time.desc()).limit(500)).all()

    entries = [{
        "resource": {
            "resourceType": "Observation",
            "id": str(o.id),
            "status": "final" if o.quality == "verified" else "preliminary",
            "category": [{"coding": [{
                "system": "http://terminology.hl7.org/CodeSystem/observation-category",
                "code": "vital-signs"}]}],
            "code": {"coding": [{"system": "http://loinc.org", "code": o.code,
                                 "display": o.display}]},
            "subject": {"reference": f"Patient/{patient}"},
            "effectiveDateTime": iso(o.effective_time),
            "valueQuantity": {"value": o.value_num, "unit": o.unit,
                              "system": "http://unitsofmeasure.org"},
            "device": {"display": o.device_id},
        }
    } for o in rows]

    return {"resourceType": "Bundle", "type": "searchset",
            "total": len(entries), "entry": entries}


# ───────────── websocket ─────────────
@router.websocket("/ws/vitals")
async def ws_vitals(ws: WebSocket, token: str = ""):
    import jwt as _jwt
    try:
        _jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_alg])
    except _jwt.PyJWTError:
        await ws.close(code=4401)
        return
    await hub.connect(ws)
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        hub.drop(ws)
    finally:
        hub.drop(ws)
