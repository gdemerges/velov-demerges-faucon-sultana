# Exigences du système velov-availability

Ce document est le contrat du projet fil rouge, de S1 à S9. Chaque session ajoute des briques ;
ces exigences, elles, ne changent pas. Elles servent de grille à chaque rendu de TP et à la soutenance.

Une exigence est **vérifiable** : pour chacune, il existe une commande, un test ou une revue
qui dit oui ou non.

| ID | Exigence | Comment on la vérifie | Vérifiable dès |
|---|---|---|---|
| EX-01 | Une entrée invalide renvoie une erreur 4xx, jamais un 500 | Tests de contrat : bornes, champ inconnu, champ manquant, timestamp sans fuseau → 422 ; entrées hostiles (`NaN`, `Infinity`, JSON mal formé, un élément fautif dans un lot) → 422 qui ne recopie pas la valeur reçue (`tests/test_api.py`) | S1 |
| EX-02 | `/ready` reflète la capacité réelle à prédire | `/ready` répond 503 si le modèle est absent ou son empreinte invalide ; le HEALTHCHECK de l'image interroge `/ready` | S1, S2 |
| EX-03 | Chaque prédiction indique la version du modèle qui l'a produite | Champ `model_version` dans chaque réponse | S1 |
| EX-04 | Le service démarre depuis un clone propre en suivant la procédure documentée | Un autre binôme suit le README sans aide : en Python (S1), avec `docker compose up` (S2) | S1, S2 |
| EX-05 | Le modèle justifie sa complexité face à la baseline de persistance | MAE du modèle inférieure à celle de la persistance sur le test temporel, lue dans `metadata.json` ; seuil automatisé en CI en S4 | S1, S4 |
| EX-06 | Aucun secret dans le dépôt ni dans l'image | `.env` absent de git ; rien dans `docker history` ni `docker inspect` ; scan automatisé à partir de S4 | S2 |
| EX-07 | Les erreurs importantes sont observables dans les logs | Modèle non chargé, base indisponible : la cause est lisible dans les logs (terminal uvicorn en S1, `docker compose logs` en S2) | S1, S2 |
| EX-08 | Chaque prédiction est traçable | Entrées, sortie, version du modèle et horodatage UTC journalisés en base | S2 |
| EX-09 | Un autre binôme peut exploiter le service avec le README et le runbook | Revue croisée : démarrer, vérifier la santé, arrêter, diagnostiquer `/ready` en 503 | S2, S9 |
| EX-10 | Rejouer le pipeline sur une même période ne change pas la table gold | `scripts/check_idempotence.sh` : empreinte de bronze et de gold identique après un second passage complet | S3 |
| EX-11 | Aucune feature n'utilise une information postérieure à l'instant de prédiction | Test dbt `no_lookahead` : chaque feature de gold égale la valeur silver de la même heure ; seule la cible vient de l'heure suivante | S3 |
| EX-12 | Une table gold qui viole le contrat n'est jamais publiée | Contrat dbt `enforced` + tests silver qui bloquent la construction de gold (`dbt build`) ; Pandera (`velov.contract`) refuse l'entraînement sur une table hors contrat (`tests/test_contract.py`) | S3 |
| EX-13 | Le modèle servi est retrouvable jusqu'à son code et ses données | `GET /v1/model` donne la version du registre et le run ; le run porte commit, `git_dirty`, empreinte et période des données, paramètres, métriques (`tests/test_registry.py`) | S4 |
| EX-14 | Un modèle n'est promu que s'il bat le champion et la persistance sur la même fenêtre | Sortie de `velov.promote`, tag `promotion` sur la version, alias `previous-champion` ; règle testée (`tests/test_model_quality.py`) | S4 |
| EX-15 | Rien n'arrive sur main sans CI au vert | Workflow `ci` (lint, tests, secrets, données, image) ; protection de branche sur main exigeant ces jobs | S4 |
| EX-16 | L'API a un SLO de latence écrit, vérifié par un test de charge | SLO et capacité mesurée dans le runbook ; tableau des paliers Locust et courbe de saturation dans le README, avec machine et protocole | S5 |
| EX-17 | Une optimisation du modèle n'est servie qu'avec son triplet mesuré | Écart de prédiction ou précision, taille et latence avant et après, dans un ADR | S5 |
| EX-18 | Le remplacement du modèle suit une stratégie et des critères de retour arrière écrits d'avance | Section du runbook : stratégie, signaux, seuils, commande de retour arrière | S5 |
| EX-19 | Le service n'est joignable qu'en HTTPS, par le proxy | Port 8000 fermé vu du poste ; `/ready` en 200 avec `--cacert` ; `/metrics` en 404 ; clé privée hors de git (`certs/` ignoré) | S6 |
| EX-20 | Le SLO d'EX-16 est suivi en continu et une alerte prévient quand il est menacé | Règle d'enregistrement du SLI, alertes vérifiées par `promtool` (`docker/prometheus/alerts.yml`), tableau de bord versionné et provisionné (`docker/grafana/dashboards/velov.json`) | S6 |
| EX-21 | La dérive et l'erreur réelle sont mesurées sur les prédictions journalisées | Rapport `velov.monitor` commenté (model card, Monitoring) ; MAE face à la persistance, globale et par station ; conduite à tenir dans le runbook (section 10) | S6 |
| EX-22 | Le déploiement cloud est justifié, chiffré et démonté | Un ADR qui retient un service et en écarte deux par écrit ([ADR-0006](adr/0006-deploiement-cloud.md)) ; [docs/couts.md](couts.md) avec trois niveaux de trafic, chaque poste et ses hypothèses ; la preuve du teardown au 10/12 (`scripts/teardown.sh`, puis deux listes vides : [docs/teardown.md](teardown.md), capture `docs/teardown.png`) | S7, S8 |
| EX-23 | Aucun secret dans le dépôt, l'image ni la définition de tâche ; les secrets vivent dans `.env` (VM) ou Secrets Manager (cloud) | Job CI `secrets` (gitleaks sur tout l'historique) ; job `image` : `docker history` et `docker inspect` sans clé, l'image refuse de démarrer sans `API_KEY` ; la révision Fargate n'a `API_KEY` que dans `secrets` (ARN), pas dans `environment` ([preuves](preuves_tp8.md)) ; `.env` ignoré, `.env.example` sans valeur | S8 |
| EX-24 | Les routes métier refusent un client sans clé valide ; les sondes restent publiques | `tests/test_security.py` : sans clé 401, mauvaise clé 401, bonne clé 200 sur `/v1/predict` et `/v1/predict/batch`, `/health` et `/ready` sans clé, démarrage refusé sans clé ; job CI `image` : 401, 401, 200 sur l'image construite ; en séance, sur la VM par le proxy et sur la tâche Fargate ([ADR-0007](adr/0007-securite.md)) | S8 |
| EX-25 | Les permissions cloud sont minimales, et chaque protection est prouvée par un refus | Simulateur IAM sur le rôle de tâche : `GetObject` allowed, `PutObject` et `DeleteObject` implicitDeny ; `aws s3 ls` en HTTP refusé (politique `aws:SecureTransport`) ; blocage d'accès public et versioning actifs ; le rôle d'exécution ne lit que `velov/<B>/*` ([preuves](preuves_tp8.md)) | S8 |

EX-05 et EX-06 sont vérifiées par la CI à chaque push depuis S4 (`test_model_beats_persistence_baseline`, job `secrets`).

## Conventions associées

- **Horodatage** : les instants sont échangés et stockés en UTC, avec fuseau explicite (ISO 8601).
  Les features calendaires sont calculées en heure locale (Europe/Paris).
- **Versions** : une image est identifiée par la version du modèle et le SHA court du commit, jamais par `latest`.
- **Mesures de performance** : un chiffre de latence ou de débit ne compte pour EX-16 et EX-17 qu'avec son protocole
  (machine, cœurs, versions, commit, paliers, durée, échauffement). Le test de charge part d'une autre machine que l'API.

## Suivi

Chaque rendu indique, dans son README, les exigences couvertes et la preuve associée (test, commande, capture).
Les sessions suivantes ajoutent des moyens de vérification (CI, monitoring, scan), pas de nouvelles exigences
sans qu'elles soient inscrites ici.
