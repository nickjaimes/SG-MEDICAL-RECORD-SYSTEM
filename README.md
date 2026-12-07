# SG MEDICAL RECORD SYSTEM

A working reference implementation: smartwatch → secure ingest API → clinical record store → live dashboard on the "main computer", with a threshold alerting engine and full audit trail.

> **Scope note:** this is a functional prototype (runs end-to-end today), not certified medical software. Anything touching real patients needs HSA/medical-device registration, penetration testing, and a clinical validation study — see the last section.

**Author:** Nicolas E. Santiago
**License:** Apache-2.0 — see [LICENSE](LICENSE).

---

## 1. Architecture

```
┌──────────────┐   BLE    ┌──────────────┐   TLS    ┌────────────────────────────┐
│  Smartwatch  │ ───────► │ Phone bridge │ ───────► │  Edge Gateway (hospital)   │
│ (Wear OS /   │          │ (optional)   │          │  mTLS termination, queue   │
│  watchOS)    │          └──────────────┘          └─────────────┬──────────────┘
│              │   LTE/Wi-Fi (direct mode)                        │
│ PPG, SpO2,   │ ─────────────────────────────────────────────────┘
│ temp, accel  │
└──────────────┘                                                 ▼
                                        ┌────────────────────────────────────────┐
                                        │  SG MEDICAL RECORD SYSTEM  (FastAPI)   │
                                        │  ├ device auth + replay protection     │
                                        │  ├ plausibility filter (artifact drop) │
                                        │  ├ LOINC-coded observation store       │
                                        │  ├ rules engine → alerts               │
                                        │  ├ audit log (every read & write)      │
                                        │  └ WebSocket fan-out                   │
                                        └───────────┬───────────────┬────────────┘
                                                    │               │
                                          ┌─────────▼──────┐  ┌─────▼─────────────┐
                                          │ PostgreSQL     │  │ Clinician console │
                                          │ (encrypted)    │  │ live + history    │
                                          └────────────────┘  └───────────────────┘
```

Two transport modes for the watch:

- **Tether mode** — watch → phone over BLE (GATT), phone relays over TLS. Lowest power, standard for consumer wearables.
- **Direct mode** — watch with eSIM/Wi-Fi posts straight to the gateway. Required for inpatient monitoring where the patient's phone isn't present.

---

## 2. Repository layout

```
sg-medical/
├── server.py            # backend: ingest, store, alerts, WS, auth
├── dashboard.html       # clinician console served at /
├── simulator.py         # emulates the watch's upload path
└── demo_credentials.json  # generated on first run
```

The watch-side capture design (Wear OS / watchOS) lives in [docs/watch-side-capture.md](docs/watch-side-capture.md).

---

## 3. Running it

```bash
pip install fastapi uvicorn sqlalchemy pyjwt requests

uvicorn server:app --reload --port 8000     # terminal 1 — "main computer"
python simulator.py                          # terminal 2 — the watch
# open http://localhost:8000  →  dr.tan / sgdemo
```

The clinician console is served at http://localhost:8000/. Login with dr.tan / sgdemo.

You'll see live heart rate, SpO2, temperature and respiratory rate streaming into the console, with a critical hypoxaemia alert every ~3.5 minutes when the simulator's desaturation episode fires.

---

## 4. Security and compliance posture

| Concern | Implementation | Production hardening |
|---|---|---|
| Device identity | API key, SHA-256 hashed at rest | X.509 device certs, mTLS via IoT hub |
| Replay | X-Timestamp ±300s window | Per-request nonce cache + monotonic counter |
| Transport | TLS (terminated at gateway) | TLS 1.3, pinned certs on device |
| Clinician auth | JWT, 60-min TTL | Hospital OIDC/SSO + hardware MFA |
| Authorization | Role claim present, not yet enforced per-route | ABAC: clinician sees only their ward's patients |
| Audit | Every read/write on patient data logged | Append-only WORM store, SIEM export |
| Data at rest | SQLite file (demo) | Postgres TDE, column-level encryption on identifiers |
| Retention | Unbounded | Policy engine: vitals 7y, audit 10y, raw waveform 48h |
| De-identification | Not implemented | Pseudonymisation layer for research extracts |

Singapore-specific: the system touches PDPA (consent, purpose limitation, breach notification within 72h), and if it's used for clinical decision-making in a hospital it falls under HSA's medical device regime. A wearable that only displays data to a human is generally lower-risk; one that alerts on deterioration is closer to a Class B/C device and needs a QMS (ISO 13485) plus clinical evidence. Get regulatory affairs involved before the pilot, not after.

---

## 5. What to build next

1. **Persistence upgrade** — Postgres + TimescaleDB hypertable on observations; the composite index already matches the access pattern.
2. **AuthN/AuthZ** — swap the demo login for OIDC, enforce per-ward scoping on every query.
3. **FHIR façade** — expose Observation and Patient as /fhir/Observation so the hospital EMR (Epic/Cerner) can pull without a custom integration.
4. **Real rules engine** — replace the hard-coded threshold list with configurable, versioned rules: sustained-dwell conditions (SpO2 < 90% for 3 consecutive minutes), NEWS2/MEWS composite scores, per-patient baselines from admission history.
5. **EWS scoring** — compute NEWS2 on every batch; that's the number clinicians actually act on, more than any single vital.
6. **Alarm fatigue controls** — tiered escalation, quiet hours for info, mandatory acknowledgement SLAs on critical, and a monthly false-positive review. This is the single biggest failure mode of inpatient monitoring systems.
7. **Offline resilience** — the outbox pattern on the watch plus a durable queue (Kafka/Redis Streams) between gateway and ingest, so a network blip doesn't drop observations.
8. **Clinical validation** — agreement study of the watch's SpO2/HR against a reference pulse oximeter and ECG across skin tones and perfusion states. Optical sensors have documented accuracy disparities; don't ship without measuring it.

---

## Family

A reference implementation in the QUENNE-MED line — sibling to SG-HIS-OS and QUENNE-MED-AI-OS (design editions).

---

© 2026 Nicolas E. Santiago. Licensed under the Apache License, Version 2.0.
