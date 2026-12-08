#!/bin/bash
# wxp single-host deployment (Amazon Linux 2023, arm64): dashboard + API + scheduled ingestion.
# Placeholders __REGION__ __ACCOUNT__ __BUCKET__ __SITE__ are filled by deploy.sh.
set -euxo pipefail
REGION=__REGION__; ACCOUNT=__ACCOUNT__; BUCKET=__BUCKET__; SITE=__SITE__
REGISTRY=$ACCOUNT.dkr.ecr.$REGION.amazonaws.com; IMAGE=$REGISTRY/wxp:latest

dnf install -y docker cronie python3
systemctl enable --now docker crond
mkdir -p /usr/local/lib/docker/cli-plugins
curl -sSL https://github.com/docker/compose/releases/download/v2.29.7/docker-compose-linux-aarch64 -o /usr/local/lib/docker/cli-plugins/docker-compose
chmod +x /usr/local/lib/docker/cli-plugins/docker-compose

# 2 GB swap: the box has 2 GB RAM and a gold rebuild can spike
if [ ! -f /swapfile ]; then fallocate -l 2G /swapfile; chmod 600 /swapfile; mkswap /swapfile; swapon /swapfile; echo '/swapfile swap swap defaults 0 0' >> /etc/fstab; fi

# data: the lake lives in S3; the box keeps a working copy and syncs back nightly
mkdir -p /opt/wxp/data
aws s3 sync s3://$BUCKET/data /opt/wxp/data --only-show-errors

# secrets: never baked into the image
ZAI=$(aws secretsmanager get-secret-value --region $REGION --secret-id wxp/zai_api_key --query SecretString --output text)
DASH=$(aws secretsmanager get-secret-value --region $REGION --secret-id wxp/dashboard --query SecretString --output text)
DUSER=$(python3 -c 'import json,sys; print(json.loads(sys.argv[1])["user"])' "$DASH")
DPASS=$(python3 -c 'import json,sys; print(json.loads(sys.argv[1])["password"])' "$DASH")
umask 077
printf 'ZAI_API_KEY=%s\nWXP_DATA=/data\n' "$ZAI" > /opt/wxp/app.env

aws ecr get-login-password --region $REGION | docker login --username AWS --password-stdin $REGISTRY
docker pull $IMAGE
HASH=$(docker run --rm caddy:2 caddy hash-password --plaintext "$DPASS")

# HTTPS (Let's Encrypt via an sslip.io name for the Elastic IP) + basic auth in front of the app
cat > /opt/wxp/Caddyfile <<CADDY
$SITE {
	basic_auth {
		$DUSER $HASH
	}
	encode gzip
	reverse_proxy wxp:8000
}
CADDY
cat > /opt/wxp/compose.yaml <<COMPOSE
services:
  wxp:
    image: $IMAGE
    container_name: wxp
    env_file: /opt/wxp/app.env
    volumes: ["/opt/wxp/data:/data"]
    restart: always
  caddy:
    image: caddy:2
    container_name: caddy
    ports: ["80:80", "443:443"]
    volumes: ["/opt/wxp/Caddyfile:/etc/caddy/Caddyfile:ro", "caddy_data:/data"]
    restart: always
volumes:
  caddy_data: {}
COMPOSE
docker compose -f /opt/wxp/compose.yaml up -d

# scheduled ingestion (UTC), same cadence as deploy/crontab.txt; nightly backup to S3
cat > /etc/cron.d/wxp <<CRON
SHELL=/bin/bash
0 8,10,13 * * * root docker exec wxp wxp job forecast_00z >> /var/log/wxp-jobs.log 2>&1
45 8,10 * * *   root docker exec wxp wxp job iex_dam      >> /var/log/wxp-jobs.log 2>&1
30 6,9 * * *    root docker exec wxp wxp job psp_daily    >> /var/log/wxp-jobs.log 2>&1
0 3 * * *       root docker exec wxp wxp job era5_daily   >> /var/log/wxp-jobs.log 2>&1
0 4 2 * *       root docker exec wxp wxp job era5_finalize >> /var/log/wxp-jobs.log 2>&1
30 23 * * *     root aws s3 sync /opt/wxp/data s3://$BUCKET/data --exclude 'demo/*' --exclude '.locks/*' --only-show-errors >> /var/log/wxp-backup.log 2>&1
CRON
chmod 644 /etc/cron.d/wxp
echo "wxp deployed at https://$SITE"
