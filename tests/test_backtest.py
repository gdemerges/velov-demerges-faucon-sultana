"""Backtest du monitoring (velov.backtest) : briques de calibration, sans le rejeu complet (~30 s)."""

from __future__ import annotations

import numpy as np
import pandas as pd

from velov import backtest
from velov.data import simulate
from velov.replay import apply_scenario


def test_judged_rows_have_known_truth():
    run_at = pd.Timestamp("2026-08-10T06:00Z")
    t = pd.date_range(pd.Timestamp("2026-08-06T00:00Z"), run_at, freq="h")
    preds = pd.DataFrame({"observed_at": t})
    judged = backtest.judged_at(preds, run_at, pd.Timedelta(days=3))
    assert judged["observed_at"].max() == run_at - pd.Timedelta(hours=1)  # la vérité de 5 h arrive à 6 h
    assert judged["observed_at"].min() > run_at - pd.Timedelta(days=3)


def test_bootstrap_interval_shrinks_with_more_predictions():
    rng = np.random.default_rng(0)
    em, ep = rng.gamma(2, 0.7, 168), rng.gamma(2, 1.0, 168)
    small = backtest.block_bootstrap_half_width(em, ep, 24, np.random.default_rng(1))
    large = backtest.block_bootstrap_half_width(em, ep, 166, np.random.default_rng(1))
    assert large < small


def test_calibration_uses_worst_station_and_caps_min_predictions():
    runs = pd.DataFrame({"run_at": range(100), "ratio": np.linspace(0.70, 0.80, 100)})
    # 20 stations par passage, la pire à 1,10 ou 1,20 : c'est elle que le seuil doit laisser passer.
    stations = pd.DataFrame(
        [{"run_at": r, "n": 70, "ratio": 0.9 + 0.01 * s} for r in range(100) for s in range(20)]
        + [{"run_at": r, "n": 70, "ratio": 1.2 if r == 99 else 1.1} for r in range(100)]
    )
    curve = pd.DataFrame({"n": [48, 96, 166], "half_width_median": [0.2, 0.12, 0.09]})
    th = backtest.calibrate(runs, stations, curve, pd.Timedelta(days=3), "test")
    assert th.station_min_predictions == 64  # 166 visé, plafonné à 90 % de 72 h
    assert th.ratio_max == 0.80
    assert 1.10 < th.station_ratio_max <= 1.20
    assert backtest.false_alarms(runs, stations, th)["false_alarm_any"] <= 0.01


def test_scenario_starts_at_given_date():
    raw = simulate(days=6, n_stations=3)
    raw["timestamp"] = pd.to_datetime(raw["timestamp"], utc=True)
    start = raw["timestamp"].min() + pd.Timedelta(days=3)
    cold = apply_scenario(raw, "froid", start=start)
    before = raw["timestamp"] < start
    assert (cold.loc[before, "temperature"] == raw.loc[before, "temperature"]).all()
    assert np.allclose(cold.loc[~before, "temperature"], raw.loc[~before, "temperature"] - 15, atol=0.11)
    moved = apply_scenario(raw, "demenagement", start=start)
    assert (moved.loc[before, "bikes_available"] == raw.loc[before, "bikes_available"]).all()


def test_stuck_sensor_freezes_three_stations_for_one_day():
    raw = simulate(days=6, n_stations=5)
    raw["timestamp"] = pd.to_datetime(raw["timestamp"], utc=True)
    start = raw["timestamp"].min() + pd.Timedelta(days=2)
    stuck = apply_scenario(raw, "capteur", start=start)
    during = (raw["timestamp"] >= start) & (raw["timestamp"] < start + pd.Timedelta(hours=24))
    frozen = raw["station_id"].isin([1, 2, 3])
    for station in (1, 2, 3):
        rows = stuck[(stuck["station_id"] == station) & during]
        assert len(rows) == 24
        assert rows["bikes_available"].nunique() == 1  # capteur figé sur sa valeur au début de la panne
        assert rows["bikes_available"].iloc[0] == raw.loc[rows.index[0], "bikes_available"]
    # Ailleurs (autres stations, avant et après la panne), rien ne change.
    assert (stuck.loc[~(frozen & during)] == raw.loc[~(frozen & during)]).all().all()
    assert apply_scenario(raw, "capteur")["bikes_available"].ne(raw["bikes_available"]).any()  # défaut : 3e jour


def test_works_halve_capacity_of_one_neighbourhood():
    raw = simulate(days=6, n_stations=10)
    raw["timestamp"] = pd.to_datetime(raw["timestamp"], utc=True)
    start = raw["timestamp"].min() + pd.Timedelta(days=2)
    works = apply_scenario(raw, "chantier", start=start)
    hit = raw["station_id"].isin([4, 5, 6, 7, 8]) & (raw["timestamp"] >= start)
    assert (works.loc[hit, "capacity"] == raw.loc[hit, "capacity"] // 2).all()
    assert (works.loc[hit, "bikes_available"] <= works.loc[hit, "capacity"]).all()
    assert (works.loc[hit, "bikes_available"] < raw.loc[hit, "bikes_available"]).any()  # des vélos ne tiennent plus
    assert (works.loc[~hit] == raw.loc[~hit]).all().all()  # autres stations et avant le chantier : inchangés


def test_late_alert_after_a_short_incident_does_not_count():
    start, window = pd.Timestamp("2026-08-10T00:00Z"), pd.Timedelta(days=3)
    run = [start + pd.Timedelta(hours=6) + k * pd.Timedelta(days=1) for k in range(7)]
    # Panne de 24 h : vue jusqu'au passage à D + 78 h (fenêtre ]D + 6 h, D + 78 h]), plus après.
    seen = [backtest.incident_in_window("capteur", start, r, window) for r in run]
    assert seen == [True, True, True, True, False, False, False]
    # Incident durable (chantier) : toujours dans la fenêtre.
    assert all(backtest.incident_in_window("chantier", start, r, window) for r in run)
