"""Emulates the watch's upload path for both demo patients."""
import json, random, time
from datetime import datetime, timezone
from uuid import uuid4
import requests

BASE = "http://127.0.0.1:8000"
devices = json.load(open("demo_credentials.json"))


def walk(state, key, sigma, lo, hi):
    state[key] = max(lo, min(hi, state[key] + random.gauss(0, sigma)))
    return round(state[key], 1)


def iso_now():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


states = {d["device_id"]: {"hr":72.0,"spo2":97.5,"temp":36.8,"rr":14.0,"sbp":122.0}
          for d in devices}
print(f"Simulator: {len(devices)} device(s)")
tick = 0
while True:
    tick += 1
    for d in devices:
        st = states[d["device_id"]]
        if tick % 47 == 0: st["spo2"] = 88.0            # desaturation episode
        if tick % 89 == 0: st["sbp"]  = 185.0           # hypertensive spike

        batch = []
        for code, key, sigma, lo, hi, unit in [
            ("8867-4","hr",2.0,40,150,"beats/min"),
            ("2708-6","spo2",0.6,85,100,"%"),
            ("8310-5","temp",0.05,35,39.5,"Cel"),
            ("9279-1","rr",0.4,8,40,"breaths/min"),
            ("8480-6","sbp",2.0,70,220,"mmHg"),
        ]:
            batch.append({"sample_uuid":str(uuid4()), "code":code,
                          "value":walk(st,key,sigma,lo,hi), "unit":unit,
                          "effective_time":iso_now()})
        try:
            r = requests.post(
                f"{BASE}/api/v1/devices/{d['device_id']}/vitals",
                json={"samples": batch},
                headers={"X-Device-Id":d["device_id"], "X-Api-Key":d["api_key"],
                         "X-Timestamp":iso_now()},
                timeout=10,
            )
            r.raise_for_status()
            j = r.json()
            print(f"[{tick:03d}] {d['patient'][:18]:18s} n={j['accepted']} "
                  f"news={j['news']['score']:>2} ({j['news']['band']:<10s}) "
                  f"alerts={j['alerts']}")
        except Exception as exc:
            print("upload failed:", exc)
    time.sleep(5)
