# ADR-0006 : Déploiement cloud de l'API (Fargate, Lambda ou batch)

- Statut : accepté
- Date : 2026-12-08
- Auteurs : binôme Demerges / Faucon / Sultana

Numéro : l'énoncé du TP7 propose `0003-deploiement-cloud.md`, mais 0003 à 0005 sont déjà pris dans ce dépôt.

## Contexte

L'API sert une prédiction à H+1 par station à partir de l'état que le client envoie (vélos disponibles, capacité,
météo, horodatage). Elle tourne sur la VM de la salle depuis S2. On la sort sur AWS (S7) avec trois contraintes :

- **la même image** que sur la VM (ADR-0004), construite en amd64, taguée par le commit ;
- **un modèle lu depuis S3** (`MODEL_URI`), sans dépendre de la VM ni du registre MLflow ;
- le **SLO** du runbook : 95 % des `/v1/predict` sous 200 ms, moins de 1 % d'erreurs.

Le compte est au plan gratuit (crédit de 100 $), en `eu-north-1`. Chiffres : [docs/couts.md](../couts.md).

## Options envisagées

| Option | Avantages | Inconvénients |
|---|---|---|
| **A. ECS Fargate, 1 tâche 0,5 vCPU / 1 Go, IP publique** | Image inchangée, déjà validée (healthcheck `/ready`, uvicorn) ; aucun démarrage à froid : p95 mesuré de 160 ms depuis le poste, dont ~45 ms de réseau ; coût fixe et prévisible (23,62 $/mois au niveau nominal) ; le TP8 sécurise ce déploiement | Payé même sans trafic (95 % du coût est fixe) ; une seule tâche, donc pas de redondance ; une IP qui change à chaque redémarrage de tâche (pas de DNS sans ALB) |
| B. Lambda (image conteneur) + URL de fonction | Facturé à la requête : 1,39 $ de calcul par mois au niveau nominal, 0 sans trafic ; mise à l'échelle automatique | Il faut changer l'image (adaptateur Lambda pour une app ASGI) : ce n'est plus celle de la VM ; démarrage à froid à chaque nouvelle instance : image de 125 Mo, import d'onnxruntime, téléchargement du modèle depuis S3, de l'ordre de la seconde (non mesuré), qui sort du SLO à faible trafic, quand les instances refroidissent |
| C. Batch horaire planifié (EventBridge Scheduler → tâche ECS → prédictions sur S3) | Le moins cher : ~0,23 $/mois mesuré (couts.md, section 5) ; rien d'exposé sur Internet | Change le contrat : l'API prédit à partir de l'état envoyé par le client, le batch ne prédit qu'à partir du relevé de l'heure pleine, donc avec jusqu'à une heure de retard sur l'état réel ; il faut aussi un moyen de servir les fichiers |

## Décision

Nous retenons **A, ECS Fargate**, parce que c'est la seule option qui sert la même image que la VM et tient le SLO
dès la première requête. Le surcoût par rapport à Lambda est d'environ 22 $ par mois au niveau nominal, pris sur le
crédit.

- **B est écartée** pour le démarrage à froid, incompatible avec le SLO tant que le trafic est faible, et parce
  qu'elle demanderait une deuxième image.
- **C est écartée comme mode de service** : elle répond à une autre question (prédictions précalculées par heure),
  pas à « combien de vélos dans une heure avec l'état que je vois maintenant ». Elle reste un bon complément (Should
  du TP7), par exemple pour pré-remplir un tableau de bord.

## Conséquences

- Le service est arrêté en dehors des séances (`desired-count 0`) : on ne paie alors que le stockage (quelques
  centimes). Il n'est joignable que depuis une IP autorisée dans le groupe de sécurité, en HTTP clair sur le port
  8000, jusqu'au TP8.
- L'adresse change à chaque nouvelle tâche : `scripts/task_ip.sh` la retrouve. Pour une adresse stable, il faut un
  ALB (+23 $/mois), prévu au niveau pic seulement.
- Le modèle servi est désigné par `MODEL_URI` dans la définition de tâche : changer de modèle revient à enregistrer
  une nouvelle révision et à mettre à jour le service, ce qui laisse une trace (révision précédente pour le retour
  arrière).
- À surveiller :
  - la capacité réelle d'une tâche de 0,5 vCPU, **supposée** à ~20 req/s et non mesurée : à vérifier avec
    `loadtest/paliers.sh` ;
  - la marge sous le SLO, de 40 ms seulement depuis le poste, le réseau en consommant ~45 ms.

## Ce qui ferait changer d'avis

- **Vers Lambda** : un trafic qui reste sous ~0,1 req/s en moyenne (moins de 0,3 M de requêtes par mois) **et** un
  p95 mesuré sous 200 ms démarrages à froid compris, avec un test qui laisse refroidir les instances. Le coût fixe
  de Fargate (23,50 $) pèse alors 170 fois le calcul Lambda (0,14 $).
- **Rester sur Fargate, même à coût égal** : au-delà de **~17 req/s en moyenne** (44 M de requêtes par mois),
  Fargate est aussi le moins cher, même face à Lambda.
- **Passer à plusieurs tâches derrière un ALB** : un débit qui dépasse ~15 req/s en pointe (75 % de la capacité
  supposée), ou un besoin de disponibilité qu'une tâche unique ne tient pas.
- **Vers le batch** : si le produit n'a besoin que des prédictions par station à l'heure pleine, et plus de
  l'état envoyé par le client.
- **Vers ARM** : le seuil est atteint. Passer le service `api` sur la définition ARM64 est recommandé, mais pas
  encore appliqué : c'est au binôme de décider. Mesuré : p95 de 130 ms contre 160 ms,
  deux fois moins de temps dans l'API, 19,65 $ au lieu de 23,62 $ par mois au niveau nominal (couts.md, section 5).
  On resterait en x86 si une dépendance n'existait pas en ARM (aucune aujourd'hui).
