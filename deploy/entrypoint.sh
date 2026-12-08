#!/usr/bin/env bash
# Container entrypoint for scheduled jobs on AWS.
# The lake lives in S3; each task pulls it, runs one idempotent job, pushes it back.
# A lock object written with If-None-Match stops two tasks writing at once.
set -euo pipefail
: "${WXP_BUCKET:?set WXP_BUCKET}"
LOCK="locks/pipeline.lock"
mkdir -p "$WXP_DATA"

# A task killed mid-run leaves its lock behind; locks older than 2 h are stale.
if lm=$(aws s3api head-object --bucket "$WXP_BUCKET" --key "$LOCK" --query LastModified --output text 2>/dev/null); then
  age=$(( $(date -u +%s) - $(date -u -d "$lm" +%s) ))
  if [ "$age" -gt 7200 ]; then
    echo "removing stale lock (${age}s old)"
    aws s3api delete-object --bucket "$WXP_BUCKET" --key "$LOCK" >/dev/null
  fi
fi

if ! aws s3api put-object --bucket "$WXP_BUCKET" --key "$LOCK" --if-none-match '*' \
      --body /dev/null --metadata "job=$*,started=$(date -u +%FT%TZ)" >/dev/null 2>&1; then
  echo "another job holds $LOCK; exiting (the next schedule will catch up)"; exit 0
fi
trap 'aws s3api delete-object --bucket "$WXP_BUCKET" --key "$LOCK" >/dev/null' EXIT

aws s3 sync "s3://$WXP_BUCKET/data/" "$WXP_DATA/" --only-show-errors
wxp "$@"
aws s3 sync "$WXP_DATA/" "s3://$WXP_BUCKET/data/" --only-show-errors --exclude "demo/*" --exclude ".locks/*"
