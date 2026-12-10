"""API de serving du modèle Vélo'v.

TP1, partie 3 : exposez le modèle. Mode : IA déclarée autorisée pour cette partie.

Endpoints attendus (niveaux du TP1 : Must, Should, Stretch) :
    POST /v1/predict        [Must]    une prédiction
    POST /v1/predict/batch  [Stretch] jusqu'à 1000 prédictions en un appel
    GET  /health            [Should]  liveness : le process répond (ne dépend pas du modèle)
    GET  /ready             [Should]  readiness : 200 si le modèle est chargé, 503 sinon
    GET  /v1/model          [S4]      quel modèle tourne : version du registre, run, données (EX-13)
    GET  /metrics           [S6]      métriques Prometheus (débit, erreurs, latence, modèle servi)

Les routes métier (/v1/predict, /v1/predict/batch) exigent l'en-tête X-API-Key (TP8, security.py) ; au-delà de
RATE_LIMIT_PER_MINUTE appels par clé, 429. /health, /ready, /v1/model et /metrics restent sans clé (ADR-0007).

Chaque réponse porte l'en-tête X-Process-Time-Ms : le temps passé DANS l'API (S1, mesuré au TP5).
/metrics n'est lu que par Prometheus, dans le réseau du compose : le proxy le renvoie en 404 (EX-19).

Configuration :
    API_KEY    obligatoire, 16 caractères au moins : sans elle l'API refuse de démarrer (TP8)
    RATE_LIMIT_PER_MINUTE  appels par minute et par clé (défaut 1200, 0 = sans limite)
    API_KEY_PREVIOUS       optionnelle : l'ancienne clé, encore acceptée pendant une rotation (security.py)
    EXPECTED_MODEL_SHA256  optionnelle : empreinte attendue d'après le registre (tag model_sha256) ; si le modèle
                           chargé en diffère, l'API refuse de démarrer (TP8, Stretch)
    MODEL_DIR  dossier contenant le modèle et metadata.json (défaut : models)
    MODEL_URI  optionnel, s3://<bucket>/models/v<N> : le dossier est téléchargé depuis S3 au
               démarrage et prend le pas sur MODEL_DIR (S7, voir model_source.py)

Lancement :
    uvicorn velov.api.main:app --reload
"""

from __future__ import annotations

import json
import logging
import os
import time
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from prometheus_client import Gauge
from prometheus_fastapi_instrumentator import Instrumentator

from velov import db
from velov.api.model_source import resolve_model_dir
from velov.api.schemas import (
    BatchPredictionRequest,
    BatchPredictionResponse,
    PredictionRequest,
    PredictionResponse,
)
from velov.api.security import check_configured, rate_limit
from velov.artifact import METADATA_FILENAME, onnx_feeds, onnx_session, sha256_of
from velov.features import FEATURES, add_features

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
logger = logging.getLogger("velov.api")

STATE: dict = {"model": None, "metadata": None}

# Quel modèle répond, vu de Prometheus : un label à une seule valeur à la fois (la version servie).
MODEL_INFO = Gauge("velov_model_info", "Modèle servi par l'API", ["model_version"])
# Seaux de latence : 0.2 s est le seuil du SLO (EX-16). Sans cette borne, « 95 % sous 200 ms » ne se
# calcule pas (S6 · 14). Au-delà de 1 s, Prometheus sait seulement que c'est « plus de 1 s ».
LATENCY_BUCKETS = (0.01, 0.025, 0.05, 0.1, 0.2, 0.5, 1)


def load_model(model_dir: Path) -> tuple[object, dict]:
    """Charge le modèle ONNX APRÈS avoir vérifié son empreinte SHA-256 (ADR-0001, ADR-0003)."""
    metadata_path = model_dir / METADATA_FILENAME
    if not metadata_path.exists():
        raise FileNotFoundError(f"{metadata_path} introuvable")
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    model_path = model_dir / metadata["artifact"]["file"]
    if sha256_of(model_path) != metadata["artifact"]["sha256"]:
        raise RuntimeError(f"Empreinte invalide pour {model_path}")
    # ONNX : un graphe de calcul, aucun code exécuté au chargement (contrairement à pickle / joblib).
    return onnx_session(model_path, int(os.getenv("ORT_INTRA_OP_THREADS", "1"))), metadata


def check_expected_fingerprint(metadata: dict | None) -> None:
    """Refuse de démarrer si le modèle n'est pas celui que le registre désigne (TP8, Stretch).

    load_model vérifie déjà le fichier contre son metadata.json ; mais qui peut écrire le modèle sur S3 ou dans
    l'image peut aussi réécrire metadata.json. EXPECTED_MODEL_SHA256 vient d'ailleurs : le tag model_sha256 de la
    version du registre, passé par release.sh (VM) ou par la définition de tâche (Fargate).
    Un modèle absent garde son comportement : l'API démarre, /ready en 503 (EX-02).
    """
    expected = os.getenv("EXPECTED_MODEL_SHA256", "").strip().lower()
    if not expected or metadata is None:
        return
    served = metadata["artifact"]["sha256"]
    if served != expected:
        raise RuntimeError(
            f"Empreinte du modèle {served[:12]} différente de celle du registre {expected[:12]} : "
            "modèle remplacé ou mauvaise version déployée, l'API refuse de démarrer"
        )
    logger.info("Empreinte du modèle conforme au registre (%s)", served[:12])


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Fourni : exécuté une fois au démarrage (avant yield) et à l'arrêt (après yield)."""
    # Avant tout le reste, et hors du try : sans clé d'API, l'API refuse de démarrer (TP8).
    check_configured()
    source = os.getenv("MODEL_URI") or os.getenv("MODEL_DIR", "models")
    try:
        model_dir = resolve_model_dir(os.getenv("MODEL_URI"), os.getenv("MODEL_DIR", "models"))
        STATE["model"], STATE["metadata"] = load_model(model_dir)
        logger.info("Modèle %s chargé depuis %s", STATE["metadata"]["model_version"], source)
        MODEL_INFO.clear()
        MODEL_INFO.labels(model_version=STATE["metadata"]["model_version"]).set(1)
    except Exception:
        logger.exception("Échec du chargement du modèle depuis %s", source)
    check_expected_fingerprint(STATE["metadata"])
    url = db.database_url()
    if url:
        try:
            db.init_db(url)
        except Exception:
            logger.exception("Base de données indisponible : les prédictions ne seront pas enregistrées")
    yield
    STATE.update(model=None, metadata=None)
    MODEL_INFO.clear()


app = FastAPI(title="Vélo'v availability API", version="1.0.0", lifespan=lifespan)

# handler = la route (jamais une donnée de la requête) ; status groupé en 2xx, 4xx, 5xx.
Instrumentator(excluded_handlers=["/metrics"]).instrument(app, latency_lowr_buckets=LATENCY_BUCKETS).expose(
    app, include_in_schema=False
)


@app.middleware("http")
async def add_process_time(request: Request, call_next):
    """Temps passé dans l'API, sans le réseau ni l'attente avant d'être servi (comparé à Locust au TP5)."""
    start = time.perf_counter()
    response = await call_next(request)
    response.headers["X-Process-Time-Ms"] = f"{(time.perf_counter() - start) * 1000:.2f}"
    return response


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    """EX-01 : une entrée refusée donne une 422, jamais une 500.

    Le gestionnaire par défaut recopie la valeur refusée (« input ») dans la réponse. Le parseur JSON de Python
    accepte NaN et Infinity, que Pydantic refuse bien, mais qu'une réponse JSON stricte ne sait pas écrire :
    la 422 elle-même plantait en 500 (correction du TP1, cas 5). On renvoie où et pourquoi, pas la valeur.
    """
    errors = [{"loc": list(e["loc"]), "msg": e["msg"], "type": e["type"]} for e in exc.errors()]
    return JSONResponse(status_code=422, content={"detail": errors})


@app.get("/health")
def health() -> dict:
    """Liveness : le process répond, sans dépendre du modèle."""
    return {"status": "ok"}


@app.get("/ready")
def ready() -> dict:
    """Readiness : 200 seulement si le modèle est chargé."""
    if STATE["model"] is None:
        raise HTTPException(status_code=503, detail="Modèle non chargé")
    return {"status": "ready", "model_version": STATE["metadata"]["model_version"]}


@app.get("/v1/model")
def model_info() -> dict:
    """Quel modèle tourne (EX-13) : version, réglages, métriques, données, et version du registre si exporté."""
    if STATE["model"] is None:
        raise HTTPException(status_code=503, detail="Modèle non chargé")
    meta = STATE["metadata"]
    keys = ("model_name", "model_version", "trained_at", "params", "metrics", "data", "registry")
    return {k: meta.get(k) for k in keys} | {"artifact_sha256": meta["artifact"]["sha256"]}


def _predict(items: list[PredictionRequest]) -> list[PredictionResponse]:
    """Les quatre étapes d'une prédiction, chronométrées une à une par scripts/bench_predict.py (TP5)."""
    if STATE["model"] is None:
        raise HTTPException(status_code=503, detail="Modèle non chargé")
    # 1. requête(s) validée(s) -> DataFrame
    raw = pd.DataFrame([item.model_dump() for item in items])
    # 2. features : add_features est partagé avec l'entraînement (le recalculer ici créerait un skew)
    features = add_features(raw)[FEATURES]
    # 3. le modèle ONNX
    preds = STATE["model"].run(None, onnx_feeds(features))[0].ravel()
    # 4. bornes [0, capacity] et réponses
    preds = np.clip(preds, 0.0, raw["capacity"].to_numpy())
    version = STATE["metadata"]["model_version"]
    return [
        PredictionResponse(
            station_id=item.station_id,
            target_timestamp=item.timestamp + timedelta(hours=1),
            predicted_bikes=float(p),
            model_version=version,
        )
        for item, p in zip(items, preds, strict=True)
    ]


def _log(items: list[PredictionRequest], responses: list[PredictionResponse]) -> None:
    """Journalise entrées et prédictions (EX-08, EX-21) ; une base indisponible ne fait jamais échouer la prédiction."""
    url = db.database_url()
    if not url:
        return
    try:
        db.save_predictions(url, items, responses)
    except Exception:
        logger.exception("Échec de l'enregistrement de la prédiction")


@app.post("/v1/predict", response_model=PredictionResponse, dependencies=[Depends(rate_limit)])
def predict(request: PredictionRequest) -> PredictionResponse:
    responses = _predict([request])
    _log([request], responses)
    return responses[0]


@app.post("/v1/predict/batch", response_model=BatchPredictionResponse, dependencies=[Depends(rate_limit)])
def predict_batch(request: BatchPredictionRequest) -> BatchPredictionResponse:
    responses = _predict(request.items)
    _log(request.items, responses)
    return BatchPredictionResponse(predictions=responses)
