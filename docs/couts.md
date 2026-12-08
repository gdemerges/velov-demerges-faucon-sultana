# Coûts du déploiement cloud (TP7, EX-22)

Binôme : `<B>` · Région : `<AWS_REGION>` · Date de la mesure : `<jj/mm/aaaa>`

## 1. Mesure

Commande lancée depuis le poste (salle) :

```bash
locust -f <locustfile de S5> --headless -u 10 -r 2 -t 2m --host http://$IP:8000 --csv reports/cloud
```

| | VM (S5) | Fargate (TP7) |
|---|---|---|
| p95 (ms) | | |
| Débit (req/s) | | |
| Erreurs (%) | | |

La latence cloud inclut le trajet réseau salle → région : `<à chiffrer ou à isoler, voir TP7 · 08>`.

## 2. Hypothèses

| Hypothèse | Valeur | Source |
|---|---|---|
| Tâche Fargate | 0,5 vCPU / 1 Go, x86, 1 tâche | deploy/ecs/taskdef.json |
| Heures allumées par mois | | |
| Requêtes par mois (3 niveaux ci-dessous) | | |
| IPv4 publique | 0,005 $/h | page tarifs VPC |
| Stockage ECR / S3 / logs | | |

## 3. Estimation (AWS Pricing Calculator)

Lien public de l'estimation : `<lien>` (le recopier ne suffit pas, le total est repris ci-dessous : le lien peut expirer)

| Niveau de trafic | Requêtes / mois | Configuration | Coût mensuel |
|---|---|---|---|
| Faible | | | |
| Nominal | | | |
| Pic | | | |

Postes fixes, payés même sans trafic : `<IPv4, stockage, journaux, ALB si Stretch>`.

## 4. Ce qu'on en conclut

Coût pour 1 000 prédictions au niveau nominal : `<x $>`. Décision et alternatives : voir l'ADR de déploiement.
