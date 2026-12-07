"""Disk-backed rows, numerical learners, native artifacts and fit accounting."""
from __future__ import annotations

import gc
import json
import numbers
from pathlib import Path
import time
from contextlib import nullcontext

import lightgbm as lgb
import numpy as np

from .common import ROOT, digest, now, save_json, stamp
from .cache_integrity import CACHE_CONTRACT_VERSION, cache_manifest, rows_fingerprint, validate_manifest
from .features import FEATURE_COLUMNS
from .catboost_contract import prediction_input, validate_model_contract
from .research_data import DATA, EXPERIMENT, OUT
from .training_memory import StageRecorder

TSV_BATCH_ROWS = 8192
PREDICTION_BATCH_ROWS = 16384


def _source_fingerprint(rows, *, learner, categorical_columns=(), quantization=None):
    """Include representation and quantization choices in new cache identity."""
    return rows_fingerprint(rows, categorical_columns=categorical_columns,
                            feature_types=None,
                            quantization=quantization or {"learner": learner})


class Rows(lgb.Sequence):
    batch_size = 16384

    def __init__(self, group, split, architecture):
        self.group, self.split, self.architecture = group, split, architecture
        layout_path = DATA / f"input_layout_{group}.json"
        self.layout_path = layout_path if layout_path.exists() else None
        self.layout = json.loads(layout_path.read_text(encoding='utf-8')) if layout_path.exists() else None
        self.input_contract_evidence=None
        if self.layout and self.layout.get('weather_contract'):
            from .weather_qa_status import active_weather_contract
            active,errors=active_weather_contract(DATA,OUT)
            if errors or active.get('contract')!=self.layout['weather_contract'] or self.layout.get('weather_source_QA_sha256')!=active.get('crosscheck_sha256'):
                raise ValueError('Weather training input contract evidence mismatch')
            self.input_contract_evidence={'weather_contract':active['contract'],'input_layout_sha256':digest(layout_path),
                'source_QA_sha256':active['crosscheck_sha256'],'shared_parity_sha256':active['parity_sha256'],
                'source_layout_sha256':active['source_layout_sha256']}
        path = DATA / (self.layout['base_matrix'] if self.layout else "features_T.npy" if group == "C" else f"features_{group}.npy")
        self.matrix_path = path
        self.quantity_path = DATA / "inventory_development.npy"
        self.index_paths = [DATA / f"rows_{split}_h{h}.npy" for h in ([1, 2, 3] if architecture == "common" else [int(architecture[1:])])]
        self.matrix = np.load(path, mmap_mode="r")
        self.quantity = np.load(self.quantity_path, mmap_mode="r")
        self.nstation = self.quantity.shape[1]
        self.columns = FEATURE_COLUMNS[group]
        self.horizons = [1, 2, 3] if architecture == "common" else [int(architecture[1:])]
        self.indices = [np.load(path, mmap_mode="r") for path in self.index_paths]
        self.offsets = np.cumsum([0, *[len(a) for a in self.indices]])
        self.weather_current, self.weather_forecasts = None, {}
        self._closed = False
        if self.layout:
            if self.layout['columns'] != self.columns or self.layout['storage'] != 'spatial_base_plus_grid_weather_by_horizon':
                raise ValueError('Compact weather feature schema mismatch')
            for key in ('current_layout','forecast_layout'):
                if not self.layout.get(key):continue
                layout=json.loads((DATA/self.layout[key]).read_text(encoding='utf-8'))
                self.weather_lookup=np.load(DATA/layout['station_grid_lookup'],mmap_mode='r')
                self.hour_snapshot=np.load(DATA/layout['hour_snapshot'],mmap_mode='r')
                if key=='current_layout':
                    self.weather_current=np.load(DATA/layout['files']['0']['path'],mmap_mode='r')
                else:
                    self.weather_forecasts={int(h):np.load(DATA/spec['path'],mmap_mode='r') for h,spec in layout['files'].items()}

    def __len__(self):
        return int(self.offsets[-1])

    def row_metadata(self, selection):
        if self._closed:
            raise RuntimeError("Rows mappings are closed")
        positions = np.arange(selection.start or 0, min(selection.stop, len(self)), selection.step or 1) if isinstance(selection, slice) else np.atleast_1d(selection).astype(np.int64)
        if np.any((positions < 0) | (positions >= len(self))):
            raise IndexError("Row index outside split")
        base, horizon = np.empty(len(positions), np.int64), np.empty(len(positions), np.uint8)
        for i, h in enumerate(self.horizons):
            keep = (positions >= self.offsets[i]) & (positions < self.offsets[i + 1])
            base[keep] = self.indices[i][positions[keep] - self.offsets[i]]
            horizon[keep] = h
        return base, horizon

    def __getitem__(self, selection):
        matrix = self.feature_batch(selection)
        return matrix[0] if isinstance(selection, numbers.Integral) else matrix

    def feature_batch(self, selection, *, dtype=np.float64, out=None):
        """Keep Sequence float64; allow lossless float32 only for stored float32."""
        base, horizon = self.row_metadata(selection)
        dtype = np.dtype(dtype)
        sources = [self.matrix, self.weather_current, *self.weather_forecasts.values()]
        if dtype == np.dtype(np.float32) and any(a is not None and a.dtype != np.float32 for a in sources):
            raise ValueError("Float32 batch requires losslessly stored float32 sources")
        matrix = np.empty((len(base), len(self.columns)), dtype=dtype) if out is None else out
        if matrix.shape != (len(base), len(self.columns)) or matrix.dtype != dtype:
            raise ValueError("Feature output buffer shape/dtype mismatch")
        if self.layout:
            matrix.fill(np.nan)
        width = min(self.matrix.shape[1], len(self.columns))
        matrix[:, :width] = self.matrix[base, :width]
        if self.layout:
            ti,si=base//self.nstation,base%self.nstation
            grids=self.weather_lookup[self.hour_snapshot[ti],si]
            for prefix,cube in [('current',self.weather_current),('forecast',None)]:
                if prefix=='current' and cube is None or prefix=='forecast' and not self.weather_forecasts:continue
                for h in self.horizons:
                    selected=(horizon==h)&(grids!=255)
                    if not selected.any():continue
                    values=(cube if prefix=='current' else self.weather_forecasts[h])[ti[selected],grids[selected]]
                    from .features import WEATHER
                    for index,var in enumerate(WEATHER):matrix[selected,self.columns.index(prefix+'_'+var)]=values[:,index]
                    age='current_weather_age_hours' if prefix=='current' else 'forecast_issue_age_hours'
                    matrix[selected,self.columns.index(age)]=values[:,-1]
        matrix[:, self.columns.index("horizon")] = horizon
        return matrix

    def close(self):
        """Release file mappings once native datasets/models no longer use Rows."""
        if self._closed:
            return
        sources = [self.matrix, self.quantity, *self.indices, self.weather_current,
                   *self.weather_forecasts.values(), getattr(self, "weather_lookup", None), getattr(self, "hour_snapshot", None)]
        seen = set()
        for array in sources:
            mapping = getattr(array, "_mmap", None)
            if mapping is not None and id(mapping) not in seen:
                seen.add(id(mapping)); mapping.close()
        self._closed = True

    def labels(self, selection):
        base, horizon = self.row_metadata(selection)
        q = self.quantity.reshape(-1)[base + horizon.astype(np.int64) * self.nstation]
        if not np.isfinite(q).all():
            raise ValueError("Prepared row contains an unknown target")
        return (q == 0).astype(np.uint8)

    def current(self, selection):
        base, _ = self.row_metadata(selection)
        return self.quantity.reshape(-1)[base]

    def label_file(self, *, cache_root=None, source_fingerprint=None):
        """Load labels; new cache roots require a source fingerprint manifest."""
        fingerprinted = cache_root is not None
        if fingerprinted and source_fingerprint is None:
            source_fingerprint = rows_fingerprint(self)
        cache_root = Path(cache_root) if fingerprinted else DATA
        p = cache_root / f"labels_{self.split}_{self.architecture}.npy"
        metadata = p.with_suffix(".json")
        if p.exists():
            labels = np.load(p, mmap_mode="r")
            if len(labels) != len(self):
                raise ValueError("Label cache length mismatch")
            if fingerprinted:
                if not metadata.exists():
                    raise ValueError("Fingerprint cache manifest missing")
                expected = cache_manifest(kind="labels", rows=len(self), features=self.columns,
                                          source_fingerprint=source_fingerprint, params={})
                validate_manifest(p, json.loads(metadata.read_text(encoding="utf-8")), expected)
            return labels
        cache_root.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".partial.npy")
        labels = np.lib.format.open_memmap(tmp, mode="w+", dtype=np.uint8, shape=(len(self),))
        for start in range(0, len(self), 200000):
            labels[start:start + 200000] = self.labels(slice(start, min(len(self), start + 200000)))
        labels.flush(); del labels; tmp.replace(p)
        if fingerprinted:
            save_json(metadata, cache_manifest(kind="labels", rows=len(self), features=self.columns,
                                               source_fingerprint=source_fingerprint, params={},
                                               file_sha256=digest(p)))
        return np.load(p, mmap_mode="r")


def lgb_dataset(rows: Rows, reference=None, suffix="inner", *, artifact_root=None,
                reference_fingerprint=None, categorical_columns=()):
    categorical_columns = list(categorical_columns or [])
    if len(set(categorical_columns)) != len(categorical_columns) or any(c not in rows.columns for c in categorical_columns):
        raise ValueError("Unknown or duplicate LightGBM categorical column")
    cache_key = getattr(rows, 'cache_key', rows.group)
    fingerprinted = artifact_root is not None
    if categorical_columns and not fingerprinted:
        raise ValueError("Categorical LightGBM diagnostics require an isolated fingerprinted artifact root")
    cache_root = Path(artifact_root) if fingerprinted else OUT
    path = cache_root / "training" / "bins" / f"{cache_key}_{rows.split}_{rows.architecture}_{suffix}.bin"
    path.parent.mkdir(parents=True, exist_ok=True)
    params = {"max_bin": 127, "feature_pre_filter": False, "num_threads": 4, "data_random_seed": 20261026}
    source_fingerprint = (_source_fingerprint(rows, learner="lightgbm",
                                              categorical_columns=categorical_columns,
                                              quantization=params)
                          if fingerprinted else None)
    manifest_path = path.with_suffix(".json")
    expected = cache_manifest(kind="lightgbm_bin", rows=len(rows), features=rows.columns,
                              source_fingerprint=source_fingerprint,
                              params={"bin_params": params, "reference_source_fingerprint": reference_fingerprint,
                                      "categorical_columns": categorical_columns}) if fingerprinted else None
    if path.exists():
        if fingerprinted:
            if not manifest_path.exists():
                raise ValueError("Fingerprint cache manifest missing")
            validate_manifest(path, json.loads(manifest_path.read_text(encoding="utf-8")), expected)
        return lgb.Dataset(str(path), params=params, free_raw_data=True)
    label_cache = cache_root / "training" / "labels" if fingerprinted else None
    dataset = lgb.Dataset(rows, label=rows.label_file(cache_root=label_cache, source_fingerprint=source_fingerprint),
                          params=params, feature_name=rows.columns, categorical_feature=categorical_columns,
                          reference=reference, free_raw_data=True)
    dataset.construct()
    # save_binary refuses to overwrite: an interrupted temporary file is kept
    # with its attempt timestamp rather than mistaken for a complete cache.
    temp = path.with_name(path.name + f".{time.time_ns()}.partial")
    dataset.save_binary(str(temp)); temp.replace(path)
    if fingerprinted:
        expected["sha256"] = digest(path)
        save_json(manifest_path, expected | {"all_valid_rows_used": True})
    else:
        save_json(manifest_path, {"rows": len(rows), "features": rows.columns, "sha256": digest(path), "all_valid_rows_used": True})
    return dataset


def release_lgb_python_inputs(dataset):
    """Keep native bins/labels; drop reconstructible Python label copies."""
    dataset.construct()
    if not dataset.free_raw_data or dataset.data is not None:
        raise ValueError('Raw inputs must be detached only after native construction')
    count = dataset.num_data()
    label = dataset.label
    released = label.nbytes if isinstance(label, np.ndarray) else 0
    # Do not call set_label(None): that would alter the native label field.
    dataset.label = None
    del label
    gc.collect()
    return {'rows': count, 'python_label_bytes_detached': released,
            'native_labels_retained': True, 'native_bins_retained': True}


def rows_for_spec(spec, split, architecture):
    base = Rows(spec['input_group'], split, architecture)
    if spec.get('station_partition') is None:
        return base
    from .partitioned_training import PartitionRows
    try:
        return PartitionRows(base, spec['station_partition'])
    except BaseException:
        base.close(); raise


def write_numeric_tsv(rows, path, batch_rows=TSV_BATCH_ROWS, *, dtype=None):
    """One reusable label+feature slab; unchanged %.9g text and row order."""
    if batch_rows <= 0:
        raise ValueError("Positive batch size required")
    # float64 formatting avoids NumPy float32 -> Python formatting overhead.
    # A smaller reusable slab retains the memory benefit without that slowdown.
    dtype = np.dtype(dtype if dtype is not None else np.float64)
    if dtype not in (np.dtype(np.float32), np.dtype(np.float64)):
        raise ValueError("TSV buffer must preserve floating-point values")
    buffer = np.empty((min(batch_rows, len(rows)), len(rows.columns) + 1), dtype=dtype)
    partial = path.with_suffix(".partial.tsv")
    with partial.open("w", encoding="utf-8", newline="") as stream:
        for first in range(0, len(rows), batch_rows):
            stop = min(len(rows), first + batch_rows)
            selection = slice(first, stop)
            slab = buffer[:stop - first]
            slab[:, 0] = rows.labels(selection)
            if isinstance(rows, Rows):
                rows.feature_batch(selection, dtype=dtype, out=slab[:, 1:])
            else:
                slab[:, 1:] = rows[selection]
            np.savetxt(stream, slab, delimiter="\t", fmt="%.9g")
    partial.replace(path)


def cat_pool(rows: Rows, borders=None, suffix="inner", recorder=None):
    from catboost import Pool
    from catboost.utils import quantize
    root = OUT / "training" / "cat_pools"; root.mkdir(parents=True, exist_ok=True)
    cache_key = getattr(rows, 'cache_key', rows.group)
    prefix = root / f"{cache_key}_{rows.split}_{rows.architecture}_{suffix}"
    quantized, metadata = prefix.with_suffix(".quantized"), prefix.with_suffix(".json")
    if quantized.exists() and metadata.exists():
        record = json.loads(metadata.read_text(encoding="utf-8"))
        if (record.get("rows") != len(rows) or record.get("features") != rows.columns
                or record.get("categorical_columns") != [] or not record.get("all_valid_rows_used")):
            raise ValueError("Frozen numerical CatBoost pool cache contract mismatch")
        with recorder.stage(f"{rows.split}_pool_cache_load", rows=len(rows)) if recorder else nullcontext():
            pool = Pool("quantized://" + str(quantized), thread_count=4)
        if (pool.num_row() != len(rows) or pool.num_col() != len(rows.columns)
                or pool.get_cat_feature_indices() or pool.get_feature_names() != rows.columns):
            raise ValueError("Frozen numerical CatBoost loaded pool mismatch")
        return pool
    tsv = prefix.with_suffix(".tsv")
    if not tsv.exists():
        with recorder.stage(f"{rows.split}_TSV_write", rows=len(rows), batch_rows=TSV_BATCH_ROWS) if recorder else nullcontext():
            policy_path=OUT/'numeric_tsv_writer_policy_v2.json'
            if policy_path.exists():
                policy=json.loads(policy_path.read_text(encoding='utf-8'))
                from .numeric_tsv import write_arrow_tsv
                if policy.get('enabled') is not True or digest(ROOT/'cycleon/numeric_tsv.py')!=policy.get('writer_module_sha256'):
                    raise ValueError('Validated numerical TSV writer policy mismatch')
                written=write_arrow_tsv(rows,tsv,batch_rows=TSV_BATCH_ROWS)
                save_json(tsv.with_suffix('.export.json'),{'engine':'pyarrow_float32_roundtrip','rows':written,
                    'columns':rows.columns,'all_valid_rows_used':True,'source_values_or_row_order_changed':False,
                    'writer_policy_sha256':digest(policy_path),'sha256':digest(tsv)})
            else:
                write_numeric_tsv(rows, tsv)
    cd = prefix.with_suffix(".cd")
    cd.write_text("0\tLabel\n" + "".join(f"{i + 1}\tNum\t{c}\n" for i, c in enumerate(rows.columns)), encoding="utf-8")
    kwargs = {"data_path": str(tsv), "column_description": str(cd), "thread_count": 4, "border_count": 64,
              "random_seed": 20261026, "nan_mode": "Min"}
    if borders:
        kwargs["input_borders"] = str(borders)
    with recorder.stage(f"{rows.split}_quantization", rows=len(rows)) if recorder else nullcontext():
        pool = quantize(**kwargs)
    partial = quantized.with_name(quantized.name + f".{time.time_ns()}.partial")
    with recorder.stage(f"{rows.split}_pool_save", rows=len(rows)) if recorder else nullcontext():
        pool.save(str(partial)); partial.replace(quantized)
    save_json(metadata, {"rows": len(rows), "features": rows.columns, "all_valid_rows_used": True,
        "categorical_columns": [], "sha256": digest(quantized), "border_source": str(borders) if borders else "this_training_split_only"})
    return pool


def fit_configuration(spec, protocol, *, artifact_root=None):
    categorical_columns = list(spec.get("categorical_columns", []))
    if len(set(categorical_columns)) != len(categorical_columns):
        raise ValueError("Duplicate categorical column")
    if categorical_columns and artifact_root is None:
        raise ValueError("Frozen 64 numerical path: categorical diagnostics require an isolated artifact root")
    fingerprinted_artifact = artifact_root is not None
    artifact_root = Path(artifact_root) if artifact_root is not None else OUT
    directory = artifact_root / "models" / spec["id"]
    complete = directory / "fit_complete.json"
    if complete.exists():
        record = json.loads(complete.read_text(encoding="utf-8"))
        if digest(directory / record["model_file"]) != record["model_sha256"]:
            raise RuntimeError("Successful model hash changed")
        return record
    from .experiment_scope import require_new_fit
    require_new_fit(spec['id'])
    directory.mkdir(parents=True, exist_ok=True)
    recorder = StageRecorder(directory / f"memory_stages_{time.time_ns()}.json")
    group, architecture, learner = spec["input_group"], spec["architecture"], spec["learner"]
    train, valid = rows_for_spec(spec, "inner_train", architecture), rows_for_spec(spec, "early_stop", architecture)
    history = {"started_at": stamp(now()), "specification": spec, "fits": [], "all_valid_training_rows": True,
               "training_rows_inner": len(train), "early_stop_rows": len(valid)}
    if spec.get('station_partition') is not None:
        history.update(station_partition=spec['station_partition'],
            valid_rows_scope='all_valid_rows_assigned_to_this_station_partition')
    save_json(directory / "fit_started.json", history)
    params = protocol["settings"][spec["setting"]][learner] | protocol["shared_parameters"][learner]
    if learner == "lightgbm":
        params |= {"objective": "binary", "metric": "binary_logloss", "num_threads": 4, "seed": 20261026, "verbosity": -1}
        with recorder.stage("inner_dataset_load", rows=len(train), validation_rows=len(valid)):
            train_fingerprint = (_source_fingerprint(train, learner="lightgbm",
                                                     categorical_columns=categorical_columns,
                                                     quantization={"max_bin": 127, "feature_pre_filter": False,
                                                                   "num_threads": 4, "data_random_seed": 20261026})
                                 if fingerprinted_artifact else None)
            tr = lgb_dataset(train, suffix="inner", artifact_root=artifact_root if fingerprinted_artifact else None,
                             categorical_columns=categorical_columns)
            va = lgb_dataset(valid, reference=tr, suffix=f"innerref_{group}",
                             artifact_root=artifact_root if fingerprinted_artifact else None,
                             reference_fingerprint=train_fingerprint,
                             categorical_columns=categorical_columns)
            tr.construct(); va.construct()
        with recorder.stage('inner_detach_python_inputs') as event:
            event['datasets'] = [release_lgb_python_inputs(tr), release_lgb_python_inputs(va)]
            train.close(); valid.close()
        started = stamp(now())
        with recorder.stage("inner_model_fit", rows=len(train), validation_rows=len(valid)):
            evals_result = {}
            callbacks = [lgb.early_stopping(100, verbose=False)]
            if fingerprinted_artifact:
                callbacks.append(lgb.record_evaluation(evals_result))
            selected = lgb.train(params, tr, num_boost_round=1500, valid_sets=[va], callbacks=callbacks)
        iterations = selected.best_iteration or selected.current_iteration()
        history["fits"].append({"kind": "early_stopping", "rows": len(train), "iterations_selected": iterations, "started_at": started, "ended_at": stamp(now())})
        if fingerprinted_artifact:
            save_json(directory / "training_metrics.json", {
                "learner": "lightgbm", "actual_params": params, "num_boost_round": 1500,
                "early_stopping_rounds": 100, "iterations_selected": iterations,
                "evals_result": evals_result, "source_fingerprint": train_fingerprint,
            })
        selected.save_model(str(directory / "inner_model.txt"))
        del selected, tr, va
        with recorder.stage("inner_release_mappings"):
            train.close(); valid.close()
            del train, valid; gc.collect()
        rows = rows_for_spec(spec, "full_refit", architecture)
        with recorder.stage("full_dataset_load", rows=len(rows)):
            full = lgb_dataset(rows, suffix="full_refit", artifact_root=artifact_root if fingerprinted_artifact else None,
                               categorical_columns=categorical_columns)
            full.construct()
        with recorder.stage('full_detach_python_inputs') as event:
            event['datasets'] = [release_lgb_python_inputs(full)]
            rows.close()
        started = stamp(now())
        with recorder.stage("full_model_fit", rows=len(rows)):
            model = lgb.train(params, full, num_boost_round=iterations)
        model_path = directory / "model.txt"
        model.save_model(str(model_path))
        history["fits"].append({"kind": "full_refit", "rows": len(rows), "iterations": iterations, "started_at": started, "ended_at": stamp(now())})
    else:
        from catboost import CatBoostClassifier
        params |= {"iterations": 1500, "loss_function": "Logloss", "eval_metric": "Logloss", "thread_count": 4,
                   "random_seed": 20261026, "allow_writing_files": False, "verbose": False}
        tr = cat_pool(train, suffix="inner", recorder=recorder)
        borders = directory / "inner_borders.tsv"; tr.save_quantization_borders(str(borders))
        va = cat_pool(valid, borders=borders, suffix="innerref", recorder=recorder)
        with recorder.stage('inner_detach_source_mappings'):
            train.close(); valid.close()
        started = stamp(now())
        selected = CatBoostClassifier(**params)
        with recorder.stage("inner_model_fit", rows=len(train), validation_rows=len(valid)):
            selected.fit(tr, eval_set=va, early_stopping_rounds=100, use_best_model=True)
        iterations = selected.get_best_iteration() + 1
        if iterations <= 0:
            iterations = selected.tree_count_
        history["fits"].append({"kind": "early_stopping", "rows": len(train), "iterations_selected": iterations, "started_at": started, "ended_at": stamp(now())})
        if fingerprinted_artifact:
            save_json(directory / "training_metrics.json", {
                "learner": "catboost", "actual_params": params, "num_boost_round": 1500,
                "early_stopping_rounds": 100, "iterations_selected": iterations,
                "evals_result": selected.get_evals_result(),
                "source_fingerprint": (_source_fingerprint(train, learner="catboost",
                                                            categorical_columns=[],
                                                            quantization={"border_count": params.get("border_count", 64)})),
            })
        selected.save_model(str(directory / "inner_model.cbm"))
        del selected, tr, va
        with recorder.stage("inner_release_mappings"):
            train.close(); valid.close()
            del train, valid; gc.collect()
        rows = rows_for_spec(spec, "full_refit", architecture)
        full = cat_pool(rows, suffix="full_refit", recorder=recorder)
        with recorder.stage('full_detach_source_mappings'):
            rows.close()
        params["iterations"] = iterations
        started = stamp(now())
        model = CatBoostClassifier(**params)
        with recorder.stage("full_model_fit", rows=len(rows)):
            model.fit(full)
        model_path = directory / "model.cbm"; model.save_model(str(model_path))
        validate_model_contract(model, rows.columns, [])
        history["fits"].append({"kind": "full_refit", "rows": len(rows), "iterations": iterations, "started_at": started, "ended_at": stamp(now())})
    history.update(completed_at=stamp(now()), actual_fit_count=len(history["fits"]), model_file=model_path.name,
                   model_sha256=digest(model_path), feature_columns=rows.columns, categorical_columns=categorical_columns,
                   memory_stage_file=recorder.path.name)
    if rows.input_contract_evidence is not None:
        history['input_contract_evidence']=rows.input_contract_evidence
    save_json(complete, history)
    # A separate process returns native allocator arenas to Windows before
    # prediction; the driver invokes fit and prediction as separate children.
    del model, full
    with recorder.stage("full_release_mappings"):
        rows.close(); gc.collect()
    return history


def predict_configuration(spec, split, horizon, *, artifact_root=None):
    fingerprinted_artifact = artifact_root is not None
    artifact_root = Path(artifact_root) if artifact_root is not None else OUT
    directory = artifact_root / "models" / spec["id"]
    record = json.loads((directory / "fit_complete.json").read_text(encoding="utf-8"))
    if spec["architecture"] not in ("common", f"h{horizon}"):
        raise ValueError("Wrong horizon for individual model")
    rows = rows_for_spec(spec, split, f"h{horizon}")
    record_categories = record.get("categorical_columns", [])
    source_fingerprint = (_source_fingerprint(
        rows, learner=spec["learner"], categorical_columns=record_categories,
        quantization={"max_bin": 127, "feature_pre_filter": False,
                      "num_threads": 4, "data_random_seed": 20261026} if spec["learner"] == "lightgbm" else
                      {"border_count": 64}) if fingerprinted_artifact else None)
    recorder = StageRecorder(directory / f"prediction_memory_{split}_h{horizon}_{time.time_ns()}.json")
    path = artifact_root / "predictions" / spec["id"] / f"{split}_h{horizon}.npy"
    metadata = path.with_suffix(".json")
    if path.exists() and metadata.exists():
        m = json.loads(metadata.read_text())
        if m["model_sha256"] == record["model_sha256"] and m["rows"] == len(rows):
            if fingerprinted_artifact:
                if m.get("cache_contract_version") != CACHE_CONTRACT_VERSION or m.get("source_fingerprint") != source_fingerprint:
                    rows.close()
                    raise ValueError("Prediction cache source fingerprint mismatch")
                if m.get("feature_columns") != rows.columns or m.get("sha256") != digest(path):
                    rows.close()
                    raise ValueError("Prediction cache schema/digest mismatch")
            rows.close()
            return path
        raise ValueError("Prediction cache does not match immutable model")
    if spec["learner"] == "lightgbm":
        model = lgb.Booster(model_file=str(directory / record["model_file"]))
    else:
        from catboost import CatBoostClassifier
        model = CatBoostClassifier(); model.load_model(str(directory / record["model_file"]))
        validate_model_contract(model, rows.columns, record.get("categorical_columns", []))
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(".partial.npy")
    result = np.lib.format.open_memmap(partial, mode="w+", dtype=np.float32, shape=(len(rows),))
    with recorder.stage("prediction_batches", rows=len(rows), batch_rows=PREDICTION_BATCH_ROWS):
        for start in range(0, len(rows), PREDICTION_BATCH_ROWS):
            selection = slice(start, min(len(rows), start + PREDICTION_BATCH_ROWS))
            x = rows.feature_batch(selection, dtype=np.float32) if spec["learner"] == "catboost" else rows[selection]
            p = model.predict(x, num_threads=4) if spec["learner"] == "lightgbm" else model.predict_proba(
                prediction_input(x, rows.columns, record.get("categorical_columns", [])), thread_count=4)[:, 1]
            if not np.isfinite(p).all():
                raise ValueError("Nonfinite prediction")
            result[selection] = p
    result.flush(); del result; partial.replace(path)
    metadata_record = {"rows": len(rows), "model_sha256": record["model_sha256"], "split": split, "horizon": horizon,
        "feature_columns": rows.columns, "sha256": digest(path)}
    if fingerprinted_artifact:
        metadata_record.update({"cache_contract_version": CACHE_CONTRACT_VERSION,
                                "source_fingerprint": source_fingerprint})
    save_json(metadata, metadata_record)
    rows.close()
    return path
