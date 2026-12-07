"""Disk-backed spatial features from the latest publicly listed snapshot.

Listing dates only provide a conditional publication bound, not proven original
bytes at that date or precise station movement dates. All inventory rows remain.
"""
from __future__ import annotations

from bisect import bisect_right
import calendar
import csv
from datetime import datetime, timedelta
import io
import json
import re

import numpy as np
from scipy.sparse import csr_matrix

from .common import KST, ROOT, digest, now, save_json, stamp
from .features import COLUMNS_T, COLUMNS_S, kernel, neighborhoods
from .research_data import OUT, DATA


def catalogue_records(path):
    if path.suffix == '.csv':
        try:
            text = path.read_bytes().decode('utf-8-sig')
        except UnicodeError:
            text = path.read_bytes().decode('cp949')
        rows = csv.reader(io.StringIO(text))
        yield from rows
    else:
        import openpyxl
        book = openpyxl.load_workbook(path, read_only=True, data_only=True)
        try:
            yield from book.worksheets[0].iter_rows(values_only=True)
        finally:
            book.close()


def read_catalogue(path):
    coordinates, bad, rows_seen = {}, set(), 0
    installed_dates = []
    for row in catalogue_records(path):
        rows_seen += 1
        if len(row) < 6:
            continue
        try:
            code, lat, lon = int(row[0]), float(row[4]), float(row[5])
        except (ValueError, TypeError):
            continue
        if not isinstance(row[1], str) or not row[1].strip() or not 37 <= lat <= 38 or not 126 <= lon <= 128:
            bad.add(code); continue
        if len(row) > 6:
            installed = row[6]
            if isinstance(installed, datetime):
                installed_dates.append(installed.date())
            elif isinstance(installed, str):
                try:
                    installed_dates.append(datetime.strptime(installed.strip().split()[0], '%Y-%m-%d').date())
                except (ValueError, IndexError):
                    pass
        value = (lat, lon)
        if code in coordinates and coordinates[code] != value:
            bad.add(code)
        else:
            coordinates[code] = value
    for code in bad:
        coordinates.pop(code, None)
    return coordinates, {'source_rows_including_headers': rows_seen, 'valid_unique_coordinates': len(coordinates),
                         'invalid_or_conflicting_numeric_codes': sorted(bad),
                         'installation_dates_parsed': len(installed_dates),
                         'maximum_installation_date': max(installed_dates).isoformat() if installed_dates else None}


def snapshot_registry():
    listing = ROOT / 'data/raw/pages/stations.body'
    html = listing.read_text(encoding='utf-8')
    snapshots = []
    for block in re.findall(r'<tr id="fileTr_\d+">(.*?)</tr>', html, re.S):
        match = re.search(r'<span title="([^"]+)" onclick="javascript:downloadFile\(\'(\d+)\'\)', block)
        published = re.search(r'<td>(20\d\d\.\d\d\.\d\d\.)</td>', block)
        if not match or not published or not 14 <= int(match[2]) <= 21:
            continue
        seq = int(match[2])
        extension = '.csv' if match[1].endswith('.csv') else '.xlsx'
        path = ROOT / ('data/raw/stations_202412.xlsx' if seq == 21 else f'data/raw/cycleon_station_history/stations_seq{seq}{extension}')
        if not path.exists():
            raise ValueError('Historical station snapshot is missing')
        coords, audit = read_catalogue(path)
        vintage = re.search(r'\((\d{2})\.(\d{1,2})', match[1])
        if not vintage:
            raise ValueError('Snapshot filename has no declared vintage')
        year, month = 2000 + int(vintage[1]), int(vintage[2])
        cutoff = datetime(year, month, calendar.monthrange(year, month)[1]).date()
        if audit['maximum_installation_date'] and audit['maximum_installation_date'] > cutoff.isoformat():
            raise ValueError('Station snapshot contains installations after its declared vintage')
        # Date-only listing: use the NEXT local midnight as an upper bound,
        # rather than claiming a made-up time of original publication/receipt.
        available = datetime.strptime(published[1], '%Y.%m.%d.').replace(tzinfo=KST) + timedelta(days=1)
        snapshots.append({'seq': seq, 'name': match[1], 'path': str(path.relative_to(ROOT)), 'sha256': digest(path),
            'listing_published_date_kst': published[1], 'available_after_kst': available.isoformat(),
            'coordinates': coords, 'audit': audit})
    if len(snapshots) != 8:
        raise ValueError('Expected eight development station snapshots')
    snapshots.sort(key=lambda x: x['available_after_kst'])
    save_json(DATA / 'station_coordinate_snapshots.json', {'at': stamp(now()),
        'listing_sha256': digest(listing), 'snapshots': [{k: v for k, v in s.items() if k != 'coordinates'} for s in snapshots],
        'basis': 'conditional_latest_listing_publication_snapshot_carried_forward_no_current_coordinate_backfill',
        'original_past_bytes_and_exact_movement_dates_verified': False, 'H2_inventory_labels_opened': False})
    return snapshots


def choose_snapshot(snapshots, at):
    return bisect_right([datetime.fromisoformat(s['available_after_kst']) for s in snapshots], at) - 1


def graph(indices, n):
    rows = np.repeat(np.arange(n), [len(a) for a in indices])
    columns = np.concatenate(indices) if len(rows) else np.array([], int)
    return csr_matrix((np.ones(len(rows), np.float32), (rows, columns)), shape=(n, n))


def spatial_chunk(quantity, first, stop, neighbors):
    """Batch adapter mathematically equivalent to the shared spatial kernel."""
    q = np.asarray(quantity[first:stop], np.float32)
    output = {}
    for prefix, indices in zip(('near5', 'radius500'), neighbors):
        adjacency = graph(indices, q.shape[1])
        def means(values):
            known = np.isfinite(values)
            counts = (adjacency @ known.astype(np.float32).T).T
            sums = (adjacency @ np.where(known, values, 0).T).T
            return np.divide(sums, counts, out=np.full_like(sums, np.nan), where=counts > 0), counts
        mean, count = means(q)
        zeros = (adjacency @ (q == 0).astype(np.float32).T).T
        output[prefix + '_inventory_mean'], output[prefix + '_known'] = mean, count
        output[prefix + '_zero_rate'] = np.divide(zeros, count, out=np.full_like(count, np.nan), where=count > 0)
        for h in (1, 3, 24):
            lag = np.full_like(q, np.nan)
            start = max(first, h)
            if start < stop:
                lag[start-first:] = quantity[start-h:stop-h]
            mean, count = means(q-lag)
            output[f'{prefix}_delta_{h}_mean'], output[f'{prefix}_delta_{h}_known'] = mean, count
    return np.stack([output[column] for column in COLUMNS_S[len(COLUMNS_T):]], axis=-1)


def prepare_spatial():
    final, metadata = DATA / 'features_S.npy', DATA / 'features_S.json'
    if final.exists() and metadata.exists():
        if digest(final) != json.loads(metadata.read_text(encoding='utf-8'))['sha256']:
            raise ValueError('Spatial feature hash changed')
        return
    snapshots = snapshot_registry()
    ids = json.loads((DATA / 'station_registry.json').read_text(encoding='utf-8'))['station_ids']
    q = np.load(DATA / 'inventory_development.npy', mmap_mode='r')
    temporal = np.load(DATA / 'features_T.npy', mmap_mode='r')
    partial = final.with_suffix('.partial.npy')
    result = np.lib.format.open_memmap(partial, mode='w+', dtype=np.float32, shape=(q.size, len(COLUMNS_S)))
    start = datetime(2022, 1, 1, tzinfo=KST)
    snapshot_indices = np.array([choose_snapshot(snapshots, start+timedelta(hours=t)) for t in range(len(q))])
    if np.any(snapshot_indices < 0):
        raise ValueError('No publicly listed snapshot for part of the inventory interval')
    coverage, parity = [], []
    for index, snapshot in enumerate(snapshots):
        times = np.flatnonzero(snapshot_indices == index)
        if not len(times):
            continue
        coords = np.array([snapshot['coordinates'].get(code, (np.nan, np.nan)) for code in ids])
        neighbors = neighborhoods(coords)
        coverage.append({'snapshot_seq': snapshot['seq'], 'hours': len(times), 'coordinate_known_stations': int(np.isfinite(coords).all(axis=1).sum()),
                         'registry_station_count': len(ids), 'first_hour_kst': (start+timedelta(hours=int(times[0]))).isoformat()})
        for first in range(int(times[0]), int(times[-1])+1, 168):
            stop = min(first+168, int(times[-1])+1)
            result[first*len(ids):stop*len(ids), :len(COLUMNS_T)] = temporal[first*len(ids):stop*len(ids)]
            spatial = spatial_chunk(q, first, stop, neighbors)
            result[first*len(ids):stop*len(ids), len(COLUMNS_T):] = spatial.reshape(-1, spatial.shape[-1])
            if first == times[0]:
                expected = kernel(q[max(0, first-168):first+1], start+timedelta(hours=first), np.array(ids), 1, 'S', neighbors)
                actual = np.array(result[first*len(ids):(first+1)*len(ids)])
                np.testing.assert_allclose(actual, expected, rtol=1e-5, atol=1e-5, equal_nan=True)
                parity.append({'snapshot_seq': snapshot['seq'], 'full_station_hour_compared': first})
            result.flush()
            save_json(OUT / 'spatial_preparation_state.json', {'at': stamp(now()), 'hours_completed': stop, 'hours_total': len(q),
                'snapshot_seq': snapshot['seq'], 'valid_training_rows_removed': 0, 'status': 'materializing_spatial_features'})
    result.flush(); del result
    partial.replace(final)
    save_json(metadata, {'at': stamp(now()), 'sha256': digest(final), 'columns': COLUMNS_S,
        'input_T_sha256': json.loads((DATA/'features_T.json').read_text(encoding='utf-8'))['sha256'],
        'all_inventory_rows_materialized': True, 'conditional_publication_snapshot_coverage': coverage,
        'shared_kernel_parity_full_catalogue_at_each_snapshot': parity,
        'historical_coordinate_change_dates_not_verified': True, 'H2_inventory_labels_opened': False})
    state_path = OUT / 'data_preparation_complete.json'
    state = json.loads(state_path.read_text(encoding='utf-8'))
    state['groups_prepared'] = list(dict.fromkeys([*state['groups_prepared'], 'S']))
    state['groups_pending_external_inputs'] = [g for g in state['groups_pending_external_inputs'] if g != 'S']
    state['S_timing_scope'] = 'conditional_official_listing_snapshot_publication_not_precise_movement_history'
    save_json(state_path, state)
    save_json(OUT / 'spatial_preparation_state.json', {'at': stamp(now()), 'status': 'spatial_features_prepared',
        'hours_completed': len(q), 'columns': len(COLUMNS_S), 'valid_training_rows_removed': 0, 'whole_project_complete': False})


if __name__ == '__main__':
    prepare_spatial()
