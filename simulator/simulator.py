"""SaveNadi IoT sensor simulator (the 'Sense' layer).

Generates realistic multi-parameter readings for every deployed sensor and POSTs
them to the ingestion API every cycle. Most readings are clean; with a small
probability (or on demand) it injects a covert industrial discharge event whose
chemical signature matches a real nearby industry — so the platform's anomaly
detection, polluter attribution and evidence pipeline have something to catch.

Usage (from project root, with the API server already running):
    python -m simulator.simulator --once            # one clean cycle
    python -m simulator.simulator --once --inject    # force one pollution event
    python -m simulator.simulator --interval 2       # continuous, 2s/cycle
    python -m simulator.simulator --interval 1 --event-prob 0.15 --nighttime
"""
from __future__ import annotations

import argparse
import math
import random
import sys
import time
from datetime import datetime, timedelta, timezone

import requests
from sqlalchemy import select

# Allow running as a script from project root.
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent.parent))

from savenadi.config import settings  # noqa: E402
from savenadi.database import SessionLocal  # noqa: E402
from savenadi.models import Industry, Sensor, Site  # noqa: E402
from savenadi.seed import seed  # noqa: E402
from savenadi.standards import PARAMETERS  # noqa: E402

API = f"http://{settings.host}:{settings.port}/api/ingest"

ACIDIC_SECTORS = {"chemical", "pharma", "sugar_food"}
ALKALINE_SECTORS = {"textile_dye", "tannery"}


def _haversine(a, b):
    r = 6371.0
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    dphi = math.radians(b[0] - a[0])
    dl = math.radians(b[1] - a[1])
    h = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


def clean_reading() -> dict:
    vals = {}
    for p in PARAMETERS:
        v = random.gauss(p.baseline, p.noise)
        if p.key in ("do",):
            v = max(4.5, v)
        elif p.key == "ph":
            v = min(8.4, max(6.6, v))
        else:
            v = max(0.0, v)
        vals[p.key] = round(v, 4)
    return vals


def apply_discharge(vals: dict, industry: Industry, intensity: float) -> dict:
    """Overlay an industry's effluent fingerprint onto a clean reading."""
    fp = industry.fingerprint or {}
    out = dict(vals)
    for p in PARAMETERS:
        off = float(fp.get(p.key, 0.0))
        if off == 0.0:
            continue
        if p.key == "do":
            out["do"] = round(max(0.5, vals["do"] - off * intensity), 4)
        elif p.key == "ph":
            sign = -1 if industry.sector in ACIDIC_SECTORS else 1
            out["ph"] = round(min(12.5, max(2.0, vals["ph"] + sign * off * intensity)), 4)
        else:
            out[p.key] = round(vals[p.key] + off * intensity, 4)
    return out


def build_targets():
    """Map each sensor to its site and (for outfalls) a plausible suspect industry."""
    db = SessionLocal()
    try:
        sensors = db.scalars(select(Sensor)).all()
        industries = db.scalars(select(Industry)).all()
        targets = []
        for s in sensors:
            site = db.get(Site, s.site_id)
            suspect = None
            cands = [i for i in industries if i.water_body == site.water_body]
            if cands:
                suspect = min(cands, key=lambda i: _haversine(
                    (site.lat, site.lon), (i.lat, i.lon)))
            targets.append({"sensor": s.code, "site": site, "suspect": suspect})
        return targets
    finally:
        db.close()


def night_timestamp() -> str:
    """A timestamp inside the 02:00-04:00 IST illegal-discharge window."""
    now = datetime.now(timezone.utc)
    # 02:30 IST == 21:00 UTC previous day.
    ist = now.astimezone(timezone.utc)  # base
    target = ist.replace(hour=21, minute=random.randint(0, 59), second=random.randint(0, 59))
    if target > now:
        target -= timedelta(days=1)
    return target.isoformat()


def post(sensor_code: str, values: dict, ts: str | None, session: requests.Session):
    body = {"sensor_code": sensor_code, "values": values}
    if ts:
        body["ts"] = ts
    try:
        r = session.post(API, json=body, timeout=10)
        if r.status_code == 200:
            return r.json()
        return {"error": r.status_code, "detail": r.text[:120]}
    except requests.RequestException as exc:
        return {"error": "conn", "detail": str(exc)[:120]}


def run(args):
    # Ensure DB is seeded so the simulator has sensors to drive.
    seed(reset=False)
    targets = build_targets()
    outfalls = [t for t in targets if t["site"].site_type == "outfall" and t["suspect"]]
    if not targets:
        print("No sensors found. Run: python -m savenadi.seed")
        return

    session = requests.Session()
    cycle = 0
    print(f"Simulator -> {API}  ({len(targets)} sensors, {len(outfalls)} dischargeable outfalls)")

    while True:
        cycle += 1
        inject = args.inject if cycle == 1 else (random.random() < args.event_prob)
        event_target = random.choice(outfalls) if (inject and outfalls) else None

        flagged = []
        for t in targets:
            vals = clean_reading()
            ts = None
            if event_target and t["sensor"] == event_target["sensor"]:
                intensity = random.uniform(args.min_intensity, args.max_intensity)
                vals = apply_discharge(vals, t["suspect"], intensity)
                if args.nighttime:
                    ts = night_timestamp()
            res = post(t["sensor"], vals, ts, session)
            if isinstance(res, dict) and res.get("alert_id"):
                flagged.append((t["site"].name, res))

        if event_target:
            print(f"  cycle {cycle}: injected discharge at "
                  f"{event_target['site'].name} (suspect: {event_target['suspect'].name})")
        for name, res in flagged:
            ev = res.get("evidence_ref")
            print(f"    -> ALERT [{res['severity']}] {name}"
                  + (f"  evidence={ev}" if ev else ""))
        if not event_target and cycle % 10 == 0:
            print(f"  cycle {cycle}: {len(targets)} clean readings sent")

        if args.once or (args.rounds and cycle >= args.rounds):
            break
        time.sleep(args.interval)

    print("Simulator finished.")


def main():
    ap = argparse.ArgumentParser(description="SaveNadi IoT sensor simulator")
    ap.add_argument("--once", action="store_true", help="send a single cycle and exit")
    ap.add_argument("--rounds", type=int, default=0, help="stop after N cycles (0=infinite)")
    ap.add_argument("--interval", type=float, default=2.0, help="seconds between cycles")
    ap.add_argument("--inject", action="store_true", help="force a pollution event on cycle 1")
    ap.add_argument("--event-prob", type=float, default=0.08,
                    help="per-cycle probability of an injected discharge event")
    ap.add_argument("--nighttime", action="store_true",
                    help="timestamp injected events in the 02:00-04:00 IST window")
    ap.add_argument("--min-intensity", type=float, default=0.6)
    ap.add_argument("--max-intensity", type=float, default=1.4)
    run(ap.parse_args())


if __name__ == "__main__":
    main()
