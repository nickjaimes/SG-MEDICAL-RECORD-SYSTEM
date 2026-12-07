import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional

import jwt
from fastapi import Depends, Header, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from .config import get_settings
from .db import SessionLocal, utcnow
from .models import Device

settings = get_settings()

DEMO_USERS = {
    "dr.tan":    {"password": "sgdemo", "role": "clinician", "wards": ["Cardio 7B", "Resp 3A"]},
    "nurse.lee": {"password": "sgdemo", "role": "nurse",     "wards": ["Cardio 7B"]},
    "admin.ong": {"password": "sgdemo", "role": "admin",     "wards": ["*"]},
}

bearer = HTTPBearer(auto_error=False)


def hash_key(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def issue_token(username: str) -> str:
    rec = DEMO_USERS[username]
    now = datetime.now(timezone.utc)
    return jwt.encode(
        {"sub": username, "role": rec["role"], "wards": rec["wards"],
         "iat": now, "exp": now + timedelta(minutes=settings.token_ttl_min)},
        settings.jwt_secret, algorithm=settings.jwt_alg,
    )


def require_clinician(
    cred: Optional[HTTPAuthorizationCredentials] = Depends(bearer),
) -> dict:
    if not cred:
        raise HTTPException(401, "missing bearer token")
    try:
        return jwt.decode(cred.credentials, settings.jwt_secret,
                          algorithms=[settings.jwt_alg])
    except jwt.PyJWTError as exc:
        raise HTTPException(401, f"invalid token: {exc}")


def can_access(claims: dict, ward: str) -> bool:
    wards = claims.get("wards", [])
    return "*" in wards or ward in wards or claims.get("role") == "admin"


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def require_device(
    x_device_id: str = Header(...),
    x_api_key:   str = Header(...),
    x_timestamp: str = Header(default=""),
    db: Session = Depends(get_db),
) -> Device:
    dev = db.get(Device, x_device_id)
    if not dev or not hmac.compare_digest(dev.api_key_hash, hash_key(x_api_key)):
        raise HTTPException(401, "invalid device credentials")

    if x_timestamp:
        try:
            ts = datetime.fromisoformat(x_timestamp.replace("Z", "")).replace(tzinfo=None)
        except ValueError:
            raise HTTPException(400, "malformed X-Timestamp")
        if abs((utcnow() - ts).total_seconds()) > settings.clock_skew_s:
            raise HTTPException(400, "stale request — check device clock")

    dev.last_seen = utcnow()
    db.commit()
    return dev
