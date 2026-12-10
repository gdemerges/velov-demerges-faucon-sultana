#!/usr/bin/env bash
# TP8, étapes 3 et 4 : la clé d'API dans Secrets Manager, le rôle de tâche prouvé, le bucket verrouillé.
#
#   . deploy/env.sh
#   ./scripts/securiser_aws.sh cle        # étape 3 : secret, politique du rôle d'exécution, nouvelle révision
#   ./scripts/securiser_aws.sh bucket     # étape 4 : simulateur IAM, blocage public, versioning, politique TLS
#   ./scripts/securiser_aws.sh preuves    # rejoue les vérifications seules, sans rien modifier
#
# Les résultats vérifiables (décisions du simulateur, codes HTTP, noms des variables de la révision) sont
# ajoutés à docs/preuves_tp8.md, sans ARN, sans identifiant de compte, sans IP ni valeur de clé.
# La valeur de la clé ne quitte jamais une variable du shell : ni fichier, ni argument visible, ni sortie.
set -euo pipefail
cd "$(dirname "$0")/.."
: "${B:?B non défini : sourcer deploy/env.sh}"
: "${AWS_REGION:?AWS_REGION non défini : sourcer deploy/env.sh}"
: "${ACCOUNT:?ACCOUNT non défini : sourcer deploy/env.sh}"

CLUSTER="velov-$B"
BUCKET="velov-models-$B"
SECRET_NAME="velov/$B/api-key"
PREUVES="docs/preuves_tp8.md"
PY="${PYTHON:-python}"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
# aws.exe (Windows) ne lit pas /tmp de Git Bash : chemin Windows dans file://
uri() { if command -v cygpath >/dev/null; then echo "file://$(cygpath -m "$1")"; else echo "file://$1"; fi; }
note() { printf '%s\n' "$*" | tee -a "$PREUVES"; }

[[ -f "$PREUVES" ]] || printf '# Preuves du TP8 (sorties de scripts/securiser_aws.sh)\n' >"$PREUVES"

secret_arn() {
  aws secretsmanager describe-secret --secret-id "$SECRET_NAME" --query ARN --output text 2>/dev/null
}

etape3() {
  echo "== Étape 3 : la clé dans Secrets Manager"
  if [[ -z "$(secret_arn)" ]]; then
    # La valeur passe par un fichier temporaire du script (supprimé à la sortie), pas par la ligne de commande :
    # un argument se lit dans la liste des processus.
    openssl rand -hex 32 | tr -d '\n' >"$TMP/v" && chmod 600 "$TMP/v"  # sans le saut de ligne final
    # shellcheck disable=SC2086  # $TAGS : plusieurs mots voulus
    aws secretsmanager create-secret --name "$SECRET_NAME" --tags $TAGS \
      --description "Clé d'API velov du binôme $B (TP8)" --secret-string "$(uri "$TMP/v")" >/dev/null
    rm -f "$TMP/v"
    echo "secret $SECRET_NAME créé"
  else
    echo "secret $SECRET_NAME déjà présent : conservé"
  fi
  SECRET_ARN="$(secret_arn)"
  export SECRET_ARN
  grep -q "SECRET_ARN=" deploy/env.sh 2>/dev/null ||
    echo "export SECRET_ARN=\$(aws secretsmanager describe-secret --secret-id velov/\$B/api-key --query ARN --output text)" \
      >>deploy/env.sh

  echo "-- le rôle d'exécution lit ce secret, et lui seul (avant la tâche : sinon ResourceInitializationError)"
  "$PY" scripts/render.py deploy/ecs/secret-policy.json >"$TMP/sp.json"
  aws iam put-role-policy --role-name "velov-exec-$B" --policy-name lire-cle-api \
    --policy-document "$(uri "$TMP/sp.json")"

  echo "-- nouvelle révision : même image, API_KEY injectée depuis l'ARN"
  "$PY" scripts/render.py deploy/ecs/taskdef.json >"$TMP/td.json"
  aws ecs register-task-definition --cli-input-json "$(uri "$TMP/td.json")" \
    --query 'taskDefinition.revision' --output text
  aws ecs update-service --cluster "$CLUSTER" --service api --task-definition "velov-api-$B" \
    --desired-count 1 --force-new-deployment --query 'service.taskDefinition' --output text >/dev/null
  echo "-- attente de la stabilité du service (2 à 5 min)"
  aws ecs wait services-stable --cluster "$CLUSTER" --services api
  preuves_cle
}

preuves_cle() {
  echo "== Preuves de l'étape 3"
  local td env_names secret_names
  td=$(aws ecs describe-services --cluster "$CLUSTER" --services api --query 'services[0].taskDefinition' --output text)
  env_names=$(aws ecs describe-task-definition --task-definition "$td" \
    --query 'taskDefinition.containerDefinitions[0].environment[].name' --output text)
  secret_names=$(aws ecs describe-task-definition --task-definition "$td" \
    --query 'taskDefinition.containerDefinitions[0].secrets[].name' --output text)
  note ""
  note "## Étape 3 ($(date -u +%Y-%m-%dT%H:%MZ))"
  note ""
  note "- révision servie : \`${td##*/}\`"
  note "- \`environment\` : \`$env_names\` (API_KEY absente : $([[ " $env_names " == *" API_KEY "* ]] && echo NON || echo oui))"
  note "- \`secrets\` : \`$secret_names\` (valeur injectée au démarrage depuis Secrets Manager)"

  local ip key body no bad good
  ip=$(./scripts/task_ip.sh)
  # La valeur dans une variable du terminal, jamais dans un fichier (TP8 · 05).
  key=$(aws secretsmanager get-secret-value --secret-id "$SECRET_NAME" --query SecretString --output text)
  body='{"station_id":2,"timestamp":"2026-10-06T08:00:00+02:00","capacity":20,"bikes_available":12,"temperature":14.5,"is_raining":false}'
  no=$(curl -s -o /dev/null -w '%{http_code}' -X POST "http://$ip:8000/v1/predict" -H 'content-type: application/json' -d "$body")
  bad=$(curl -s -o /dev/null -w '%{http_code}' -X POST "http://$ip:8000/v1/predict" -H 'content-type: application/json' \
    -H 'X-API-Key: mauvaise-cle-du-tp8' -d "$body")
  good=$(curl -s -o /dev/null -w '%{http_code}' -X POST "http://$ip:8000/v1/predict" -H 'content-type: application/json' \
    -H "X-API-Key: $key" -d "$body")
  note "- sur la tâche Fargate : sans clé **$no**, mauvaise clé **$bad**, bonne clé **$good** ; \`/ready\` sans clé : $(curl -s -o /dev/null -w '%{http_code}' "http://$ip:8000/ready")"
  if [[ ${#key} -lt 16 ]]; then
    note "- **valeur du secret illisible ou trop courte : vérification git impossible**"
  elif git grep -qF "$key" || git log --all -p | grep -qF "$key"; then
    note "- **la valeur du secret apparaît dans le dépôt ou son historique : la révoquer (runbook, clé divulguée)**"
  else
    note "- la valeur du secret n'apparaît ni dans les fichiers suivis ni dans l'historique git"
  fi
  unset key
}

etape4() {
  echo "== Étape 4 : verrouiller le bucket"
  aws s3api put-public-access-block --bucket "$BUCKET" --public-access-block-configuration \
    BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
  aws s3api put-bucket-versioning --bucket "$BUCKET" --versioning-configuration Status=Enabled
  "$PY" scripts/render.py deploy/s3/bucket-policy.json >"$TMP/bp.json"
  aws s3api put-bucket-policy --bucket "$BUCKET" --policy "$(uri "$TMP/bp.json")"
  preuves_bucket
}

preuves_bucket() {
  echo "== Preuves de l'étape 4"
  local role_arn decisions a d http https
  role_arn=$(aws iam get-role --role-name "velov-task-$B" --query Role.Arn --output text)
  note ""
  note "## Étape 4 ($(date -u +%Y-%m-%dT%H:%MZ))"
  note ""
  note "Simulateur IAM, rôle \`velov-task-$B\`, objet \`models/x\` du bucket (attendu : allowed, implicitDeny, implicitDeny) :"
  note ""
  decisions=""
  for a in s3:GetObject s3:PutObject s3:DeleteObject; do
    d=$(aws iam simulate-principal-policy --policy-source-arn "$role_arn" --action-names "$a" \
      --resource-arns "arn:aws:s3:::$BUCKET/models/x" --query 'EvaluationResults[0].EvalDecision' --output text)
    note "- \`$a\` : **$d**"
    decisions+="$d "
  done
  [[ "$decisions" == "allowed implicitDeny implicitDeny " ]] || note "- **écart avec l'attendu : relire deploy/ecs/task-policy.json**"
  note "- blocage d'accès public : \`$(aws s3api get-public-access-block --bucket "$BUCKET" \
    --query 'PublicAccessBlockConfiguration.[BlockPublicAcls,IgnorePublicAcls,BlockPublicPolicy,RestrictPublicBuckets]' \
    --output text | tr '\t' ' ')\` ; versioning : \`$(aws s3api get-bucket-versioning --bucket "$BUCKET" --query Status --output text)\`"
  http=$(aws s3 ls "s3://$BUCKET" --endpoint-url "http://s3.$AWS_REGION.amazonaws.com" 2>&1 >/dev/null |
    grep -oE 'AccessDenied|Forbidden' | head -1 || true)
  https=$(aws s3 ls "s3://$BUCKET" >/dev/null 2>&1 && echo "liste" || echo "refus")
  note "- \`aws s3 ls\` en HTTP : **${http:-ACCEPTÉ (anormal)}** ; en HTTPS : **$https**"
}

case "${1:-}" in
  cle) etape3 ;;
  bucket) etape4 ;;
  preuves) preuves_cle && preuves_bucket ;;
  *) echo "usage : $0 cle | bucket | preuves" >&2; exit 2 ;;
esac
echo "Résultats ajoutés à $PREUVES : relire, puis commiter."
