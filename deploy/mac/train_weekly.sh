#!/bin/bash
# Weekly price-model training on the Mac (the 2 GB host only runs the daily forecast).
# Installed as a LaunchAgent by deploy/mac/install.sh; a run missed while the Mac sleeps runs on wake.
# Needs AWS credentials that can write s3://wxp-lake-970061059570/models/ (e.g. the wxp-deploy user):
# set AWS_PROFILE in deploy/mac/env if you use a named profile.
set -euo pipefail
cd "$(dirname "$0")/../.."
[ -f deploy/mac/env ] && source deploy/mac/env
mkdir -p logs
{
  echo "== $(date -u +%FT%TZ) train-mcp"
  /usr/bin/caffeinate -is .venv/bin/wxp train-mcp 2>&1 | grep -v "Warning\|return (g" | tail -25
  echo "== done rc=${PIPESTATUS[0]}"
} >> logs/train_weekly.log 2>&1
