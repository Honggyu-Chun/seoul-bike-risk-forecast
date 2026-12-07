"""Obtain missing station histories, preserving the original receipt timestamps."""
from cycleon.common import KST, private_values
from scripts.cycleon_probability_bundle_20261109 import strict_crosswalk
from .acquisition import now, key_hour
from .bridge import write
from collections import Counter
import json, gzip, hashlib, math

def fetch_hour(root,client,bridge,hour):
    dest=root/key_hour(hour)
    dest.mkdir(exist_ok=True)
    receipt=dest/"receipt.json"
    if receipt.is_file():
        return True
    label=hour.astimezone(KST).strftime("%Y%m%d%H")
    original=[]; pages=[]
    api=private_values()["SEOUL_COLLECTION_API_KEY"]
    for start in range(1,20001,1000):
        obj,received,request_id=client.get_json("seoul",f"http://openapi.seoul.go.kr:8088/{api}/json/bikeListHist/{start}/{start+999}/{label}/")
        body=obj.get("getStationListHist",{})
        result=body.get("RESULT",obj.get("RESULT",{})).get("CODE")
        if result=="INFO-200" and original and len(original)%1000==0:
            break
        if result!="INFO-000":
            raise RuntimeError("history_source_"+str(result))
        rows=body["row"]
        if not 0<len(rows)<=1000 or any(r["stationDt"]!=label for r in rows):
            raise ValueError("historical_timestamp_or_page_size")
        pages.append({"start":start,"rows":len(rows),"provider_count":int(body["list_total_count"]),"received_at":received.isoformat()})
        original.extend(rows)
        if len(rows)<1000:
            break
    else:
        raise ValueError("historical_pagination_bound")
    if len(original)!=len({r["stationId"] for r in original}):
        raise ValueError("duplicate_station_id_in_hour")
    if any(p["provider_count"] not in (p["rows"],len(original)) for p in pages):
        raise ValueError("historical_total_conflict")
    catalogue=[]; quantities={}
    for r in original:
        sid=r["stationId"]
        try:
            lat=float(r["stationLatitude"]);lon=float(r["stationLongitude"])
            if not 37<=lat<=38 or not 126<=lon<=128:
                raise ValueError()
        except (ValueError,TypeError):
            lat=lon=None
        catalogue.append({"station_id":sid,"source_station_id":sid,"name":r["stationName"],
                          "latitude":lat,"longitude":lon,"identity_status":"verified" if lat is not None else "unverified"})
        try:
            q=float(r["parkingBikeTotCnt"])
            quantities[sid]=int(q) if math.isfinite(q) and q>=0 and q.is_integer() else None
        except (ValueError,TypeError):
            quantities[sid]=None
    mapping,rejected=strict_crosswalk(catalogue,bridge.service.runtime.allowed_codes,bridge.metadata)
    values={}
    for s in catalogue:
        sid=s["station_id"]; code=mapping.get(sid)
        if code is not None and bridge.codebook.get(sid)==code:
            values[sid]=[code,bridge.signature(s,code),s["latitude"],s["longitude"],quantities[sid]]
    raw=json.dumps({"provider_rows":original,"values":values},ensure_ascii=False,allow_nan=False,separators=(",",":")).encode()
    tmp=dest/"frame.tmp"
    tmp.write_bytes(gzip.compress(raw,compresslevel=3,mtime=0))
    tmp.replace(dest/"frame.json.gz")
    write(receipt,{"observed_hour":hour.isoformat(),"provider_hour_kst":label,"acquired_at":now().isoformat(),
        "availability_rule":"usable only for forecasts issued after all pages were actually obtained",
        "source":"서울시 bikeListHist","pages":pages,"rows":len(original),"verified_rows":len(values),
        "rejection_counts":dict(Counter(r["reason"] for r in rejected)),"sha256":hashlib.sha256(raw).hexdigest()})
    return True
