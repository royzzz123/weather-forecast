#!/bin/bash
# Idempotent host configuration: proxy logins, job wrapper with alerts, cron schedule.
# Run by user-data at first boot and again (via Systems Manager) whenever it changes:
#   aws s3 cp s3://$BUCKET/deploy/host-config.sh - | bash -s -- <region> <bucket> <site>
set -euo pipefail
REGION=$1; BUCKET=$2; SITE=$3
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
TOPIC=arn:aws:sns:$REGION:$ACCOUNT:wxp-alerts

# ---- logins: owner (wxp/dashboard) plus an optional read-only reviewer (wxp/dashboard_reviewer)
users=""
for sid in wxp/dashboard wxp/dashboard_reviewer; do
  s=$(aws secretsmanager get-secret-value --region $REGION --secret-id $sid --query SecretString --output text 2>/dev/null) || continue
  u=$(python3 -c 'import json,sys; print(json.loads(sys.argv[1])["user"])' "$s")
  p=$(python3 -c 'import json,sys; print(json.loads(sys.argv[1])["password"])' "$s")
  h=$(docker run --rm caddy:2 caddy hash-password --plaintext "$p")
  users+=$'\t\t'"$u $h"$'\n'
done
umask 077
cat > /opt/wxp/Caddyfile.new <<CADDY
$SITE {
	basic_auth {
$users	}
	encode gzip
	reverse_proxy wxp:8000
}
CADDY
umask 022
if ! cmp -s /opt/wxp/Caddyfile.new /opt/wxp/Caddyfile; then
  # rewrite in place: the file is bind-mounted, and mv would leave the container on the old inode
  cat /opt/wxp/Caddyfile.new > /opt/wxp/Caddyfile
  docker exec caddy caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile 2>/dev/null || true
fi
rm -f /opt/wxp/Caddyfile.new

# ---- job wrapper: runs one job in the app container, alerts on any non-zero exit
cat > /opt/wxp/job.sh <<JOB
#!/bin/bash
job=\$1
out=\$(timeout 3h docker exec wxp wxp job "\$job" 2>&1); rc=\$?
{ echo "\$(date -u +%FT%TZ) \$job rc=\$rc"; echo "\$out" | tail -25; } >> /var/log/wxp-jobs.log
if [ \$rc -ne 0 ]; then
  aws sns publish --region $REGION --topic-arn $TOPIC --subject "wxp: job \$job failed (rc=\$rc)" \\
    --message "\$(echo "\$out" | tail -c 3000)" > /dev/null || echo "alert publish failed" >> /var/log/wxp-jobs.log
fi
exit \$rc
JOB
chmod 755 /opt/wxp/job.sh

# ---- schedule (UTC); see src/wxp/schedule.py for why each time
cat > /etc/cron.d/wxp <<CRON
SHELL=/bin/bash
15 2,3 * * *    root /opt/wxp/job.sh forecast_18z
0 8,10,13 * * * root /opt/wxp/job.sh forecast_00z
30 8,11 * * *   root /opt/wxp/job.sh forecast_fine
45 8,10 * * *   root /opt/wxp/job.sh iex_dam
30 6,9 * * *    root /opt/wxp/job.sh psp_daily
0 1 * * *       root /opt/wxp/job.sh stations_daily
0 3 * * *       root /opt/wxp/job.sh era5_daily
0 4 2 * *       root /opt/wxp/job.sh era5_finalize
0 5 * * 0       root /opt/wxp/job.sh weekly_refresh
40 */6 * * *    root /opt/wxp/job.sh health
# price model: trained weekly by a temporary instance (launch template wxp-trainer), pulled here; forecast at 09:30 IST
30 3 * * *      root mkdir -p /opt/wxp/data/models && aws s3 cp s3://$BUCKET/models/mcp_v2.joblib /opt/wxp/data/models/mcp_v2.joblib --only-show-errors && aws s3 cp s3://$BUCKET/models/mcp_v2.json /opt/wxp/data/models/mcp_v2.json --only-show-errors
0 4 * * *       root /opt/wxp/job.sh mcp_forecast
30 23 * * *     root aws s3 sync /opt/wxp/data s3://$BUCKET/data --exclude 'demo/*' --exclude '.locks/*' --only-show-errors >> /var/log/wxp-backup.log 2>&1 || aws sns publish --region $REGION --topic-arn $TOPIC --subject "wxp: S3 backup failed" --message "see /var/log/wxp-backup.log" > /dev/null
CRON
chmod 644 /etc/cron.d/wxp
echo "host config applied"
