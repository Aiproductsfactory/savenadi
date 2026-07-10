"""OCEMS feed simulator — the *industry-owned* at-source monitoring stream.

Models how the existing CPCB-mandated OCEMS actually behaves in practice: units
mostly self-report comfortably-clean values (under-reporting bias), and a fraction
are simply silent (the documented "switched off the PC" / connectivity data-gaps).

SaveNadi ingests this only to cross-check it against its own independent ambient
sensors — so whenever the device agent injects a real discharge, the OCEMS
verdict for that unit becomes ``divergent`` (clean self-report) or ``data_gap``.

Run alongside the server and device agent:
    python -m iot.ocems_feed --interval 2 --gap-prob 0.25
"""
from __future__ import annotations

import argparse
import random
import sys
import time
from pathlib import Path

import requests
from sqlalchemy import select

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from savenadi.config import settings  # noqa: E402
from savenadi.database import SessionLocal  # noqa: E402
from savenadi.models import Industry  # noqa: E402
from simulator.simulator import clean_reading  # noqa: E402

API = f"http://{settings.host}:{settings.port}/api/v1/ocems"


def load_units():
    db = SessionLocal()
    try:
        return [(i.id, i.name, bool(i.ocems_mandated))
                for i in db.scalars(select(Industry)).all()]
    finally:
        db.close()


def clean_ocems_values() -> dict:
    """A reassuringly-compliant self-report (values comfortably under limits)."""
    v = clean_reading()
    # Industries self-report tidy mid-band numbers; nudge toward 'very clean'.
    v["cod"] = round(random.uniform(20, 90), 2)
    v["bod"] = round(random.uniform(4, 18), 2)
    v["chromium"] = round(random.uniform(0.005, 0.04), 4)
    v["ph"] = round(random.uniform(7.0, 7.8), 3)
    return v


def run(args):
    units = load_units()
    mandated = [(i, n) for (i, n, m) in units if m]
    session = requests.Session()
    print(f"OCEMS feed: {len(mandated)} mandated units -> {API}")
    cycle = 0
    while True:
        cycle += 1
        sent = gaps = 0
        for ind_id, name in mandated:
            if random.random() < args.gap_prob:
                gaps += 1  # unit silent this cycle (disconnection / outage)
                continue
            try:
                session.post(API, json={"industry_id": ind_id,
                                        "values": clean_ocems_values()}, timeout=10)
                sent += 1
            except requests.RequestException:
                pass
        if cycle % 10 == 0 or args.once:
            print(f"  cycle {cycle}: {sent} units reported clean, {gaps} in data-gap")
        if args.once or (args.rounds and cycle >= args.rounds):
            break
        time.sleep(args.interval)
    print("OCEMS feed finished.")


def main():
    ap = argparse.ArgumentParser(description="SaveNadi OCEMS (industry self-report) feed")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--rounds", type=int, default=0)
    ap.add_argument("--interval", type=float, default=2.0)
    ap.add_argument("--gap-prob", type=float, default=0.2,
                    help="per-cycle probability a unit is silent (disconnection)")
    run(ap.parse_args())


if __name__ == "__main__":
    main()
