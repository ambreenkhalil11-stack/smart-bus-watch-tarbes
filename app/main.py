from __future__ import annotations

import csv
import io
import time
import zipfile
from datetime import datetime, date, time as dtime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import requests
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from google.transit import gtfs_realtime_pb2

STATIC_URL = "https://www.data.gouv.fr/api/1/datasets/r/84f7501c-de7b-46d9-8e0c-14c30d9fa58b"
REALTIME_URL = "https://zenbus.net/gtfs/rt/poll.proto?dataset=tlp-mobilites"
TZ = ZoneInfo("Europe/Paris")
CACHE_DIR = Path("data")
CACHE_DIR.mkdir(exist_ok=True)
GTFS_FILE = CACHE_DIR / "tlp_gtfs.zip"

app = FastAPI(title="Smart Bus Watch — Tarbes", version="0.1.0")
gtfs: dict[str, list[dict[str, str]]] = {}
last_rt_fetch = 0.0
last_rt: dict[str, Any] = {"ok": False, "message": "Flux pas encore interrogé", "timestamp": None,
                           "vehicles": [], "trip_updates": []}


def rows_from_zip(zf: zipfile.ZipFile, filename: str) -> list[dict[str, str]]:
    with zf.open(filename) as f:
        return list(csv.DictReader(io.TextIOWrapper(f, encoding="utf-8-sig")))


def load_static_gtfs() -> None:
    if not GTFS_FILE.exists():
        r = requests.get(STATIC_URL, timeout=30)
        r.raise_for_status()
        GTFS_FILE.write_bytes(r.content)
    with zipfile.ZipFile(GTFS_FILE) as zf:
        names = set(zf.namelist())
        for required in ("routes.txt", "trips.txt", "stops.txt", "stop_times.txt"):
            if required not in names:
                raise RuntimeError(f"GTFS file missing {required}")
        gtfs["routes"] = rows_from_zip(zf, "routes.txt")
        gtfs["trips"] = rows_from_zip(zf, "trips.txt")
        gtfs["stops"] = rows_from_zip(zf, "stops.txt")
        gtfs["stop_times"] = rows_from_zip(zf, "stop_times.txt")
        if "calendar.txt" in names:
            gtfs["calendar"] = rows_from_zip(zf, "calendar.txt")
        if "calendar_dates.txt" in names:
            gtfs["calendar_dates"] = rows_from_zip(zf, "calendar_dates.txt")


@app.on_event("startup")
def startup() -> None:
    try:
        load_static_gtfs()
    except Exception as e:
        print("GTFS startup load failed:", e)


def ensure_gtfs() -> None:
    if not gtfs.get("routes"):
        try:
            load_static_gtfs()
        except Exception as e:
            raise HTTPException(503, f"Impossible de charger les horaires TLP: {e}")


def realtime(force: bool = False) -> dict[str, Any]:
    global last_rt_fetch, last_rt
    if not force and time.time() - last_rt_fetch < 12:
        return last_rt
    last_rt_fetch = time.time()
    try:
        r = requests.get(REALTIME_URL, timeout=12, headers={"User-Agent": "SmartBusWatch/0.1"})
        r.raise_for_status()
        feed = gtfs_realtime_pb2.FeedMessage()
        feed.ParseFromString(r.content)
        vehicles, updates = [], []
        for entity in feed.entity:
            if entity.HasField("vehicle"):
                v = entity.vehicle
                vehicles.append({
                    "vehicle_id": v.vehicle.id if v.HasField("vehicle") else "",
                    "trip_id": v.trip.trip_id if v.HasField("trip") else "",
                    "route_id": v.trip.route_id if v.HasField("trip") else "",
                    "stop_id": v.stop_id if v.HasField("stop_id") else "",
                    "lat": v.position.latitude if v.HasField("position") else None,
                    "lon": v.position.longitude if v.HasField("position") else None,
                    "timestamp": int(v.timestamp) if v.HasField("timestamp") else None,
                })
            if entity.HasField("trip_update"):
                tu = entity.trip_update
                updates.append({
                    "trip_id": tu.trip.trip_id if tu.HasField("trip") else "",
                    "route_id": tu.trip.route_id if tu.HasField("trip") else "",
                    "vehicle_id": tu.vehicle.id if tu.HasField("vehicle") else "",
                    "stops": [{
                        "stop_id": stu.stop_id,
                        "arrival": int(stu.arrival.time) if stu.HasField("arrival") and stu.arrival.HasField("time") else None,
                        "departure": int(stu.departure.time) if stu.HasField("departure") and stu.departure.HasField("time") else None,
                        "delay": int(stu.arrival.delay) if stu.HasField("arrival") and stu.arrival.HasField("delay") else None,
                    } for stu in tu.stop_time_update]
                })
        stamp = int(feed.header.timestamp) if feed.header.HasField("timestamp") else None
        last_rt = {"ok": True, "message": "Flux GTFS-RT reçu", "timestamp": stamp,
                   "vehicles": vehicles, "trip_updates": updates}
    except Exception as e:
        last_rt = {"ok": False, "message": f"Flux temps réel indisponible: {e}",
                   "timestamp": None, "vehicles": [], "trip_updates": []}
    return last_rt


def route_maps():
    route_by_id = {r["route_id"]: r for r in gtfs["routes"]}
    trip_by_id = {t["trip_id"]: t for t in gtfs["trips"]}
    return route_by_id, trip_by_id


@app.get("/api/health")
def health():
    return {"ok": True, "gtfs_loaded": bool(gtfs.get("routes"))}


@app.get("/api/routes")
def routes():
    ensure_gtfs()
    found = []
    for r in gtfs["routes"]:
        short = (r.get("route_short_name") or "").strip().upper()
        if short in ("T1", "T2"):
            found.append({"route_id": r["route_id"], "short_name": short,
                          "long_name": r.get("route_long_name", ""),
                          "color": r.get("route_color", "")})
    return sorted(found, key=lambda x: x["short_name"])


@app.get("/api/stops")
def stops(route: str = Query(..., description="T1 or T2")):
    ensure_gtfs()
    route = route.upper()
    route_ids = {r["route_id"] for r in gtfs["routes"]
                 if (r.get("route_short_name") or "").strip().upper() == route}
    if not route_ids:
        raise HTTPException(404, "Ligne introuvable dans le flux GTFS actuel")
    trip_ids = {t["trip_id"] for t in gtfs["trips"] if t["route_id"] in route_ids}
    stop_ids = {st["stop_id"] for st in gtfs["stop_times"] if st["trip_id"] in trip_ids}
    stop_by_id = {s["stop_id"]: s for s in gtfs["stops"]}
    out = []
    for sid in stop_ids:
        s = stop_by_id.get(sid)
        if s:
            out.append({"stop_id": sid, "name": s.get("stop_name", sid),
                        "lat": s.get("stop_lat"), "lon": s.get("stop_lon")})
    return sorted(out, key=lambda x: x["name"].casefold())


def service_active(service_id: str, today: date) -> bool:
    # If calendar data is missing, keep the timetable as a fallback rather than hiding trips.
    calendars = {c["service_id"]: c for c in gtfs.get("calendar", [])}
    active = service_id not in calendars
    c = calendars.get(service_id)
    if c:
        start = datetime.strptime(c["start_date"], "%Y%m%d").date()
        end = datetime.strptime(c["end_date"], "%Y%m%d").date()
        weekday = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"][today.weekday()]
        active = start <= today <= end and c.get(weekday) == "1"
    for ex in gtfs.get("calendar_dates", []):
        if ex["service_id"] == service_id and ex["date"] == today.strftime("%Y%m%d"):
            active = ex["exception_type"] == "1"
    return active


def parse_gtfs_time(value: str, today: date) -> datetime | None:
    try:
        h, m, s = [int(x) for x in value.split(":")]
        return datetime.combine(today, dtime.min, TZ) + timedelta(hours=h, minutes=m, seconds=s)
    except Exception:
        return None


@app.get("/api/arrivals")
def arrivals(route: str, stop_id: str):
    ensure_gtfs()
    route = route.upper()
    now = datetime.now(TZ)
    route_ids = {r["route_id"] for r in gtfs["routes"]
                 if (r.get("route_short_name") or "").strip().upper() == route}
    if not route_ids:
        raise HTTPException(404, "Ligne T1/T2 introuvable")
    trip_by_id = {t["trip_id"]: t for t in gtfs["trips"]}
    stop_by_id = {s["stop_id"]: s for s in gtfs["stops"]}
    if stop_id not in stop_by_id:
        raise HTTPException(404, "Arrêt introuvable")
    rt = realtime(force=True)
    live_updates = {u["trip_id"]: u for u in rt["trip_updates"] if u["trip_id"]}
    vehicles = [v for v in rt["vehicles"] if v["route_id"] in route_ids]
    results = []

    for st in gtfs["stop_times"]:
        if st["stop_id"] != stop_id:
            continue
        trip = trip_by_id.get(st["trip_id"])
        if not trip or trip["route_id"] not in route_ids:
            continue
        if not service_active(trip.get("service_id", ""), now.date()):
            continue
        scheduled = parse_gtfs_time(st.get("departure_time") or st.get("arrival_time", ""), now.date())
        if not scheduled:
            continue
        # Ignore trips already well in the past; allow after-midnight GTFS times.
        if scheduled < now - timedelta(minutes=2):
            continue
        update = live_updates.get(st["trip_id"])
        predicted = None
        live = False
        delay = None
        if update:
            for su in update["stops"]:
                if su["stop_id"] == stop_id:
                    ts = su["departure"] or su["arrival"]
                    if ts:
                        predicted = datetime.fromtimestamp(ts, TZ)
                        live = True
                    delay = su["delay"]
                    break
        if predicted is None:
            predicted = scheduled
        seconds = int((predicted - now).total_seconds())
        if seconds < -90:
            continue
        results.append({
            "trip_id": st["trip_id"],
            "destination": trip.get("trip_headsign", ""),
            "scheduled": scheduled.isoformat(),
            "predicted": predicted.isoformat(),
            "minutes": max(0, round(seconds / 60)),
            "live_prediction": live,
            "delay_seconds": delay,
            "status": "Temps réel" if live else "Horaire théorique",
            "passage_confirmed": False
        })
    results.sort(key=lambda x: x["predicted"])
    # The existence of vehicle positions is a feed-level signal, not proof this specific bus passed this stop.
    return {
        "route": route,
        "stop": stop_by_id[stop_id]["stop_name"],
        "feed_ok": rt["ok"],
        "feed_timestamp": rt["timestamp"],
        "vehicle_positions_count": len(vehicles),
        "arrivals": results[:5],
        "passed_status": "Passage non confirmé",
        "explanation": ("Le flux véhicule est disponible, mais aucune preuve fiable ne confirme encore le passage à cet arrêt."
                        if rt["ok"] else "Le GPS/flux temps réel n'est pas disponible. Seuls les horaires théoriques sont affichés.")
    }


@app.get("/")
def index():
    return FileResponse("app/static/index.html")


app.mount("/static", StaticFiles(directory="app/static"), name="static")
