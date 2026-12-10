#!/usr/bin/env bash
# IP publique de la tâche en cours du service api (S7, TP7 · 07).
#   . deploy/env.sh && export IP=$(./scripts/task_ip.sh)
# list-tasks -> describe-tasks (interface réseau de la tâche) -> describe-network-interfaces (IP).
set -euo pipefail
: "${B:?B non défini : sourcer deploy/env.sh}"
CLUSTER="velov-$B"

TASK=$(aws ecs list-tasks --cluster "$CLUSTER" --service-name api --desired-status RUNNING \
  --query 'taskArns[0]' --output text)
if [[ -z "$TASK" || "$TASK" == "None" ]]; then
  echo "Aucune tâche RUNNING dans $CLUSTER/api (runningCount à 0, ou tâche encore en PROVISIONING)" >&2
  exit 1
fi

ENI=$(aws ecs describe-tasks --cluster "$CLUSTER" --tasks "$TASK" \
  --query "tasks[0].attachments[0].details[?name=='networkInterfaceId'].value | [0]" --output text)
if [[ -z "$ENI" || "$ENI" == "None" ]]; then
  echo "La tâche n'a pas encore d'interface réseau : réessayer dans quelques secondes" >&2
  exit 1
fi

IP=$(aws ec2 describe-network-interfaces --network-interface-ids "$ENI" \
  --query 'NetworkInterfaces[0].Association.PublicIp' --output text)
if [[ -z "$IP" || "$IP" == "None" ]]; then
  echo "Pas d'IP publique sur $ENI : assignPublicIp=ENABLED dans create-service ?" >&2
  exit 1
fi
echo "$IP"
