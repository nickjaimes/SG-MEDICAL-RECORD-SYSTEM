import asyncio
import json
import secrets
import uuid
from contextlib import asynccontextmanager
from datetime import timedelta

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from sqlalchemy import select

from .api import fhir, router
from .config import get_settings
from .db import Base, SessionLocal, engine, iso, utcnow
from .hub import hub
from .models import Alert, Device, Patient, Rule
from .security import hash_key

settings = get_settings()


DEFAULT_RULES = [
    # threshold
    dict(key="spo2.crit",     kind="threshold", code="2708-6", op="lt", threshold=90, severity="critical",
         message="Hypoxaemia — SpO2 < 90%"),
    dict(key="spo2.warn",     kind="threshold", code="2708-6", op="lt", threshold=94, severity="warning",
         message="Low SpO2"),
    dict(key="hr.tachy",      kind="threshold", code="8867-4", op="gt", threshold=130, severity="critical",
         message="Tachycardia"),
    dict(key="hr.brady",      kind="threshold", code="8867-4", op="lt", threshold=40, severity="critical",
         message="Bradycardia"),
    dict(key="temp.fever",    kind="threshold", code="8310-5", op="gt", threshold=38.0, severity="warning",
         message="Fever"),
    dict(key="rr.tachypnoea", kind="threshold", code="9279-1", op="gt", threshold=30, severity="critical",
         message="Tachypnoea"),
    # dwell — sustained breach
    dict(key="spo2.sustained", kind="dwell", code="2708-6", op="lt", threshold=90, dwell_seconds=180,
         severity="critical", message="Sustained hypoxaemia — SpO2 < 90% for ≥3 min"),
    dict(key="hr.sustained",   kind="dwell", code="8867-4", op="gt", threshold=120, dwell_seconds=300,
         severity="warning",  message="Sustained tachycardia — HR > 120 for ≥5 min"),
]


def seed() -> None:
    with SessionLocal() as db:
        if not db.scalar(select(Rule).limit(1)):
            for r in DEFAULT_RULES:
                db.add(Rule(**r))
            db.commit()
            print(f"[seed] {len(DEFAULT_RULES)} rules loaded")

        if not settings.demo_mode or db.scalar(select(Patient).limit(1)):
            return

        patients = [
            Patient(id=str(uuid.uuid4()), mrn="SG-000123", name="Tan Ah Kow",
                    dob="1958-04-12", sex="M", ward="Cardio 7B"),
            Patient(id=str(uuid.uuid4()), mrn="SG-000456", name="Lim Siew Mei",
                    dob="1972-09-03", sex="F", ward="Resp 3A", on_oxygen=True, spo2_scale=2),
        ]
        db.add_all(patients)
        db.flush()

        creds = []
        for i, p in enumerate(patients, start=1):
            api_key = "sgw_" + secrets.token_urlsafe(24)
            d = Device(id=str(uuid.uuid4()), patient_id=p.id,
                       model="WristWatch Pro 3", serial=f"WW3-{i:04d}",
                       api_key_hash=hash_key(api_key))
            db.add(d)
            creds.append({"device_id": d.id, "api_key": api_key,
                          "patient_id": p.id, "patient": p.name})
        db.commit()

        with open("demo_credentials.json", "w") as fh:
            json.dump(creds, fh, indent=2)
        print("[seed] demo patients + devices → demo_credentials.json")


async def escalation_loop() -> None:
    """Warn if a critical alert goes unacknowledged; re-broadcast stubborn ones."""
    while True:
        await asyncio.sleep(60)
        try:
            with SessionLocal() as db:
                cutoff = utcnow() - timedelta(seconds=settings.escalation_after_s)
                stale = db.scalars(
                    select(Alert).where(Alert.status == "active",
                                        Alert.severity == "critical",
                                        Alert.escalated.is_(False),
                                        Alert.created_at <= cutoff)
                ).all()
                for a in stale:
                    a.escalated = True
                    await hub.broadcast({
                        "type": "alert.escalated", "id": a.id,
                        "patient_id": a.patient_id, "message": a.message,
                    })
                if stale:
                    db.commit()
                    print(f"[escalation] escalated {len(stale)} unacknowledged critical alert(s)")
        except Exception as exc:
            print("[escalation] error:", exc)


@asynccontextmanager
async def lifespan(_: FastAPI):
    Base.metadata.create_all(engine)
    seed()
    task = asyncio.create_task(escalation_loop())
    yield
    task.cancel()


app = FastAPI(title="SG MEDICAL RECORD SYSTEM", version="2.0.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"],
                   allow_headers=["*"])
app.include_router(router)
app.include_router(fhir)


@app.get("/", include_in_schema=False)
def dashboard():
    return FileResponse("dashboard.html")


@app.get("/healthz", include_in_schema=False)
def health():
    return {"status": "ok", "time": iso(utcnow())}
