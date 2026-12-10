#!/usr/bin/env bash
# Supprime TOUTES les ressources AWS du binôme créées en TP7 et TP8 (fin de TP8, 10/12).
#
#   . deploy/env.sh
#   ./scripts/teardown.sh --dry-run     # affiche les commandes, ne supprime rien
#   ./scripts/teardown.sh               # supprime, puis vérifie par les tags (docs/teardown.md)
#   ./scripts/teardown.sh --check       # la vérification seule, à relancer si l'index de tags traîne
#
# Ordre : ce qui consomme (service, tâches) avant ce dont il dépend (rôles, groupe de sécurité).
# Une ressource déjà absente n'arrête pas le script : il est rejouable autant de fois que nécessaire.
set -uo pipefail
: "${B:?B non défini : sourcer deploy/env.sh}"
: "${AWS_REGION:?AWS_REGION non défini : sourcer deploy/env.sh}"

DRY=0
[[ "${1:-}" == "--dry-run" ]] && DRY=1
CLUSTER="velov-$B"
BUCKET="velov-models-$B"
FAILED=0

run() {
  if ((DRY)); then
    printf '[dry-run] %s\n' "$*"
  else
    printf '+ %s\n' "$*"
    "$@" >/dev/null || { echo "  (échec ou déjà supprimé)"; FAILED=1; }
  fi
}

# Vérifier par les tags, pas de mémoire (TP8 · 11) : deux listes vides, consignées dans docs/teardown.md.
# L'index de tags peut garder une ressource supprimée quelques minutes : relancer `--check` avant de conclure.
check() {
  local tagged roles
  tagged=$(aws resourcegroupstaggingapi get-resources --region "$AWS_REGION" \
    --tag-filters Key=Project,Values=velov "Key=Owner,Values=$B" \
    --query 'ResourceTagMappingList[].ResourceARN' --output json)
  # Les rôles IAM sont mondiaux : l'API de tags régionale ne les voit pas.
  roles=$(aws iam list-roles --query "Roles[?starts_with(RoleName, 'velov-')].RoleName" --output json)
  {
    echo "# Preuve du teardown (binôme $B, $AWS_REGION)"
    echo
    echo "Vérifié le $(date -u '+%Y-%m-%d à %H:%M UTC') par \`scripts/teardown.sh\`. Capture de la console Tag Editor"
    echo "(filtre Project=velov, Owner=$B) : [teardown.png](teardown.png)."
    echo
    echo '```'
    echo "\$ aws resourcegroupstaggingapi get-resources --region $AWS_REGION --tag-filters Key=Project,Values=velov Key=Owner,Values=$B --query 'ResourceTagMappingList[].ResourceARN'"
    echo "$tagged"
    echo "\$ aws iam list-roles --query \"Roles[?starts_with(RoleName, 'velov-')].RoleName\""
    echo "$roles"
    echo '```'
  } | tee docs/teardown.md
  if [[ "$(tr -d ' \n' <<<"$tagged")" == "[]" && "$(tr -d ' \n' <<<"$roles")" == "[]" ]]; then
    echo "== Deux listes vides : teardown vérifié. Commiter docs/teardown.md et la capture docs/teardown.png."
  else
    echo "== Il reste des ressources : relancer dans quelques minutes, ou les supprimer à la main (console)." >&2
    FAILED=1
  fi
  echo "Vérifier aussi : console Billing (coûts du jour) et IPv4 publiques (EC2 > Network interfaces)."
}
if [[ "${1:-}" == "--check" ]]; then
  cd "$(dirname "$0")/.."
  check
  exit $FAILED
fi

echo "== Teardown du binôme $B dans $AWS_REGION (compte $(aws sts get-caller-identity --query Account --output text))"

echo "-- EventBridge Scheduler : batch horaire (Should), avant le cluster qu'il cible"
if aws scheduler get-schedule --name "velov-batch-$B" >/dev/null 2>&1; then
  run aws scheduler delete-schedule --name "velov-batch-$B"
fi

echo "-- ECS : services (api, api-arm64), tâches batch, définitions de tâche, cluster"
for svc in api api-arm64; do
  if aws ecs describe-services --cluster "$CLUSTER" --services "$svc" \
    --query "services[?status=='ACTIVE'] | [0].serviceName" --output text 2>/dev/null | grep -qx "$svc"; then
    run aws ecs update-service --cluster "$CLUSTER" --service "$svc" --desired-count 0
    run aws ecs delete-service --cluster "$CLUSTER" --service "$svc" --force
    ((DRY)) || aws ecs wait services-inactive --cluster "$CLUSTER" --services "$svc"
  fi
done
for task in $(aws ecs list-tasks --cluster "$CLUSTER" --family "velov-batch-$B" --query 'taskArns[]' \
  --output text 2>/dev/null); do
  run aws ecs stop-task --cluster "$CLUSTER" --task "$task"
done
for family in "velov-api-$B" "velov-batch-$B"; do
  for td in $(aws ecs list-task-definitions --family-prefix "$family" --query 'taskDefinitionArns[]' \
    --output text 2>/dev/null); do
    run aws ecs deregister-task-definition --task-definition "$td"
    run aws ecs delete-task-definitions --task-definitions "$td"
  done
done
run aws ecs delete-cluster --cluster "$CLUSTER"

echo "-- ECR : dépôt et images"
run aws ecr delete-repository --repository-name "velov-api-$B" --force

echo "-- S3 : toutes les versions, marqueurs de suppression, puis le bucket"
if aws s3api head-bucket --bucket "$BUCKET" 2>/dev/null; then
  for kind in Versions DeleteMarkers; do
    aws s3api list-object-versions --bucket "$BUCKET" \
      --query "${kind}[].[Key,VersionId]" --output text 2>/dev/null |
      while IFS=$'\t' read -r key vid; do
        [[ -z "$key" || "$key" == "None" ]] && continue
        run aws s3api delete-object --bucket "$BUCKET" --key "$key" --version-id "$vid"
      done
  done
  run aws s3api delete-bucket --bucket "$BUCKET"
fi

echo "-- Secrets Manager : velov/$B/*"
for arn in $(aws secretsmanager list-secrets --filters "Key=name,Values=velov/$B/" \
  --query 'SecretList[].ARN' --output text 2>/dev/null); do
  run aws secretsmanager delete-secret --secret-id "$arn" --force-delete-without-recovery
done

echo "-- IAM : rôles d'exécution, de tâche, du batch et du scheduler"
for role in "velov-exec-$B" "velov-task-$B" "velov-batch-$B" "velov-scheduler-$B"; do
  aws iam get-role --role-name "$role" >/dev/null 2>&1 || continue
  for p in $(aws iam list-attached-role-policies --role-name "$role" \
    --query 'AttachedPolicies[].PolicyArn' --output text); do
    run aws iam detach-role-policy --role-name "$role" --policy-arn "$p"
  done
  for p in $(aws iam list-role-policies --role-name "$role" --query 'PolicyNames[]' --output text); do
    run aws iam delete-role-policy --role-name "$role" --policy-name "$p"
  done
  run aws iam delete-role --role-name "$role"
done

echo "-- CloudWatch Logs"
run aws logs delete-log-group --log-group-name "/velov/$B"

echo "-- Groupe de sécurité (après l'arrêt des tâches : leur interface réseau le retient)"
for name in "velov-api-$B" "velov-batch-$B"; do
  SG=$(aws ec2 describe-security-groups --filters "Name=group-name,Values=$name" \
    --query 'SecurityGroups[0].GroupId' --output text 2>/dev/null)
  if [[ -n "$SG" && "$SG" != "None" ]]; then
    run aws ec2 delete-security-group --group-id "$SG"
  fi
done

if ((DRY)); then
  echo "== dry-run : rien n'a été supprimé"
  exit 0
fi

cd "$(dirname "$0")/.."
check
exit $FAILED
