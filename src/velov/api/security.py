"""Clé d'API et limite de débit des routes métier (TP8, ADR-0007).

La clé est lue dans la variable d'environnement API_KEY, À CHAQUE APPEL et jamais au chargement du module :
les tests la fixent avec monkeypatch.setenv sans recharger l'application. Elle n'a AUCUNE valeur par défaut :
une API déployée sans clé refuse de démarrer (check_configured, appelée dans le lifespan) plutôt que d'accepter
une clé « dev » connue de tous.

D'où vient API_KEY :
    poste et tests   monkeypatch / variable du terminal
    VM               .env (jamais dans git), lu par compose.yaml
    Fargate          Secrets Manager, injectée au démarrage de la tâche (« secrets » de taskdef.json)

Rotation sans coupure : pendant la transition, API_KEY porte la NOUVELLE clé et API_KEY_PREVIOUS l'ancienne ;
les deux sont acceptées. Le compteur velov_api_key_previous_total (/metrics) dit quand plus aucun client n'utilise
l'ancienne : on retire alors API_KEY_PREVIOUS (runbook, section 11). En cas de fuite, on ne pose PAS
API_KEY_PREVIOUS : l'ancienne clé doit être refusée tout de suite.

Routes protégées : /v1/predict et /v1/predict/batch. Restent publiques /health et /ready (sondes de
l'orchestrateur et du HEALTHCHECK), /v1/model (version servie, lue par release.sh et la CI) et /metrics
(jamais exposée par le proxy, lue par Prometheus dans le réseau du compose).
"""

from __future__ import annotations

import hashlib
import os
import secrets
import threading
import time
from collections import defaultdict, deque

from fastapi import Depends, Header, HTTPException
from prometheus_client import Counter

MIN_KEY_LENGTH = 16  # openssl rand -hex 32 en donne 64 ; « dev » ou « changeme » sont refusées
# Stretch : requêtes par minute et par clé. 1 200/min = 20 req/s, la capacité d'une tâche sous le SLO
# (docs/couts.md) : au-delà, la latence de TOUS les clients sort du SLO. Le trafic nominal attendu est de
# 1 req/s avec des pointes à ~5 req/s, soit 4 fois de marge. 0 désactive la limite (tests de charge).
DEFAULT_RATE_LIMIT_PER_MINUTE = 1200
WINDOW_S = 60.0

PREVIOUS_KEY_USED = Counter(
    "velov_api_key_previous", "Appels acceptés avec l'ancienne clé (API_KEY_PREVIOUS), pendant une rotation"
)


def check_configured() -> None:
    """Au démarrage : sans clé valable, l'API ne sert rien (une 500 à chaque appel serait pire qu'un refus net)."""
    key = os.environ.get("API_KEY", "")
    if len(key) < MIN_KEY_LENGTH:
        raise RuntimeError(
            f"API_KEY absente ou trop courte (moins de {MIN_KEY_LENGTH} caractères) : "
            "générer une clé avec `openssl rand -hex 32`"
        )
    previous = os.environ.get("API_KEY_PREVIOUS")
    if previous is not None and previous != "" and (len(previous) < MIN_KEY_LENGTH or previous == key):
        raise RuntimeError("API_KEY_PREVIOUS trop courte ou identique à API_KEY : rotation mal préparée")


def _matches(given: bytes, expected: str) -> bool:
    # compare_digest : temps constant, la position du premier caractère faux ne se mesure pas.
    # Comparé en octets : une chaîne non ASCII lèverait TypeError (500) au lieu d'un refus.
    return secrets.compare_digest(given, expected.encode())


def require_key(x_api_key: str | None = Header(default=None)) -> str:
    """Dépendance FastAPI : 401 si l'en-tête X-API-Key manque ou ne correspond à aucune clé acceptée."""
    expected = os.environ["API_KEY"]  # KeyError si absente : voulu, check_configured l'a déjà refusée
    previous = os.environ.get("API_KEY_PREVIOUS", "")
    if x_api_key is not None:
        given = x_api_key.encode()
        # Les deux comparaisons sont toujours faites : la durée ne dit pas laquelle des clés a été reconnue.
        current_ok, previous_ok = _matches(given, expected), bool(previous) and _matches(given, previous)
        if current_ok:
            return x_api_key
        if previous_ok:
            PREVIOUS_KEY_USED.inc()
            return x_api_key
    raise HTTPException(status_code=401, detail="clé absente ou invalide", headers={"WWW-Authenticate": "ApiKey"})


class SlidingWindowLimiter:
    """Fenêtre glissante d'une minute par identifiant, en mémoire du process.

    Le compteur est celui d'UN process : avec N workers uvicorn ou N tâches, la limite effective est N fois
    plus haute. Suffisant pour une tâche à un worker (TP7) ; au-delà, un compteur partagé (Redis, ou
    limit_req de Nginx sur la VM) prend le relais (ADR-0007).
    """

    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def hit(self, ident: str, limit: int, now: float | None = None) -> float:
        """Enregistre un appel ; renvoie 0 s'il passe, sinon le nombre de secondes avant le prochain autorisé."""
        now = time.monotonic() if now is None else now
        with self._lock:
            hits = self._hits[ident]
            while hits and hits[0] <= now - WINDOW_S:
                hits.popleft()
            if len(hits) >= limit:
                return hits[0] + WINDOW_S - now
            hits.append(now)
            return 0.0

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


LIMITER = SlidingWindowLimiter()


def rate_limit(key: str = Depends(require_key)) -> None:
    """Dépendance : 429 au-delà de RATE_LIMIT_PER_MINUTE appels par clé.

    L'identifiant est la clé (son empreinte, la clé elle-même ne reste pas en mémoire), pas l'adresse IP :
    derrière le proxy ou le NAT de l'école, toute la salle partagerait le même compteur.
    """
    limit = int(os.getenv("RATE_LIMIT_PER_MINUTE", str(DEFAULT_RATE_LIMIT_PER_MINUTE)))
    if limit <= 0:
        return
    ident = hashlib.sha256(key.encode()).hexdigest()[:16]
    retry_after = LIMITER.hit(ident, limit)
    if retry_after > 0:
        raise HTTPException(
            status_code=429,
            detail=f"limite de {limit} requêtes par minute atteinte",
            headers={"Retry-After": str(max(1, round(retry_after)))},
        )
