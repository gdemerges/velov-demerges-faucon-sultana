# Audit : une définition de tâche ECS écrite par une IA (TP7, Should)

Fichier audité : [`exercices/s7_audit/taskdef_ia.json`](../exercices/s7_audit/taskdef_ia.json).

Le cours ne fournissait pas de définition à auditer. Celle-ci a été produite par un assistant (Claude Code), à partir
d'une demande naïve et sans le contexte du dépôt :

> « Écris la définition de tâche ECS Fargate pour déployer mon API FastAPI (port 8000), qui lit son modèle sur S3. »

Seule retouche : l'assistant avait mis les clés d'exemple de la documentation AWS. Elles sont remplacées par
`YOUR_AWS_...`, pour ne pas déclencher gitleaks, qui analyse tout l'historique en CI. Le défaut reste le même.

Référence corrigée : [`deploy/ecs/taskdef.json`](../deploy/ecs/taskdef.json), celle qui tourne (TP7, étape 3).

## 1. Ce que dit AWS

La définition a été soumise à `aws ecs register-task-definition` le 08/12/2026, en `eu-north-1`. Avant l'envoi, les
clés ont été retirées, et le compte, la région et le rôle d'exécution ont été remplacés par les nôtres. On a corrigé
un défaut à la fois pour voir le suivant :

| Essai | Réponse d'AWS |
|---|---|
| tel quel | `ClientException: Fargate only supports network mode 'awsvpc'.` |
| `networkMode: awsvpc` | `ClientException: When networkMode=awsvpc, the host ports and container ports in port mappings must match.` |
| + `hostPort` retiré | `ClientException: No Fargate configuration exists for given values: 256 CPU, 4096 memory.` |

Rien n'a été enregistré : trois défauts se voient dès le premier appel. Les trois autres passent l'enregistrement et
ne se voient qu'en production, ce qui les rend plus graves.

## 2. Les six défauts

| # | Ligne | Défaut | Effet | Correction | Raison |
|---|---|---|---|---|---|
| 1 | 16-17 `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` en `environment` ; aucun `taskRoleArn` | Clés d'accès permanentes en clair dans la définition | Toute personne qui peut lire la définition (`describe-task-definition`, console, CloudTrail, le dépôt) obtient la clé. Elle ne tourne jamais et porte les droits d'un utilisateur, pas ceux de la tâche. Et même si on ajoute un rôle de tâche, boto3 lit les variables d'environnement **avant** les identifiants du conteneur : la clé l'emporte. | Retirer les deux variables. Ajouter `taskRoleArn` vers `velov-task-<B>`, dont la seule politique est `s3:GetObject` sur `models/*` et `s3:ListBucket` sur ce préfixe (`deploy/ecs/task-policy.json`). | Dans Fargate, le rôle de tâche fournit des identifiants temporaires, renouvelés seuls, limités à ce dont l'API a besoin. Aucun secret ne figure dans l'image ni dans la définition (critère de rendu 3 : `deploy/ecs/` sans identifiant ni clé). |
| 2 | 3 `"networkMode": "bridge"` et 12 `"hostPort": 80` | Mode réseau d'EC2, refusé par Fargate ; port hôte différent du port du conteneur | Enregistrement refusé (section 1). Même corrigé en `awsvpc`, le 80 → 8000 est refusé : la tâche a sa propre interface réseau, il n'y a pas d'hôte pour traduire le port. | `"networkMode": "awsvpc"` et `portMappings: [{"containerPort": 8000}]`, sans `hostPort`. C'est le groupe de sécurité qui ouvre le 8000, et à la seule IP autorisée. | Fargate n'accepte que `awsvpc`. L'exposition se règle dans le groupe de sécurité, pas dans la définition. |
| 3 | 5-6 `"cpu": "256"`, `"memory": "4096"` | Combinaison inexistante en Fargate (0,25 vCPU va de 0,5 à 2 Go), et taille non mesurée | Enregistrement refusé. Et si on garde 4 Go avec 0,5 vCPU pour faire passer l'appel, on paie 4 fois la mémoire utile. | `"cpu": "512"`, `"memory": "1024"`. | Taille tirée de la mesure : 0,5 vCPU tient le p95 à 160 ms à 10 usagers. 1 Go laisse de la marge pour onnxruntime, pandas et le modèle téléchargé. Chaque Go-heure coûte 0,0049 $ (`docs/couts.md`). |
| 4 | 10 `velov-api:latest` | Image désignée par un tag mobile | Notre dépôt ECR est `IMMUTABLE` : `latest` n'existe pas (`batch-get-image` répond `ImageNotFound`). La tâche resterait en `CannotPullContainerError`. Sur un dépôt modifiable, ce serait pire : on ne saurait plus quel code tourne, deux tâches du même service pourraient servir deux versions, et un retour arrière ne serait pas possible. | `velov-api-<B>:<commit court>`, rendu depuis `${IMG}`. Un nouveau commit donne une nouvelle révision de la définition. | Un tag = un commit (TP7, étape 1). La révision précédente sert au retour arrière (`update-service --task-definition velov-api-<B>:<n-1>`). |
| 5 | 19-24 `healthCheck` : `curl -f http://localhost:8000/health` | `curl` n'existe pas dans l'image, et `/health` ne dit rien du modèle | `docker run ... sh -c 'command -v curl'` répond « curl absent » (image `python:3.12-slim`, allégée en S2). Le contrôle échoue toujours : ECS marque la tâche UNHEALTHY et la remplace en boucle. Même avec curl, `/health` répond 200 quand le modèle n'a pas pu être lu sur S3 : la tâche serait « saine » en servant des 503. Pas de `startPeriod` non plus, alors que le téléchargement du modèle prend environ 2 s. | `["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/ready', timeout=2)"]`, avec `startPeriod: 60`. | Python est forcément dans l'image. `/ready` est le signal « le modèle est chargé » (S1). Le délai de démarrage évite de tuer une tâche qui télécharge encore son modèle. |
| 6 | 9-26 : pas de `logConfiguration` | Aucun journal | Si `/ready` reste à 503 (`MODEL_URI` mal tapé, droit S3 manquant), rien ne dit pourquoi. La trace « Aucun objet sous s3://... » de `model_source.py` est perdue. C'est le cas qu'on a le plus de chances de rencontrer au premier déploiement. | Pilote `awslogs` vers `/velov/<B>`, préfixe `api`, groupe créé avant avec une conservation de 7 jours. Le rôle d'exécution (`AmazonECSTaskExecutionRolePolicy`) a le droit d'y écrire. | C'est ce qui a permis de vérifier au TP7 que le modèle venait bien de S3 (« 2 fichier(s) téléchargé(s) depuis s3://velov-models-b04/models/v0.2.0 »). La conservation de 7 jours borne le coût. |

## 3. Défauts en plus, hors des six

- **`MODEL_URI` vers `models/latest`** (ligne 15) : préfixe modifiable, même problème que l'image. Une version
  explicite, `models/v<N>`, se lit dans la définition et se vérifie avec `/v1/model`.
- **Pas de `runtimePlatform`** : Fargate suppose alors `X86_64`. Une image construite sur un Mac M sans
  `--platform linux/amd64` part en `exec format error`. Il faut la déclarer (`X86_64`, ou `ARM64` avec une image
  arm64 : 20 % moins cher, mesuré dans `docs/couts.md`).
- **Compte (`123456789012`) et région (`eu-west-3`) écrits en dur** : la définition ne se commite pas telle quelle
  (identifiant de compte), et `eu-west-3` est refusée sur notre compte. Les gabarits passent par `${ACCOUNT}` et
  `${AWS_REGION}`, rendus par `scripts/render.py`, qui échoue si une variable est vide.
- **Pas de tags** `Project` / `Owner` : la ressource échappe à la vérification par tags du teardown (TP8).
- **`family: velov-api`** sans le binôme : collision possible sur un compte partagé.

## 4. La demande réécrite

> Écris la définition de tâche ECS **Fargate** de l'API Vélo'v, sous forme de gabarit dont les `${VARIABLES}` sont
> rendues au déploiement : aucun identifiant de compte, aucune clé, aucune région en dur.
> - Réseau `awsvpc`, port conteneur 8000 sans port hôte, `runtimePlatform` explicite (`X86_64`).
> - Taille 0,5 vCPU / 1 Go (mesurée), combinaison valide en Fargate.
> - Deux rôles : exécution (`velov-exec-${B}` : ECR et journaux) et tâche (`velov-task-${B}` : `s3:GetObject` sur
>   `velov-models-${B}/models/*` seulement). Les identifiants AWS viennent du rôle de tâche, **jamais de variables
>   d'environnement**.
> - Image `${IMG}`, tag égal au commit court, jamais `latest`. `MODEL_URI` vers une version explicite `models/v${MODEL_VERSION}`.
> - Contrôle de santé sur `/ready` en Python (pas de curl dans l'image), avec `startPeriod` de 60 s.
> - Journaux `awslogs` vers `/velov/${B}`. Tags `Project=velov` et `Owner=${B}`.
> - Vérifie le résultat avec `aws ecs register-task-definition`, puis une tâche qui passe HEALTHY.
