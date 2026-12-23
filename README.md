# Smart Bus Watch — Tarbes (T1 / T2)

A first runnable MVP for a mobile-friendly bus-stop dashboard using TLP Mobilités' published GTFS and GTFS-Realtime data.

## What this MVP does
- Loads official TLP static GTFS data automatically on backend startup.
- Finds the T1 and T2 routes and their stops from the current feed (no guessed stop IDs).
- Lets a passenger select a line and stop.
- Checks the published GTFS-Realtime feed for stop-time predictions and vehicle positions.
- Clearly distinguishes **real-time information** from **scheduled timetable fallback**.
- Does **not** claim a bus has passed unless a reliable passage signal is available. This first version intentionally reports "Passage non confirmé" when it cannot prove it.

## Important limitation
This is source code for a locally runnable prototype, not a publicly hosted app. It cannot independently locate a bus when the operator's GPS feed is silent. Cameras, mobile-network location and roadside sensors require lawful access, operator/authority cooperation, and additional infrastructure. Satellite imagery is not continuous live bus tracking.

## Run locally
Requires Python 3.11+.

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux:
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000

The first startup downloads the public GTFS ZIP. The backend polls GTFS-RT when the page requests data. If the feed is unavailable, the UI says so instead of inventing an arrival.

## Data sources
- Static GTFS: https://www.data.gouv.fr/api/1/datasets/r/84f7501c-de7b-46d9-8e0c-14c30d9fa58b
- GTFS-Realtime: https://zenbus.net/gtfs/rt/poll.proto?dataset=tlp-mobilites
- Dataset information: https://transport.data.gouv.fr/datasets/horaires-theoriques-du-reseau-tarbes-lourdes-tlp-mobilites-gtfs

## Next production steps
1. Host the backend on a reliable HTTPS server and add monitoring/caching.
2. Validate T1/T2 route IDs and stop names with TLP.
3. Add a conservative "passed" detector using verified vehicle trajectory or authorized roadside detections.
4. Seek permission for camera/sensor pilots; comply with French privacy and CNIL requirements.
