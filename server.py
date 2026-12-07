"""
SG MEDICAL RECORD SYSTEM — core backend
FastAPI + SQLAlchemy. SQLite for the demo; point SG_DB_URL at Postgres in prod.
"""
from __future__ import annotations

import hmac
import hashlib
import json
import os
import secrets
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Optional
from uuid import uuid4

import jwt
from fastapi import (Depends, FastAPI, Header, HTTPException, Request,
                     WebSocket, WebSocketDisconnect)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel, Field
from sqlalchemy import (DateTime, Float, ForeignKey, Index, Integer, String,
                        create_engine, desc, select)
from sqlalchemy.orm import (DeclarativeBase, Mapped, Session, mapped_column,
                            sessionmaker)


# ─────────────────────────── config ───────────────────────────
DB_URL     = os.getenv("SG_DB_URL", "sqlite:///./sg_medical.db")
JWT_SECRET = os.getenv("SG_JWT_SECRET", secrets.token_urlsafe(48))
JWT_ALG    = "HS256"
TOKEN_TTL  = timedelta(minutes=60)
CLOCK_SKEW = 300  # seconds of tolerated device clock drift

# Demo identities. Replace with hospital OIDC (Azure AD / Keycloak) in prod.
DEMO_USERS = {
    "dr.tan":    ("sgdemo", "clinician"),
    "nurse.lee": ("sgdemo", "nurse"),
}

engine = create_engine(
    DB_URL,
    connect_args={"check_same_thread": False} if DB_URL.startswith("sqlite") else {},
    pool_pre_ping=True,
)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def utcnow() -> datetime:
    """Naive UTC — SQLite stores no tzinfo, so we normalise everywhere."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def hash_key(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def iso(dt: datetime) -> str:
    return dt.isoformat() + "Z"


# ─────────────────────────── schema ───────────────────────────
class Base(DeclarativeBase):
    pass


class Patient(Base):
    __tablename__ = "patients"
    id:         Mapped[str] = mapped_column(String(36), primary_key=True)
    mrn:        Mapped[str] = mapped_column(String(32), unique=True, index=True)
    name:       Mapped[str] = mapped_column(String(128))
    dob:        Mapped[str] = mapped_column(String(10))
    sex:        Mapped[str] = mapped_column(String(8))
    ward:       Mapped[str] = mapped_column(String(32), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Device(Base):
    __tablename__ = "devices"
    id:           Mapped[str] = mapped_column(String(36), primary_key=True)
    patient_id:   Mapped[str] = mapped_column(ForeignKey("patients.id"))
    kind:         Mapped[str] = mapped_column(String(24), default="smartwatch")
    model:        Mapped[str] = mapped_column(String(64), default="")
    serial:       Mapped[str] = mapped_column(String(64), unique=True)
    api_key_hash: Mapped[str] = mapped_column(String(64))
    paired_at:    Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_seen:    Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)


class Observation(Base):
    __tablename__ = "observations"
    id:             Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    patient_id:     Mapped[str] = mapped_column(ForeignKey("patients.id"))
    device_id:      Mapped[str] = mapped_column(ForeignKey("devices.id"))
    code:           Mapped[str] = mapped_column(String(16), index=True)   # LOINC
    display:        Mapped[str] = mapped_column(String(64))
    value_num:      Mapped[float] = mapped_column(Float)
    unit:           Mapped[str] = mapped_column(String(24))
    quality:        Mapped[str] = mapped_column(String(16), default="verified")
    effective_time: Mapped[datetime] = mapped_column(DateTime, index=True)
    received_at:    Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    __table_args__ = (Index("ix_obs_lookup", "patient_id", "code", "effective_time"),)


class Alert(Base):
    __tablename__ = "alerts"
    id:         Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    patient_id: Mapped[str] = mapped_column(ForeignKey("patients.id"), index=True)
    code:       Mapped[str] = mapped_column(String(16))
    severity:   Mapped[str] = mapped_column(String(16))          # info|warning|critical
    message:    Mapped[str] = mapped_column(String(160))
    value_num:  Mapped[float] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    acked_at:   Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    acked_by:   Mapped[Optional[str]] = mapped_column(String(64), nullable=True)


class AuditLog(Base):
    __tablename__ = "audit_log"
    id:      Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts:      Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    actor:   Mapped[str] = mapped_column(String(64))
    action:  Mapped[str] = mapped_column(String(48))
    subject: Mapped[str] = mapped_column(String(64))
    detail:  Mapped[str] = mapped_column(String(256), default="")


# ─────────────────────── clinical vocabulary ───────────────────────
# code → (display, canonical unit, plausible lo, plausible hi)
# Ranges are physiological plausibility gates, NOT clinical thresholds.
VITAL_CODES = {
    "8867-4": ("Heart rate",            "beats/min",   20,  300),
    "2708-6": ("Oxygen saturation",     "%",           50,  100),
    "8480-6": ("Systolic BP",           "mmHg",        50,  300),
    "8462-4": ("Diastolic BP",          "mmHg",        20,  200),
    "8310-5": ("Body temperature",      "Cel",         30,   45),
    "9279-1": ("Respiratory rate",      "breaths/min",  4,   80),
    "9272-6": ("Activity steps (5min)", "steps",        0, 5000),
}

ALERT_RULES = [
    {"code": "2708-6", "op": "lt", "thr": 90,  "sev": "critical", "msg": "Hypoxaemia — SpO2 < 90%"},
    {"code": "2708-6", "op": "lt", "thr": 94,  "sev": "warning",  "msg": "Low SpO2"},
    {"code": "8867-4", "op": "gt", "thr": 130, "sev": "critical", "msg": "Tachycardia"},
    {"code": "8867-4", "op": "lt", "thr": 40,  "sev": "critical", "msg": "Bradycardia"},
    {"code": "8310-5", "op": "gt", "thr": 38.0, "sev": "warning", "msg": "Fever"},
    {"code": "9279-1", "op": "gt", "thr": 30,  "sev": "critical", "msg": "Tachypnoea"},
    {"code": "8480-6", "op": "gt", "thr": 180, "sev": "critical", "msg": "Hypertensive crisis"},
]
ALERT_COOLDOWN = timedelta(minutes=5)


def _matches(value: float, op: str, thr: float) -> bool:
    return value < thr if op == "lt" else value > thr


# ─────────────────────────── realtime hub ───────────────────────────
class Hub:
    def __init__(self) -> None:
        self.clients: set[WebSocket] = set()

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self.clients.add(ws)

    def drop(self, ws: WebSocket) -> None:
        self.clients.discard(ws)

    async def broadcast(self, msg: dict) -> None:
        dead = []
        for ws in list(self.clients):
            try:
                await ws.send_json(msg)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.drop(ws)


hub = Hub()


# ─────────────────────────── lifecycle ───────────────────────────
def seed_demo() -> None:
    with SessionLocal() as db:
        if db.scalar(select(Patient).limit(1)):
            return
        patient = Patient(
            id=str(uuid4()), mrn="SG-000123", name="Tan Ah Kow",
            dob="1958-04-12", sex="M", ward="Cardio 7B",
        )
        db.add(patient)
        db.flush()

        api_key = "sgw_" + secrets.token_urlsafe(24)
        device = Device(
            id=str(uuid4()), patient_id=patient.id, kind="smartwatch",
            model="WristWatch Pro 3", serial="WW3-0001",
            api_key_hash=hash_key(api_key),
        )
        db.add(device)
        db.commit()

        with open("demo_credentials.json", "w") as fh:
            json.dump({"device_id": device.id, "api_key": api_key,
                       "patient_id": patient.id}, fh, indent=2)
        print("[seed] demo patient + device created → demo_credentials.json")


@asynccontextmanager
async def lifespan(_: FastAPI):
    Base.metadata.create_all(engine)
    seed_demo()
    yield


app = FastAPI(title="SG MEDICAL RECORD SYSTEM", version="1.0.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"],
                   allow_headers=["*"])


# ─────────────────────────── dependencies ───────────────────────────
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def audit(db: Session, actor: str, action: str, subject: str, detail: str = "") -> None:
    db.add(AuditLog(actor=actor, action=action, subject=subject, detail=detail))


def require_device(
    x_device_id: str = Header(...),
    x_api_key:   str = Header(...),
    x_timestamp: str = Header(default=""),
    db: Session = Depends(get_db),
) -> Device:
    dev = db.get(Device, x_device_id)
    if not dev or not hmac.compare_digest(dev.api_key_hash, hash_key(x_api_key)):
        raise HTTPException(401, "invalid device credentials")

    if x_timestamp:                       # replay window
        try:
            ts = datetime.fromisoformat(x_timestamp.replace("Z", "")).replace(tzinfo=None)
        except ValueError:
            raise HTTPException(400, "malformed X-Timestamp")
        if abs((utcnow() - ts).total_seconds()) > CLOCK_SKEW:
            raise HTTPException(400, "stale request — check device clock")

    dev.last_seen = utcnow()
    db.commit()
    return dev


bearer = HTTPBearer(auto_error=False)


def require_clinician(
    cred: Optional[HTTPAuthorizationCredentials] = Depends(bearer),
) -> dict:
    if not cred:
        raise HTTPException(401, "missing bearer token")
    try:
        return jwt.decode(cred.credentials, JWT_SECRET, algorithms=[JWT_ALG])
    except jwt.PyJWTError:
        raise HTTPException(401, "invalid or expired token")


# ─────────────────────────── payload models ───────────────────────────
class Sample(BaseModel):
    code:           str
    value:          float
    unit:           str = ""
    effective_time: datetime
    quality:        str = "verified"


class VitalsBatch(BaseModel):
    samples: list[Sample] = Field(min_length=1, max_length=500)


class LoginRequest(BaseModel):
    username: str
    password: str


# ─────────────────────────── endpoints ───────────────────────────
@app.get("/", include_in_schema=False)
def console():
    return FileResponse("dashboard.html")


@app.post("/api/v1/auth/token")
def login(body: LoginRequest):
    rec = DEMO_USERS.get(body.username)
    if not rec or not secrets.compare_digest(rec[0], body.password):
        raise HTTPException(401, "bad credentials")
    now = datetime.now(timezone.utc)
    token = jwt.encode(
        {"sub": body.username, "role": rec[1], "iat": now, "exp": now + TOKEN_TTL},
        JWT_SECRET, algorithm=JWT_ALG,
    )
    return {"access_token": token, "token_type": "bearer", "role": rec[1]}


@app.get("/api/v1/patients")
def list_patients(claims: dict = Depends(require_clinician),
                  db: Session = Depends(get_db)):
    rows = db.scalars(select(Patient)).all()
    audit(db, claims["sub"], "read", "patient_list", f"{len(rows)} records")
    db.commit()
    return [{"id": p.id, "mrn": p.mrn, "name": p.name, "ward": p.ward} for p in rows]


@app.get("/api/v1/patients/{patient_id}/vitals")
def get_vitals(patient_id: str, code: str = "", minutes: int = 60,
               limit: int = 500, claims: dict = Depends(require_clinician),
               db: Session = Depends(get_db)):
    since = utcnow() - timedelta(minutes=minutes)
    q = (select(Observation)
         .where(Observation.patient_id == patient_id,
                Observation.effective_time >= since))
    if code:
        q = q.where(Observation.code == code)
    rows = db.scalars(q.order_by(desc(Observation.effective_time)).limit(limit)).all()

    audit(db, claims["sub"], "read", f"patient:{patient_id}",
          f"vitals code={code or '*'} window={minutes}m")
    db.commit()

    return [{"code": o.code, "display": o.display, "value": o.value_num,
             "unit": o.unit, "quality": o.quality,
             "t": iso(o.effective_time)} for o in reversed(rows)]


@app.get("/api/v1/patients/{patient_id}/alerts")
def get_alerts(patient_id: str, claims: dict = Depends(require_clinician),
               db: Session = Depends(get_db)):
    rows = db.scalars(
        select(Alert).where(Alert.patient_id == patient_id)
        .order_by(desc(Alert.created_at)).limit(50)
    ).all()
    audit(db, claims["sub"], "read", f"patient:{patient_id}", "alerts")
    db.commit()
    return [{"id": a.id, "code": a.code, "severity": a.severity,
             "message": a.message, "value": a.value_num,
             "created_at": iso(a.created_at),
             "acked": a.acked_at is not None} for a in rows]


@app.post("/api/v1/alerts/{alert_id}/ack")
def ack_alert(alert_id: int, claims: dict = Depends(require_clinician),
              db: Session = Depends(get_db)):
    alert = db.get(Alert, alert_id)
    if not alert:
        raise HTTPException(404, "no such alert")
    alert.acked_at = utcnow()
    alert.acked_by = claims["sub"]
    audit(db, claims["sub"], "ack", f"alert:{alert_id}", alert.message)
    db.commit()
    return {"ok": True}


@app.post("/api/v1/devices/{device_id}/vitals")
async def ingest(device_id: str, batch: VitalsBatch,
                 device: Device = Depends(require_device),
                 db: Session = Depends(get_db)):
    """Device → main computer upload path. Batched, idempotent-ish, per-sample filtering."""
    if device.id != device_id:
        raise HTTPException(403, "credential/device mismatch")

    accepted: list[Observation] = []
    rejected: list[dict] = []

    for s in batch.samples:
        spec = VITAL_CODES.get(s.code)
        if not spec:
            rejected.append({"code": s.code, "reason": "unknown LOINC code"})
            continue
        display, unit, lo, hi = spec
        if not (lo <= s.value <= hi):
            rejected.append({"code": s.code, "reason": f"implausible; expected {lo}–{hi}"})
            continue

        eff = s.effective_time.astimezone(timezone.utc).replace(tzinfo=None) \
            if s.effective_time.tzinfo else s.effective_time

        obs = Observation(
            patient_id=device.patient_id, device_id=device.id,
            code=s.code, display=display, value_num=s.value,
            unit=s.unit or unit, quality=s.quality, effective_time=eff,
        )
        db.add(obs)
        accepted.append(obs)

    db.commit()

    # ── rules engine ──
    fired: list[Alert] = []
    for obs in accepted:
        for rule in ALERT_RULES:
            if rule["code"] != obs.code or not _matches(obs.value_num, rule["op"], rule["thr"]):
                continue
            recent = db.scalar(
                select(Alert).where(
                    Alert.patient_id == obs.patient_id,
                    Alert.code == obs.code,
                    Alert.severity == rule["sev"],
                    Alert.created_at > utcnow() - ALERT_COOLDOWN,
                ).limit(1)
            )
            if recent:
                continue
            alert = Alert(patient_id=obs.patient_id, code=obs.code,
                          severity=rule["sev"], message=rule["msg"],
                          value_num=obs.value_num)
            db.add(alert)
            fired.append(alert)
    db.commit()

    # ── fan-out to clinician consoles ──
    for obs in accepted:
        await hub.broadcast({
            "type": "observation", "patient_id": obs.patient_id,
            "code": obs.code, "display": obs.display,
            "value": obs.value_num, "unit": obs.unit, "t": iso(obs.effective_time),
        })
    for a in fired:
        await hub.broadcast({
            "type": "alert", "id": a.id, "patient_id": a.patient_id,
            "severity": a.severity, "message": a.message,
            "value": a.value_num, "created_at": iso(a.created_at),
        })

    return {"accepted": len(accepted), "rejected": rejected,
            "alerts_fired": len(fired)}


@app.websocket("/ws/vitals")
async def ws_vitals(ws: WebSocket, token: str = ""):
    try:
        jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALG])
    except jwt.PyJWTError:
        await ws.close(code=4401)
        return

    await hub.connect(ws)
    try:
        while True:
            await ws.receive_text()      # client keepalive pings
    except WebSocketDisconnect:
        hub.drop(ws)
    finally:
        hub.drop(ws)
