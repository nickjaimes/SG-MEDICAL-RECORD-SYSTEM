from datetime import datetime
from typing import Optional

from sqlalchemy import (Boolean, DateTime, Float, ForeignKey, Index, Integer,
                        String, Text, UniqueConstraint)
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base, utcnow


class Patient(Base):
    __tablename__ = "patients"
    id:         Mapped[str] = mapped_column(String(36), primary_key=True)
    mrn:        Mapped[str] = mapped_column(String(32), unique=True, index=True)
    name:       Mapped[str] = mapped_column(String(128))
    dob:        Mapped[str] = mapped_column(String(10))
    sex:        Mapped[str] = mapped_column(String(8))
    ward:       Mapped[str] = mapped_column(String(32), default="", index=True)
    on_oxygen:  Mapped[bool] = mapped_column(Boolean, default=False)
    spo2_scale: Mapped[int] = mapped_column(Integer, default=1)   # 1 = standard, 2 = 88–92% target
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Device(Base):
    __tablename__ = "devices"
    id:           Mapped[str] = mapped_column(String(36), primary_key=True)
    patient_id:   Mapped[str] = mapped_column(ForeignKey("patients.id"), index=True)
    model:        Mapped[str] = mapped_column(String(64), default="")
    serial:       Mapped[str] = mapped_column(String(64), unique=True)
    api_key_hash: Mapped[str] = mapped_column(String(64))
    paired_at:    Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_seen:    Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)


class Observation(Base):
    __tablename__ = "observations"
    id:             Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    sample_uuid:    Mapped[str] = mapped_column(String(36), unique=True, index=True)
    patient_id:     Mapped[str] = mapped_column(ForeignKey("patients.id"), index=True)
    device_id:      Mapped[str] = mapped_column(ForeignKey("devices.id"))
    code:           Mapped[str] = mapped_column(String(16), index=True)   # LOINC
    display:        Mapped[str] = mapped_column(String(64))
    value_num:      Mapped[float] = mapped_column(Float)
    unit:           Mapped[str] = mapped_column(String(24))
    quality:        Mapped[str] = mapped_column(String(16), default="verified")
    effective_time: Mapped[datetime] = mapped_column(DateTime, index=True)
    received_at:    Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    __table_args__ = (Index("ix_obs_patient_code_time", "patient_id", "code", "effective_time"),)


class NewsScore(Base):
    __tablename__ = "news_scores"
    id:          Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    patient_id:  Mapped[str] = mapped_column(ForeignKey("patients.id"), index=True)
    score:       Mapped[int] = mapped_column(Integer)
    max_single:  Mapped[int] = mapped_column(Integer)
    band:        Mapped[str] = mapped_column(String(16))    # low|low-medium|medium|high
    components:  Mapped[str] = mapped_column(Text)          # JSON blob
    computed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class Alert(Base):
    __tablename__ = "alerts"
    id:          Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    patient_id:  Mapped[str] = mapped_column(ForeignKey("patients.id"), index=True)
    rule_key:    Mapped[str] = mapped_column(String(48), index=True)
    kind:        Mapped[str] = mapped_column(String(16))    # threshold|dwell|news
    code:        Mapped[str] = mapped_column(String(16))
    severity:    Mapped[str] = mapped_column(String(16))    # info|warning|critical
    message:     Mapped[str] = mapped_column(String(200))
    value_num:   Mapped[float] = mapped_column(Float)
    status:      Mapped[str] = mapped_column(String(16), default="active", index=True)
    created_at:  Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    acked_at:    Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    acked_by:    Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    resolved_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    escalated:   Mapped[bool] = mapped_column(Boolean, default=False)
    __table_args__ = (
        Index("ix_alert_active", "patient_id", "rule_key", "status"),
    )


class Rule(Base):
    __tablename__ = "rules"
    id:            Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    key:           Mapped[str] = mapped_column(String(48), unique=True)
    kind:          Mapped[str] = mapped_column(String(16))     # threshold|dwell|news
    code:          Mapped[str] = mapped_column(String(16), default="")
    op:            Mapped[str] = mapped_column(String(4), default="")   # lt|gt
    threshold:     Mapped[float] = mapped_column(Float, default=0.0)
    dwell_seconds: Mapped[int] = mapped_column(Integer, default=0)
    severity:      Mapped[str] = mapped_column(String(16), default="warning")
    message:       Mapped[str] = mapped_column(String(200), default="")
    enabled:       Mapped[bool] = mapped_column(Boolean, default=True)
    version:       Mapped[int] = mapped_column(Integer, default=1)


class AuditLog(Base):
    __tablename__ = "audit_log"
    id:      Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts:      Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    actor:   Mapped[str] = mapped_column(String(64))
    action:  Mapped[str] = mapped_column(String(48))
    subject: Mapped[str] = mapped_column(String(64))
    detail:  Mapped[str] = mapped_column(String(256), default="")
