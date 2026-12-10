"""Fixtures partagées : un petit modèle entraîné une seule fois par session de tests."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from velov.data import simulate
from velov.train import train

# Valeur de test, pas un secret : lisible exprès, et jamais acceptée ailleurs que dans pytest.
TEST_API_KEY = "cle-de-test-pour-pytest"


@pytest.fixture(autouse=True)
def api_key(monkeypatch) -> str:
    """Toute API démarrée dans les tests a une clé (sans elle, le lifespan refuse de démarrer)."""
    from velov.api.security import LIMITER

    monkeypatch.setenv("API_KEY", TEST_API_KEY)
    monkeypatch.delenv("RATE_LIMIT_PER_MINUTE", raising=False)
    monkeypatch.delenv("API_KEY_PREVIOUS", raising=False)
    monkeypatch.delenv("EXPECTED_MODEL_SHA256", raising=False)
    LIMITER.reset()  # le compteur vit dans le process : un test ne doit pas hériter des appels du précédent
    return TEST_API_KEY


@pytest.fixture(scope="session")
def model_dir(tmp_path_factory) -> Path:
    workdir = tmp_path_factory.mktemp("model")
    data_path = workdir / "history.csv"
    simulate(days=20, n_stations=3, seed=0).to_csv(data_path, index=False)
    out = workdir / "models"
    train(data_path, out, version="0.0.0-test", test_days=3)
    return out


@pytest.fixture
def client(model_dir, monkeypatch):
    monkeypatch.setenv("MODEL_DIR", str(model_dir))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    from velov.api.main import app

    # Le "with" déclenche le lifespan (chargement du modèle) ; la clé est envoyée par défaut.
    with TestClient(app, headers={"X-API-Key": TEST_API_KEY}) as c:
        yield c


@pytest.fixture
def valid_payload() -> dict:
    return {
        "station_id": 2,
        "timestamp": "2026-10-06T08:00:00+02:00",  # 8 h à Lyon, soit 6 h UTC
        "capacity": 20,
        "bikes_available": 12,
        "temperature": 14.5,
        "is_raining": False,
    }
