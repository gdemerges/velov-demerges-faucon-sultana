"""Origine du modèle servi : dossier local (VM, image) ou préfixe S3 (cloud, S7).

MODEL_URI=s3://<bucket>/<prefix>  le dossier exporté par velov.export (model.joblib, metadata.json,
                                   éventuellement le .onnx) est téléchargé dans un dossier temporaire,
                                   puis chargé exactement comme en local : même contrôle d'empreinte.
MODEL_URI absent                  MODEL_DIR, comme depuis S2.

Dans une tâche Fargate, boto3 prend les identifiants temporaires du rôle de tâche : aucune clé
dans l'image ni dans la définition de tâche.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path, PurePosixPath
from urllib.parse import urlparse

logger = logging.getLogger("velov.api")


def parse_s3_uri(uri: str) -> tuple[str, str]:
    """s3://bucket/a/b -> ("bucket", "a/b/"). Refuse tout autre schéma et un bucket vide."""
    parsed = urlparse(uri)
    if parsed.scheme != "s3" or not parsed.netloc:
        raise ValueError(f"MODEL_URI invalide : {uri!r} (attendu s3://<bucket>/<préfixe>)")
    prefix = parsed.path.lstrip("/")
    if prefix and not prefix.endswith("/"):
        prefix += "/"
    return parsed.netloc, prefix


def download_prefix(uri: str, dest: Path, client=None) -> Path:
    """Télécharge tous les objets sous le préfixe dans dest ; renvoie dest.

    Échoue si le préfixe est vide : un MODEL_URI mal tapé doit se voir au démarrage (/ready en 503
    et une trace explicite dans les journaux), pas à la première prédiction.
    """
    bucket, prefix = parse_s3_uri(uri)
    if client is None:
        import boto3  # importé ici : inutile quand le modèle est local

        client = boto3.client("s3")

    count = 0
    for page in client.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
        for obj in page.get("Contents", []):
            key = obj["Key"]
            relative = PurePosixPath(key[len(prefix) :])
            if not relative.parts or key.endswith("/"):
                continue  # « dossier » créé depuis la console
            if ".." in relative.parts:
                raise ValueError(f"Clé S3 refusée (remonte hors du dossier) : {key}")
            target = dest.joinpath(*relative.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            client.download_file(bucket, key, str(target))
            count += 1
    if count == 0:
        raise FileNotFoundError(f"Aucun objet sous {uri}")
    logger.info("%d fichier(s) téléchargé(s) depuis %s", count, uri)
    return dest


def resolve_model_dir(model_uri: str | None, model_dir: str) -> Path:
    """Dossier à charger : téléchargé depuis S3 si MODEL_URI est défini, sinon MODEL_DIR."""
    if not model_uri:
        return Path(model_dir)
    # Pas MODEL_DIR : dans l'image, /app/models appartient à root et l'API tourne en appuser.
    dest = Path(tempfile.mkdtemp(prefix="velov-model-"))
    return download_prefix(model_uri, dest)
