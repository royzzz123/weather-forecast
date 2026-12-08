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
umask 077
printf 'ZAI_API_KEY=%s\nWXP_DATA=/data\n' "$ZAI" > /opt/wxp/app.env

aws ecr get-login-password --region $REGION | docker login --username AWS --password-stdin $REGISTRY
docker pull $IMAGE
docker pull caddy:2

# placeholder proxy config so compose can start; host-config.sh writes the real one
printf '%s {\n\trespond "starting" 503\n}\n' "$SITE" > /opt/wxp/Caddyfile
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

# logins, job wrapper with alerts, cron schedule (deploy/ec2/host-config.sh, kept in S3)
aws s3 cp s3://$BUCKET/deploy/host-config.sh /opt/wxp/host-config.sh
bash /opt/wxp/host-config.sh $REGION $BUCKET $SITE
echo "wxp deployed at https://$SITE"
