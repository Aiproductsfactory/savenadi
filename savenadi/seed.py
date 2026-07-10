"""Seed the database with Maharashtra priority deployment zones, sensors,
known industries (with effluent fingerprints) and demo users.

Site selection mirrors the proposal's priority deployment plan (MMR, Nashik &
Godavari, Pune & Bhima, Konkan Coast & Raigad).
"""
from __future__ import annotations

import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from .auth import hash_password
from .config import settings
from .database import SessionLocal, init_db
from .devices import provision
from .models import Industry, Sensor, Site, User

# (code, name, zone, priority, water_body, type, lat, lon, corridor, order)
SITES = [
    # --- CRITICAL: Mumbai Metropolitan Region ----------------------------------
    ("ULH-DOM-OUT", "Dombivli MIDC ETP Outfall", "MMR", "CRITICAL", "Ulhas River", "outfall", 19.2150, 73.0860, "ulhas", 2),
    ("ULH-DOM-UP", "Ulhas Buoy — Dombivli Upstream", "MMR", "CRITICAL", "Ulhas River", "buoy", 19.2400, 73.1100, "ulhas", 1),
    ("ULH-DOM-DN", "Ulhas Buoy — Dombivli Downstream", "MMR", "CRITICAL", "Ulhas River", "buoy", 19.1950, 73.0700, "ulhas", 3),
    ("ULH-AMB-OUT", "Ambernath MIDC Outfall", "MMR", "CRITICAL", "Ulhas River", "outfall", 19.1840, 73.1860, "ulhas", 4),
    ("ULH-BAD-OUT", "Badlapur MIDC Outfall", "MMR", "CRITICAL", "Ulhas River", "outfall", 19.1600, 73.2360, "ulhas", 5),
    ("MIT-KUR-OUT", "Mithi Kurla Industrial Outfall", "MMR", "CRITICAL", "Mithi River", "outfall", 19.0720, 72.8830, "mithi", 1),
    ("MIT-AND-BUOY", "Mithi Buoy — Andheri Corridor", "MMR", "CRITICAL", "Mithi River", "buoy", 19.1100, 72.8650, "mithi", 2),
    ("THC-RAMSAR", "Thane Creek (Ramsar) Monitor", "MMR", "CRITICAL", "Thane Creek", "coastal", 19.2000, 72.9900, None, None),
    ("PAT-RAS-OUT", "Rasayani MIDC Outfall", "MMR", "CRITICAL", "Patalganga River", "outfall", 18.8500, 73.1000, "patalganga", 1),
    # --- HIGH: Nashik & Godavari Basin -----------------------------------------
    ("GOD-NSK-UP", "Godavari Buoy — Nashik Upstream", "Nashik & Godavari", "HIGH", "Godavari River", "buoy", 19.9970, 73.7900, "godavari", 1),
    ("GOD-NSK-DN", "Godavari Buoy — Nashik Downstream", "Nashik & Godavari", "HIGH", "Godavari River", "buoy", 19.9600, 73.7600, "godavari", 2),
    ("GOD-AMBAD-OUT", "Ambad MIDC Outfall", "Nashik & Godavari", "HIGH", "Godavari River", "outfall", 19.9500, 73.7100, "godavari", 3),
    ("GOD-OJHAR-OUT", "Ojhar Industrial Outfall", "Nashik & Godavari", "HIGH", "Godavari River", "outfall", 20.1000, 73.9300, "godavari", 4),
    ("DAR-NSK-BUOY", "Darna River Buoy", "Nashik & Godavari", "HIGH", "Darna River", "buoy", 19.9300, 73.8600, None, None),
    # --- HIGH: Pune & Bhima Basin ----------------------------------------------
    ("MUM-PUN-UP", "Mula-Mutha Buoy — Pune Upstream", "Pune & Bhima", "HIGH", "Mula-Mutha River", "buoy", 18.5300, 73.8600, "mulamutha", 1),
    ("MUM-PUN-DN", "Mula-Mutha Buoy — Pune Downstream", "Pune & Bhima", "HIGH", "Mula-Mutha River", "buoy", 18.5000, 73.8400, "mulamutha", 2),
    ("PCMC-OUT", "Pimpri-Chinchwad MIDC Outfall", "Pune & Bhima", "HIGH", "Mula-Mutha River", "outfall", 18.6200, 73.8000, "mulamutha", 3),
    ("IND-CHAKAN-OUT", "Chakan MIDC Outfall (Indrayani)", "Pune & Bhima", "HIGH", "Indrayani River", "outfall", 18.7500, 73.8400, "indrayani", 1),
    ("BHI-PAND-BUOY", "Bhima Buoy — Pandharpur", "Pune & Bhima", "HIGH", "Bhima River", "buoy", 17.6700, 75.3300, None, None),
    # --- MEDIUM: Konkan Coast & Raigad -----------------------------------------
    ("SAV-MAHAD-OUT", "Mahad MIDC Outfall (Savitri)", "Konkan & Raigad", "MEDIUM", "Savitri River", "outfall", 18.0800, 73.4100, "savitri", 1),
    ("KUN-ROHA-OUT", "Roha MIDC Outfall (Kundlika)", "Konkan & Raigad", "MEDIUM", "Kundlika River", "outfall", 18.4300, 73.1200, "kundlika", 1),
    ("RAT-LNG-OUT", "Ratnagiri LNG/Cashew Outfall", "Konkan & Raigad", "MEDIUM", "Arabian Sea Coast", "coastal", 16.9900, 73.3000, None, None),
    ("CON-SEA-MON", "Konkan Coastal Sea Monitor", "Konkan & Raigad", "MEDIUM", "Arabian Sea Coast", "coastal", 17.0000, 73.2700, None, None),
]

# (name, sector, midc_zone, water_body, consent_no, lat, lon, fingerprint)
INDUSTRIES = [
    ("Kalyan Dyestuff & Textiles Pvt Ltd", "textile_dye", "Dombivli MIDC", "Ulhas River", "MPCB/RO-KL/2019/4421", 19.2160, 73.0880,
     {"cod": 450, "bod": 90, "turbidity": 70, "chromium": 0.6, "ph": 1.6, "ammonia": 8, "conductivity": 2500}),
    ("Phoenix Pharma Intermediates", "pharma", "Dombivli MIDC", "Ulhas River", "MPCB/RO-KL/2020/5510", 19.2130, 73.0840,
     {"cod": 600, "bod": 120, "ammonia": 35, "conductivity": 2000, "ph": 1.2, "mercury": 0.02, "do": 4}),
    ("Ambernath Speciality Chemicals", "chemical", "Ambernath MIDC", "Ulhas River", "MPCB/RO-KL/2018/3320", 19.1850, 73.1880,
     {"cod": 500, "conductivity": 3000, "ph": 2.0, "chromium": 0.3, "arsenic": 0.3, "lead": 0.4, "do": 5}),
    ("Badlapur Agro-Pesticides Ltd", "pesticide_agro", "Badlapur MIDC", "Ulhas River", "MPCB/RO-KL/2021/6610", 19.1610, 73.2380,
     {"cod": 400, "ammonia": 30, "arsenic": 0.4, "do": 4, "turbidity": 30}),
    ("Mumbai Tannery Cluster", "tannery", "Kurla", "Mithi River", "MPCB/RO-MB/2017/2210", 19.0730, 72.8850,
     {"chromium": 1.5, "cod": 400, "conductivity": 2500, "turbidity": 50}),
    ("Andheri Textile Processors", "textile_dye", "Andheri MIDC", "Mithi River", "MPCB/RO-MB/2019/3015", 19.1090, 72.8640,
     {"cod": 380, "bod": 80, "turbidity": 65, "chromium": 0.4, "ph": 1.4}),
    ("Rasayani Heavy Chemicals", "chemical", "Rasayani MIDC", "Patalganga River", "MPCB/RO-RG/2016/1180", 18.8520, 73.1010,
     {"cod": 520, "conductivity": 3200, "ph": 2.2, "arsenic": 0.35, "lead": 0.45, "do": 5}),
    ("Nashik Dye & Food Processing", "sugar_food", "Ambad MIDC", "Godavari River", "MPCB/RO-NS/2018/2240", 19.9510, 73.7120,
     {"bod": 130, "cod": 700, "turbidity": 40, "do": 6, "ph": 1.0}),
    ("Ojhar Aerospace Pharma Unit", "pharma", "Ojhar MIDC", "Godavari River", "MPCB/RO-NS/2020/4480", 20.1010, 73.9310,
     {"cod": 580, "ammonia": 32, "conductivity": 1900, "mercury": 0.018, "do": 4}),
    ("Pune Pharmaceuticals & Auto", "pharma", "Pimpri-Chinchwad MIDC", "Mula-Mutha River", "MPCB/RO-PN/2019/3360", 18.6210, 73.8010,
     {"cod": 560, "bod": 110, "ammonia": 30, "lead": 0.4, "do": 4}),
    ("Chakan Auto Components Park", "auto_engineering", "Chakan MIDC", "Indrayani River", "MPCB/RO-PN/2021/5590", 18.7510, 73.8410,
     {"cod": 300, "lead": 0.5, "chromium": 0.4, "conductivity": 1800, "turbidity": 25}),
    ("Mahad Chemical Cluster", "chemical", "Mahad MIDC", "Savitri River", "MPCB/RO-RG/2017/1990", 18.0810, 73.4110,
     {"cod": 540, "conductivity": 3100, "ph": 2.1, "arsenic": 0.3, "lead": 0.4, "do": 5}),
    ("Roha Organic Chemicals", "chemical", "Roha MIDC", "Kundlika River", "MPCB/RO-RG/2018/2120", 18.4310, 73.1210,
     {"cod": 480, "conductivity": 2800, "ph": 1.9, "chromium": 0.35, "do": 5}),
    ("Ratnagiri Cashew & LNG", "cashew", "Ratnagiri MIDC", "Arabian Sea Coast", "MPCB/RO-RT/2020/4410", 16.9910, 73.3010,
     {"bod": 100, "cod": 350, "turbidity": 30, "do": 4}),
]

# Consented discharge limits (Consent to Operate) by sector — generally tighter
# than generic CPCB norms. Used to judge attributed violations against the unit's
# own consent. Only key parameters listed; others fall back to CPCB norms.
CONSENT_LIMITS = {
    "textile_dye":     {"cod": 250, "bod": 30, "chromium": 0.1, "ph_min": 6.5, "ph_max": 8.5},
    "pharma":          {"cod": 250, "bod": 30, "ammonia": 50, "mercury": 0.01},
    "chemical":        {"cod": 250, "arsenic": 0.2, "lead": 0.1, "ph_min": 6.0, "ph_max": 8.5},
    "tannery":         {"cod": 250, "chromium": 0.1, "bod": 30},
    "sugar_food":      {"cod": 250, "bod": 30},
    "auto_engineering":{"cod": 250, "lead": 0.1, "chromium": 0.1},
    "pesticide_agro":  {"cod": 250, "arsenic": 0.2, "ammonia": 50},
    "cashew":          {"cod": 250, "bod": 30},
}

# (username, password, full_name, role, org)
USERS = [
    ("admin",     "savenadi123", "System Administrator",      "admin",     "Aegis / Ministry of Environment"),
    ("mpcb",      "mpcb123",     "Regional Officer (MPCB)",   "mpcb",      "Maharashtra Pollution Control Board"),
    ("cpcb",      "cpcb123",     "Monitoring Cell (CPCB)",    "cpcb",      "Central Pollution Control Board"),
    ("municipal", "muni123",     "Water Dept (KDMC)",         "municipal", "Kalyan-Dombivli Municipal Corp"),
    ("viewer",    "viewer123",   "Public / NGT Observer",     "viewer",    "Vanashakti (NGO)"),
]


def _sensors_for(site_code: str, site_type: str) -> list[tuple[str, str]]:
    if site_type == "buoy":
        return [(f"{site_code}-MP", "buoy")]
    if site_type == "coastal":
        return [(f"{site_code}-MP", "multiparam"), (f"{site_code}-SAT", "satellite")]
    # outfall: probe + a second redundant probe at high-volume sites
    return [(f"{site_code}-P1", "multiparam"), (f"{site_code}-P2", "multiparam")]


def seed(reset: bool = False) -> dict:
    init_db()
    db: Session = SessionLocal()
    try:
        if db.scalar(select(Site).limit(1)) and not reset:
            return {"status": "already_seeded",
                    "sites": db.query(Site).count(),
                    "sensors": db.query(Sensor).count()}

        if reset:
            from .models import Device, OcemsReading
            for model in (OcemsReading, Device, Sensor, Industry, Site, User):
                db.query(model).delete()
            db.commit()

        device_keys = {}
        n_sensors = 0
        n_devices = 0
        for (code, name, zone, prio, wb, stype, lat, lon, corr, order) in SITES:
            site = Site(code=code, name=name, zone=zone, priority=prio,
                        water_body=wb, site_type=stype, lat=lat, lon=lon,
                        corridor=corr, corridor_order=order)
            db.add(site)
            db.flush()
            sensor_codes = []
            for sc, kind in _sensors_for(code, stype):
                db.add(Sensor(code=sc, site_id=site.id, kind=kind, status="online"))
                sensor_codes.append(sc)
                n_sensors += 1
            # Provision one field device/gateway per site, choosing an uplink that
            # matches the deck (LoRaWAN for remote rivers, 4G urban, satellite coastal).
            uplink = _uplink_for(stype, prio)
            hw = {"buoy": "ESP32-RiverBuoy", "coastal": "Industrial-Buoy-Sat",
                  "outfall": "ESP32-OutfallProbe"}.get(stype, "ESP32-MultiParam")
            dev, key = provision(db, device_id=f"SND-{code}", site_id=site.id,
                                 label=f"{name} node", hardware=hw, uplink=uplink)
            device_keys[dev.device_id] = {"key": key, "sensors": sensor_codes,
                                          "site": name, "uplink": uplink}
            n_devices += 1

        for (name, sector, zone, wb, consent, lat, lon, fp) in INDUSTRIES:
            db.add(Industry(name=name, sector=sector, midc_zone=zone, water_body=wb,
                            consent_no=consent, lat=lat, lon=lon, fingerprint=fp,
                            consent_limits=CONSENT_LIMITS.get(sector),
                            ocems_mandated=(sector != "cashew")))

        for (uname, pwd, full, role, org) in USERS:
            db.add(User(username=uname, full_name=full, role=role, org=org,
                        password_hash=hash_password(pwd)))

        db.commit()

        # Export device keys so the reference device agent can emulate the fleet.
        # (In production, keys are shown once at provisioning and never persisted.)
        settings.ensure_dirs()
        keys_path = settings.db_path.parent / "device_keys.json"
        keys_path.write_text(json.dumps(device_keys, indent=2), encoding="utf-8")

        return {"status": "seeded",
                "sites": len(SITES), "sensors": n_sensors, "devices": n_devices,
                "industries": len(INDUSTRIES), "users": len(USERS),
                "device_keys": str(keys_path)}
    finally:
        db.close()


def _uplink_for(site_type: str, priority: str) -> str:
    if site_type == "coastal":
        return "Satellite"
    if site_type == "buoy":
        return "LoRaWAN"
    return "4G" if priority == "CRITICAL" else "NB-IoT"


if __name__ == "__main__":
    import sys
    print(seed(reset="--reset" in sys.argv))
