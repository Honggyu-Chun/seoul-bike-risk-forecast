"""Get current stock from the official Seoul Bike map when bikeList times out."""
import hashlib
import json
import math
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.request import Request, build_opener

from cycleon.collectors import CollectionError, SameHostRedirect

URL = "https://www.bikeseoul.com/app/station/getStationRealtimeStatus.do"
SOURCE = "bikeseoul_official_map"

def quantities(rows, catalogue):
    seen = set()
    matched = {}
    for row in rows:
        sid = row["stationId"]
        if sid in seen:
            raise ValueError("duplicate_station")
        seen.add(sid)
        station = catalogue.get(sid)
        if station is None or row["stationName"].strip() != station["name"].strip():
            continue
        if not all(math.isclose(float(row[field]), station[attr], rel_tol=0, abs_tol=0.00001)
                   for field, attr in (("stationLatitude", "latitude"), ("stationLongitude", "longitude"))):
            continue
        fields = ["parkingQRBikeCnt", "parkingELECBikeCnt"]
        if row["stationSeCd"] == "RAK_001":
            fields.append("parkingBikeTotCnt")
        elif row["stationSeCd"] != "RAK_002":
            continue
        values = [str(row.get(field, "")) for field in fields]
        if not all(v.isascii() and v.isdigit() for v in values):
            continue
        matched[sid] = sum(int(v) for v in values)
    return matched

def fetch_latest(catalogue):
    req = Request(URL, data=b"stationGrpSeq=ALL&tabId=", headers={"Content-Type": "application/x-www-form-urlencoded",
                  "Cache-Control": "no-cache", "Accept": "application/json", "User-Agent":"CycleOn/1.0"})
    with build_opener(SameHostRedirect()).open(req, timeout=6) as response:
        raw = response.read(4_000_001)
        received = datetime.now(timezone.utc)
        server_date = parsedate_to_datetime(response.headers["Date"])
        if (response.status != 200 or len(raw) > 4_000_000 or int(response.headers.get("Age", "0")) > 0
                or not -5 <= (received - server_date).total_seconds() <= 60):
            raise CollectionError("official_map_response_not_fresh")
    payload = json.loads(raw)
    if payload.get("checkResult") is not True or not isinstance(payload.get("realtimeList"), list):
        raise CollectionError("official_map_response_invalid")
    matched = quantities(payload["realtimeList"], catalogue)
    if not matched:
        raise CollectionError("official_map_no_verified_stations")
    # Do not retain website session identifiers. Hash only validated station IDs and quantities.
    digest = hashlib.sha256(json.dumps(matched, sort_keys=True).encode()).hexdigest()
    return {"source": SOURCE, "received_at": received.isoformat(), "values": matched, "sha256": digest}
