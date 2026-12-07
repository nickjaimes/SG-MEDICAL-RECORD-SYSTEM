# SG MEDICAL RECORD SYSTEM

A working reference implementation: smartwatch → secure ingest API → clinical record store → live dashboard on the "main computer", with a threshold alerting engine and full audit trail.

> **Scope note:** this is a functional prototype (runs end-to-end today), not certified medical software. Anything touching real patients needs HSA/medical-device registration, penetration testing, and a clinical validation study — see the last section.

**Author:** Nicolas E. Santiago
**License:** Apache-2.0 — see [LICENSE](LICENSE).
**Version:** 2.0.0 — Clinical Core (Package 2, Dec 7, 2026).

---

## Package 2 — Clinical Core

Package 1 proved the pipeline end-to-end. Package 2 upgrades it from prototype to something you can put in front of a clinical safety committee: real deterioration scoring, a lifecycle-managed alerting system with escalation and alarm-fatigue controls, versioned rules, FHIR R4 interoperability, ward-scoped ABAC, idempotent ingest, and the full on-device capture code.

| Area | Delivered |
|---|---|
| Deterioration scoring | Full NEWS2 implementation (both SpO2 scales, supplemental O2, ACVPU) computed on every batch, banded low / low-medium / medium / high |
| Alert lifecycle | active → acked → resolved state machine, suppression windows, automatic escalation of unacknowledged criticals, mandatory ack trail |
| Rules engine | DB-backed, versioned, hot-reloadable. Three rule kinds: threshold, dwell (sustained breach), news (score/band change) |
| Interoperability | FHIR R4 façade — CapabilityStatement, Patient, Observation, Bundle. Any EMR can pull without custom integration |
| Auth & authz | JWT with role + ward claims; every patient query ward-scoped by ABAC |
| Ingest hardening | Per-sample UUID idempotency; replay window; plausibility gates; batch partial acceptance |
| Watch client | Complete Wear OS module — Keystore-backed credentials, Room outbox, WorkManager sync with exponential backoff, pairing flow |
| Ops | Docker Compose (Postgres + app), Alembic-ready models, structured audit log on every read/write, pytest suite |
| Validation | Bland–Altman agreement harness for the clinical validation study the regulator will ask for |

**Layout migration:** Package 2 replaces Package 1's flat `server.py` monolith with the `app/` package below. `server.py` has been removed from the repo; `dashboard.html` and `simulator.py` are the v2 editions.

---

## 1. Architecture

```
┌──────────────┐   BLE    ┌──────────────┐   TLS    ┌────────────────────────────┐
│  Smartwatch  │ ───────► │  Phone bridge │ ───────► │  Edge Gateway (hospital)   │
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
                                        │  ├ NEWS2 scoring + alert lifecycle     │
                                        │  ├ versioned rules engine              │
                                        │  ├ FHIR R4 façade                      │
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
├── docker-compose.yml
├── Dockerfile
├── requirements.txt
├── .env.example
├── app/
│   ├── __init__.py
│   ├── config.py
│   ├── db.py
│   ├── models.py
│   ├── security.py
│   ├── ews.py
│   ├── rules.py
│   ├── hub.py
│   ├── schemas.py
│   ├── api.py
│   └── main.py
├── dashboard.html
├── simulator.py
├── validate.py
├── tests/
│   ├── test_ews.py
│   ├── test_rules.py
│   └── test_ingest.py
└── watch/
    ├── PairingActivity.kt
    ├── VitalsService.kt
    ├── SampleOutbox.kt
    └── SyncWorker.kt
```

The watch-side capture design (Wear OS / watchOS) lives in [docs/watch-side-capture.md](docs/watch-side-capture.md). `demo_credentials.json` is generated on first run.

---

## 3. Running it

```bash
# Option A — Compose (Postgres + app)
export SG_JWT_SECRET=$(openssl rand -hex 32)
docker compose up --build

# Option B — local
pip install -r requirements.txt
SG_DB_URL=sqlite:///./sg.db uvicorn app.main:app --reload --port 8000

# in a second terminal
python simulator.py

# open http://localhost:8000 → dr.tan / sgdemo
# try switching to nurse.lee — Resp 3A patients disappear (ABAC working)

# tests
pytest -q

# validation study (once you have subject data)
python validate.py validation.csv
```

The clinician console is served at http://localhost:8000/. Login with dr.tan / sgdemo.

You'll see live heart rate, SpO2, temperature and respiratory rate streaming into the console, with a NEWS2 tile and alert lifecycle buttons (Ack / Resolve). The simulator fires a desaturation episode every 47 ticks and a hypertensive spike every 89 ticks.

Expected simulator output once running:

```
[012] Tan Ah Kow         n=5 news= 0 (low       ) alerts=0
[047] Tan Ah Kow         n=5 news= 7 (high      ) alerts=2      ← desaturation episode
[048] Lim Siew Mei       n=5 news= 3 (low-medium) alerts=1
```

---

## 4. Security and compliance posture

| Concern | Implementation | Production hardening |
|---|---|---|
| Device identity | API key, SHA-256 hashed at rest | X.509 device certs, mTLS via IoT hub |
| Replay | X-Timestamp ±300s window | Per-request nonce cache + monotonic counter |
| Transport | TLS (terminated at gateway) | TLS 1.3, pinned certs on device |
| Clinician auth | JWT, 60-min TTL | Hospital OIDC/SSO + hardware MFA |
| Authorization | JWT role + ward claims; every patient query ward-scoped (ABAC) | Hospital OIDC/SSO + hardware MFA |
| Audit | Every read/write on patient data logged | Append-only WORM store, SIEM export |
| Data at rest | SQLite file (demo) or Postgres via Compose | Postgres TDE, column-level encryption on identifiers |
| Retention | Unbounded | Policy engine: vitals 7y, audit 10y, raw waveform 48h |
| De-identification | Not implemented | Pseudonymisation layer for research extracts |

Singapore-specific: the system touches PDPA (consent, purpose limitation, breach notification within 72h), and if it's used for clinical decision-making in a hospital it falls under HSA's medical device regime. A wearable that only displays data to a human is generally lower-risk; one that alerts on deterioration is closer to a Class B/C device and needs a QMS (ISO 13485) plus clinical evidence. Get regulatory affairs involved before the pilot, not after.

---

## 5. What to build next

Package 2 delivered most of the v1 roadmap — Postgres (via Compose), per-ward ABAC, the FHIR façade, the versioned rules engine, NEWS2 scoring, alarm-fatigue controls (cooldowns, escalation, ack trail), the watch outbox, and the validation harness. What remains:

1. **Persistence upgrade** — TimescaleDB hypertable on observations; the composite index already matches the access pattern.
2. **AuthN/AuthZ** — swap the demo login for OIDC (ward scoping itself is already enforced on every query).
3. **Rules authoring UI** — the PATCH endpoint exists; a clinical informatics portal with a review/approve workflow is still needed.
4. **Multi-tenant isolation** — single hospital today; row-level security in Postgres + a tenant column for more.
5. **Alembic migrations** — models are ready; `alembic init` + autogenerate on first deploy.
6. **Key rotation** — one static API key per device today; device cert provisioning (EST/SCEP), auto-rotate on 90 days.
7. **Observability** — structured prints today; OpenTelemetry → Prometheus/Grafana, with an SLO on alert→ack latency.
8. **Clinical evidence** — `validate.py` is the harness; ethics approval → recruit 50+ subjects across skin tones and perfusion states.

---

## 6. What's deliberately still open

| Gap | Why it's not in this package | Next step |
|---|---|---|
| ACVPU consciousness | Wrist sensor can't determine it | Ward-nurse manual entry, folded into the panel before scoring |
| Real rules authoring UI | PATCH endpoint exists; no UI | Clinical informatics portal with review/approve workflow |
| Multi-tenant isolation | Single hospital | Row-level security in Postgres + tenant column |
| Alembic migrations | Models are ready | alembic init + autogenerate on first deploy |
| Key rotation | One static API key per device | Device cert provisioning (EST/SCEP), auto-rotate on 90d |
| Observability | Structured prints | OpenTelemetry → Prometheus/Grafana; SLO on alert→ack latency |
| Clinical evidence | validate.py is the harness | Ethics approval → recruit 50+ subjects across skin tones and perfusion states |

The two areas where a real deployment will fail without more work are alarm fatigue tuning (expect to spend weeks in the ward after go-live adjusting cooldowns and thresholds with the nursing staff) and SpO2 accuracy across skin pigmentation — published data shows consumer optical sensors can over-read SpO2 in darker skin tones by several percentage points. Measure it in your own validation study, don't assume the vendor's numbers transfer.

---

## Family

A reference implementation in the QUENNE-MED line — sibling to SG-HIS-OS and QUENNE-MED-AI-OS (design editions).

---

© 2026 Nicolas E. Santiago. Licensed under the Apache License, Version 2.0.
