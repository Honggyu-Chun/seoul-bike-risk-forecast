"""Precompute frozen hourly forecasts from verified, time-stamped receipts."""
from __future__ import annotations
from datetime import datetime, timedelta, timezone
from pathlib import Path
import csv
import gzip
import hashlib
import json
import os

ONE = timedelta(hours=1)
FIVE = timedelta(minutes=5)
DIGEST = "d8d0578241a4bbe7bf6d88c0f450fbfe4c5add985b7886e08a05e265a9121009"
PRIMARY = ("older_weekly_complete3_h1","profile51_h2","targetlag48_h3")

def utc():
    return datetime.now(timezone.utc)

def time_of(text):
    return datetime.fromisoformat(text.replace("Z","+00:00"))

def digest(data):
    return hashlib.sha256(data).hexdigest()

def load(path):
    return json.loads(path.read_text("utf-8"))

def put(path, obj):
    tmp = path.with_suffix(path.suffix + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    tmp.replace(path)

def slot(work, base):
    return work/"slots"/base.strftime("%Y%m%dT%HZ")

def read_frame(work, base, truth=False):
    kind = "truth" if truth else "inventory"
    ref = slot(work,base)/(kind+".json")
    if not ref.exists():
        return None
    info = load(ref)
    if not info.get("post_target_eligible" if truth else "hourly_eligible") or time_of(info["base"]) != base:
        return None
    raw = gzip.decompress(ref.with_suffix(".json.gz").read_bytes())
    if digest(raw) != info["frame_sha256"]:
        raise ValueError("inventory_frame_digest")
    frame = json.loads(raw)
    if frame["capture_id"] != info["capture_id"] or frame["expected"] != frame["actual"] or len(set(frame["all_live_ids"])) != frame["actual"]:
        raise ValueError("incomplete_catalogue")
    lo, hi = (base,base+FIVE) if truth else (base-FIVE,base)
    if not lo <= time_of(frame["started_at"]) <= time_of(info["received_at"]) <= time_of(info["checked_at"]) <= hi:
        raise ValueError("capture_time_mismatch")
    for row in frame["rows"].values():
        if not lo <= time_of(row[5]) <= hi or time_of(row[6]) > hi:
            raise ValueError("inventory_row_time_mismatch")
    return info, frame

def weather(work, base, h, coordinates):
    import numpy as np
    from cycleon.features import kma_grid
    from cycleon.hourly_weather import hourly_job, canonical_grid, VARIABLES
    grid = [kma_grid(*xy) if np.isfinite(xy).all() else None for xy in coordinates]
    indices = np.array([(y-1)*149+x-1 if point is not None else -1 for point in grid for x,y in [point or (0,0)]])
    if np.any(indices >= 149*253) or np.any(indices < -1):
        raise ValueError("grid_index_range")
    external, hashes = {}, {}
    for var in VARIABLES:
        ref = slot(work,base)/f"{var}-h{h}.json"
        if not ref.is_file():
            return None,None
        info = load(ref)
        job = hourly_job(base,var,h)
        if any(info[k]!=job[k] for k in ("parameters","endpoint","base_at","requested_valid_at","requested_issue_at","contract")) or not time_of(job["requested_issue_at"]) <= time_of(info["received_at"]) <= base:
            raise ValueError("forecast_cutoff_or_product_mismatch")
        raw = gzip.decompress(ref.with_suffix(".csv.gz").read_bytes())
        if digest(raw) != info["raw_sha256"]:
            raise ValueError("forecast_digest_mismatch")
        values = canonical_grid(raw,var,current=False)[indices].copy()
        values[indices<0] = np.nan
        external["forecast_"+var] = values
        hashes[var] = info["raw_sha256"]
    external["forecast_issue_age_hours"] = np.full(len(indices),job["source_vintage_age_hours"],np.float32)
    return external,hashes

def official_before(work,hour,base):
    directory=work/"official_history"/hour.strftime("%Y%m%dT%HZ")
    ref=directory/"receipt.json"
    if not ref.is_file():
        return None
    receipt=load(ref)
    if receipt["source"]!="서울시 bikeListHist" or time_of(receipt["observed_hour"])!=hour or hour>=base or time_of(receipt["acquired_at"])>base:
        return None
    if not all(time_of(p["received_at"])<=base for p in receipt["pages"]):
        raise ValueError("late_historical_input")
    raw=gzip.decompress((directory/"frame.json.gz").read_bytes())
    if digest(raw)!=receipt["sha256"]:
        raise ValueError("historical_input_digest")
    data=json.loads(raw)
    if len(data["provider_rows"])!=receipt["rows"] or any(r["stationDt"]!=receipt["provider_hour_kst"] for r in data["provider_rows"]):
        raise ValueError("historical_input_identity_or_time")
    return data["values"],receipt["sha256"]

def assemble_history(work,base,axis):
    import numpy as np
    history = np.full((672,len(axis)),np.nan,np.float32)
    epochs = np.zeros(history.shape,np.uint16)
    lookup = {sid:i for i,sid in enumerate(axis)}
    last={}
    history_sources={}
    for k in range(672):
        hour = base-(671-k)*ONE
        item = read_frame(work,hour)
        if item is not None:
            rows=item[1]["rows"]
            history_sources[hour.isoformat()]=["before_hour_live_receipt",item[0]["frame_sha256"]]
        else:
            official=official_before(work,hour,base)
            if official is None:
                last={}
                continue
            rows,sha=official
            history_sources[hour.isoformat()]=["official_history_received_before_model_base",sha]
        for sid,r in rows.items():
            if sid not in lookup:
                continue
            i=lookup[sid]
            epochs[k,i]=epochs[k-1,i] if k and last.get(sid)==r[1] else k+1
            if r[4] is not None:
                history[k,i]=r[4]
        last={sid:r[1] for sid,r in rows.items()}
    history[-169:]=np.where(epochs[-169:]==epochs[-1],history[-169:],np.nan)
    return history,epochs,history_sources

def probabilities(bundle,route,matrix):
    import lightgbm as lgb
    import numpy as np
    from cycleon.evaluation import calibrated
    path=bundle/route["model_file"]
    if digest(path.read_bytes()) != route["model_sha256"]:
        raise ValueError("model_file_changed")
    model=lgb.Booster(model_file=str(path))
    if model.feature_name()!=route["columns"] or matrix.shape[1]!=model.num_feature():
        raise ValueError("feature_manifest_mismatch")
    risk=np.asarray(calibrated(np.asarray(model.predict(matrix,num_threads=2),np.float32),route["calibration"]),np.float64)
    if not np.isfinite(risk).all() or np.any((risk<0)|(risk>1)):
        raise ValueError("invalid_probabilities")
    return risk

def issue(work,base):
    import numpy as np
    from cycleon.features import neighborhoods
    from scripts.cycleon_candidate_history_transform_20261104 import build_features,history_eligibility
    from scripts.cycleon_older_weekly_complete3_h1_20261106 import _features_from_hourly_matrix
    directory=slot(work,base)
    if (directory/"issue.json").exists() or (directory/"warmup.json").exists():
        return
    frame=read_frame(work,base)
    if frame is None:
        return
    info,catalogue=frame
    def abstain(reason):
        put(directory/"warmup.json",{"base":base.isoformat(),"reason":reason,"source_rows":catalogue["actual"],
            "identity_supported":len(catalogue["rows"]),"paired":0,"assessed_at":utc().isoformat()})
    if not (slot(work,base-168*ONE)/"inventory.json").is_file() and official_before(work,base-168*ONE,base) is None:
        abstain("missing_verified_inventory_at_t_minus_168")
        return
    bundle=Path(__file__).resolve().parents[2]/"artifacts/cycleon_service_v1/candidate_bundles/probability_P53_20261109"
    manifest_bytes=(bundle/"manifest.json").read_bytes()
    if digest(manifest_bytes)!=DIGEST:
        raise ValueError("bundle_digest")
    manifest=json.loads(manifest_bytes)
    axis=[r["station_id"] for r in manifest["spatial_axis"]]
    rows=catalogue["rows"]
    history,epochs,history_sources=assemble_history(work,base,axis)
    ready=history_eligibility(history[-169:],"profile51")
    if not ready.any():
        abstain("no_verified_station_with_same_epoch_and_recent_history")
        return
    coordinates=np.asarray([rows[sid][2:4] if sid in rows else (np.nan,np.nan) for sid in axis])
    codes=np.array([manifest["station_codes"].get(sid,0) for sid in axis],np.float32)
    neighbors=neighborhoods(coordinates)
    # Avoid contamination by neighbor changes within the graph of verified stations.
    previous=epochs[[-2,-4,-25]]
    changed=(epochs[-1]!=0) & (previous!=epochs[-1]).any(axis=0)
    spatial=np.array([not(changed[five].any() or changed[radius].any()) for five,radius in zip(*neighbors)])
    routes={r["id"]:r for r in manifest["routes"]}
    issued, hashes, counts = [],{},{}
    for h in (1,2,3):
        external,provenance=weather(work,base,h,coordinates)
        if external is None:
            abstain("incomplete_forecast_vintage")
            return
        spec=routes[PRIMARY[h-1]]
        c_spec=routes[f"C_h{h}"]
        mask=ready & spatial & np.isfinite(external["forecast_T1H"]) & np.isfinite(external["forecast_RN1"])
        indices=np.flatnonzero(mask)
        if not indices.size:
            abstain("no_eligible_paired_cohort")
            return
        if h==1:
            primary=_features_from_hourly_matrix(history,epochs,base,codes,neighbors,external)
        else:
            primary=build_features(history[-169:],base,codes,h,spec["feature_variant"],neighbors,external)
        baseline=build_features(history[-169:],base,codes,h,"C")
        p=probabilities(bundle,spec,primary[indices])
        c=probabilities(bundle,c_spec,baseline[indices])
        hashes[h]={"weather":provenance,"primary":spec["model_sha256"],"C":c_spec["model_sha256"]}
        counts[h]=len(indices)
        for j,i in enumerate(indices):
            sid=axis[i]
            issued.append((sid,rows[sid][1],int(history[-1,i]),h,PRIMARY[h-1],float(p[j]),float(c[j]),
                int(p[j]>=spec["threshold"]),int(c[j]>=c_spec["threshold"]),base.isoformat(),
                (base+h*ONE).isoformat(),float(external["forecast_T1H"][i]),float(external["forecast_RN1"][i])))
    path=directory/"paired_predictions.csv"
    temp=path.with_suffix(".tmp")
    with temp.open("w",encoding="utf-8",newline="") as f:
        writer=csv.writer(f)
        writer.writerow(("station_id","identity","inventory_at_base","horizon","model","p_primary","p_C","decision_primary","decision_C","base_utc","target_utc","forecast_temperature_raw","forecast_hourly_precip_raw"))
        writer.writerows(issued)
    committed=utc()
    if not base <= committed <= base+FIVE:
        temp.unlink()
        abstain("issuance_deadline_exceeded")
        return
    temp.replace(path)
    put(directory/"issue.json",{"base":base.isoformat(),"issued_at":committed.isoformat(),"scope":"prospective_live_API_verified_station_subgraph",
        "source_rows":catalogue["actual"],"identity_supported":len(rows),"paired_counts":counts,"bundle":DIGEST,
        "inventory":info["frame_sha256"],"history_sources":history_sources,"inputs":hashes,"predictions_sha256":digest(path.read_bytes()),
        "strict_production_equivalence":False})


