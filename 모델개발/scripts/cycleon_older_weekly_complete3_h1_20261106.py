"""Candidate-only h1 features for the older same-weekday depletion profile."""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path
import sys
import unicodedata

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

from cycleon.common import ROOT, digest, hour_base, instant
from cycleon.spatial_data import catalogue_records
from scripts.cycleon_candidate_history_transform_20261104 import build_features
from scripts.cycleon_target_hour_profile_h1_20261103 import PROFILE_COLUMNS, TargetHourProfileRows


HISTORY_SLOTS = 672
OFFSETS = (335, 503, 671)  # h1 target hour minus 2, 3, and 4 weeks
EXTRA_COLUMNS = ["target_same_weekday_old3_zero_rate", "target_same_weekday_old3_known_count"]
COLUMNS = PROFILE_COLUMNS + EXTRA_COLUMNS
DATA = ROOT / "artifacts/cycleon_service_v1/data"
SNAPSHOTS = DATA / "station_coordinate_snapshots.json"
INVENTORY_META = DATA / "inventory_development.json"
IDENTITY_POLICY = "consecutive available official snapshots with equal normalized name and exact coordinates"


def read_pinned_json(path: Path, expected):
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != expected:
        raise ValueError(f"Source digest mismatch: {path}")
    return json.loads(raw.decode("utf-8-sig"))


def archive_time_contract(protocol):
    data = protocol["data"]
    meta = read_pinned_json(INVENTORY_META, data["inventory_metadata_sha256"])
    manifest = read_pinned_json(SNAPSHOTS, data["station_snapshot_manifest_sha256"])
    previous = data["archive_time_contract_reference"]
    witness = read_pinned_json(ROOT.parent / previous["path"], previous["sha256"])["source_hashes"]
    if (witness["inventory"]["sha256"] != data["inventory_sha256"]
            or witness["inventory_metadata"]["sha256"] != data["inventory_metadata_sha256"]
            or witness["station_snapshots"]["sha256"] != data["station_snapshot_manifest_sha256"]):
        raise ValueError("Archive timing pins differ from the prior qualification")
    first, last = (instant(meta[k]) for k in ("first_hour_kst", "last_hour_kst"))
    if (meta["sha256"] != data["inventory_sha256"] or hour_base(first) != first or hour_base(last) != last
            or last != first + timedelta(hours=meta["shape"][0] - 1)
            or meta["last_hour_kst"] != "2025-06-30T23:00:00+09:00"):
        raise ValueError("Unexpected preserved development time axis")
    return meta, manifest


def validate_hourly_axis(slot_hours, base):
    base = instant(base)
    hours = tuple(instant(value) for value in slot_hours)
    if hour_base(base) != base or len(hours) != HISTORY_SLOTS or hours[-1] != base:
        raise ValueError("Expected 672 timezone-aware hourly slots ending exactly at base")
    if any(later - earlier != timedelta(hours=1) for earlier, later in zip(hours, hours[1:])):
        raise ValueError("Hourly slots must be strictly ascending without gaps")
    return hours, base


def catalogue_identity(path: Path):
    entries = {}
    conflicting = set()
    for row in catalogue_records(path):
        if len(row) < 6:
            continue
        try:
            code = int(row[0])
        except (TypeError, ValueError, OverflowError):
            continue
        try:
            lat, lon = float(row[4]), float(row[5])
        except (TypeError, ValueError, OverflowError):
            conflicting.add(code)
            continue
        name = " ".join(unicodedata.normalize("NFC", row[1]).split()) if isinstance(row[1], str) else ""
        if not name or not 37 <= lat <= 38 or not 126 <= lon <= 128:
            conflicting.add(code)
            continue
        identity = (name, lat, lon)
        if code in entries and entries[code] != identity:
            conflicting.add(code)
        entries[code] = identity
    return {code: value for code, value in entries.items() if code not in conflicting}


class ArchiveIdentity:
    """Use only official snapshots effective at each hour, with gaps breaking continuity."""

    def __init__(self, first_hour, hour_count, station_ids, snapshot_records):
        records = snapshot_records
        first = datetime.fromisoformat(first_hour)
        offsets = []
        station_ids = [int(code) for code in station_ids]
        self.epochs = np.zeros((len(records), len(station_ids)), dtype=np.uint16)
        previous = [None] * len(station_ids)
        for i, item in enumerate(records):
            path = ROOT / item["path"]
            if digest(path) != item["sha256"]:
                raise ValueError(f"Historical catalogue digest mismatch: {path}")
            at = datetime.fromisoformat(item["available_after_kst"])
            hour, remainder = divmod((at - first).total_seconds(), 3600)
            if remainder or (offsets and hour <= offsets[-1]):
                raise ValueError("Invalid catalogue availability order")
            offsets.append(int(hour))
            catalogue = catalogue_identity(path)
            current = [catalogue.get(code) for code in station_ids]
            for j, value in enumerate(current):
                if value is not None:
                    self.epochs[i, j] = self.epochs[i - 1, j] if i and value == previous[j] else i + 1
            previous = current
        self.hour_catalogue = np.searchsorted(offsets, np.arange(hour_count), side="right") - 1

    def at(self, hour, station):
        valid = (hour >= 0) & (hour < len(self.hour_catalogue))
        index = self.hour_catalogue[np.clip(hour, 0, len(self.hour_catalogue) - 1)]
        return np.where(valid & (index >= 0), self.epochs[np.maximum(index, 0), station], 0)


def complete3(values, same_identity):
    values = np.asarray(values, dtype=np.float32)
    same_identity = np.asarray(same_identity, dtype=bool)
    if values.ndim != 2 or values.shape[0] != len(OFFSETS) or same_identity.shape != values.shape:
        raise ValueError("Expected three aligned older observations and identity checks")
    known = same_identity & np.isfinite(values) & (values >= 0)
    count = known.sum(axis=0, dtype=np.uint8)
    zero_count = (known & (values == 0)).sum(axis=0, dtype=np.uint8)
    result = np.full((values.shape[1], 2), np.nan, dtype=np.float32)
    full = count == len(OFFSETS)
    result[full, 0] = zero_count[full].astype(np.float32) / np.float32(len(OFFSETS))
    result[:, 1] = count
    return result


class OlderWeeklyComplete3Rows(TargetHourProfileRows):
    """Preserve h1 row order and append only two canonical float32 features."""

    def __init__(self, split, identity):
        super().__init__(split, "h1")
        self.columns = COLUMNS
        self.group = self.cache_key = "F_targetlag_profile_oldweekly_complete3_h1"
        self.identity = identity
        if (len(identity.hour_catalogue), identity.epochs.shape[1]) != self.quantity.shape:
            self.close()
            raise ValueError("Archive identity axes do not match the preserved inventory")

    def feature_batch(self, selection, *, dtype=np.float64, out=None):
        base, _ = self.row_metadata(selection)
        hours, stations = np.divmod(base, self.nstation)
        historical = hours[None, :] - np.asarray(OFFSETS)[:, None]
        versions = self.identity.at(hours, stations)
        prior_versions = self.identity.at(historical, stations)
        valid = (versions > 0) & (prior_versions == versions)
        past = self.quantity[np.maximum(historical, 0), stations]
        extra = complete3(past, valid)
        matrix = np.empty((len(base), len(COLUMNS)), dtype=dtype) if out is None else out
        if matrix.shape != (len(base), len(COLUMNS)) or matrix.dtype != np.dtype(dtype):
            raise ValueError("Older-week profile output buffer shape/dtype mismatch")
        matrix[:, :len(PROFILE_COLUMNS)] = super().feature_batch(selection, dtype=dtype)
        matrix[:, len(PROFILE_COLUMNS):] = extra
        return matrix


def _features_from_hourly_matrix(history, effective_identity, base, station_codes, neighbors, external=None):
    """Pure kernel. Callers must first enforce the appropriate timing contract."""
    values = np.asarray(history, dtype=np.float32)
    identity = np.asarray(effective_identity)
    if values.ndim != 2 or values.shape[0] != HISTORY_SLOTS or values.shape[1] == 0:
        raise ValueError("Expected 672 hourly slots ending at the h1 base time")
    if identity.shape != values.shape or identity.dtype.kind not in "iu" or np.any(identity < 0):
        raise ValueError("Expected aligned, nonnegative integer station identity epochs")
    positions = HISTORY_SLOTS - 1 - np.asarray(OFFSETS)
    same = (identity[-1] > 0) & (identity[positions] == identity[-1])
    extra = complete3(values[positions], same)
    p51 = build_features(values[-169:], base, station_codes, 1, "profile51", neighbors, external)
    return np.column_stack((p51, extra))


def archive_features(history, effective_identity, slot_hours, base, station_codes, neighbors, external=None):
    """Observed-hour archive replay; no claim of recorded historical receipt times."""
    _, base = validate_hourly_axis(slot_hours, base)
    return _features_from_hourly_matrix(history, effective_identity, base, station_codes, neighbors, external)
