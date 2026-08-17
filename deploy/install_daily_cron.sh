#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON_BIN="${PYTHON_BIN:-$(command -v python)}"
SCRIPT="$PROJECT_DIR/focos_fogo_dash.py"
LOG="$PROJECT_DIR/data/cache/dashboard_update.log"
TAG="# FOCOS_FOGO_DASH_DAILY_UPDATE"

if [[ -z "$PYTHON_BIN" ]]; then
  echo "Python não encontrado no PATH." >&2
  exit 1
fi

mkdir -p "$PROJECT_DIR/data/cache"

CRON_LINE="0 7 * * * /usr/bin/flock -n /tmp/focos_fogo_dash_daily_update.lock /bin/bash -lc 'cd \"$PROJECT_DIR\" && \"$PYTHON_BIN\" \"$SCRIPT\" --update-only >> \"$LOG\" 2>&1' $TAG"

{
  crontab -l 2>/dev/null | grep -v "FOCOS_FOGO_DASH_DAILY_UPDATE" || true
  echo "$CRON_LINE"
} | crontab -

echo "Cron instalado: atualização diária às 07:00."
echo "Projeto: $PROJECT_DIR"
echo "Python:  $PYTHON_BIN"
echo "Log:     $LOG"
crontab -l | grep "FOCOS_FOGO_DASH_DAILY_UPDATE" || true
