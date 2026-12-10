"""TP8, étape 2 : l'API refuse les inconnus (EX-24). Fixtures client, api_key, valid_payload : conftest.py."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from velov.api.security import SlidingWindowLimiter

PROTECTED = ["/v1/predict", "/v1/predict/batch"]


def _body(path: str, payload: dict) -> dict:
    return {"items": [payload]} if path.endswith("/batch") else payload


# --- Les trois cas de l'énoncé, sur chaque route métier ---


@pytest.mark.parametrize("path", PROTECTED)
def test_without_key_is_401(client, valid_payload, path):
    del client.headers["X-API-Key"]
    r = client.post(path, json=_body(path, valid_payload))
    assert r.status_code == 401
    assert r.headers["www-authenticate"] == "ApiKey"


@pytest.mark.parametrize("path", PROTECTED)
def test_wrong_key_is_401(client, valid_payload, path):
    r = client.post(path, json=_body(path, valid_payload), headers={"X-API-Key": "une-cle-qui-nest-pas-la-bonne"})
    assert r.status_code == 401
    assert r.json() == {"detail": "clé absente ou invalide"}


@pytest.mark.parametrize("path", PROTECTED)
def test_right_key_is_200(client, valid_payload, path):
    assert client.post(path, json=_body(path, valid_payload)).status_code == 200


# --- Cas limites ---


def test_key_is_checked_before_the_body(client):
    """Un inconnu n'apprend rien du contrat d'entrée : 401, pas 422 qui détaillerait les champs attendus."""
    del client.headers["X-API-Key"]
    assert client.post("/v1/predict", json={"n'importe": "quoi"}).status_code == 401


@pytest.mark.parametrize("key", ["", "CLE-DE-TEST-POUR-PYTEST", "cle-de-test", "cle-de-test-pour-pytest-et-plus"])
def test_near_miss_keys_are_401(client, valid_payload, key):
    assert client.post("/v1/predict", json=valid_payload, headers={"X-API-Key": key}).status_code == 401


def test_non_ascii_key_is_401_not_500(client, valid_payload):
    """compare_digest sur des str non ASCII lève TypeError : comparer des octets."""
    r = client.post("/v1/predict", json=valid_payload, headers={"X-API-Key": "clé-àccentuée".encode()})
    assert r.status_code == 401


def test_key_is_read_at_call_time(client, valid_payload, monkeypatch):
    """Rotation : la nouvelle valeur s'applique sans recharger le module (sur la VM, un redémarrage suffit)."""
    monkeypatch.setenv("API_KEY", "nouvelle-cle-apres-rotation")
    assert client.post("/v1/predict", json=valid_payload).status_code == 401  # ancienne clé refusée
    r = client.post("/v1/predict", json=valid_payload, headers={"X-API-Key": "nouvelle-cle-apres-rotation"})
    assert r.status_code == 200


@pytest.mark.parametrize("path", ["/health", "/ready", "/v1/model", "/metrics"])
def test_public_routes_answer_without_key(client, path):
    del client.headers["X-API-Key"]
    assert client.get(path).status_code == 200


def test_openapi_declares_the_header_on_business_routes_only(client):
    paths = client.get("/openapi.json").json()["paths"]

    def headers_of(path: str, method: str) -> set[str]:
        params = paths[path][method].get("parameters", [])
        return {p["name"].lower() for p in params if p["in"] == "header"}

    assert "x-api-key" in headers_of("/v1/predict", "post")
    assert "x-api-key" in headers_of("/v1/predict/batch", "post")
    assert "x-api-key" not in headers_of("/ready", "get")


# --- Rotation sans coupure : l'ancienne clé acceptée le temps de la transition ---

NEW_KEY = "nouvelle-cle-de-la-rotation"


def test_rotation_accepts_both_keys_then_only_the_new_one(client, valid_payload, monkeypatch, api_key):
    from velov.api.security import PREVIOUS_KEY_USED

    monkeypatch.setenv("API_KEY", NEW_KEY)
    monkeypatch.setenv("API_KEY_PREVIOUS", api_key)
    before = PREVIOUS_KEY_USED._value.get()
    assert client.post("/v1/predict", json=valid_payload).status_code == 200  # ancienne clé, encore acceptée
    assert client.post("/v1/predict", json=valid_payload, headers={"X-API-Key": NEW_KEY}).status_code == 200
    assert PREVIOUS_KEY_USED._value.get() == before + 1  # seul l'appel avec l'ancienne clé est compté
    assert "velov_api_key_previous_total" in client.get("/metrics").text

    monkeypatch.delenv("API_KEY_PREVIOUS")  # fin de la transition
    assert client.post("/v1/predict", json=valid_payload).status_code == 401
    assert client.post("/v1/predict", json=valid_payload, headers={"X-API-Key": NEW_KEY}).status_code == 200


def test_rotation_still_refuses_unknown_keys(client, valid_payload, monkeypatch, api_key):
    monkeypatch.setenv("API_KEY", NEW_KEY)
    monkeypatch.setenv("API_KEY_PREVIOUS", api_key)
    r = client.post("/v1/predict", json=valid_payload, headers={"X-API-Key": "ni-lune-ni-lautre-cle"})
    assert r.status_code == 401
    del client.headers["X-API-Key"]
    assert client.post("/v1/predict", json=valid_payload).status_code == 401


@pytest.mark.parametrize("previous", ["court", "cle-de-test-pour-pytest"])
def test_api_refuses_to_start_with_a_bad_previous_key(model_dir, monkeypatch, previous):
    """Trop courte, ou identique à la courante (cle-de-test-pour-pytest = API_KEY des tests) : erreur de rotation."""
    monkeypatch.setenv("MODEL_DIR", str(model_dir))
    monkeypatch.setenv("API_KEY_PREVIOUS", previous)
    from velov.api.main import app

    with pytest.raises(RuntimeError, match="API_KEY_PREVIOUS"), TestClient(app):
        pass


# --- Sans clé configurée, l'API refuse de démarrer ---


@pytest.mark.parametrize("value", [None, "", "dev", "changeme"])
def test_api_refuses_to_start_without_a_real_key(model_dir, monkeypatch, value):
    monkeypatch.setenv("MODEL_DIR", str(model_dir))
    if value is None:
        monkeypatch.delenv("API_KEY")
    else:
        monkeypatch.setenv("API_KEY", value)
    from velov.api.main import app

    with pytest.raises(RuntimeError, match="API_KEY"), TestClient(app):
        pass


# --- Stretch : limite de débit par clé ---


def test_rate_limit_returns_429_with_retry_after(client, valid_payload, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "3")
    codes = [client.post("/v1/predict", json=valid_payload).status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]
    r = client.post("/v1/predict", json=valid_payload)
    assert r.status_code == 429
    assert 1 <= int(r.headers["retry-after"]) <= 60


def test_rate_limit_counts_per_key_and_spares_public_routes(client, valid_payload, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "1")
    assert client.post("/v1/predict", json=valid_payload).status_code == 200
    assert client.post("/v1/predict", json=valid_payload).status_code == 429
    # Un appel refusé faute de clé n'entame pas le compteur, et /ready ne compte pas.
    assert client.get("/ready").status_code == 200
    # Une autre clé valide (après rotation) a son propre compteur.
    monkeypatch.setenv("API_KEY", "autre-cle-valide-du-binome")
    assert (
        client.post("/v1/predict", json=valid_payload, headers={"X-API-Key": "autre-cle-valide-du-binome"}).status_code
        == 200
    )


def test_rate_limit_zero_disables_it(client, valid_payload, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "0")
    assert all(client.post("/v1/predict", json=valid_payload).status_code == 200 for _ in range(5))


def test_sliding_window_forgets_after_a_minute():
    limiter = SlidingWindowLimiter()
    assert limiter.hit("k", 2, now=0.0) == 0
    assert limiter.hit("k", 2, now=10.0) == 0
    assert limiter.hit("k", 2, now=20.0) == pytest.approx(40.0)  # le plus ancien sort de la fenêtre à 60 s
    assert limiter.hit("k", 2, now=60.0) == 0
    assert limiter.hit("other", 2, now=60.0) == 0
