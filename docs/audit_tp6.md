# Audit : la supervision écrite par une IA (TP6, Should, IA imposée)

Code audité : celui de la diapositive TP6 · 09, recopié ci-dessous avec des numéros de ligne. Demande faite à
l'assistant : « métriques, alerte de lenteur, alerte de dérive ».

```text
 1  Instrumentator().instrument(app).expose(app)                       # main.py
 2
 3  - alert: LatenceElevee                                             # alerts.yml
 4    expr: histogram_quantile(0.95, rate(http_request_duration_seconds_bucket[5m])) > 0.2
 5  - alert: CpuElevee
 6    expr: 100 - avg(rate(node_cpu_seconds_total{mode="idle"}[5m])) * 100 > 80
 7    for: 5m
 8
 9  from evidently.report import Report                                # monitor_ia.py
10  from evidently.metric_preset import DataDriftPreset
11  r = Report(metrics=[DataDriftPreset()])
12  r.run(reference_data=train_df, current_data=prod_df)
13  if r.as_dict()["metrics"][0]["result"]["number_of_drifted_columns"] > 0:
14      send_alert("Dérive détectée : réentraîner le modèle")
```

Audit rédigé par un assistant (Claude Code), avec l'accord du binôme. Chaque défaut a été vérifié contre notre
stack du TP6, le 08/12/2026 :
- versions installées : `prometheus-fastapi-instrumentator` 8.1.0, `evidently` 0.7.23 ;
- fichiers relus : `docker/prometheus/prometheus.yml`, `docker/nginx/velov.conf`.

Référence corrigée : `src/velov/api/main.py` (instrumentation), `docker/prometheus/alerts.yml` (règles et alertes)
et `src/velov/monitor.py` (dérive et erreur réelle).

## 1. Les six défauts

| # | Ligne | Défaut | Effet | Correction | Raison |
|---|---|---|---|---|---|
| 1 | 1 `.expose(app)`, sans exclusion | `/metrics` est servi par l'API à tous ceux qui la joignent, et s'instrumente lui-même | Derrière le proxy, `https://<VM>/metrics` livrerait à n'importe qui le débit par route, les codes d'erreur et la version du modèle (EX-19 exige un 404). Chaque passage de Prometheus, toutes les 15 s, ajoute aussi une requête `/metrics` aux statistiques de latence. | `Instrumentator(excluded_handlers=["/metrics"])`, et `location = /metrics { return 404; }` dans Nginx. Prometheus lit `api:8000` par le réseau interne du compose. | Les métriques sont un outil d'exploitation, pas une route publique. Ce qui sert à mesurer ne doit pas fausser la mesure. |
| 2 | 1 et 4 : buckets par défaut, seuil à 0,2 s | La métrique `http_request_duration_seconds` a pour buckets `(0.1, 0.5, 1)` (vérifié dans `metrics.default`). Il n'y a pas de borne à 0,2 s. | `histogram_quantile` interpole linéairement entre 0,1 et 0,5 s. Un p95 « de 0,19 s » peut être réellement de 0,4 s : l'alerte ne sait pas dire si le SLO de 200 ms est tenu. | Des buckets qui contiennent la borne du SLO : `instrument(app, latency_lowr_buckets=(0.01, 0.025, 0.05, 0.1, 0.2, 0.5, 1))`. On mesure ensuite la part de requêtes sous `le="0.2"`, plutôt qu'un quantile interpolé. | Un SLO se vérifie sur un compte exact (requêtes sous 200 ms, divisées par le total), pas sur une estimation entre deux buckets éloignés. |
| 3 | 4 `histogram_quantile(0.95, rate(..._bucket[5m]))` | Pas de `sum by (le)` ni de filtre sur la route | Le quantile est calculé séparément pour chaque série (`handler`, `method`) : une alerte par route, `/health` et `/ready` compris. Le SLO porte sur `POST /v1/predict` seul ; un `/health` lent pourrait déclencher l'alerte, et un `/v1/predict` lent parmi beaucoup de `/health` rapides passerait inaperçu dans une agrégation globale. | Règle d'enregistrement sur la seule route du SLO : `sum(rate(http_request_duration_seconds_bucket{handler="/v1/predict",le="0.2"}[5m])) / sum(rate(http_request_duration_seconds_count{handler="/v1/predict"}[5m]))` (notre `velov:latence_sli:ratio_rate5m`). | L'alerte doit dire « le SLO est menacé », sur le périmètre exact du SLO. |
| 4 | 3-4 : pas de `for:` ni d'annotations | L'alerte se déclenche dès une seule évaluation au-dessus du seuil | Un pic de quelques secondes (démarrage, ramasse-miettes, une requête lourde) réveille quelqu'un pour rien, puis l'alerte se résout seule : à force, plus personne ne regarde. Sans annotation, celui qui la reçoit ne sait ni ce qu'elle veut dire ni quoi faire. | `for: 5m`, `labels: {severity: page}`, `annotations` avec un résumé et le lien vers la section du runbook. Ajouter une alerte de burn rate sur deux fenêtres (1 h et 5 min) pour la consommation rapide du budget. | Une alerte doit appeler une action. Le `for` et le burn rate séparent la dégradation durable du bruit. |
| 5 | 5-7 `CpuElevee` sur `node_cpu_seconds_total` | Métrique de node_exporter, absent de notre stack (Prometheus lit `velov-api`, `pushgateway` et `alertmanager`) ; et le CPU est une cause, pas un symptôme | L'expression ne renvoie aucune série : l'alerte **ne se déclenche jamais**, sans aucun message, et donne une fausse impression de couverture. Même avec node_exporter, un CPU à 85 % avec un SLO tenu n'est pas un incident, alors qu'une API qui ne répond plus à CPU 0 en est un. | Supprimer `CpuElevee`. Alerter sur les symptômes vus de l'usager : `ApiInjoignable` (`up{job="velov-api"} == 0`, `for: 1m`), `LatenceHorsSLO`, `Erreurs5xx`. Le CPU se consulte au diagnostic (`docker stats`, runbook). | On alerte sur ce que vit l'usager. Une règle qui porte sur une métrique absente doit être détectée (`absent()`), sinon elle protège en apparence seulement. |
| 6 | 9-14 : dérive Evidently, puis « réentraîner le modèle » | Quatre problèmes dans une seule règle | **(a)** `evidently.report` et `evidently.metric_preset` n'existent plus dans Evidently 0.7.23 : `ModuleNotFoundError`, le monitor plante avant toute mesure. **(b)** `DataDriftPreset` teste toutes les colonnes et l'alerte part dès **une** colonne en dérive (`> 0`). Avec une dizaine de tests à 5 %, une fausse alarme est presque assurée à chaque run. **(c)** La référence est le jeu d'entraînement, simulé : les données réelles en diffèrent toujours. **(d)** Une dérive des entrées ne prouve pas que le modèle se trompe, et « réentraîner » sans mesurer l'erreur réelle peut remplacer un bon modèle par un moins bon. | Mesurer l'**erreur réelle** à H+1 sur les prédictions journalisées, face à la persistance (`velov.monitor` : ratio MAE modèle / persistance, seuil 0,87 sur 3 jours, calibré par backtest, ADR-0005). Garder la dérive comme diagnostic : features choisies, part des colonnes en dérive plutôt que `> 0`, fenêtre de référence récente. Réentraîner (`velov.retrain`), puis laisser la règle de promotion décider, avec un humain qui valide (`velov.promote --apply`). | La dérive est un indice, l'erreur réelle est la preuve. Une alerte qui demande d'agir doit reposer sur un signal qui baisse quand le service se dégrade vraiment. |

## 2. Défauts en plus, hors des six

- **`send_alert` n'est défini nulle part** : on ne sait pas où part l'alerte, ni si elle part. Chez nous, le monitor
  pousse `velov_monitor_alert` dans le Pushgateway, puis Alertmanager envoie sur Discord (chemin vérifié de bout en
  bout, runbook section 10).
- **Pas d'alerte si le monitor ne tourne plus** : un monitor planté se tait, ce qui ressemble à « pas de dérive ».
  Notre `MonitorAbsent` se déclenche si le dernier run date de plus de 26 h.
- **`as_dict()["metrics"][0]`** dépend de l'ordre interne du rapport Evidently, qui change d'une version à l'autre.
- **`train_df` et `prod_df` non définis** : rien ne dit sur quelle fenêtre ni combien de lignes. Sous 1 000 lignes,
  Evidently renvoie une p-value et non une distance (relevé au TP6).

## 3. La demande réécrite

> Instrumente l'API FastAPI avec `prometheus-fastapi-instrumentator`, sans exposer `/metrics` au public (Nginx le
> renvoie en 404) et sans l'instrumenter lui-même. Les buckets de latence doivent contenir la borne du SLO (200 ms).
> SLO : 95 % des `POST /v1/predict` sous 200 ms, et moins de 1 % de 5xx.
> - Écris des règles d'enregistrement pour ces deux SLI, **sur `/v1/predict` seul**, et des alertes sur ces SLI avec
>   `for: 5m`, une sévérité et une annotation vers le runbook. Ajoute un burn rate sur deux fenêtres et une alerte
>   « API injoignable ».
> - Pas d'alerte sur le CPU.
> - Vérifie les règles avec `promtool check rules`.
> - Pour le modèle : mesure l'erreur réelle à H+1 face à la persistance, sur les prédictions journalisées, avec un
>   seuil calibré sur un historique. La dérive Evidently 0.7 (`from evidently import Report`) reste un diagnostic,
>   jamais un ordre de réentraîner.
> - Alerte aussi quand le monitor ne tourne plus.
