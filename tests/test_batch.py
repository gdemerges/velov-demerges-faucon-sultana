"""Batch horaire (TP7, Should) : relevé -> prédictions -> CSV, sans réseau."""

from __future__ import annotations

from datetime import UTC, datetime

import pandas as pd

import velov.batch as batch
from velov.ingest import fetch_grandlyon

NOW = datetime(2026, 12, 8, 14, 37, tzinfo=UTC)
STATIONS = [
    {"number": 1001, "bike_stands": 20, "available_bikes": 7},
    {"number": 1002, "bike_stands": 15, "available_bikes": 15},
    {"number": 1003, "bike_stands": 0, "available_bikes": 0},  # station fermée : ignorée
    {"number": 1004, "bike_stands": 10, "available_bikes": None},  # relevé incomplet : ignoré
]


class FakeS3:
    def __init__(self):
        self.objects = {}

    def put_object(self, Bucket, Key, Body, ContentType):  # noqa: N803 (signature boto3)
        self.objects[(Bucket, Key)] = Body


def _snapshot(monkeypatch):
    monkeypatch.setattr("velov.ingest.fetch_weather", lambda: (6.5, False))
    return fetch_grandlyon(NOW, stations=STATIONS)


def test_predict_frame_borne_et_ignore_les_stations_invalides(model_dir, monkeypatch):
    from velov.api.main import load_model

    session, metadata = load_model(model_dir)
    out = batch.predict_frame(session, metadata, _snapshot(monkeypatch))

    assert out["station_id"].tolist() == [1001, 1002]
    assert (out["predicted_bikes"] >= 0).all()
    assert (out["predicted_bikes"] <= out["capacity"]).all()
    assert (out["target_timestamp"] == pd.Timestamp("2026-12-08T15:00:00Z")).all()
    assert set(out["model_version"]) == {"0.0.0-test"}


def test_output_key_heure_utc():
    assert batch.output_key(datetime(2026, 12, 8, 14, 0, tzinfo=UTC)) == "2026-12-08/14.csv"


def test_write_predictions_s3():
    fake = FakeS3()
    df = pd.DataFrame({"station_id": [1], "predicted_bikes": [3.0]})
    location = batch.write_predictions(df, "s3://velov-models-b04/predictions", "2026-12-08/14.csv", client=fake)
    assert location == "s3://velov-models-b04/predictions/2026-12-08/14.csv"
    assert fake.objects[("velov-models-b04", "predictions/2026-12-08/14.csv")].startswith(b"station_id,")


def test_run_local_rejouable(model_dir, tmp_path, monkeypatch):
    monkeypatch.setattr(batch, "fetch_grandlyon", lambda now: _snapshot(monkeypatch))
    first = batch.run(str(tmp_path), None, str(model_dir), now=NOW)
    second = batch.run(str(tmp_path), None, str(model_dir), now=NOW)

    assert first["location"] == second["location"] == str(tmp_path / "2026-12-08" / "14.csv")
    assert first["rows"] == 2
    assert len(pd.read_csv(first["location"])) == 2
