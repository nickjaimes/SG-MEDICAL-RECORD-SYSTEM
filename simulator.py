"""
Emulates the smartwatch upload path: generates physiologically plausible
vitals with a random walk and posts them to the record system every 5s.
"""
import json
import random
import time
from datetime import datetime, timezone

import requests

BASE  = "http://127.0.0.1:8000"
creds = json.load(open("demo_credentials.json"))

state = {"hr": 72.0, "spo2": 97.5, "temp": 36.8, "rr": 14.0, "steps": 40}


def walk(key, sigma, lo, hi):
    state[key] = max(lo, min(hi, state[key] + random.gauss(0, sigma)))
    return round(state[key], 1)


def now_iso():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def post(samples):
    r = requests.post(
        f"{BASE}/api/v1/devices/{creds['device_id']}/vitals",
        json={"samples": samples},
        headers={
            "X-Device-Id": creds["device_id"],
            "X-Api-Key":   creds["api_key"],
            "X-Timestamp": now_iso(),
        },
        timeout=10,
    )
    r.raise_for_status()
    return r.json()


print("SG watch simulator running — Ctrl-C to stop")
tick = 0
while True:
    tick += 1
    # occasional desaturation episode so the alert engine has something to do
    if tick % 40 == 0:
        state["spo2"] = 88.0

    samples = [
        {"code": "8867-4", "value": walk("hr",   2.0, 40, 150), "unit": "beats/min", "effective_time": now_iso()},
        {"code": "2708-6", "value": walk("spo2", 0.6, 85, 100), "unit": "%",         "effective_time": now_iso()},
        {"code": "8310-5", "value": walk("temp", 0.05, 35, 39.5), "unit": "Cel",     "effective_time": now_iso()},
        {"code": "9279-1", "value": walk("rr",   0.4, 8, 40),   "unit": "breaths/min", "effective_time": now_iso()},
        {"code": "9272-6", "value": walk("steps", 6.0, 0, 900), "unit": "steps",     "effective_time": now_iso()},
    ]
    try:
        res = post(samples)
        print(f"[{tick:03d}] accepted={res['accepted']} alerts={res['alerts_fired']}"
              + (f" rejected={res['rejected']}" if res["rejected"] else ""))
    except Exception as exc:
        print("upload failed:", exc)
    time.sleep(5)
