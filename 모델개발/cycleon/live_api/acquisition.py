"""Store the actual pre-hour inventory and the corresponding KMA forecast vintage."""
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode
from urllib.request import Request, build_opener
import gzip
import hashlib
import json
import time

from cycleon.common import private_values, instant
from cycleon.collectors import SameHostRedirect
from cycleon.hourly_weather import hourly_job, canonical_grid, VARIABLES
from .bridge import write

def now():
    return datetime.now(timezone.utc)

def key_hour(base):
    return base.strftime("%Y%m%dT%HZ")

def audit(work, event, **fields):
    with (work / "events.jsonl").open("a", encoding="utf-8") as out:
        out.write(json.dumps({"at": now().isoformat(), "event": event, **fields}, ensure_ascii=False) + "\n")

def save_frame(work, bridge, capture, path, base):
    received = instant(capture["completed_at"])
    checked = now()
    eligible = base - timedelta(minutes=5) <= received <= checked <= base
    receipt = {"capture_id": capture["capture_id"], "received_at": received.isoformat(),
               "checked_at": checked.isoformat(), "base": base.isoformat(),
               "source_rows": capture["rows"], "identity_supported": len(bridge.accepted),
               "hourly_eligible": eligible, "identity_sha256": bridge.state["latest_identity_evidence_sha256"]}
    snapshot = bridge.store.inventory_snapshot(received)
    if snapshot["capture_id"] != capture["capture_id"]:
        raise ValueError("other_inventory_receipt_selected")
    rows = {}
    for row in snapshot["rows"]:
        sid = row["entity_id"]
        if sid not in bridge.accepted:
            continue
        station = bridge.accepted[sid]
        ident = bridge.identity[sid]
        value = row["value"] if row["quality"] == "valid" and not row["conflict"] else None
        rows[sid] = [ident["code"], ident["signature"], station["latitude"], station["longitude"],
                     value, row["received_at"], ident["verified_at"]]
    with bridge.store.connection() as db:
        record = db.execute("SELECT started_at,expected_rows,actual_rows FROM captures WHERE capture_id=?", (capture["capture_id"],)).fetchone()
    frame_file = path.with_suffix(".json.gz")
    raw = json.dumps({"rows": rows, "started_at": record["started_at"], "capture_id":capture["capture_id"],
                      "all_live_ids": sorted(r["entity_id"] for r in snapshot["rows"]),
                      "expected":record["expected_rows"],"actual":record["actual_rows"]}, ensure_ascii=False, allow_nan=False).encode("utf-8")
    frame_tmp = frame_file.with_suffix(".tmp")
    frame_tmp.write_bytes(gzip.compress(raw, compresslevel=4, mtime=0))
    frame_tmp.replace(frame_file)
    checked = now()
    eligible = base - timedelta(minutes=5) <= instant(record["started_at"]) <= received <= checked <= base
    receipt.update(checked_at=checked.isoformat(),hourly_eligible=eligible,frame_sha256=hashlib.sha256(raw).hexdigest(),
                   post_target_eligible=base<=instant(record["started_at"])<=received<=checked<=base+timedelta(minutes=5))
    write(path, receipt)
    audit(work, "inventory_frame", **receipt)

def get_weather(work, base, directory):
    opener = build_opener(SameHostRedirect())
    api_key = private_values()["KMA_APIHUB_AUTH_KEY"]
    for h in (1, 2, 3):
        for variable in VARIABLES:
            receipt = directory / f"{variable}-h{h}.json"
            if receipt.is_file() or now() >= base:
                continue
            job = hourly_job(base, variable, h)
            url = "https://apihub.kma.go.kr/api/typ01/cgi-bin/url/" + job["endpoint"] + "?" + urlencode(job["parameters"] | {"authKey": api_key})
            req = Request(url, headers={"User-Agent": "CycleOn-Research/1.0", "Accept-Encoding": "gzip"})
            try:
                with opener.open(req, timeout=25) as response:
                    buf = response.read(6*1024*1024 + 1)
                    if len(buf) > 6*1024*1024:
                        raise ValueError("oversize")
                    raw = gzip.decompress(buf) if response.headers.get("Content-Encoding", "").lower() == "gzip" else buf
                received = now()
                values = canonical_grid(raw, variable, current=False)
                if received > base:
                    audit(work, "late_weather", base=base.isoformat(), variable=variable, horizon=h)
                    continue
                dest = receipt.with_suffix(".csv.gz")
                temp = dest.with_suffix(".tmp")
                temp.write_bytes(gzip.compress(raw, compresslevel=4, mtime=0))
                temp.replace(dest)
                write(receipt, {**job, "received_at": received.isoformat(), "raw_bytes": len(raw),
                      "raw_sha256": hashlib.sha256(raw).hexdigest(), "grid_cells": len(values),
                      "provider":"KMA_APIHub_VSRT", "archive_equivalence":"not_established"})
            except Exception as error:
                audit(work, "weather_unavailable", base=base.isoformat(), horizon=h, variable=variable,
                      error=type(error).__name__, http_status=getattr(error,"code",None))
                return
            time.sleep(0.4)

