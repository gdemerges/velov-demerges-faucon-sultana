# Runbook : API velov-availability

> Public cible : une personne d'astreinte qui ne connaît pas le projet et doit rétablir le service à 3 h du matin.
> Toutes les commandes se lancent depuis le dossier du dépôt (sur la VM : `~/velov-mlops`).

## 1. Vue d'ensemble
- Ce que fait le service : pour une station Vélo'v et un instant donné, l'API prédit le nombre de vélos
  disponibles une heure plus tard (`POST /v1/predict`, ou `/v1/predict/batch` jusqu'à 1000 lignes).
  Chaque prédiction porte la version du modèle et est journalisée en base.
- Schéma d'architecture : README, sections Docker, Pipeline (TP3) et TP4.
- Dépendances : PostgreSQL (`db`, journal `predictions`, tables bronze/silver/gold, registre MLflow) ;
  le modèle est **dans l'image** (`/app/models/model.onnx` + `metadata.json`, empreinte vérifiée au démarrage).
  Sans base, l'API prédit quand même (journalisation désactivée, erreur dans les logs).
- SLO : 95 % des `/v1/predict` sous 200 ms, moins de 1 % d'erreurs (section 8).

## 2. Démarrer / arrêter
```bash
cp .env.example .env                      # une seule fois ; POSTGRES_PASSWORD à changer, jamais dans git
echo "API_KEY=$(openssl rand -hex 32)" >> .env   # TP8 : sans clé, l'API refuse de démarrer (section 11)
docker compose up -d --build --wait       # démarrer API + base (attend les healthchecks)
docker compose stop                       # arrêter sans rien perdre (le volume pgdata reste)
docker compose restart api                # redémarrer un seul service
docker compose logs --tail 100 -f api     # suivre les logs
```
Ne jamais lancer `docker compose down -v` sur la VM : `-v` supprime le volume de la base (journal, registre).

## 3. Vérifier que tout va bien

Depuis S6, l'API n'est joignable **que par le proxy, en HTTPS** (EX-19) : le port 8000 n'est plus publié.
Sur la VM, `.env` contient `COMPOSE_FILE=compose.yaml:compose.mlflow.yaml:compose.monitoring.yaml`, lu par toute
commande `docker compose` (`release.sh` compris). Le client fait confiance au certificat auto-signé avec
`--cacert certs/velov.crt` (copié depuis la VM ; la clé `certs/velov.key` n'en sort jamais).

Les cinq appels de contrôle, depuis le poste (`VM=192.168.1.234`) :
```bash
curl -s -o /dev/null -w "%{http_code} %{redirect_url}\n" http://$VM/ready     # 301 https://192.168.1.234/ready
curl -sS https://$VM/ready                                                    # curl: (60) self-signed certificate
curl -s --cacert certs/velov.crt https://$VM/ready                            # {"status":"ready","model_version":"0.1.0"}
curl -s --cacert certs/velov.crt -o /dev/null -w "%{http_code}\n" https://$VM/metrics   # 404 : /metrics reste interne
# sur la VM : docker compose stop api, puis depuis le poste
curl -s --cacert certs/velov.crt -o /dev/null -w "%{http_code}\n" https://$VM/ready     # 502 : le proxy ne joint plus l'API
curl -s -m 3 http://$VM:8000/ready                                            # aucune réponse : port 8000 fermé
```

| Vérification | Commande | Résultat attendu |
|---|---|---|
| Le process répond | `curl -s --cacert certs/velov.crt https://<hôte>/health` | `{"status":"ok"}` |
| Le modèle est chargé | `curl -s --cacert certs/velov.crt https://<hôte>/ready` | HTTP 200 + version |
| Quel modèle tourne | `curl -s --cacert certs/velov.crt https://<hôte>/v1/model` | version, `registry.version`, métriques, données |
| Une prédiction exige la clé (EX-24) | `curl -s --cacert certs/velov.crt -o /dev/null -w "%{http_code}\n" -X POST https://<hôte>/v1/predict -H 'content-type: application/json' -d "$BODY"` (`BODY` : README, section TP8), puis la même avec `-H "X-API-Key: $API_KEY"` | `401`, puis `200` |
| Prometheus lit l'API | `http://<hôte>:9090/targets` | `velov-api` UP |
| Alertes | `http://<hôte>:9090/alerts` | toutes `inactive` en temps normal |
| Tableau de bord | `https://<hôte>/grafana/` (dossier Velov, « Vélo'v · API ») | débit, 5xx, SLI, modèle servi |
| Conteneurs sains | `docker compose ps` | `api` et `db` `Up (healthy)` |
| Une prédiction est journalisée | `docker compose exec db psql -U velov -d velov -c "select * from predictions order by id desc limit 3"` | lignes récentes, `created_at` en UTC |
| Temps passé dans l'API | `curl -s --cacert certs/velov.crt -D - -o /dev/null https://<hôte>/ready \| grep -i x-process-time` | quelques ms |
| Temps vu par le proxy | `docker compose logs --tail 20 proxy` | `rt=` (total) proche de `urt=` (API) |

## 4. Incidents connus
| Symptôme | Cause probable | Diagnostic | Action |
|---|---|---|---|
| `/ready` renvoie 503 | modèle absent ou empreinte SHA-256 invalide (artefact modifié) | `docker compose logs api \| grep -i "chargement du modèle"` | reconstruire l'image (`docker compose up -d --build api`) ou revenir à l'image précédente (section 5) |
| Le conteneur redémarre en boucle | `.env` absent (`POSTGRES_PASSWORD` requis), port 8000 déjà pris | `docker compose ps -a`, `docker compose logs api` | créer `.env` ; `API_PORT=8001 docker compose up -d` |
| Prédictions non journalisées | base indisponible ou `DATABASE_URL` erronée | `docker compose logs api \| grep -i "base de données"` ; `docker compose ps db` | `docker compose up -d db`, puis `docker compose restart api` |
| Latence élevée | file d'attente (débit proche de la capacité) ou CPU bridé | section 8 : comparer `X-Process-Time-Ms` à la latence client ; `docker stats --no-stream` | section 8, « près du plafond » |
| L'API ne démarre pas, `RuntimeError: API_KEY absente ou trop courte` dans les logs | `API_KEY` absente de `.env` (VM) ou secret non injecté (Fargate) | `grep -c ^API_KEY= .env` ; Fargate : `describe-task-definition`, champ `secrets` | section 11, « Mettre une clé en place » |
| `401` en masse côté client | client sans clé, ou clé changée sans prévenir les clients (rotation) | `docker compose logs proxy \| grep '" 401 '` : quelles adresses ? | donner la clé courante au client par un canal sûr ; si personne n'attend ces appels : tentative d'accès, section 11 |
| L'API ne démarre pas, « Empreinte du modèle … différente de celle du registre » dans les logs | le modèle de l'image ou de S3 n'est pas la version que le registre désigne : modèle remplacé, ou `MODEL_SHA256` / `EXPECTED_MODEL_SHA256` d'une autre version | comparer `sha256sum` du `model.onnx` déployé au tag `model_sha256` de la version (interface MLflow) | **ne pas** vider la variable pour forcer le démarrage : relivrer depuis le registre (`./scripts/release.sh`) ; si le fichier a été modifié sans livraison, traiter comme un incident de sécurité (section 11, escalade) |
| `429` côté client | plus de `RATE_LIMIT_PER_MINUTE` appels par minute avec la même clé (1 200 par défaut) dans l'API, ou plus de 20 req/s (burst 40) par clé au proxy Nginx | en-tête `Retry-After` : présent si c'est l'API, absent si c'est Nginx ; débit dans Grafana | client légitime : `/v1/predict/batch` (1 000 lignes par appel) ; test de charge : `RATE_LIMIT_PER_MINUTE=0` le temps de la mesure |
| `422` en masse côté client | client hors contrat (timestamp sans fuseau, champ inconnu, vélos > capacité) | corps de la réponse (`detail`) | corriger le client : ce n'est pas une panne de l'API (EX-01) |

## 5. Déployer une nouvelle version du modèle
Sur la VM (le serveur MLflow y est joignable, `MLFLOW_TRACKING_URI=http://127.0.0.1:5000`) :
1. Vérifier la décision : `python -m velov.promote --from-gold` (challenger, champion et persistance sur la
   même fenêtre). Si elle dit PROMOUVOIR et qu'on est d'accord : `python -m velov.promote --from-gold --apply`
   (l'ancien champion prend l'alias `previous-champion`, la raison est taguée sur la version).
2. Livrer : `git pull origin main && ./scripts/release.sh` (export de `@champion`, image
   `velov-api:m<version>-<commit>`, redémarrage de l'API, attend le healthcheck).
3. Contrôler : `curl -s --cacert certs/velov.crt https://$VM/v1/model` -> `registry.version` est la nouvelle version.
4. Retour arrière (rollback) :
   - le plus rapide, sans build : `docker image ls velov-api`, puis
     `API_IMAGE=velov-api:m<ancienne version>-<commit> docker compose up -d --no-build --wait api` ;
   - par le registre : `python -m velov.promote --rollback` (champion <- previous-champion), puis
     `./scripts/release.sh`. `./scripts/release.sh previous-champion` livre l'ancien modèle sans toucher aux alias.

### Serveur MLflow
| Vérification | Commande | Attendu |
|---|---|---|
| La stack tourne | `docker compose -f compose.yaml -f compose.mlflow.yaml ps` | `db` healthy, `mlflow` Up (healthy), `mlflow-db-init` Exited (0) |
| Le serveur répond | `curl -s localhost:5000/health` | `OK` |
| 403 `Invalid Host header` | en-tête Host absent de `--allowed-hosts` (MLflow >= 3.5) | ajouter l'hôte:port dans `compose.mlflow.yaml` |

`docker compose down -v` supprime aussi le registre (base `mlflow` dans le volume `pgdata`, artefacts dans
`mlartifacts`) : ne jamais l'utiliser sur la VM.

## 6. Contacts et escalade
- Binôme Demerges / Faucon / Sultana (dépôt `gdemerges/velov-demerges-faucon-sultana`), canal Teams du cours.
- VM, réseau de l'école, accès Proxmox : l'enseignant (Mohamed Gassem).

## 7. Pipeline de données (S3)

### La collecte s'est arrêtée

Signal : l'alerte `CollecteArretee` (dernier relevé de plus de 3 h, lu par `dbt source freshness` à chaque
build horaire ; détail dans `logs/dbt_freshness.last.txt`). Vérifier à la main :
`cd dbt && dbt source freshness --profiles-dir .` (PASS si le dernier relevé a moins de 2 h).

| Étape | Commande | Attendu |
|---|---|---|
| Le collecteur tourne | `docker compose --profile collect ps collector` | `Up` |
| Dernier relevé | `docker compose exec db psql -U velov -d velov -c "select max(observed_at), count(*) from bronze.station_status"` | heure UTC pleine récente |
| Cause | `docker compose logs --tail 50 collector` | une trace `Relevé grandlyon échoué` indique l'API ou le réseau |
| Relancer | `docker compose --profile collect up -d collector` | `restart: unless-stopped` le relance seul après un crash |

Un relevé manqué ne peut pas être récupéré (la source ne fournit que l'état courant) : le trou reste dans
bronze et gold n'y fabrique pas de cible. Relancer vite limite la perte ; chaque jour sans collecte manque à l'entraînement.

### Enrichissements (référentiel, altitude, prévision météo)
Le collecteur les écrit après chaque relevé. Un échec est journalisé
(`Enrichissement « ... » échoué : relevé conservé`) et ne fait jamais perdre le relevé des stations.

| Vérification | Commande | Attendu |
|---|---|---|
| Référentiel et altitudes | `docker compose exec db psql -U velov -d velov -c "select count(*), count(elevation_m) from bronze.station_info"` | ~459 stations, toutes avec une altitude |
| Prévisions | `docker compose exec db psql -U velov -d velov -c "select max(issued_at), count(*) from bronze.weather_forecast"` | `issued_at` = heure du dernier relevé, 3 lignes par heure |
| Features | `cd dbt && dbt build --profiles-dir .` | `gold_features_hourly` construite, `features_no_lookahead` PASS |
| Build planifié | `crontab -l` ; `tail -5 logs/dbt_build.log` | `55 * * * * .../scripts/dbt_build.sh` ; une ligne `OK ... PASS=34` par heure |

`dbt build` tourne toutes les heures à :55 (crontab de la VM, `scripts/dbt_build.sh`). Une ligne `ÉCHEC` dans
`logs/dbt_build.log` renvoie au détail dans `logs/dbt_build.last.txt`. Gold garde alors sa dernière version valide
(tests bloquants) : on corrige la cause (section « `dbt build` échoue » ci-dessous), puis on relance le script à la main.
`SAUTÉ` signifie que le build précédent n'était pas fini : à surveiller s'il se répète.

Ajouter un événement (match, grève TCL, travaux) : une ligne par jour dans `dbt/seeds/events_lyon.csv`, **avec sa
source**, puis `dbt seed --profiles-dir .`. Mettre à jour les gares et universités : `python scripts/refresh_poi.py`,
puis relire le diff.

### Rejouer une journée
Le rejeu ne duplique rien (clé primaire station + heure, `ON CONFLICT DO NOTHING`) :
```bash
python -m velov.ingest --source simulator --start 2026-06-01 --days 1   # relecture d'une source rejouable
cd dbt && dbt build --profiles-dir .                                     # reconstruit silver et gold depuis bronze
```
Pour corriger des données déjà écrites en bronze, supprimer d'abord les lignes de la période
(`delete from bronze.station_status where observed_at >= '...' and observed_at < '...'`), puis relancer l'ingestion.
Vérifier ensuite l'idempotence : `./scripts/check_idempotence.sh`.

### `dbt build` échoue
| Symptôme | Cause probable | Action |
|---|---|---|
| `FAIL n value_between_...capacity` | relevés aberrants en bronze (n > 5) | `select * from silver.silver_station_status where capacity not between 1 and 80`, corriger ou purger la source, relancer |
| `Contract Error` sur gold | colonne ou type différent du contrat | comparer `dbt/models/gold/gold.yml` et `src/velov/contract.py` |
| `SKIP relation gold...` | un test silver est en échec en amont | gold garde sa dernière version valide ; traiter l'échec silver |
| `train --from-gold` : `SchemaErrors` | table gold hors contrat | l'entraînement s'arrête volontairement (EX-12) ; lire le détail des violations |

### Capteur bloqué

Le test dbt `capteur_bloque` (avertissement, il ne bloque pas gold) liste les stations dont `bikes_available` est
identique depuis au moins 12 relevés consécutifs et l'est encore au dernier relevé, hors station vide ou pleine.
`scripts/dbt_build.sh` pousse leur nombre (`velov_capteurs_bloques`, -1 si le test n'a pas tourné) ; l'alerte
`CapteurBloque` part sur Discord dès le build suivant.

- Voir les stations : `cd dbt && dbt show --profiles-dir . --select capteur_bloque` (station, valeur figée, depuis
  quand, nombre de relevés).
- Conduite : vérifier que la source renvoie bien la même valeur au relevé suivant
  (`python -m velov.ingest --source grandlyon` fait un relevé immédiat) ; si oui, ouvrir un ticket au gestionnaire et exclure la station de l'analyse des alertes du
  monitor (section 10) ; ne pas réentraîner.
- Seuil de 12 relevés choisi sur l'historique simulé (palier normal le plus long : 10 h). Sur les vraies stations,
  si l'alerte se déclenche sur des stations calmes la nuit, relever le seuil dans `dbt/tests/capteur_bloque.sql`.

## 8. Performance et capacité (EX-16)

- **SLO** : 95 % des `POST /v1/predict` sous **200 ms**, moins de **1 %** d'erreurs.
- **Capacité mesurée** (1 worker, 1 cœur, ORT 1 thread, mesure locale, README section Performance) :
  **~42 req/s sous le SLO**, plafond **74 req/s** ; au-delà la latence explose (p95 610 ms à 100 usagers).
- **Près du plafond** (débit > 35 req/s par worker, ou p95 qui monte) :
  1. comparer `X-Process-Time-Ms` (temps dans l'API) à la latence vue par le client : s'ils sont proches, l'API calcule
     lentement (CPU, `docker stats`) ; si l'écart grandit, les requêtes attendent leur tour (file) ;
  2. vérifier que le conteneur n'est pas bridé : `docker exec <api> cat /sys/fs/cgroup/cpu.stat` (`nr_throttled`) ;
     `ORT_INTRA_OP_THREADS` doit valoir 1 ;
  3. ajouter un worker et un cœur (`compose.workers.yaml`, `docker update --cpus 2`) en surveillant la mémoire
     (~100 Mo par worker : 211 Mio mesurés à deux workers contre 99 à un). Gain mesuré à 150 usagers :
     **117 req/s au lieu de 74, p95 550 ms au lieu de 1 400 ms**. Ça repousse le plafond mais ne suffit pas à
     tenir le SLO à 150 usagers : prévenir avant d'atteindre ~100 req/s, même à deux workers ;
  4. la journalisation (75 % du temps d'une prédiction) est le prochain goulot : pool de connexions.

## 9. Remplacer le modèle : stratégie et retour arrière (EX-18)

Une seule VM, un seul conteneur API, pas de répartiteur de charge : un **canary** (x % du trafic vers le
nouveau modèle) demanderait un proxy qu'on n'a pas. On fait donc **shadow, puis bascule**, avec retour arrière
par l'image précédente.

| Phase | Ce qui tourne | Durée | On passe à la suite si |
|---|---|---|---|
| 0. Hors ligne | `velov.promote` : challenger, champion et persistance sur la même fenêtre (EX-14) | — | décision PROMOUVOIR |
| 1. Shadow | le challenger est livré dans une 2e image (`API_IMAGE=velov-api:m<v>-<commit>`, `API_PORT=8001`) ; un rejeu des requêtes de la veille (table `predictions`) lui est envoyé, ses réponses ne servent à personne | 24 h | MAE à H+1 du challenger <= MAE du champion sur les mêmes requêtes, 0 erreur 5xx, p95 sous le SLO (paliers de la section 8 sur le port 8001) |
| 2. Bascule | `./scripts/release.sh` (section 5) : le challenger devient l'API | — | `/v1/model` donne la nouvelle version |
| 3. Surveillance | le nouveau modèle sert seul ; l'ancienne image reste sur la VM (`docker image ls velov-api`) | 48 h | aucun seuil franchi |

**Signaux et seuils de retour arrière** (pendant la phase 3, on revient en arrière dès qu'un seuil est franchi, sans débat) :

| Signal | Où le lire | Seuil |
|---|---|---|
| `/ready` en 503 ou conteneur qui redémarre | `docker compose ps`, `curl /ready` | dès la première occurrence |
| Erreurs 5xx sur `/v1/predict` | `docker compose logs api` | > 1 % sur 15 min |
| Latence p95 | paliers de la section 8 (et Prometheus à partir de S6) | > 200 ms sous la charge habituelle |
| Erreur du modèle | MAE à H+1 : `predictions` jointes à `bronze.station_status` une heure après | > MAE du champion précédent + 10 % sur 24 h |
| Prédictions aberrantes | `select model_version, avg(predicted_bikes), count(*) from predictions group by 1` | moyenne qui s'écarte de plus de 30 % de la veille |

**Commande de retour arrière** (moins d'une minute, sans build ni registre) :
```bash
docker image ls velov-api                                               # l'image d'avant : m<ancienne version>-<commit>
API_IMAGE=velov-api:m<ancienne version>-<commit> docker compose up -d --no-build --wait api
curl -s --cacert certs/velov.crt https://$VM/v1/model                  # registry.version = l'ancienne version
python -m velov.promote --rollback                                      # puis remettre le registre d'accord (@champion)
```
Noter dans le registre la raison du retour arrière (tag `rollback` sur la version) et ouvrir un ticket :
un modèle retiré ne revient qu'avec une nouvelle décision `velov.promote`.

## 10. Alertes et surveillance du modèle (EX-20, EX-21)

Règles : `docker/prometheus/alerts.yml`, vérifiées par
`docker compose exec prometheus promtool check rules /etc/prometheus/alerts.yml` après chaque modification
(puis `docker compose restart prometheus`). État : `http://<hôte>:9090/alerts`.

| Alerte | Déclenche quand | Premier geste | Ensuite |
|---|---|---|---|
| `ApiInjoignable` | `up{job="velov-api"} == 0` pendant 1 min | `docker compose ps api`, `docker compose logs --tail 100 api` | `docker compose up -d api` ; si l'image est en cause : image précédente (section 5) |
| `LatenceHorsSLO` | moins de 95 % des `/v1/predict` sous 200 ms pendant 5 min | panneau « Débit par route » : le débit dépasse-t-il ~35 req/s ? | section 8, « près du plafond » ; si le débit est normal : `docker stats`, journaux du proxy (`rt` vs `urt`) |
| `Erreurs5xx` | plus de 1 % de 5xx sur `/v1/predict` pendant 5 min | `docker compose logs api \| grep -i error` | base indisponible ou modèle : section 4 ; après une livraison : retour arrière immédiat (section 9) |
| `LatenceBudgetBrule` | plus de 30 % de requêtes lentes sur 1 h **et** sur 5 min | comme `LatenceHorsSLO` | c'est le signal à traiter en premier : le budget du mois fond |
| `CollecteArretee` | le dernier relevé de `bronze.station_status` a plus de 3 h | `docker compose --profile collect ps collector` | section 7, « La collecte s'est arrêtée » ; un relevé manqué est perdu : relancer d'abord |
| `ModeleDegrade` | le dernier `velov.monitor` a levé une alerte (code 1) | `reports/<date>/monitor.txt` | tableau « Le modèle » ci-dessous |
| `MonitorAbsent` | aucun monitor ayant jugé le modèle depuis 26 h | `tail logs/monitor.log`, `crontab -l` | `logs/monitor.last.txt` ; `RIEN-À-JUGER` : l'API ne journalise plus (section 4) |
| `DbtBuildEnEchec` | le dernier `dbt build` planifié a échoué | `logs/dbt_build.last.txt` | section 7, « `dbt build` échoue » |
| `DbtBuildAbsent` | aucun `dbt build` depuis 3 h | `crontab -l`, `systemctl status cron` | relancer `scripts/dbt_build.sh` à la main |
| `CapteurBloque` | au moins une station figée depuis 12 relevés (test dbt `capteur_bloque`) | `dbt show --select capteur_bloque` | section 7, « Capteur bloqué » |

**Notifications Discord.** Prometheus envoie les alertes à Alertmanager (`docker/alertmanager/alertmanager.yml`),
qui les regroupe et poste dans le salon Discord de l'équipe, avec un second message quand l'alerte retombe.
Rappel toutes les 4 h pour le service, toutes les 24 h pour le modèle et dbt. Les tâches planifiées poussent leur
résultat dans le Pushgateway (port 9091, local à la VM), que Prometheus lit.
- **Webhook** : `secrets/discord_webhook_url` sur la VM, hors de git, lisible par le conteneur (mode 644). Quiconque
  a l'URL peut écrire dans le salon : en cas de fuite, la supprimer dans Discord (Paramètres du salon,
  Intégrations, Webhooks), en créer une autre et remplacer le fichier. Alertmanager relit le fichier à chaque envoi.
- **Tester la chaîne sans incident** :
  `docker compose exec alertmanager amtool alert add alertname=TestDiscord severity=test --annotation=summary="test, à ignorer" --annotation=runbook="-" --alertmanager.url=http://localhost:9093`
  (message sous 30 s).
- **Vérifié le 20/11 de bout en bout** : semaine « déménagement » rejouée, monitor en code 1 à 11:06:38,
  `ModeleDegrade` en firing à 11:07:02, message Discord dans les 30 s suivantes ; semaine normale rejouée à 11:08:25,
  message « Résolue » à 11:10:53 (`alertmanager_notifications_total{integration="discord"}` : 0 échec).
- **Silence pendant une intervention prévue** :
  `docker compose exec alertmanager amtool silence add alertname=ApiInjoignable --duration=1h --comment="maintenance" --alertmanager.url=http://localhost:9093`.
- **Après une modification** de `prometheus.yml` ou `alerts.yml` : `docker compose restart prometheus` (le fichier
  est monté, le conteneur ne le relit pas tout seul) ; de `alertmanager.yml` : `docker compose restart alertmanager`.

**Burn rate : facteur et fenêtres.** Le SLO tolère 5 % de requêtes lentes : c'est le budget d'erreur. Un facteur 6
signifie que le budget est consommé six fois trop vite (30 % de requêtes lentes) : à ce rythme, le budget d'une
semaine part en un peu plus d'une journée. On l'exige à la fois sur 1 h, pour ne pas alerter sur un pic, et sur
5 min, pour que l'alerte retombe dès que la cause est corrigée (la fenêtre longue, elle, mettrait une heure à
oublier). Un facteur plus bas (2 à 3, sur 6 h) attraperait les dégradations lentes, mais n'a pas de sens tant que
Prometheus ne garde que 15 jours et que le trafic de la VM est celui des tests. À revoir avec un trafic réel.

**Le modèle (`velov.monitor`).** Il se lance sur la VM, avec la base joignable en local :
```bash
pip install -r requirements-monitoring.txt && set -a && . ./.env && set +a
export DATABASE_URL=postgresql+psycopg://velov:$POSTGRES_PASSWORD@127.0.0.1:5432/velov
python -m velov.monitor --db "$DATABASE_URL" --data data/velov_history.csv --model-dir <dossier du modèle servi> --out reports/
```
`--model-dir` doit contenir le `model.onnx` et le `metadata.json` **servis** :
`docker compose cp api:/app/models/. models/served/`. `--data` correspond aux données d'entraînement indiquées par
`/v1/model` (champ `data`) ; le monitor prévient si l'empreinte diffère.
Code de sortie : 0 tout va bien, 1 alerte de performance, 2 rien à surveiller.

| Ce que dit le rapport | Qui | Conduite à tenir |
|---|---|---|
| Colonnes en dérive (score > 0,1), erreur stable | équipe data, dans la semaine | lire `reports/drift.html` : saisonnalité attendue (température) ou défaut de qualité (contrats S3) ? une note dans la model card ; **pas de réentraînement automatique** |
| Ratio global modèle / persistance > 0,87 (fenêtre de 3 jours) | équipe data, sous 24 h | comparer à l'entraînement (0,71) ; réentraîner (`velov.retrain`), puis la règle de S4 décide (`velov.promote`) et un membre du binôme valide ; `release.sh` |
| Une station nettement au-dessus de la persistance (ratio > 1,19, au moins 64 prédictions) | équipe data, sous 24 h | `reports/stations.csv` donne les stations ; la cause se lit dans la table `predictions` (requête ci-dessous). **Capteur bloqué** (une seule valeur de `bikes_available` pendant des heures) : exclure la station et ouvrir un ticket, ne pas réentraîner. **Capacité réduite** (`capacity` en baisse : chantier, bornes hors service) : ne pas réentraîner, la situation est temporaire et un modèle appris dessus serait faux à la fin des travaux ; noter stations et dates dans la model card, accepter l'alerte sur ces stations jusqu'à la fin des travaux, puis vérifier que leur ratio redescend. **Changement d'usage** (capteur et capacité normaux, stations d'un même profil, ex. bureaux) : réentraîner sur des données récentes |
| Code 2 (aucune prédiction) | astreinte | l'API ne journalise plus : section 4, « Prédictions non journalisées » |

Distinguer les trois causes d'une alerte par station (remplacer `4,5,6` par les stations de `stations.csv`) :
```bash
docker compose exec -T db psql -U velov -d velov <<'SQL'
with p as (
  select distinct on (station_id, observed_at) station_id, observed_at, capacity, bikes_available
  from predictions
  where observed_at > now() - interval '3 days' and station_id in (4,5,6)
  order by station_id, observed_at, created_at desc
), paliers as (
  select *, count(*) filter (where change) over (partition by station_id order by observed_at) as palier
  from (select *, bikes_available is distinct from lag(bikes_available)
                  over (partition by station_id order by observed_at) as change from p) x
)
select station_id, min(capacity) as cap_min, max(capacity) as cap_max, max(n) as plus_long_palier_h
from (select station_id, capacity, count(*) over (partition by station_id, palier) as n from paliers) t
group by station_id order by station_id;
SQL
```
- `cap_min < cap_max` : capacité réduite pendant la fenêtre (chantier, bornes hors service).
- `plus_long_palier_h` au-delà de 12 h : capteur bloqué. Sur l'historique simulé, le plus long palier normal
  est de 10 h ; sur les vraies stations, une station vide toute la nuit peut aussi rester à 0 : vérifier l'heure.
- Ni l'un ni l'autre : changement d'usage.

Requête testée le 10/12 sur un PostgreSQL local, table `predictions` remplie avec 3 jours d'historique simulé où
capteur et chantier sont injectés : palier de 24 h sur une station figée, capacité 28 puis 14 sur une station en
chantier, palier de 3 h sur une station normale. Pas encore lancée sur la base de la VM.

Une dérive ne promeut jamais un modèle toute seule : la règle de S4 et un humain décident.

Seuils et fenêtre calibrés par backtest ([ADR-0005](adr/0005-seuils-monitoring.md)) ; après un changement de
données (vraies stations) : `python -m velov.backtest`, puis reporter les seuils dans `velov/monitor.py`.

**Exécution quotidienne.** La crontab de la VM lance `scripts/monitor_daily.sh` chaque jour à 6 h 10 UTC. Il juge
le modèle que sert l'API à cet instant (copié depuis le conteneur), écrit le rapport dans `reports/<date>/` et
ajoute une ligne à `logs/monitor.log`.

| Ligne du journal | Code | Où d'autre | Conduite |
|---|---|---|---|
| `OK modèle …, ratio …` | 0 | — | rien |
| `ALERTE modèle …, ratio … : station …` | 1 | `journalctl -t velov-monitor` | tableau ci-dessus (ratio global ou stations) |
| `RIEN-À-JUGER` | 2 | — | l'API ne journalise plus, ou aucune vérité à H+1 : section 4 |
| `ERREUR` | 3 ou autre | `journalctl -t velov-monitor` | `logs/monitor.last.txt` ; conteneur `api` arrêté : `docker compose up -d api` |

Vérifié le 20/11 : semaine « déménagement » rejouée, le script sort en code 1, et l'alerte (7 stations) se retrouve
dans `logs/monitor.log` et dans `journalctl`.

## 11. Clé d'API divulguée (TP8, EX-23, EX-24)

La clé protège `/v1/predict` et `/v1/predict/batch` ([ADR-0007](adr/0007-securite.md)). Une seule clé est valide à la
fois : la changer coupe tous les clients qui ont l'ancienne, ce qui est le but en cas de fuite.

| Étape | VM | Cloud (Fargate) |
|---|---|---|
| **Symptôme** | la clé apparaît là où elle ne devrait pas (commit, capture, message Teams, journal) ; alerte du job `secrets` (gitleaks) ; pic de `/v1/predict` en 200 depuis une adresse inconnue | idem, et `GetSecretValue` inattendu dans CloudTrail |
| **Diagnostic** (5 min) | `docker compose logs proxy \| grep 'POST /v1/predict' \| awk '{print $1}' \| sort \| uniq -c` : qui appelle ? ; `git log -S "<début de la clé>" --all` : depuis quand dans l'historique ? | `aws cloudtrail lookup-events --lookup-attributes AttributeKey=EventName,AttributeValue=GetSecretValue --max-results 20` : qui a lu le secret ? |
| **Action** : nouvelle clé, ancienne refusée | `sed -i "s/^API_KEY=.*/API_KEY=$(openssl rand -hex 32)/" .env`, puis `docker compose up -d --no-build --wait api` (recrée le conteneur avec la nouvelle variable ; `restart` ne relit pas `.env`) | `aws secretsmanager put-secret-value --secret-id velov/$B/api-key --secret-string "$(openssl rand -hex 32)"`, puis `aws ecs update-service --cluster velov-$B --service api --force-new-deployment` (la valeur n'est lue qu'au démarrage d'une tâche) ; attendre `aws ecs wait services-stable` |
| **Prévenir les clients** | nouvelle clé transmise par un canal sûr (gestionnaire de mots de passe de l'équipe), jamais par Teams ni par courriel | idem |
| **Vérification** | depuis le poste, par le proxy : ancienne clé → `401`, nouvelle → `200` (section 3) | sur l'IP de la tâche (`./scripts/task_ip.sh`) : ancienne → `401`, nouvelle → `200` ; `./scripts/securiser_aws.sh preuves` |
| **Nettoyer** | si la clé est dans l'historique git : elle est déjà révoquée, c'est l'essentiel ; réécrire l'historique (`git filter-repo`) seulement si le dépôt est public, et noter l'incident ici | idem |
| **Escalade** | accès anormaux avant la révocation : prévenir l'enseignant (responsable du service) et conserver les journaux du proxy (`docker compose logs proxy > incident-<date>.log`) | idem, plus les événements CloudTrail |

**Mettre une clé en place** (premier déploiement) :
- sur la VM : `echo "API_KEY=$(openssl rand -hex 32)" >> .env`, puis `./scripts/release.sh` ;
- dans le cloud : `./scripts/securiser_aws.sh cle`. Le script crée le secret, autorise le rôle d'exécution à le lire,
  puis enregistre une nouvelle révision de la tâche.

Pour lire la clé courante, la mettre dans une variable du terminal, jamais dans un fichier :
- VM : `export API_KEY=$(grep ^API_KEY= .env | cut -d= -f2-)` ;
- cloud : `export API_KEY=$(aws secretsmanager get-secret-value --secret-id velov/$B/api-key --query SecretString --output text)`.

**Rotation planifiée, sans coupure** (clé qui arrive à échéance, départ d'un membre de l'équipe : pas de fuite) :

1. VM : dans `.env`, `API_KEY_PREVIOUS=<clé actuelle>` puis `API_KEY=$(openssl rand -hex 32)`, et
   `docker compose up -d --no-build --wait api`. Les deux clés sont acceptées.
2. Donner la nouvelle clé aux clients (canal sûr).
3. Suivre `velov_api_key_previous_total` (Prometheus, `http://<hôte>:9090/graph`, `increase(velov_api_key_previous_total[1h])`) :
   l'ancienne clé ne sert plus quand l'augmentation reste à 0.
4. Retirer `API_KEY_PREVIOUS` de `.env`, puis `docker compose up -d --no-build --wait api`. L'ancienne clé est alors en
   401.

Sur Fargate, même chose avec une variable `API_KEY_PREVIOUS` injectée depuis un second secret, le temps de la
transition. L'API refuse de démarrer si `API_KEY_PREVIOUS` est trop courte ou égale à `API_KEY` : c'est une erreur de
manipulation. **Après une fuite, ne jamais poser `API_KEY_PREVIOUS`** : tableau ci-dessus.

**Durée de la rotation** (Should, à mesurer) : temps entre la décision et le moment où l'ancienne clé est refusée
partout, VM comprise. Mesure : `date +%T` avant la première commande, puis boucle
`until [ "$(curl -s -o /dev/null -w '%{http_code}' ... -H "X-API-Key: $ANCIENNE")" = 401 ]; do sleep 1; done; date +%T`,
sur la VM et sur la tâche. Ordre de grandeur attendu : quelques secondes sur la VM, 2 à 5 minutes sur Fargate
(démarrage d'une tâche, puis arrêt de l'ancienne). **Mesuré : à compléter (VM : … s, Fargate : … min).**

