from fastapi.testclient import TestClient
from app.main import app

def test_ingest_requires_credentials():
    with TestClient(app) as c:
        r = c.post("/api/v1/devices/xxx/vitals", json={"samples": []})
        assert r.status_code in (401, 422)


def test_fhir_capability():
    with TestClient(app) as c:
        r = c.get("/fhir/metadata")
        assert r.status_code == 200
        assert r.json()["fhirVersion"] == "4.0.1"


def test_ward_scoping_blocks_cross_ward_read():
    with TestClient(app) as c:
        tok = c.post("/api/v1/auth/token",
                     json={"username": "nurse.lee", "password": "sgdemo"}).json()["access_token"]
        h = {"Authorization": f"Bearer {tok}"}
        patients = c.get("/api/v1/patients", headers=h).json()
        assert all(p["ward"] == "Cardio 7B" for p in patients)
