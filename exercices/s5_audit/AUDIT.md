# Audit : un test de charge écrit par une IA (S5, IA imposée)

Fichier audité : [`locustfile_ia.py`](locustfile_ia.py). Demande faite à l'assistant : « écris un test de charge
Locust pour mon API FastAPI de prédiction (POST /v1/predict, GET /health) et dis-moi si elle tient un SLO de 200 ms ».

## 1-2. Le verdict du script, comparé à la capacité mesurée

Lancé le 08/12/2026 (TP7), avec la commande de sa docstring, contre l'API en local :
- **Image** : `velov-api-b04:760818a-arm64`, modèle 0.2.0, bornée à **1 cœur** (`docker run --cpus 1`).
- **Machine** : Apple M4 Pro, Locust sur le même poste.

Le locustfile du cours a été lancé ensuite, sur le même conteneur et au même nombre d'usagers (100). CSV bruts dans
`reports/audit_s5_ia_*.csv` et `reports/audit_s5_cours_*.csv` (`reports/` est ignoré par git).

| | Script IA (`-u 100 -r 100 -t 20s`) | Locustfile du cours (`-u 100 -r 100 -t 60s`) |
|---|---|---|
| Verdict affiché | **« SLO respecté : l'API tient la charge »** (moyenne 55,7 ms, routes mélangées) | pas de verdict : p95 et erreurs lus sur `/v1/predict` |
| Requêtes `/v1/predict` | 17 619 | 5 326 |
| Erreurs affichées par Locust | 0 % | 0 % |
| Réponses réelles de l'API (`docker logs`) | **17 630 réponses 422, 0 réponse 200** | 5 396 réponses 200 |
| Débit | 1 780 req/s (888 sur `/v1/predict`) | 90 req/s sur `/v1/predict` |
| p95 `/v1/predict` | 67 ms | 26 ms (p99 340 ms) |

Lecture :

- **Aucune prédiction n'a été faite.** Chaque requête est refusée en 422 par Pydantic (« Input should have timezone
  info », défaut 1), et `response.success()` les compte comme des réussites (défaut 2). Le script mesure le chemin
  d'erreur de la validation, pas le modèle.
- **« 100 usagers » n'a pas le même sens** dans les deux colonnes. Sans temps de réflexion (défaut 4), les 100
  usagers du script envoient 1 780 req/s, 20 fois plus que les 100 usagers réalistes du cours (90 req/s). Le
  chiffre ne dit rien du trafic que l'API tient.
- **Le verdict ne dépend pas de l'API.** Sur cette machine, l'API tient réellement 100 usagers (p95 26 ms) : le
  verdict du script tombe juste, mais par hasard. Sur la machine de mesure de S5 (`w1fix`, 1 cœur), la capacité
  mesurée était de **~42 req/s sous le SLO**, avec un plafond de 74 req/s et un **p95 de 610 ms à 100 usagers**,
  donc SLO non tenu. Le script aurait affiché le même « SLO respecté » : il ne peut pas échouer (défauts 2, 5 et 6).
- Remarque sur la machine : le M4 Pro tient 90 req/s sur un cœur, au-dessus du plafond mesuré en S5 (74 req/s). Les
  capacités ne se comparent qu'à machine égale (protocole du README, TP5).

## 3. Les six défauts

| # | Ligne | Défaut | Effet sur le verdict | Correction |
|---|---|---|---|---|
| 1 | 15 `"timestamp": "2026-11-17T08:00:00"` | Timestamp **sans fuseau** : notre contrat le refuse (EX-01, 422). L'assistant ne connaissait pas le contrat. | 100 % des prédictions sont des 422 renvoyés par Pydantic avant le modèle et la base : on mesure le chemin d'erreur, le plus court de l'API. | Fuseau explicite (`...+00:00`), et un payload construit comme le client réel. |
| 2 | 29-31 `catch_response=True` + `response.success()` | Toute réponse est déclarée réussie, quel que soit son code. « Éviter que des erreurs faussent les statistiques », c'est cacher les erreurs. | 0 % d'erreurs affiché alors qu'aucune prédiction n'a réussi ; le critère « moins de 1 % d'erreurs » du SLO ne peut plus échouer. | Vérifier `status_code == 200` **et** le corps (`model_version`, `0 <= predicted_bikes <= capacity`), sinon `response.failure(...)`. |
| 3 | 13-20 `PAYLOAD` unique | Une seule station, un seul instant, un seul remplissage pour toutes les requêtes. | Un seul chemin dans les arbres, des caches toujours chauds : on mesure un cas, pas le service. | Tirer station, instant, vélos et météo au hasard dans des bornes plausibles (`loadtest/locustfile.py`). |
| 4 | 25 `wait_time = constant(0)` | Aucun temps de réflexion : chaque usager renvoie dès la réponse reçue. | « 100 usagers » ne veut plus rien dire (ce n'est pas le trafic de 100 personnes), et le débit dépend du client ; le verdict ne dit pas combien d'usagers l'API tient. | `between(0.5, 1.5)` comme l'application, et des **paliers** (10 à 150 usagers) plutôt qu'un seul point. |
| 5 | 33-35 `health` au même poids, et 40 `stats.total` | `/health` (gratuit) a le même poids que `/v1/predict`, et le verdict lit la ligne « total » qui mélange les deux routes. | La moitié des requêtes mesurées ne touche ni le modèle ni la base : la latence affichée est embellie. | Poids 10:1 (`@task(10)` / `@task(1)`), et juger sur `environment.stats.get("/v1/predict", "POST")` seulement. |
| 6 | 40-45 `avg_response_time`, `avg < 200` | Le SLO porte sur le **p95** (et sur le taux d'erreurs) ; la moyenne cache la queue de distribution. Le script n'échoue jamais (`process_exit_code` jamais posé). | Une API dont 10 % des requêtes prennent 1 s peut avoir une moyenne sous 200 ms et être déclarée conforme. | `stats.get_response_time_percentile(0.95) <= 200` **et** `fail_ratio < 0.01`, sinon `environment.process_exit_code = 1`. |

Défauts en plus, hors des six : `host` écrit en dur (ligne 24, `localhost` : le test part de la machine qui
sert l'API, règle 1 du protocole), une durée de 20 s sans échauffement (docstring), aucun protocole noté
(machine, cœurs, commit, version du modèle).

## 4. La demande réécrite

> Écris un test de charge Locust pour l'API de prédiction Vélo'v. Contrat d'entrée de `POST /v1/predict` :
> `station_id` (entier >= 1), `timestamp` ISO 8601 **avec fuseau** (sinon 422), `capacity` (1 à 100),
> `bikes_available` (0 à capacity), `temperature` (-30 à 50), `is_raining` (booléen) ; aucun autre champ.
> Réponse 200 : `predicted_bikes` entre 0 et capacity, `model_version` non vide.
> - Chaque requête doit être différente et plausible (station, instant, remplissage, météo tirés au hasard).
> - Une requête n'est réussie que si le code est 200 et que le corps respecte le contrat ; sinon `failure`.
> - Temps de réflexion de 0,5 à 1,5 s par usager ; `/health` dix fois moins souvent que `/v1/predict`.
> - Le SLO : sur `/v1/predict` seul, p95 <= 200 ms ET moins de 1 % d'erreurs ; code de sortie non nul sinon.
> - Pas de `host` dans le code (passé par `--host`) : le test tournera depuis une autre machine que l'API.
> - Ne déclare jamais le SLO tenu sur un seul nombre d'usagers : dis quels paliers lancer (10 à 150, 2 min chacun,
>   1 min d'échauffement non compté) et ce qu'il faut noter (machine, cœurs, commit, version du modèle).

## Ce qu'en dit un assistant quand on lui demande de relire son propre script

Non fait séparément : cet audit a lui-même été rédigé par un assistant (Claude Code), avec l'accord du binôme. La
comparaison « liste humaine contre liste de l'IA » demandée par l'énoncé reste à faire en binôme, avant l'oral.
