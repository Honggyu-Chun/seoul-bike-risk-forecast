"""Assemble a separate immutable probability candidate; no model fitting or server changes."""
from collections import Counter
from datetime import timedelta
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import sqlite3

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT.parent / "작업기록/CycleOn_확률서비스_최종선정검증_20261109"
SNAPSHOT = ROOT.parent / "작업기록/CycleOn_9차목표시간프로필_h23_20261104/candidate_handoff_snapshot_20261106_03"
DEST = ROOT / "artifacts/cycleon_service_v1/candidate_bundles/probability_20261109"
PINS = {
    SNAPSHOT / "bundle_manifest.json": "55d30d0d00c463bb3268de5bab2ecf4efa7b0389e77a7d4c59c8cb7bceab3625",
    ROOT / "artifacts/cycleon_service_v1/development_bundles/development_TC_20261027_v2/manifest.json": "91755fba0f8716d78eebf908bc0c7e0ab21117f0ebce17c77b5c9f1b1e77bacd",
    ROOT / "artifacts/cycleon_service_v1/station_identity_crosswalk.json": "923a599f7018c5ba646fef3a7c1a1b0345c2f16291fdf29ffe79cdb2698585ec",
    ROOT / "artifacts/cycleon_service_v1/data/station_registry.json": "f5311bf1c9335d177d75621f3095fd33fdc1f0e61121f8d54ed060c3636b869b",
    ROOT / "data/raw/stations_202506.xlsx": "c1114647ac92eae48fedf9a3f425637b406b7d1562db185151fe3a012ade4523",
}
ROUTES = {1: ["profile51_h1", "S_h1", "C_h1"], 2: ["profile51_h2", "S_h2", "C_h2"],
          3: ["targetlag48_h3", "S_h3", "C_h3"]}
IDENTITY_FIELDS = ("station_id", "source_station_id", "name", "latitude", "longitude", "valid_from", "valid_to",
                   "received_at", "revision", "source", "identity_status", "validity_basis", "source_valid_from", "source_valid_to")


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def identity_fingerprint(station):
    from cycleon.contracts import Station
    record = Station.model_validate(station).model_dump(mode="json")
    return hashlib.sha256(canonical({k: record.get(k) for k in IDENTITY_FIELDS}).encode()).hexdigest()


def write_new(path, value):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)


def strict_crosswalk(stations, registry, metadata):
    # Deliberately no use of the ST-* suffix or catalogue offset as a model feature.
    counts = Counter(s["station_id"] for s in stations)
    numbered = Counter(int(m[1]) for s in stations if (m := re.match(r"^(\d+)\.\s*(.+)$", s["name"])))
    result, rejected = {}, []
    norm = lambda s: re.sub(r"\s+", "", s).strip()
    for station in stations:
        sid, reason = station["station_id"], None
        match = re.match(r"^(\d+)\.\s*(.+)$", station["name"])
        if counts[sid] != 1:
            reason = "duplicate_api_station_id"
        elif not match or station["identity_status"] != "verified":
            reason = "current_identity_unverified"
        else:
            code = int(match[1]); public = metadata.get(code)
            if numbered[code] != 1:
                reason = "duplicate_current_number"
            elif code not in registry or public is None:
                reason = "historical_registry_or_snapshot_match_missing"
            elif norm(public[0]) != norm(match[2]):
                reason = "station_name_changed_or_mismatch"
            elif not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
                         for v in (station["latitude"], station["longitude"], public[1], public[2])):
                reason = "invalid_coordinates"
            else:
                lat, lon, lat2, lon2 = map(math.radians, (station["latitude"], station["longitude"], public[1], public[2]))
                a = math.sin((lat2-lat)/2)**2 + math.cos(lat)*math.cos(lat2)*math.sin((lon2-lon)/2)**2
                distance = 6371000 * 2 * math.asin(min(1, math.sqrt(a)))
                if distance <= 100:
                    result[sid] = code
                else:
                    reason = "station_location_changed_or_mismatch"
        if reason:
            rejected.append({"station_id": sid, "reason": reason})
    return result, rejected


def assemble():
    from cycleon.common import instant, stamp, hour_base
    from cycleon.contracts import Station
    import openpyxl
    for file, expected in PINS.items():
        if digest(file) != expected:
            raise ValueError(f"source hash changed: {file.name}")
    if DEST.exists():
        raise FileExistsError("Candidate bundles are immutable; prior partial/result requires review")
    src = json.loads((SNAPSHOT / "bundle_manifest.json").read_text(encoding="utf-8-sig"))
    tc = json.loads((ROOT / "artifacts/cycleon_service_v1/development_bundles/development_TC_20261027_v2/manifest.json").read_text(encoding="utf-8-sig"))
    original_identity = json.loads((ROOT / "artifacts/cycleon_service_v1/station_identity_crosswalk.json").read_text(encoding="utf-8-sig"))
    registry = json.loads((ROOT / "artifacts/cycleon_service_v1/data/station_registry.json").read_text(encoding="utf-8-sig"))["station_ids"]
    at = instant(original_identity["at"])
    source_db = ROOT / "data/runtime_cache/service_v1/backend.sqlite3"
    # Read-only transaction; do not instantiate Store or run its schema/WAL setup on the real cache.
    with sqlite3.connect(source_db.as_uri()+"?mode=ro", uri=True) as db:
        db.execute("BEGIN")
        rows = db.execute("SELECT payload,conflict FROM stations WHERE seq IN (SELECT max(seq) FROM stations WHERE received_at<=? AND valid_from<=? GROUP BY station_id)", (stamp(at), stamp(at))).fetchall()
        stations = [Station.model_validate(json.loads(payload)).model_dump(mode="json") for payload, conflict in rows
                    if not conflict and (not json.loads(payload).get("valid_to") or instant(json.loads(payload)["valid_to"]) > at)]
    metadata = {}
    workbook = openpyxl.load_workbook(ROOT / "data/raw/stations_202506.xlsx", read_only=True, data_only=True)
    try:
        for row in workbook.worksheets[0].iter_rows(min_row=6, values_only=True):
            try:
                code, lat, lon = int(row[0]), float(row[4]), float(row[5])
                if not isinstance(row[1], str) or not math.isfinite(lat) or not math.isfinite(lon) or not 37<=lat<=38 or not 126<=lon<=128:
                    continue
                if code in metadata:
                    raise ValueError("duplicate public station code")
                metadata[code] = (row[1], lat, lon)
            except (TypeError, IndexError):
                continue
            except ValueError as error:
                if str(error) == "duplicate public station code":
                    raise
                continue
    finally:
        workbook.close()
    codes, rejected = strict_crosswalk(stations, set(registry), metadata)
    if codes != tc["station_codes"] or len(codes) != original_identity["verified"] or len(stations) != original_identity["current_station_total"]:
        raise ValueError("read-only original-capture crosswalk does not reproduce pinned evidence")
    if len(set(codes.values())) != len(codes) or any(code not in registry for code in codes.values()):
        raise ValueError("station codes are not unique trained historical IDs")
    offline_base = hour_base(at) + timedelta(hours=1)
    identity = {"scope": "original_capture_offline_only", "verified_at": stamp(at),
        "offline_supported_base_at": stamp(offline_base),
        "offline_base_basis": "first subsequent hour chosen only for QA replay; not a claimed source effective interval",
        "live_serving_eligible": False, "current_identity_freshness_verified": False,
        "historical_coordinate_validity_established": False,
        "source_catalogue_as_of": stamp(at), "catalogue_rows": len(stations), "accepted": len(codes), "rejected": rejected,
        "catalogue_sha256": hashlib.sha256(canonical(sorted(stations,key=lambda s:s['station_id'])).encode()).hexdigest(),
        "station_fingerprints": {s["station_id"]: identity_fingerprint(s) for s in stations if s["station_id"] in codes}}
    DEST.mkdir(parents=True)
    (DEST / "models").mkdir()
    selected = []
    for h, ids in ROUTES.items():
        for route_id in ids:
            original = next(r for r in src["routes"] if r["id"] == route_id)
            route = json.loads(json.dumps(original))
            source = SNAPSHOT / route["model_file"]
            if digest(source) != route["model_sha256"]:
                raise ValueError("snapshot model hash changed")
            shutil.copy2(source, DEST / route["model_file"])
            if digest(DEST / route["model_file"]) != route["model_sha256"]:
                raise ValueError("candidate model copy differs")
            selected.append(route)
    manifest = {**src, "id": "probability_P51_P51_P48_capture_candidate_20261109",
        "stage": "offline_probability_candidate_not_frozen_not_live", "routes": selected,
        "fallback_order": {str(h): ids for h,ids in ROUTES.items()}, "station_codes": codes,
        "station_identity_scope": "capture_matched_offline_only_current_live_use_rejected",
        "identity_receipt": identity, "source_snapshot03_sha256": PINS[SNAPSHOT / "bundle_manifest.json"],
        "probability_display": {"available_probability": "1 - risk_probability", "event": "inventory_at_least_one_at_target_hour", "rental_success_probability": False},
        "final_selection_frozen": False, "H2_opened": False, "production_pointer_changed": False}
    write_new(DEST / "manifest.json", manifest)
    write_new(DEST / "catalogue_capture.json", {"as_of": stamp(at), "rows": stations, "source_read_only": True})
    result = {"status": "candidate_assembled_offline_identity_scope_only", "path": str(DEST),
        "manifest_sha256": digest(DEST / "manifest.json"), "routes": len(selected), "station_codes": len(codes),
        "station_code_example": {k: codes[k] for k in list(codes)[:4]}, "identity_receipt": identity,
        "model_sha256": {r["id"]:r["model_sha256"] for r in selected},
        "new_learner_fits": 0, "new_calibration_fits": 0, "H2_opened": False, "live_eligibility": False}
    write_new(WORK / "dev_bundle_assembly.json", result)
    return {k:v for k,v in result.items() if k != "identity_receipt"}


if __name__ == "__main__":
    print(json.dumps(assemble(), ensure_ascii=False))
