"""Fingerprints for new experiment caches.

Legacy artifacts intentionally keep their historical cache behavior. New
artifact roots opt into this contract so input data, row order, feature schema,
code, and bin parameters cannot silently reuse a stale cache.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .common import ROOT, canonical, digest


CACHE_CONTRACT_VERSION = "fingerprint_v1"
_VERIFIED_SOURCE_DIGESTS = {}


def _path_string(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(ROOT.resolve())).replace("\\", "/")
    except ValueError:
        return str(path.resolve()).replace("\\", "/")


def source_descriptor(path: Path) -> dict:
    """Return a source descriptor after verifying the bytes once per file identity.

    A sidecar hash is evidence, not a substitute for hashing the source.  The
    first encounter computes the actual digest and checks any sidecar; later
    calls reuse that verified digest while size/mtime/ctime and sidecar stats
    remain unchanged.
    """
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(path)
    audit = path.with_suffix(".json")
    stat = path.stat()
    audit_stat = audit.stat() if audit.exists() else None
    key = (str(path.resolve()), stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns,
           (audit_stat.st_size, audit_stat.st_mtime_ns, audit_stat.st_ctime_ns) if audit_stat else None)
    audit_sha = None
    if audit.exists():
        try:
            value = json.loads(audit.read_text(encoding="utf-8"))
            audit_sha = value.get("sha256")
        except (OSError, json.JSONDecodeError):
            audit_sha = None
    verified = _VERIFIED_SOURCE_DIGESTS.get(key)
    if verified is None:
        actual_sha = digest(path)
        if audit_sha and audit_sha != actual_sha:
            raise ValueError(f"Protected source hash mismatch: {path}")
        verified = (actual_sha, bool(audit_sha))
        _VERIFIED_SOURCE_DIGESTS[key] = verified
    return {
        "path": _path_string(path),
        "bytes": stat.st_size,
        "sha256": verified[0],
        "hash_basis": "file_verified_against_sidecar" if verified[1] else "file",
    }


def rows_fingerprint(rows, *, categorical_columns=(), quantization=None, feature_types=None) -> dict:
    """Fingerprint the source arrays and row ordering used by a Rows object."""
    sources = [
        ("matrix", rows.matrix_path),
        ("quantity", rows.quantity_path),
        *[(f"row_index_{i}", path) for i, path in enumerate(rows.index_paths)],
    ]
    if getattr(rows, "layout_path", None) is not None:
        sources.append(("input_layout", rows.layout_path))
    payload = {
        "contract_version": CACHE_CONTRACT_VERSION,
        "group": rows.group,
        "split": rows.split,
        "architecture": rows.architecture,
        "cache_key": getattr(rows, "cache_key", rows.group),
        "columns": list(rows.columns),
        "categorical_columns": list(categorical_columns or []),
        "feature_types": list(feature_types) if feature_types is not None else None,
        "quantization": quantization or {},
        "sources": [dict(role=role, **source_descriptor(path)) for role, path in sources],
        "input_contract_evidence": getattr(rows, "input_contract_evidence", None),
        "code": {
            "features_sha256": digest(ROOT / "cycleon/features.py"),
            "training_sha256": digest(ROOT / "cycleon/training.py"),
        },
    }
    encoded = canonical(payload).encode("utf-8")
    return {"sha256": hashlib.sha256(encoded).hexdigest(), "payload": payload}


def cache_manifest(*, kind: str, rows: int, features: list[str], source_fingerprint: dict,
                   params: dict | None = None, file_sha256: str | None = None) -> dict:
    return {
        "cache_contract_version": CACHE_CONTRACT_VERSION,
        "kind": kind,
        "rows": int(rows),
        "features": list(features),
        "source_fingerprint": source_fingerprint,
        "params": params or {},
        "sha256": file_sha256,
    }


def validate_manifest(path: Path, manifest: dict, expected: dict) -> None:
    """Reject a stale or tampered cache before it is loaded."""
    for key in ("cache_contract_version", "kind", "rows", "features", "source_fingerprint", "params"):
        if manifest.get(key) != expected.get(key):
            raise ValueError(f"Cache manifest mismatch: {key}")
    recorded = manifest.get("sha256")
    if not recorded or digest(path) != recorded:
        raise ValueError("Cache file digest mismatch")
