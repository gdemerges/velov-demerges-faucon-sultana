"""Batch horaire (TP7, Should) : les prédictions de l'heure pour toutes les stations, écrites sur S3.

Lancé par EventBridge Scheduler (une tâche Fargate par heure, même image que l'API) :
    1. relevé temps réel de toutes les stations + météo (velov.ingest.fetch_grandlyon, la source de la collecte) ;
    2. modèle lu comme par l'API : MODEL_URI (S3) ou MODEL_DIR, même contrôle d'empreinte ;
    3. mêmes features et mêmes bornes que POST /v1/predict ;
    4. un CSV par heure : <PREDICTIONS_URI>/<AAAA-MM-JJ>/<HH>.csv (heure UTC du relevé).

Rejouable : relancer dans la même heure réécrit le même fichier.

Usage :
    MODEL_URI=s3://velov-models-b04/models/v0.2.0 PREDICTIONS_URI=s3://velov-models-b04/predictions \\
        python -m velov.batch
    MODEL_DIR=models PREDICTIONS_URI=/tmp/predictions python -m velov.batch     # en local
"""

from __future__ import annotations

import logging
import os
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from velov.api.main import load_model
from velov.api.model_source import parse_s3_uri, resolve_model_dir
from velov.artifact import onnx_feeds
from velov.features import FEATURES, add_features
from velov.ingest import fetch_grandlyon

logger = logging.getLogger("velov.batch")

OUTPUT_COLUMNS = ["station_id", "timestamp", "target_timestamp", "capacity", "bikes_available", "predicted_bikes"]


def predict_frame(session, metadata: dict, snapshot: pd.DataFrame) -> pd.DataFrame:
    """Prédit H+1 pour chaque ligne valide du relevé. Ignore les stations sans capacité ou sans compte de vélos."""
    raw = snapshot.rename(columns={"observed_at": "timestamp"})
    valid = raw["capacity"].notna() & (raw["capacity"] > 0) & raw["bikes_available"].notna()
    skipped = int((~valid).sum())
    if skipped:
        logger.warning("%d station(s) ignorée(s) : capacité nulle ou relevé incomplet", skipped)
    raw = raw[valid].reset_index(drop=True)
    raw["timestamp"] = pd.to_datetime(raw["timestamp"], utc=True)
    features = add_features(raw)[FEATURES]
    preds = session.run(None, onnx_feeds(features))[0].ravel()
    out = raw.assign(
        target_timestamp=raw["timestamp"] + timedelta(hours=1),
        predicted_bikes=np.clip(preds, 0.0, raw["capacity"].to_numpy()).round(2),
    )[OUTPUT_COLUMNS]
    out["model_version"] = metadata["model_version"]
    return out


def output_key(observed_at: datetime) -> str:
    """Chemin relatif du fichier de l'heure : 2026-12-08/14.csv."""
    return observed_at.astimezone(UTC).strftime("%Y-%m-%d/%H.csv")


def write_predictions(df: pd.DataFrame, destination: str, key: str, client=None) -> str:
    """Écrit le CSV sur S3 (s3://bucket/prefix) ou dans un dossier local. Renvoie l'emplacement écrit."""
    body = df.to_csv(index=False).encode("utf-8")
    if destination.startswith("s3://"):
        bucket, prefix = parse_s3_uri(destination)
        if client is None:
            import boto3

            client = boto3.client("s3")
        client.put_object(Bucket=bucket, Key=prefix + key, Body=body, ContentType="text/csv")
        return f"s3://{bucket}/{prefix}{key}"
    target = Path(destination) / key
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(body)
    return str(target)


def run(destination: str, model_uri: str | None, model_dir: str, now: datetime | None = None) -> dict:
    started = time.perf_counter()
    session, metadata = load_model(resolve_model_dir(model_uri, model_dir))
    loaded = time.perf_counter()
    snapshot = fetch_grandlyon(now)
    fetched = time.perf_counter()
    df = predict_frame(session, metadata, snapshot)
    location = write_predictions(df, destination, output_key(snapshot["observed_at"].iloc[0]))
    done = time.perf_counter()
    summary = {
        "location": location,
        "rows": len(df),
        "model_version": metadata["model_version"],
        "model_s": round(loaded - started, 2),
        "fetch_s": round(fetched - loaded, 2),
        "predict_write_s": round(done - fetched, 2),
        "total_s": round(done - started, 2),
    }
    logger.info("Batch terminé : %s", summary)
    return summary


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    destination = os.getenv("PREDICTIONS_URI")
    if not destination:
        raise SystemExit("PREDICTIONS_URI non définie (s3://<bucket>/predictions ou un dossier local)")
    run(destination, os.getenv("MODEL_URI"), os.getenv("MODEL_DIR", "models"))


if __name__ == "__main__":
    main()
