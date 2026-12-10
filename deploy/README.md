# Déploiement AWS (S7, TP7 et TP8)

Gabarits fournis : chaque `${VARIABLE}` est remplacée au moment de l'utiliser, jamais dans le
fichier commité (il ne doit contenir ni identifiant de compte ni clé).

| Fichier | Rôle |
|---|---|
| `env.sh.example` | variables du binôme, à copier en `deploy/env.sh` (ignoré par git) |
| `ecs/trust.json` | qui peut endosser les rôles : le service `ecs-tasks.amazonaws.com` |
| `ecs/task-policy.json` | rôle de tâche : lire `models/` dans votre bucket, rien d'autre |
| `ecs/taskdef.json` | définition de tâche Fargate : 0,5 vCPU / 1 Go, deux rôles, `MODEL_URI`, journaux ; TP8 : `API_KEY` depuis `${SECRET_ARN}` |
| `ecs/secret-policy.json` | TP8 : rôle d'exécution, lecture des secrets `velov/<B>/*` |
| `s3/bucket-policy.json` | TP8 : refuse tout accès au bucket hors TLS |
| `ecs/taskdef-arm64.json` | TP7 Should : même tâche sur Graviton (`ARM64`), image `${IMG_ARM64}` |
| `ecs/taskdef-batch.json` | TP7 Should : batch horaire `python -m velov.batch`, 0,25 vCPU / 0,5 Go |
| `ecs/batch-policy.json` | rôle de tâche du batch : lire `models/*`, écrire `predictions/*` |
| `scheduler/trust.json`, `scheduler/policy.json` | rôle d'EventBridge Scheduler : lancer la tâche batch dans le cluster, passer ses deux rôles |

## Rendre un gabarit

`envsubst` n'existe pas dans Git Bash ni sur macOS sans gettext, et laisse passer une variable
vide. Le script du dépôt échoue au contraire si une variable manque :

```bash
. deploy/env.sh
python scripts/render.py deploy/ecs/taskdef.json > /tmp/td.json
aws ecs register-task-definition --cli-input-json file:///tmp/td.json
```

## Région

Un compte créé avec « Sign up for AWS (new) » a une région imposée (Europe : `eu-north-1`) et
aucune autre n'est utilisable. Mettre cette région dans `deploy/env.sh` ; toutes les commandes du
TP la reprennent. Un compte « advanced » garde `eu-west-3`.

## Étape 2 : exporter le champion

L'API charge un dossier `model.joblib` + `metadata.json` (empreinte vérifiée), le même que
`velov.export` produit depuis S4. On dépose ce dossier sur S3, et `MODEL_URI` le désigne :

```bash
# sur la VM, MLFLOW_TRACKING_URI positionnée
python -m velov.export --alias champion --out export/champion
# sur le poste
scp -r vm:~/velov-mlops/export/champion export/
export MODEL_VERSION=$(python -c "import json; print(json.load(open('export/champion/metadata.json'))['registry']['version'])")
aws s3 sync export/champion s3://velov-models-$B/models/v$MODEL_VERSION/
MODEL_URI=s3://velov-models-$B/models/v$MODEL_VERSION uvicorn velov.api.main:app
```

Reporter `MODEL_VERSION` dans `deploy/env.sh`.

## Fin de séance et teardown

- Fin du TP7 : `aws ecs update-service --cluster velov-$B --service api --desired-count 0`.
- TP8, avant le teardown : `./scripts/securiser_aws.sh cle` puis `bucket` (secret, rôle prouvé, bucket verrouillé).
- Fin du TP8 : `./scripts/teardown.sh --dry-run`, relire, puis `./scripts/teardown.sh` ; il finit par la vérification
  par les tags (`--check` pour la relancer seule) et l'écrit dans `docs/teardown.md`.
- `./scripts/task_ip.sh` donne l'IP publique de la tâche en cours.
