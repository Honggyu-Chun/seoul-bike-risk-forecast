"""Map current Seoul station identities to the frozen model codebook."""
from __future__ import annotations
import copy, hashlib, json, math, os, re, threading, time
from datetime import datetime, timedelta, timezone
from pathlib import Path

def utcnow(): return datetime.now(timezone.utc)
def sha(path):
    with Path(path).open("rb") as stream: return hashlib.file_digest(stream,"sha256").hexdigest()
def canonical(value):return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False)
REPLACE_ATTEMPTS=12
def write(path,value,attempts=REPLACE_ATTEMPTS,pause=time.sleep):
    # Windows refuses os.replace while another process (reader, indexer, antivirus) holds the target open.
    # A short retry keeps one transient lock from stopping the hourly feed (2026-12-05 PermissionError).
    temp=path.with_name(path.name+f".{os.getpid()}.{threading.get_ident()}.tmp")
    temp.write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf-8",newline="\n")
    for attempt in range(attempts):
        try:
            os.replace(temp,path);return
        except PermissionError:
            if attempt==attempts-1:
                try:temp.unlink()
                except OSError:pass
                raise
            pause(min(0.05*2**attempt,1.0))

class LiveBridge:
    def __init__(self,app,project,work,port):
        from cycleon.store import Store
        from cycleon.collectors import Client
        from cycleon.common import private_values
        self.app,self.service,self.project,self.work,self.port=app,app.state.service,project,work,port
        self.store=Store(work/"live_inventory.sqlite3")
        policy=json.loads((project/"config/service_collection_policy.json").read_text(encoding="utf-8"))
        values=private_values()
        if not values.get("SEOUL_COLLECTION_API_KEY"):raise ValueError("missing_collection_key")
        self.client=Client(self.store,policy,values={"SEOUL_COLLECTION_API_KEY":values["SEOUL_COLLECTION_API_KEY"]})
        self.policy=policy;self.lock=threading.RLock();self.stop=threading.Event()
        self.identity={};self.accepted={};self.latest_capture=None;self.capture_count=0
        self.base_identity_block=set();self.current_base=None
        self.state={"pid":os.getpid(),"port":port,"host":"DESKTOP-MCQSO9Q","started_at":utcnow().isoformat(),
                    "status":"starting","source":"seoul_bike_live","model_routes":["C_h1","C_h2","C_h3"],
                    "primary_live_enabled":False,"whole_service_approved":False,"new_fit":0,"H2_read":False,
                    "collection_interval_seconds":60,"last_error":None,"captures":0,
                    "provider_observed_at_present":False,"other_services_modified":False}
        metadata=project/"data/raw/stations_202506.xlsx"
        if sha(metadata)!="c1114647ac92eae48fedf9a3f425637b406b7d1562db185151fe3a012ade4523":raise ValueError("metadata_reference_hash_changed")
        codebook=project/"artifacts/cycleon_service_v1/candidate_bundles/probability_P53_20261109/manifest.json"
        if sha(codebook)!="d8d0578241a4bbe7bf6d88c0f450fbfe4c5add985b7886e08a05e265a9121009":raise ValueError("codebook_reference_hash_changed")
        self.codebook=json.loads(codebook.read_text(encoding="utf-8"))["station_codes"]
        import openpyxl
        book=openpyxl.load_workbook(metadata,read_only=True,data_only=True);self.metadata={}
        try:
            for row in book.worksheets[0].iter_rows(min_row=6,values_only=True):
                try:
                    code,lat,lon=int(row[0]),float(row[4]),float(row[5])
                    if not isinstance(row[1],str) or not math.isfinite(lat) or not math.isfinite(lon) or not 37<=lat<=38 or not 126<=lon<=128:continue
                    if code in self.metadata:raise RuntimeError("duplicate_public_station_code")
                    self.metadata[code]=(row[1],lat,lon)
                except (ValueError,TypeError,IndexError):continue
        finally:book.close()
        self.state["identity_reference_sha256"]=sha(metadata)
        self.state["historical_codebook_sha256"]=sha(codebook)
        (work/"evidence").mkdir(exist_ok=True)
        self.restore_identity_receipt()

    def restore_identity_receipt(self):
        previous_file=self.work/"state.json"
        if not previous_file.exists():
            self.state["identity_recovery_status"]="no_previous_receipt";return
        previous=json.loads(previous_file.read_text(encoding="utf-8"))
        proof_path=Path(previous.get("latest_identity_evidence","not_present")).resolve()
        if not proof_path.is_relative_to((self.work/"evidence").resolve()):
            self.state["identity_recovery_status"]="previous_path_not_trusted";return
        if not proof_path.exists() or sha(proof_path)!=previous.get("latest_identity_evidence_sha256"):
            self.state["identity_recovery_status"]="previous_proof_hash_mismatch";return
        proof=json.loads(proof_path.read_text(encoding="utf-8"))
        if proof.get("metadata_sha256")!=self.state["identity_reference_sha256"] or previous.get("historical_codebook_sha256")!=self.state["historical_codebook_sha256"]:
            self.state["identity_recovery_status"]="reference_changed";return
        with self.store.connection() as db:
            row=db.execute("SELECT completed_at,state FROM captures WHERE capture_id=?",(proof["capture_id"],)).fetchone()
            total=db.execute("SELECT count(*) FROM captures WHERE state='complete'").fetchone()[0]
        if row is None or row["state"]!="complete" or row["completed_at"]!=proof["received_complete_at"]:
            self.state["identity_recovery_status"]="source_capture_not_proven";return
        from cycleon.common import instant
        restored={}
        for sid,record in proof.get("accepted_signatures",{}).items():
            if self.codebook.get(sid)!=record["code"] or record["code"] not in self.service.runtime.allowed_codes:continue
            if not re.fullmatch(r"[a-f0-9]{64}",record["signature"]):continue
            if instant(record["verified_at"])>instant(proof["checked_at"]) or instant(proof["checked_at"])>utcnow():continue
            restored[sid]=record
        self.identity=restored;self.capture_count=int(total)
        self.state.update(identity_recovery_status="verified_saved_source_receipt",recovered_identities=len(restored),
            recovered_source_captures=self.capture_count,captures=self.capture_count,
            recovered_identity_proof_sha256=sha(proof_path))

        # Resume from the exact verified capture. Preserve its real receipt times,
        # so expired stock can never qualify a station for a recommendation.
        captured_at = instant(row["completed_at"])
        current = self.store.inventory_snapshot(utcnow())
        if current is None or current["capture_id"] != proof["capture_id"]:
            return
        self.accepted = {s["station_id"]: s for s in self.store.stations_at(captured_at)
                         if s["station_id"] in restored and self.signature(s, restored[s["station_id"]]["code"]) == restored[s["station_id"]]["signature"]}
        self.latest_capture = {"capture_id": proof["capture_id"], "completed_at": row["completed_at"]}
        self.state.update(latest_identity_evidence=str(proof_path), latest_identity_evidence_sha256=sha(proof_path),
                          last_success_at=previous.get("last_success_at"), current_identity_supported=len(self.accepted))

    def signature(self,station,code):
        return hashlib.sha256(canonical({k:station.get(k) for k in ("station_id","source_station_id","name","latitude","longitude")}|{"model_station_code":code}).encode()).hexdigest()

    def verify_catalogue(self,capture):
        from scripts.cycleon_probability_bundle_20261109 import strict_crosswalk
        from cycleon.common import instant
        at=instant(capture["completed_at"])
        stations=self.store.stations_at(at)
        snapshot=self.store.inventory_snapshot(at)
        liveids={r["entity_id"] for r in snapshot["rows"]}
        stations=[s for s in stations if s["station_id"] in liveids]
        mapping,rejected=strict_crosswalk(stations,self.service.runtime.allowed_codes,self.metadata)
        current={}
        for s in stations:
            sid=s["station_id"];code=mapping.get(sid)
            if code is None:continue
            if self.codebook.get(sid)!=code:
                rejected.append({"station_id":sid,"reason":"original_API_identity_mapping_changed"});continue
            signature=self.signature(s,code)
            old=self.identity.get(sid)
            if old is None or old["signature"]!=signature:
                self.identity[sid]={"signature":signature,"verified_at":utcnow().isoformat(),"code":code}
            current[sid]=s
        self.accepted=current
        evidence={"capture_id":capture["capture_id"],"checked_at":utcnow().isoformat(),
            "received_complete_at":capture["completed_at"],"source_rows":capture["rows"],
            "identity_supported":len(current),"rejected":rejected,
            "rules":["unique API ID and historical number","exact normalized public name",
                     "coordinates within pre-existing 100m rule","same prior API ID to model-code mapping"],
            "metadata_sha256":self.state["identity_reference_sha256"],
            "identity_verified_at_is_real_current_time":True,"historical_unit_or_weather_proof":False,
            "accepted_signatures":{sid:self.identity[sid] for sid in sorted(current)}}
        target=self.work/"evidence"/f'{capture["capture_id"]}.json';write(target,evidence)
        self.state.update(source_station_count=capture["rows"],current_identity_supported=len(current),
            current_identity_rejected=capture["rows"]-len(current),latest_identity_evidence=str(target),
            latest_identity_evidence_sha256=sha(target))

    def refresh_snapshot(self, map_stock=None):
        from team_model.service import Snapshot,hour,instant
        at=utcnow();base=hour(at)
        if not self.latest_capture:return
        latest=self.store.inventory_snapshot(instant(self.latest_capture["completed_at"]))
        if latest is None or latest["capture_id"]!=self.latest_capture["capture_id"]:return
        current_rows={r["entity_id"]:r for r in latest["rows"]}
        base_capture=self.store.inventory_snapshot(base,max_age_seconds=300)
        base_rows={r["entity_id"]:r for r in base_capture["rows"]} if base_capture else {}
        catalogue={s["station_id"]:s for s in self.store.stations_at(base)} if base_capture else self.accepted
        if self.current_base!=base:self.current_base=base;self.base_identity_block=set()
        result=[];rejections={}
        prior=self.service.read_published()
        prior_fields={s.station_id:s.model_dump(exclude={"latest_inventory","latest_inventory_received_at","latest_inventory_observed_at"}) for s in prior.stations.values()} if prior.base_at==base else {}
        def quantity(row):
            if row and row["quality"]=="valid" and not row["conflict"] and row["value"] is not None:
                return int(row["value"]),row["received_at"]
            return None,None
        for sid in sorted(self.accepted):
            if sid not in current_rows or sid not in catalogue or sid in self.base_identity_block:continue
            s=catalogue[sid];identity=self.identity[sid]
            if self.signature(s,identity["code"])!=identity["signature"]:
                rejections[sid]="identity_changed_since_base";continue
            known=base_capture is not None and instant(identity["verified_at"])<=base
            q,q_at=quantity(base_rows.get(sid)) if known else (None,None)
            latestq,latest_at=quantity(current_rows[sid])
            if map_stock and (latest_at is None or instant(map_stock["received_at"]) > instant(latest_at)):
                latestq=map_stock["values"].get(sid)
                latest_at=map_stock["received_at"] if latestq is not None else None
            item={"station_id":sid,"model_station_code":identity["code"],"name":s["name"],
                "latitude":s["latitude"],"longitude":s["longitude"],
                "identity_verified":known,"identity_verified_at":identity["verified_at"],
                "identity_evidence":f'current_public_name_coordinate_ID_match:{identity["signature"]}',
                "identity_revision":identity["signature"],"inventory_at_base":q,"base_inventory_received_at":q_at,
                "latest_inventory":latestq,"latest_inventory_received_at":latest_at,"latest_inventory_observed_at":None}
            candidate=__import__("team_model.service",fromlist=["StationInput"]).StationInput.model_validate(item)
            fixed=candidate.model_dump(exclude={"latest_inventory","latest_inventory_received_at","latest_inventory_observed_at"})
            if sid in prior_fields and fixed!=prior_fields[sid]:
                self.base_identity_block.add(sid);rejections[sid]="base_identity_input_changed_within_hour";continue
            result.append(item)
        payload={"capture_complete":True,"source_capture_id":latest["capture_id"],"base_at":base.isoformat(),
                 "materialized_at":at.isoformat(),"stations":result}
        if map_stock:
            payload["source_capture_id"] = "official-map:" + map_stock["sha256"]
        accepted=self.service.ingest(Snapshot.model_validate(payload))
        self.state.update(latest_inventory_source=map_stock["source"] if map_stock else "seoul_bikeList",
                          latest_inventory_received_at=map_stock["received_at"] if map_stock else latest["completed_at"])
        state_kind="ready" if accepted["qualified_stations"] else "warming_until_next_valid_hour"
        self.state.update(status=state_kind,base_at=base.isoformat(),next_hour_at=(base+timedelta(hours=1)).isoformat(),
            latest_capture_id=latest["capture_id"],base_capture_id=base_capture["capture_id"] if base_capture else None,
            base_capture_completed_at=base_capture["completed_at"] if base_capture else None,
            latest_capture_completed_at=latest["completed_at"],snapshot_rows=len(result),
            qualified_stations=accepted["qualified_stations"],predictions=accepted["qualified_stations"]*3,
            snapshot_exclusions=len(rejections),last_materialized_at=at.isoformat())
        write(self.work/"latest_model_snapshot.json",payload)

    def state_copy(self):
        with self.lock:return copy.deepcopy(self.state)

