# Coûts du déploiement cloud (TP7, EX-22)

Binôme : `b04` · Région : `eu-north-1` (Stockholm) · Date de la mesure : `08/12/2026`, 13 h 33 UTC

Le compte a été créé au plan gratuit d'AWS : `eu-west-3` est refusée par une politique de l'organisation
(« explicit deny »), seule `eu-north-1` est utilisable (voir `deploy/README.md`). La console Billing de ce plan
n'a pas de rubrique Budgets : le garde-fou est le crédit, **100,00 $ restants au début du TP (182 jours, jusqu'au
07/06/2027)**, à relire en fin de journée. Ce plan ne facture rien au-delà du crédit : les ressources s'arrêtent.

## 1. Mesure

Commande lancée depuis le poste (Mac, connexion domestique, la salle n'étant pas accessible ce jour-là) :

```bash
locust -f loadtest/locustfile.py --headless -u 10 -r 2 -t 2m --host http://$IP:8000 --csv reports/cloud
```

Service mesuré : 1 tâche Fargate 0,5 vCPU / 1 Go x86, image `velov-api-b04:2c29090`, modèle 0.2.0 lu depuis
`s3://velov-models-b04/models/v0.2.0`. Ligne `/v1/predict` seule ; CSV bruts dans `reports/cloud_*.csv`
(`reports/` est ignoré par git : chiffres recopiés ici).

| | VM (S5, `w1fix`, palier 10 usagers) | Fargate (TP7) |
|---|---|---|
| Requêtes | 1 015 | 988 |
| p50 (ms) | 59 | 65 |
| p95 (ms) | 66 | **160** |
| p99 (ms) | 85 | 270 |
| Débit (req/s) | 8,6 | 8,3 |
| Erreurs (%) | 0 | 0 |

La référence S5 n'a pas été prise sur la VM mais en local (VM indisponible ce jour-là, README section TP5) :
l'API bornée à 1 cœur, Locust sur le même poste, **sans réseau**. La comparaison isole donc surtout le trajet réseau.

Décomposition de la latence cloud (même poste, juste avant Locust) :

| Part | Mesure | Comment |
|---|---|---|
| Trajet réseau poste → Stockholm | **~45 ms** | `curl -w %{time_connect}` sur `/health`, 5 essais (45 à 46 ms, 128 ms au premier) |
| Temps dans l'API | **~13 ms** (p50 12,6 ms, max 15,8 ms) | en-tête `X-Process-Time-Ms` sur 20 `/v1/predict` |
| Reste (client Locust, file, TCP) | ~7 ms au p50 | p50 Locust 65 ms − 45 − 13 |

Le débit est le même dans les deux cas : à 10 usagers il est fixé par les usagers (environ 1 req/s chacun, temps de
réflexion de 0,5 à 1,5 s), pas par l'API. Le p95 de 160 ms tient le SLO (200 ms), mais avec 40 ms de marge
seulement contre 134 ms en local : le réseau en consomme un quart. Depuis la salle, le trajet sera différent : à
remesurer avec la même commande.

**Non mesuré** : la capacité d'une tâche de 0,5 vCPU. On la suppose à la moitié de celle mesurée en S5 sur 1 cœur
(42 req/s sous le SLO), soit **~20 req/s**. C'est l'hypothèse la plus fragile de ce document ; elle se vérifie avec
`loadtest/paliers.sh http://$IP:8000 cloud`.

## 2. Hypothèses

Tarifs à la demande de `eu-north-1`, lus le 08/12/2026 dans l'API AWS Price List (même source que le Pricing
Calculator) : `aws pricing get-products --region us-east-1 --service-code AmazonECS --filters
Type=TERM_MATCH,Field=usagetype,Value=EUN1-Fargate-vCPU-Hours:perCPU`, et de même pour les autres lignes.

| Hypothèse | Valeur | Source |
|---|---|---|
| Tâche Fargate | 0,5 vCPU / 1 Go, x86, 1 tâche | `deploy/ecs/taskdef.json` |
| Prix Fargate x86 | 0,0445 $/vCPU-h + 0,0049 $/Go-h, soit **0,02715 $/h** par tâche | Price List `EUN1-Fargate-*` |
| Prix Fargate ARM (Graviton, section 5) | 0,0356 $/vCPU-h + 0,00392 $/Go-h, soit 0,02172 $/h | Price List `EUN1-Fargate-ARM-*` |
| Heures allumées par mois | 730 (service toujours disponible, l'application est utilisée jour et nuit) | choix |
| Capacité d'une tâche sous le SLO | ~20 req/s | **supposée**, voir section 1 |
| Requêtes par mois | 0,26 M / 2,6 M / 26 M (0,1, 1 et 10 req/s en moyenne) | voir section 3 |
| IPv4 publique | 0,005 $/h par adresse, soit 3,65 $/mois | Price List `EUN1-PublicIPv4:InUseAddress` |
| Stockage ECR | 0,10 $/Go-mois ; image de 125 Mo compressée, soit 0,01 $/mois | `describe-images` |
| Stockage S3 | 0,023 $/Go-mois ; modèle de 0,5 Mo, négligeable | `aws s3 ls` |
| Journaux CloudWatch | 0,54 $/Go ingéré ; ~96 octets par requête (ligne d'accès uvicorn de ~70 octets + 26 octets comptés par événement) | 1 130 événements, 75 131 octets mesurés pendant Locust |
| Sortie réseau | ~400 octets par réponse ; 0,09 $/Go au-delà des 100 Go/mois gratuits | Price List `EUN1-DataTransfer-Out-Bytes` |
| ALB (niveau pic seulement) | 0,02394 $/h + ~1 LCU à 0,0076 $/LCU-h | Price List `EUN1-LoadBalancerUsage`, `EUN1-LCUUsage` |

## 3. Estimation

Lien public du Pricing Calculator (estimation du 08/12/2026, `eu-north-1`) :
<https://calculator.aws/#/estimate?id=ec00d35311cdf6f6850015c7167e8f888858d2a3>

Il porte les deux postes fixes du service toujours allumé :

| Poste dans le Calculator | Configuration saisie | $/mois |
|---|---|---|
| AWS Fargate | Linux, x86, 0,5 vCPU, 1 Go, 20 Go éphémères (gratuits), 1 tâche par jour × 24 h (= 730 h) | 19,82 |
| Amazon VPC, Public IPv4 Address | 1 adresse en cours d'utilisation | 3,65 |
| **Total du Calculator** | | **23,47** |

Le total est identique à notre calcul à la main (19,82 $ + 3,65 $). Les postes variables (ECR, journaux, sortie
réseau, ALB au niveau pic) ne sont pas dans le Calculator : quelques centimes aux niveaux faible et nominal. Ils sont
ajoutés ligne par ligne ci-dessous, avec les tarifs de la section 2. Le total est repris ici, parce que le lien peut
expirer.

| Niveau de trafic | Requêtes / mois | Configuration | Coût mensuel |
|---|---|---|---|
| Faible | 0,26 M (0,1 req/s) | 1 tâche 24 h/24, 1 IPv4 | **23,50 $** |
| Nominal | 2,6 M (1 req/s, pointes à ~5) | 1 tâche 24 h/24, 1 IPv4 | **23,62 $** |
| Pic | 26 M (10 req/s, pointes à ~40) | 2 tâches 24 h/24 derrière un ALB sur 2 zones, 4 IPv4 (2 tâches, 2 ALB) | **78,63 $** |

Détail :

- **Faible et nominal** : tâche 19,82 $ + IPv4 3,65 $ + ECR 0,01 $ + journaux 0,01 à 0,13 $. La sortie réseau
  (0,1 et 1 Go) reste dans les 100 Go gratuits.
- **Pic** : 2 tâches 39,64 $ + 4 IPv4 14,60 $ + ALB 17,48 $ + LCU 5,55 $ + journaux 1,35 $ + ECR 0,01 $. Les 10 Go
  de sortie restent gratuits. Deux tâches tiennent les pointes de 40 req/s avec l'hypothèse de 20 req/s par tâche :
  sans marge, d'où l'ALB qui permet d'en ajouter une troisième (+23,47 $).

**Postes fixes**, payés même sans trafic : la tâche (19,82 $) et son IPv4 (3,65 $) tant que le service tourne,
soit **95 % du coût au niveau nominal**. Puis l'image ECR (0,01 $), le modèle sur S3 et les journaux conservés
7 jours (quelques centimes), qui restent facturés même à 0 tâche. Au niveau pic, l'ALB (17,48 $).

Coût réel du TP7 : une tâche allumée moins d'une heure (13 h 31 à environ 14 h UTC), soit environ 0,03 $ (Fargate +
IPv4), plus le stockage.

### Coût par prédiction, API contre batch (tableau de S7 · 33, avec nos chiffres)

Coût pour 1 000 prédictions, selon le nombre de requêtes par mois. API : une tâche x86 toujours allumée (23,50 $
fixes + 0,05 $ de journaux par million de requêtes). Batch : la tâche horaire mesurée en section 5 (~0,23 $/mois).

| Requêtes par mois | API toujours allumée (~23,5 $/mois) | API sur ARM (~19,5 $/mois) | Batch horaire (~0,23 $/mois) |
|---|---|---|---|
| 10 000 | 2,35 $ | 1,95 $ | 0,023 $ |
| 100 000 | 0,24 $ | 0,20 $ | 0,002 $ |
| 1 000 000 | 0,024 $ | 0,020 $ | < 0,001 $ |

Le batch revient environ 13 fois moins cher que l'hypothèse du cours (~3 $ pour 1 vCPU / 2 Go et 5 min par heure). La
durée mesurée est de 40 à 49 s par run sur 0,25 vCPU / 0,5 Go, facturée 1 min, et non 5 minutes. Le coût de l'API est
au contraire proche de celui du cours (~22 $ en `us-east-1`, 23,5 $ en `eu-north-1`) : à 10 000 requêtes, elle
paie surtout son attente.

## 4. Ce qu'on en conclut

Coût pour 1 000 prédictions au niveau nominal : **0,009 $** (23,62 $ / 2 600 milliers). Il est presque entièrement
fixe : 0,09 $ au niveau faible, 0,003 $ au pic. Le coût suit les heures allumées, pas les requêtes.

Comparaisons, mêmes tarifs :

- **Lambda** (1 Go, ~20 ms facturés par requête, hypothèse tirée des 13 ms mesurés dans l'API) : 0,14 $, 1,39 $ et
  13,87 $ de calcul aux trois niveaux. Elle est moins chère tant que le trafic moyen reste sous **~17 req/s
  (44 M de requêtes par mois)** : au-delà, une tâche Fargate allumée en permanence coûte moins cher.
- **Batch horaire** (une tâche par heure qui écrit les prédictions de toutes les stations sur S3) : **~0,23 $/mois**,
  mesuré (section 5).
- **ARM (Graviton)** : **19,65 $ au lieu de 23,62 $** au niveau nominal (−17 %), avec un p95 meilleur (130 ms contre
  160 ms), mesuré (section 5).

Décision et raisons pour lesquelles l'option la moins chère n'est pas retenue : voir
[ADR-0006](adr/0006-deploiement-cloud.md).

## 5. Should : ARM64 et batch horaire, mesurés le 08/12/2026

### ARM64 (Graviton) face à x86

Même commit pour l'API (images `velov-api-b04:2c29090` en x86, `760818a-arm64` en ARM : seul `velov/batch.py`
diffère), même modèle lu sur S3 (`models/v0.2.0`), même taille de tâche (0,5 vCPU / 1 Go), deux services allumés
en même temps (`api` et `api-arm64`, gabarit `deploy/ecs/taskdef-arm64.json`). Même commande Locust depuis le poste,
x86 puis ARM, l'une après l'autre (13 h 53 à 13 h 57 UTC). CSV bruts : `reports/cloud_x86_*.csv`, `reports/cloud_arm64_*.csv`.

| `/v1/predict`, 10 usagers, 2 min | x86 (`X86_64`) | ARM (`ARM64`) |
|---|---|---|
| Requêtes / erreurs | 976 / 0 | 1 007 / 0 |
| Débit (req/s) | 8,2 | 8,4 |
| p50 / p95 / p99 (ms) | 62 / **160** / 230 | 52 / **130** / 140 |
| Temps dans l'API, `X-Process-Time-Ms` sur 20 requêtes, p50 / max (ms) | 12,5 / 13,3 | **6,1** / 11,4 |
| Prix de la tâche | 0,02715 $/h, 19,82 $/mois | 0,02172 $/h, **15,86 $/mois** |
| Coût mensuel au niveau nominal (tâche + IPv4 + ECR + journaux) | 23,62 $ | **19,65 $** (−17 %) |

Le p95 x86 retrouve celui de la première mesure (160 ms) : la mesure est reproductible. Graviton passe deux fois
moins de temps dans l'API (onnxruntime et pandas ont des chemins optimisés pour ARM) et coûte 20 % de moins par
heure. La moitié du p95 restant est du réseau, identique sur les deux architectures. L'image ARM se construit
nativement sur le Mac (pas d'émulation), en 1 minute au lieu de plusieurs.

Non mesuré : la capacité de chacune sous le SLO. Si l'écart de temps dans l'API se confirme sous charge, une
tâche ARM tiendrait environ deux fois plus de req/s, ce qui retarderait d'autant le passage à deux tâches au niveau pic.

### Batch horaire planifié

`python -m velov.batch` (même image, autre commande) relève l'état de toutes les stations (open data Grand Lyon,
la source de la collecte depuis S3) et la météo. Il charge le modèle comme l'API et écrit un CSV par heure dans
`s3://velov-models-b04/predictions/<AAAA-MM-JJ>/<HH>.csv`.

- **Déclenchement** : EventBridge Scheduler `velov-batch-b04`, `cron(5 * * * ? *)` UTC. Le rôle
  `velov-scheduler-b04` ne peut lancer que cette famille de tâches, dans ce cluster.
- **Tâche** : 0,25 vCPU / 0,5 Go (`deploy/ecs/taskdef-batch.json`). Le rôle `velov-batch-b04` lit `models/*` et
  écrit `predictions/*`, rien d'autre. Son groupe de sécurité n'a aucune règle d'entrée.

Mesures (horodatages ECS `describe-tasks` et journal `/velov/b04`, préfixe `batch`). Les deux tâches portent bien
les tags `Project=velov` et `Owner=b04` (`describe-tasks --include TAGS`) :

| Run | Lancement | Tirage de l'image | Conteneur (démarrage → sortie) | Travail utile (journal) | Tâche facturée (tirage → arrêt) | Lignes |
|---|---|---|---|---|---|---|
| Manuel, `run-task`, 13 h 50 UTC | 10 s | 4,3 s | 12,4 s | 3,7 s (modèle 1,9 s, relevé 1,6 s, prédiction et écriture 0,3 s) | 40 s, **facturée 60 s** (minimum Fargate) | 457 |
| Planifié (`startedBy: chronos-schedule/velov-batch-b04`), 14 h 05 UTC | 10 s (tâche créée 15 s après l'heure prévue) | 4,9 s | 15,8 s | 3,6 s (modèle 2,5 s, relevé 0,7 s, prédiction et écriture 0,4 s) | 49 s, **facturée 60 s** | 457 |

Coût mensuel (730 runs) :

| Poste | Calcul | $/mois |
|---|---|---|
| Fargate 0,25 vCPU / 0,5 Go | 0,013575 $/h × 1 min (minimum facturé) × 730 | 0,17 |
| IPv4 publique pendant la tâche | 0,005 $/h × 45 s × 730 | 0,05 |
| S3 : 1 PUT + 1 LIST par run, 2 GET | 0,005 $ / 1 000 requêtes | 0,01 |
| Stockage des CSV (33 Ko par heure, 24 Mo par mois cumulés) et journaux | | < 0,01 |
| **Total** | | **~0,23 $** |

C'est 100 fois moins cher que le service toujours allumé (23,62 $). Mais ce n'est pas le même produit : le batch
ne prédit qu'à partir du relevé de l'heure pleine (voir ADR-0006). Le coût est fixé par le minimum facturé
d'une minute, pas par le travail (3,7 s) : rendre le batch plus rapide ne coûterait pas moins.

En fin de séance, la planification est **désactivée** (`./scripts/batch_schedule.sh disable`). Elle
reste définie pour le TP8, comme le service.
