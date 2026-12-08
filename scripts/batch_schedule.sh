#!/usr/bin/env bash
# Active ou désactive le batch horaire planifié (TP7, Should), sans le supprimer.
#   . deploy/env.sh && ./scripts/batch_schedule.sh disable    # fin de séance
#   . deploy/env.sh && ./scripts/batch_schedule.sh enable
# update-schedule exige toute la configuration : on la relit avec get-schedule et on ne change que l'état.
set -euo pipefail
: "${B:?B non défini : sourcer deploy/env.sh}"
case "${1:-}" in
  enable) STATE=ENABLED ;;
  disable) STATE=DISABLED ;;
  *) echo "usage : $0 enable|disable" >&2; exit 2 ;;
esac
NAME="velov-batch-$B"
CONF=$(mktemp)
trap 'rm -f "$CONF"' EXIT
aws scheduler get-schedule --name "$NAME" --output json |
  python3 -c "
import json, sys
s = json.load(sys.stdin)
keep = ['Name', 'GroupName', 'ScheduleExpression', 'ScheduleExpressionTimezone', 'FlexibleTimeWindow', 'Target', 'Description']
out = {k: s[k] for k in keep if k in s}
out['State'] = sys.argv[1]
json.dump(out, sys.stdout)
" "$STATE" >"$CONF"
aws scheduler update-schedule --cli-input-json "file://$CONF" --query ScheduleArn --output text >/dev/null
aws scheduler get-schedule --name "$NAME" --query '[Name,State,ScheduleExpression]' --output text
