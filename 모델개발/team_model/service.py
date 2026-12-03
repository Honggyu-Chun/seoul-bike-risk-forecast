"""Authenticated team reference service; no collector or background training."""
from __future__ import annotations
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
import math
import secrets
from threading import Lock
from types import MappingProxyType
from zoneinfo import ZoneInfo
from typing import Literal
import numpy as np
from fastapi import FastAPI, Depends, HTTPException
from fastapi.security import HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, field_validator, model_validator
from .runtime import Runtime
from .final_inputs import FinalInputs, calculate
KST = ZoneInfo('Asia/Seoul')

def instant(x):
    if isinstance(x, str): x = datetime.fromisoformat(x.replace('Z', '+00:00'))
    if x.tzinfo is None or x.utcoffset() is None: raise ValueError('Explicit timezone required')
    return x.astimezone(timezone.utc)
def hour(at): return instant(at).astimezone(KST).replace(minute=0, second=0, microsecond=0).astimezone(timezone.utc)
def stamp(at): return instant(at).isoformat()
def distance(a,b,c,d):
    a,c,db,dd=map(math.radians,(a,c,c-a,d-b))
    z=math.sin(db/2)**2+math.cos(a)*math.cos(c)*math.sin(dd/2)**2
    return 6371008.8*2*math.asin(math.sqrt(min(1,max(0,z))))
class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
class StationInput(Strict):
    model_config = ConfigDict(frozen=True)
    station_id: str = Field(min_length=1,max_length=80)
    model_station_code: StrictInt = Field(gt=0)
    name: str = Field(min_length=1,max_length=200)
    latitude: float = Field(ge=33,le=39)
    longitude: float = Field(ge=124,le=132)
    identity_verified: StrictBool
    identity_verified_at: datetime
    identity_evidence: str = Field(min_length=1,max_length=1000)
    identity_revision: str = Field(min_length=1,max_length=100)
    inventory_at_base: StrictInt | None = Field(ge=0)
    base_inventory_received_at: datetime | None
    latest_inventory: StrictInt | None = Field(ge=0)
    latest_inventory_received_at: datetime | None
    latest_inventory_observed_at: datetime | None = None
    @field_validator('identity_verified_at','base_inventory_received_at','latest_inventory_received_at','latest_inventory_observed_at')
    @classmethod
    def zoned(cls,x): return None if x is None else instant(x)
    @model_validator(mode='after')
    def paired(self):
        if (self.inventory_at_base is None)!=(self.base_inventory_received_at is None):
            raise ValueError('Base value and received_at must be supplied together')
        if (self.latest_inventory is None)!=(self.latest_inventory_received_at is None):
            raise ValueError('Latest value and received_at must be supplied together')
        return self
class Snapshot(Strict):
    final_inputs: FinalInputs | None = None
    capture_complete: Literal[True]
    source_capture_id: str = Field(min_length=1,max_length=200)
    base_at: datetime
    materialized_at: datetime
    stations: list[StationInput] = Field(max_length=5000)
    @field_validator('base_at','materialized_at')
    @classmethod
    def zoned(cls,x): return instant(x)
    @model_validator(mode='after')
    def cutoff(self):
        if self.base_at != hour(self.base_at): raise ValueError('base_at must be an exact KST hour')
        if self.materialized_at < self.base_at: raise ValueError('materialized_at precedes base_at')
        ids=[s.station_id for s in self.stations];codes=[s.model_station_code for s in self.stations]
        if self.final_inputs is not None:
            self.final_inputs.validate_at(self.base_at,set(ids))
        if len(ids)!=len(set(ids)) or len(codes)!=len(set(codes)):
            raise ValueError('Duplicate station identity or historical model code')
        for s in self.stations:
            if s.base_inventory_received_at and s.base_inventory_received_at > self.base_at:
                raise ValueError('Future receipt cannot be a base-hour input')
            if s.latest_inventory_received_at and s.latest_inventory_received_at > self.materialized_at:
                raise ValueError('Latest receipt is after snapshot materialization')
            if s.latest_inventory_observed_at and (not s.latest_inventory_received_at or s.latest_inventory_observed_at > s.latest_inventory_received_at):
                raise ValueError('Observation is after receipt')
            if s.identity_verified and s.identity_verified_at > self.base_at:
                raise ValueError('Identity was not known by base_at')
        return self
class PredictionRequest(Strict):
    station_ids: list[str] = Field(min_length=1,max_length=500)
    horizons_hours: list[Literal[1,2,3]] = Field(default_factory=lambda:[1,2,3],min_length=1,max_length=3)
    @field_validator('station_ids')
    @classmethod
    def station_lengths(cls,x):
        if any(not 1 <= len(s) <=80 for s in x):raise ValueError('Invalid station ID length')
        return x
    @field_validator('horizons_hours',mode='before')
    @classmethod
    def strict_horizon(cls,x):
        if not isinstance(x,list) or any(type(v) is not int for v in x):raise ValueError('Integer horizons required')
        return x
class RecommendationRequest(Strict):
    latitude: float=Field(ge=33,le=39)
    longitude: float=Field(ge=124,le=132)
    horizon_hours: Literal[1,2,3]
    radius_m: float=Field(default=500,gt=0,le=1500)
    @field_validator('horizon_hours',mode='before')
    @classmethod
    def strict_horizon(cls,x):
        if type(x) is not int:raise ValueError('Integer horizon required')
        return x
class Prediction(Strict):
    station_id:str
    horizon_hours:Literal[1,2,3]
    target_at:datetime
    risk_probability:float | None=Field(ge=0,le=1)
    available_probability:float | None=Field(ge=0,le=1)
    is_risk:bool | None
    model_id:str | None
    reason:str | None
    input_group:str | None
    latest_inventory:int | None
    latest_inventory_received_at:datetime | None
    latest_inventory_age_seconds:float | None
    latest_inventory_observed_at:datetime | None
class PredictionResponse(Strict):
    base_at:datetime
    requested_at:datetime
    items:list[Prediction]
class RankedPrediction(Prediction):
    name:str
    latitude:float
    longitude:float
    distance_m:float
    score:float
class RecommendationResponse(Strict):
    base_at:datetime
    requested_at:datetime
    horizon_hours:Literal[1,2,3]
    radius_m:float
    distance_type:Literal['straight_line']='straight_line'
    automatic_radius_expansion:Literal[False]=False
    recommended:RankedPrediction | None
    alternatives:list[RankedPrediction]=Field(max_length=2)
    abstained:bool
    reason:str | None
    nearby_count:int
    eligible_count:int

class ServiceData(Strict):
    model_route:Literal['C_only','weather_primary_with_C_fallback']='C_only'
    real_model_loaded:Literal[True]=True
    primary_weather_routes_enabled:bool=False
    whole_service_approved:Literal[False]=False
    station_count:int
    primary_prediction_count:int=0
class ServiceStatus(Strict):
    service:Literal['CycleOn']='CycleOn'
    status:Literal['ready','not_ready']
    server_at:datetime
    base_at:datetime
    supported_targets:list[datetime]
    model_bundle_id:str
    model_stage:Literal['team_C_reference_requires_live_acceptance','weather_primary_live']
    last_precompute_at:datetime | None
    precompute_error:str | None
    latest_inventory_age_limit_seconds:Literal[300]=300
    time_policy:str
    data:ServiceData
class SnapshotAccepted(Strict):
    status:Literal['accepted']='accepted'
    base_at:datetime
    stations:int
    qualified_stations:int
    model_route:Literal['C_only','weather_primary_with_C_fallback']='C_only'
    real_model_loaded:Literal[True]=True
    primary_weather_routes_enabled:bool=False

@dataclass(frozen=True)
class PublishedState:
    base_at: datetime | None = None
    materialized_at: datetime | None = None
    stations: Mapping[str, StationInput] = field(default_factory=lambda: MappingProxyType({}))
    predictions: Mapping[tuple[str, int], tuple[float, bool, str, str]] = field(
        default_factory=lambda: MappingProxyType({})
    )
    reasons: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))
    primary_count: int = 0
    final_inputs: FinalInputs | None = field(default=None, repr=False)
    weather_loaded_base: datetime | None = None
    weather_error: str | None = None
    last_precompute_at: str | None = None


class Service:
    def __init__(self, runtime, clock=lambda: datetime.now(timezone.utc), weather_directory=None):
        from .weather_predictions import WeatherPredictions
        self.weather = WeatherPredictions(weather_directory, runtime.routes) if weather_directory is not None else None
        self.runtime, self.clock = runtime, clock
        # One ingest owns the weather cache and inference. Readers only take the publication lock.
        self._writer_lock = Lock()
        self._publication_lock = Lock()
        self._published = PublishedState()

    def read_published(self):
        with self._publication_lock:
            return self._published

    def _read_for_request(self):
        with self._publication_lock:
            return self._published, instant(self.clock())

    def ingest(self, data):
        with self._writer_lock:
            previous, now = self._read_for_request()
            request_base = hour(now)
            if data.materialized_at > now or data.base_at > request_base:
                raise ValueError('Snapshot is in the future')
            if previous.materialized_at is not None and (
                data.materialized_at <= previous.materialized_at or data.base_at < previous.base_at
            ):
                raise ValueError('Snapshot rollback or non-increasing materialization')
            if data.base_at < request_base:
                raise ValueError('Snapshot base is earlier than the current hour')

            stations = {station.station_id: station for station in data.stations}
            same_hour = data.base_at == previous.base_at
            if same_hour:
                if data.final_inputs != previous.final_inputs:
                    raise ValueError('Final inputs changed within the same base hour')
                if data.final_inputs is not None and stations.keys() != previous.stations.keys():
                    raise ValueError('Station catalogue changed within the same forecast hour')
                latest_fields = {'latest_inventory', 'latest_inventory_received_at', 'latest_inventory_observed_at'}
                for sid in stations.keys() & previous.stations.keys():
                    if stations[sid].model_dump(exclude=latest_fields) != previous.stations[sid].model_dump(exclude=latest_fields):
                        raise ValueError('Base-hour input changed after first materialization')

            if same_hour and data.final_inputs is not None:
                # The public snapshot path retains its frozen model inputs and predictions.
                candidate = replace(previous, materialized_at=data.materialized_at, stations=MappingProxyType(stations))
            else:
                candidate = self._prepare(data, stations, now)
            with self._publication_lock:
                if hour(self.clock()) != request_base:
                    raise ValueError('Snapshot preparation crossed the current hour')
                self._published = candidate

            return {'status': 'accepted', 'base_at': stamp(data.base_at), 'stations': len(stations),
                    'qualified_stations': len(stations) - len(candidate.reasons), 'model_route': self.route(candidate),
                    'real_model_loaded': True, 'primary_weather_routes_enabled': bool(candidate.primary_count)}

    def _prepare(self, data, stations, now):
        eligible = []
        reasons = {}
        predictions = {}
        for station in stations.values():
            if not station.identity_verified:
                reasons[station.station_id] = 'station_identity_not_verified_for_model'
            elif station.model_station_code not in self.runtime.allowed_codes:
                reasons[station.station_id] = 'historical_model_code_unknown'
            elif station.inventory_at_base is None:
                reasons[station.station_id] = 'base_inventory_unavailable'
            elif (data.base_at - station.base_inventory_received_at).total_seconds() >= 300:
                reasons[station.station_id] = 'base_inventory_stale'
            else:
                eligible.append(station)

        local = data.base_at.astimezone(KST)
        weather_rows = self.weather.load(data.base_at, now) if self.weather else {}
        primary_count = 0
        for h in (1, 2, 3):
            if not eligible:
                break
            matrix = np.asarray([
                [s.model_station_code, s.inventory_at_base, np.log1p(np.float32(s.inventory_at_base)),
                 local.hour, local.weekday(), local.month, int(local.weekday() >= 5), h]
                for s in eligible
            ], np.float32)
            probabilities, threshold = self.runtime.predict_c(matrix, h)
            for station, risk in zip(eligible, probabilities):
                key = station.station_id, h
                entry = weather_rows.get(key)
                if entry and entry[0] == station.identity_revision and entry[1] == station.inventory_at_base and entry[2] == 0:
                    predictions[key] = entry[3:]
                    primary_count += 1
                else:
                    predictions[key] = float(risk), bool(risk >= threshold), f'C_h{h}', 'C'

        if data.final_inputs is not None:
            if self.weather is not None:
                raise ValueError('Select a single primary input source')
            primary = calculate(self.runtime, data, {station.station_id for station in eligible})
            predictions.update(primary)
            primary_count = len(primary)

        return PublishedState(
            base_at=data.base_at,
            materialized_at=data.materialized_at,
            stations=MappingProxyType(stations),
            predictions=MappingProxyType(predictions),
            reasons=MappingProxyType(reasons),
            primary_count=primary_count,
            final_inputs=data.final_inputs.model_copy(deep=True) if data.final_inputs is not None else None,
            weather_loaded_base=self.weather.base if self.weather else None,
            weather_error=self.weather.error if self.weather else None,
            last_precompute_at=stamp(now),
        )
    def route(self, state):
        return 'weather_primary_with_C_fallback' if self.weather or state.final_inputs is not None else 'C_only'

    def _prediction(self, state, sid, h, base, now):
        station = state.stations.get(sid)
        ready = state.base_at == base
        risk, flag, model, group = state.predictions.get((sid, h), (None,) * 4) if ready else (None,) * 4
        reason = None
        if risk is None:
            reason = state.reasons.get(sid, 'station_unknown_or_ineligible') if ready else 'base_not_precomputed'
        received = station.latest_inventory_received_at if station else None
        observed = station.latest_inventory_observed_at if station else None
        return {
            'station_id': sid, 'horizon_hours': h, 'target_at': stamp(base + timedelta(hours=h)),
            'risk_probability': risk, 'available_probability': None if risk is None else 1 - risk,
            'is_risk': flag, 'model_id': model, 'reason': reason, 'input_group': group,
            'latest_inventory': station.latest_inventory if station else None,
            'latest_inventory_received_at': stamp(received) if received else None,
            'latest_inventory_age_seconds': (now - received).total_seconds() if received else None,
            'latest_inventory_observed_at': stamp(observed) if observed else None,
        }

    def predict(self, station_ids, horizons):
        state, now = self._read_for_request()
        base = hour(now)
        return {'base_at': stamp(base), 'requested_at': stamp(now),
                'items': [self._prediction(state, sid, h, base, now)
                          for sid in dict.fromkeys(station_ids) for h in dict.fromkeys(horizons)]}

    def _status(self, state, now):
        base = hour(now)
        ready = state.base_at == base and bool(state.predictions)
        return {'service': 'CycleOn', 'status': 'ready' if ready else 'not_ready', 'server_at': stamp(now), 'base_at': stamp(base),
                'supported_targets': [stamp(base + timedelta(hours=h)) for h in (1, 2, 3)],
                'model_bundle_id': self.runtime.manifest['id'],
                'model_stage': 'weather_primary_live' if self.route(state) != 'C_only' else 'team_C_reference_requires_live_acceptance',
                'last_precompute_at': state.last_precompute_at, 'precompute_error': state.weather_error if ready else None,
                'latest_inventory_age_limit_seconds': 300, 'time_policy': 'latest_exact_hour_base; latest_inventory_separate',
                'data': {'model_route': self.route(state), 'real_model_loaded': True,
                         'primary_weather_routes_enabled': bool(ready and state.primary_count),
                         'primary_prediction_count': state.primary_count if ready else 0,
                         'whole_service_approved': False, 'station_count': len(state.stations)}}

    def status(self):
        return self._status(*self._read_for_request())

    def recommend(self, request):
        state, now = self._read_for_request()
        base = hour(now)
        nearby_count = 0
        eligible = []
        for station in state.stations.values():
            d = distance(request.latitude, request.longitude, station.latitude, station.longitude)
            if d > request.radius_m:
                continue
            nearby_count += 1
            item = self._prediction(state, station.station_id, request.horizon_hours, base, now)
            age = item['latest_inventory_age_seconds']
            if (not station.identity_verified or item['risk_probability'] is None or item['latest_inventory'] is None
                    or item['latest_inventory'] <= 0 or age is None or not 0 <= age < 300):
                continue
            eligible.append({**item, 'name': station.name, 'latitude': station.latitude, 'longitude': station.longitude,
                             'distance_m': d, 'score': item['risk_probability'] + .05 * d / request.radius_m})
        eligible.sort(key=lambda item: (item['score'], item['distance_m'], item['station_id']))
        return {'base_at': stamp(base), 'requested_at': stamp(now),
                'horizon_hours': request.horizon_hours, 'radius_m': request.radius_m,
                'distance_type': 'straight_line', 'automatic_radius_expansion': False,
                'recommended': eligible[0] if eligible else None, 'alternatives': eligible[1:3],
                'abstained': not bool(eligible),
                'reason': None if eligible else 'no_station_within_radius' if not nearby_count else 'no_fresh_positive_eligible_prediction',
                'nearby_count': nearby_count, 'eligible_count': len(eligible)}


def create_app(token,runtime=None,clock=lambda:datetime.now(timezone.utc),weather_directory=None):
    if not token or len(token)<32:raise ValueError('Set CYCLEON_SERVICE_TOKEN to at least 32 characters')
    runtime=runtime or Runtime();service=Service(runtime,clock,weather_directory)
    bearer=HTTPBearer(auto_error=False)
    def auth(credentials=Depends(bearer)):
        if not credentials or not secrets.compare_digest(credentials.credentials,token):raise HTTPException(401,'service_authentication_required')
    app=FastAPI(title='CycleOn station probability service',version='1.0.0',dependencies=[Depends(auth)])
    app.state.service=service
    @app.get('/v1/status',response_model=ServiceStatus)
    def status():return service.status()
    @app.post('/v1/predictions',response_model=PredictionResponse)
    def predictions(request:PredictionRequest):return service.predict(request.station_ids,request.horizons_hours)
    @app.post('/v1/recommendations',response_model=RecommendationResponse)
    def recommendations(request:RecommendationRequest):return service.recommend(request)
    @app.post('/internal/ai-data/v1/snapshot',response_model=SnapshotAccepted)
    def snapshot(request:Snapshot):
        try:return service.ingest(request)
        except ValueError as e:raise HTTPException(422,str(e)) from None
    return app
