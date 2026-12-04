"""Concurrent snapshot publication without provider calls or wall-clock timing."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event
from unittest import TestCase
from unittest.mock import patch
from types import SimpleNamespace

import numpy as np

from .demo import snapshot as demo_snapshot
from .service import RecommendationRequest, Service, Snapshot
from .test_service import BASE, NOW, fixture


def snapshot(*, offset=timedelta(0), seconds=1, stock=2):
    data = fixture()
    data["base_at"] = (BASE + offset).isoformat()
    data["materialized_at"] = (NOW + offset - timedelta(seconds=seconds)).isoformat()
    station = data["stations"][0]
    station["base_inventory_received_at"] = (BASE + offset - timedelta(seconds=30)).isoformat()
    station["latest_inventory_received_at"] = (NOW + offset - timedelta(seconds=30)).isoformat()
    station["latest_inventory"] = stock
    return Snapshot.model_validate(data)


def service_at(now):
    runtime = SimpleNamespace(
        allowed_codes={102}, manifest={"id": "test"},
        predict_c=lambda matrix, h: (np.full(len(matrix), .2), .3),
    )
    return Service(runtime, lambda: now[0])


class TestSnapshotPublication(TestCase):

    def test_readers_get_the_previous_complete_state_during_inference(self):
        service = service_at([NOW])
        service.ingest(snapshot(seconds=3))
        before = service.read_published()
        entered, release = Event(), Event()

        def load(base, now):
            weather.error = "hourly_weather_predictions_pending"
            entered.set()
            assert release.wait(5)
            return {}

        weather = SimpleNamespace(load=load, base=None, error=None)
        service.weather = weather
        request = RecommendationRequest(latitude=37.5665, longitude=126.978, horizon_hours=1)
        sid = "ST-DEMO-102"
        with ThreadPoolExecutor(max_workers=4) as pool:
            writer = pool.submit(service.ingest, snapshot(stock=0))
            try:
                assert entered.wait(3)
                status = pool.submit(service.status)
                predict = pool.submit(service.predict, [sid], [1, 2, 3])
                recommend = pool.submit(service.recommend, request)
                assert status.result(2)["precompute_error"] is None
                assert {item["latest_inventory"] for item in predict.result(2)["items"]} == {2}
                assert recommend.result(2)["recommended"]["latest_inventory"] == 2
                assert service.read_published() is before
            finally:
                release.set()
            assert writer.result(5)["status"] == "accepted"

        assert service.status()["precompute_error"] == "hourly_weather_predictions_pending"
        assert service.predict([sid], [1])["items"][0]["latest_inventory"] == 0
        assert service.recommend(request)["abstained"]


    def test_hour_rollover_rejects_inflight_write_and_clears_old_probabilities(self):
        now = [NOW]
        service = service_at(now)
        service.ingest(snapshot(seconds=3))
        before = service.read_published()
        entered, release = Event(), Event()
        original_predict = service.runtime.predict_c

        def pause(matrix, h):
            entered.set()
            assert release.wait(5)
            return original_predict(matrix, h)

        service.runtime.predict_c = pause
        sid = "ST-DEMO-102"
        with ThreadPoolExecutor(max_workers=2) as pool:
            old_write = pool.submit(service.ingest, snapshot(seconds=2, stock=1))
            try:
                assert entered.wait(3)
                now[0] += timedelta(hours=1)
                assert service.status()["status"] == "not_ready"
                prediction = service.predict([sid], [1])["items"][0]
                assert prediction["risk_probability"] is None
                assert prediction["reason"] == "base_not_precomputed"
                new_write = pool.submit(service.ingest, snapshot(offset=timedelta(hours=1), stock=4))
                assert service.read_published() is before
            finally:
                release.set()
            with self.assertRaisesRegex(ValueError, "crossed the current hour"):
                old_write.result(5)
            assert new_write.result(5)["status"] == "accepted"

        with self.assertRaisesRegex(ValueError, "rollback"):
            service.ingest(snapshot(seconds=1))
        assert service.status()["status"] == "ready"
        assert service.predict([sid], [1])["items"][0]["latest_inventory"] == 4


    def test_delayed_older_refresh_cannot_replace_a_newer_publication(self):
        service = service_at([NOW])
        entered, release = Event(), Event()
        original_predict = service.runtime.predict_c

        def pause(matrix, h):
            entered.set()
            assert release.wait(5)
            return original_predict(matrix, h)

        service.runtime.predict_c = pause
        with ThreadPoolExecutor(max_workers=2) as pool:
            newer = pool.submit(service.ingest, snapshot(seconds=1, stock=5))
            try:
                assert entered.wait(3)
                older = pool.submit(service.ingest, snapshot(seconds=4, stock=9))
            finally:
                release.set()
            assert newer.result(5)["status"] == "accepted"
            with self.assertRaisesRegex(ValueError, "rollback"):
                older.result(5)
        assert service.read_published().stations["ST-DEMO-102"].latest_inventory == 5


    def test_failed_inference_does_not_publish_a_partial_snapshot(self):
        service = service_at([NOW])
        service.ingest(snapshot(seconds=3))
        previous = service.read_published()
        original_predict = service.runtime.predict_c

        def fail(matrix, h):
            if h == 2:
                raise RuntimeError("injected inference failure")
            return original_predict(matrix, h)

        service.runtime.predict_c = fail
        with self.assertRaisesRegex(RuntimeError, "injected inference failure"):
            service.ingest(snapshot(stock=0))
        assert service.read_published() is previous
        assert {item["latest_inventory"] for item in service.predict(["ST-DEMO-102"], [1, 2, 3])["items"]} == {2}


    def test_first_snapshot_does_not_accept_a_previous_hour(self):
        service = service_at([NOW + timedelta(hours=1)])
        with self.assertRaisesRegex(ValueError, "earlier than the current hour"):
            service.ingest(snapshot())
        assert service.status()["status"] == "not_ready"

    def test_public_primary_calculation_does_not_block_readers(self):
        now = [NOW]
        service = service_at(now)
        service.ingest(snapshot(seconds=3))
        now[0] += timedelta(hours=1)
        incoming = Snapshot.model_validate(demo_snapshot(now[0]))
        entered, release = Event(), Event()

        def calculate(runtime, data, eligible):
            entered.set()
            assert release.wait(5)
            assert data.final_inputs is not None
            assert eligible == {"DEMO-102"}
            return {("DEMO-102", 1): (.42, True, "older_weekly_complete3_h1", "P53")}

        with patch("team_model.service.calculate", new=calculate), ThreadPoolExecutor(max_workers=2) as pool:
            writer = pool.submit(service.ingest, incoming)
            try:
                assert entered.wait(3)
                during = pool.submit(service.status).result(2)
                assert during["status"] == "not_ready"
            finally:
                release.set()
            assert writer.result(5)["primary_weather_routes_enabled"]
        assert service.status()["data"]["primary_prediction_count"] == 1
        assert service.predict(["DEMO-102"], [1])["items"][0]["risk_probability"] == .42
