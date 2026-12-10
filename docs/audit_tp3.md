# Audit : une jointure écrite par une IA (TP3, exercice, IA imposée)

Fichier audité : `exercices/s3_audit/features_ia.sql` du dépôt du cours (branche `upstream/s7-prep`). Demande faite à
l'assistant : « Ajoute à la table horaire la moyenne des vélos sur l'heure et la météo. » La requête tourne, et le
score hors ligne s'améliore.

La requête vise le pipeline DuckDB du cours (bronze JSON, `velov_dbt`), pas notre pipeline PostgreSQL. Elle a donc
été exécutée dans le dépôt du cours le 08/12/2026 :
- **Environnement** : copie par `git archive`, venv isolé (`duckdb` 1.5.6, `dbt-duckdb` 1.11.0).
- **Données** : `python -m velov.ingest --replay data/fixtures`, soit 48 h de bronze de démonstration (5 et
  6 octobre 2026, heure d'été).
- **Pipeline** : `dbt build`, avec 11 PASS, 2 WARN et 0 erreur.

Les chiffres ci-dessous comparent sa sortie à `station_hourly`, la table gold du cours, construite point-in-time.
Audit rédigé par un assistant (Claude Code), avec l'accord du binôme.

```sql
14  with releves as (
15      select
16          cast(s.station_id as integer)  as station_id,
17          to_timestamp(s.last_reported)  as reported_at,
18          s.num_bikes_available          as bikes_available
19      from (
20          select unnest(data.stations) as s
21          from read_json('data/bronze/station_status/*/*.json')
22      )
23  ),
25  meteo as (
26      select
27          cast(strptime(unnest(hourly.time), '%Y-%m-%dT%H:%M') as timestamp) as heure,
28          unnest(hourly.temperature_2m)                                      as temperature,
29          unnest(hourly.precipitation)                                       as precipitation
30      from read_json('data/bronze/weather/*/*.json')
31  )
33  select
34      h.station_id, h."timestamp", h.capacity, h.bikes_available,
38      avg(r.bikes_available)    as bikes_mean_hour,
39      m.temperature,
40      m.precipitation > 0       as is_raining
41  from station_hourly h
42  left join releves r
43      on  r.station_id = h.station_id
44      and r.reported_at >= h."timestamp"
45      and r.reported_at <  h."timestamp" + interval 1 hour
46  left join meteo m
47      on m.heure = h."timestamp" at time zone 'Europe/Paris'
48  group by all
```

## 1. Mesures

| Mesure (931 lignes station × heure, 910 avec une cible à H+1) | Valeur |
|---|---|
| MAE de la persistance (`bikes_available` → vélos à H+1) | 2,10 |
| MAE de `bikes_mean_hour` seule, utilisée telle quelle comme prédiction | **1,16** (45 % de mieux que la persistance, sans modèle) |
| Corrélation avec la cible : `bikes_available` / `bikes_mean_hour` | 0,931 / **0,980** |
| Lignes dont la météo diffère de celle de `station_hourly` | **853 sur 931** |
| Heure dont la météo jointe correspond en réalité (décalage testé de −3 h à +3 h) | **h + 2** : 889 lignes sur 889 ; à h + 0, 78 coïncidences sur 893 seulement |
| Lignes sans météo (les 2 dernières heures n'ont pas encore de « météo à h + 2 ») | 38 |
| Relevés de stations lus / relevés distincts `(station_id, last_reported)` | 11 520 / 11 185 (335 doublons, 2,9 %) |

## 2. Les problèmes

| # | Ligne | Problème | Conséquence en production | Correction |
|---|---|---|---|---|
| 1 | 44-45 `reported_at >= h."timestamp"` et `< h."timestamp" + interval 1 hour` | **Fuite du futur** : la « moyenne sur l'heure » est celle de l'heure **qui suit** `h`, et se termine là où commence la cible (vélos à H+1) | Le score hors ligne s'améliore parce que la feature contient presque la réponse : seule, elle bat la persistance de 45 %. En production, à l'instant `h`, ces relevés n'existent pas encore. La feature est indisponible, ou calculée autrement, et le modèle s'effondre (training-serving skew). C'est la raison même pour laquelle « le score s'améliore ». | Fenêtre passée : `reported_at > h."timestamp" - interval 1 hour and reported_at <= h."timestamp"`, la même convention `]h − 1 h, h]` que `station_hourly`. Puis vérifier que la MAE hors ligne ne s'améliore plus de façon spectaculaire. |
| 2 | 47 `m.heure = h."timestamp" at time zone 'Europe/Paris'` | **Fuseaux mélangés** : la météo du bronze est en GMT (`&timezone=GMT` dans l'URL d'ingestion), `h."timestamp"` est converti en heure de Paris | Mesuré : la météo jointe est celle de **h + 2** (heure d'été), et ce serait h + 1 en hiver. C'est une deuxième fuite du futur (la pluie de dans deux heures), qui change deux fois par an au changement d'heure. 853 lignes sur 931 portent une mauvaise météo, et les deux dernières heures n'en ont aucune. | Rester en UTC de bout en bout : convertir `heure` en `timestamptz` UTC à l'ingestion (staging) et joindre `w.hour_ts = h."timestamp"`, comme `stg_weather` dans le gold du cours. Un test dbt peut comparer la température jointe à celle de `station_hourly`. |
| 3 | 30 `read_json('data/bronze/weather/*/*.json')`, puis 39-40 et 48 `group by all` | **Prévisions multiples pour une même heure** : chaque relevé météo couvre 48 heures (`past_days=1&forecast_days=1`), et la collecte en prend un par heure | Sur les 48 h de démonstration, un seul relevé couvre chaque heure : le défaut ne se voit pas (48 heures, 48 lignes). En collecte réelle, chaque heure apparaît dans environ 48 fichiers, avec des prévisions différentes. La jointure multiplie les lignes, et `group by all` (qui groupe aussi par `temperature` et `precipitation`) en garde **une par valeur de prévision** : doublons silencieux dans la table d'entraînement. On mélange aussi des prévisions publiées après `h`. | Une seule valeur par heure, connue à `h` : la dernière prévision publiée au plus tard à `h` (`qualify row_number() over (partition by heure order by publiée_à desc) = 1`). Clé unique `(station_id, timestamp)` testée (`unique_combination_of_columns`). |
| 4 | 17-21 : tous les instantanés de `station_status` | **Relevés en double** : une station qui n'a pas émis entre deux collectes réapparaît avec le même `last_reported` | Mesuré : 335 doublons sur 11 520 (2,9 %). La moyenne surpondère les stations qui émettent rarement, souvent celles en panne ou peu utilisées. Le biais varie avec la fréquence de collecte : changer le planificateur change la feature. | `select distinct station_id, last_reported, num_bikes_available`, ou partir de `stg_station_status` (déjà dédoublonné), et `where is_installed`. |
| 5 | 38 `bikes_mean_hour` | **Feature absente du contrat de service** : `POST /v1/predict` reçoit `station_id`, `timestamp`, `capacity`, `bikes_available`, `temperature`, `is_raining`, et rien d'autre | Un modèle entraîné avec `bikes_mean_hour` ne peut pas être servi tel quel : soit l'API la reçoit à `NaN` (prédictions dégradées sans erreur visible), soit il faut changer le contrat et le client. | Ajouter une feature, c'est ajouter un champ au contrat (schéma Pydantic, EX-01) et à `features.py`, partagé entre l'entraînement et l'API, avec un test qui vérifie que les deux calculent la même valeur. Sinon, ne pas l'ajouter. |
| 6 | 21, 30, 41 : `read_json('data/bronze/...')` en chemin relatif, hors de dbt | **Contournement du pipeline** : lecture directe du bronze, sans `ref()` ni `source()`, sans contrat ni test | La requête dépend du dossier depuis lequel on la lance. Elle échappe au lignage dbt (`dbt docs`), aux tests `not_null` / `unique` / `bikes_within_capacity` et au contrat Pandera du gold. Les problèmes 2 à 4 seraient passés inaperçus jusqu'à l'entraînement. | En faire un modèle dbt (`models/marts/...`) qui lit `{{ ref('stg_station_status') }}` et `{{ ref('stg_weather') }}`, avec ses tests et la mise à jour du contrat (`velov.contract`). |

En plus : **`left join` sans garde**. Une heure sans relevé donne `bikes_mean_hour` nul, que le modèle apprend
comme un signal. Dans le gold du cours, la jointure interne sur la météo fait « attendre le prochain run ».

## 3. La demande réécrite

> Ajoute à la table gold horaire (dbt, DuckDB) une feature « moyenne des vélos disponibles sur l'heure **écoulée** »,
> calculée sur `]h − 1 h, h]` à partir de `stg_station_status` dédoublonné. Aucune information postérieure à `h`,
> pour aucune colonne.
> - La météo vient de `stg_weather`, en UTC : une seule valeur par heure, la dernière connue à `h`.
> - Écris-le comme un modèle dbt avec `ref()`. Ajoute les tests d'unicité de `(station_id, timestamp)`, de non-nullité
>   et de bornes, et mets à jour le contrat.
> - Dis-moi ce qu'il faut changer dans le contrat de l'API et dans `features.py` pour servir cette feature.
> - Prouve l'absence de fuite : la MAE hors ligne avec et sans la feature, et la feature seule face à la persistance.
