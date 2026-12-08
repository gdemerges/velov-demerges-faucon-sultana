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
| Prix Fargate ARM (Should, non déployé) | 0,0356 $/vCPU-h + 0,00392 $/Go-h, soit 0,02172 $/h | Price List `EUN1-Fargate-ARM-*` |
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

Lien public du Pricing Calculator : **non généré**. Le calcul est fait à la main à partir des mêmes tarifs (section
2), ligne par ligne ci-dessous, pour pouvoir être refait sans le lien.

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

## 4. Ce qu'on en conclut

Coût pour 1 000 prédictions au niveau nominal : **0,009 $** (23,62 $ / 2 600 milliers). Il est presque entièrement
fixe : 0,09 $ au niveau faible, 0,003 $ au pic. Le coût suit les heures allumées, pas les requêtes.

Comparaisons, mêmes tarifs :

- **Lambda** (1 Go, ~20 ms facturés par requête, hypothèse tirée des 13 ms mesurés dans l'API) : 0,14 $, 1,39 $ et
  13,87 $ de calcul aux trois niveaux. Elle est moins chère tant que le trafic moyen reste sous **~17 req/s
  (44 M de requêtes par mois)** : au-delà, une tâche Fargate allumée en permanence coûte moins cher.
- **Batch horaire** (une tâche de 2 min par heure qui écrit les prédictions de toutes les stations sur S3) :
  ~0,66 $/mois.
- **ARM (Graviton)** : 15,86 $ au lieu de 19,82 $ par tâche et par mois (−20 %), p95 non mesuré.

Décision et raisons pour lesquelles l'option la moins chère n'est pas retenue : voir
[ADR-0006](adr/0006-deploiement-cloud.md).
