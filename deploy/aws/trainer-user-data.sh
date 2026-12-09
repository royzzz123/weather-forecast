#!/bin/bash
# Weekly price-model trainer: a short-lived spot instance (launched by EventBridge Scheduler from
# the launch template wxp-trainer). Installs the app from the public GitHub repo with the exact
# package versions of the host image (deploy/aws/trainer-constraints.txt, so the host can load
# the model), syncs the training lake from S3, refreshes the latest inputs, trains, uploads the
# model, saves the lake back, then terminates itself. The account's free plan allows only
# free-tier instance types; m7i-flex.large (8 GB, x86) is the one with enough memory.
# The 2 GB web host never trains; it pulls models/mcp_v2.joblib each morning.
set -uo pipefail
REGION=ap-south-1
BUCKET=wxp-lake-970061059570
TOPIC=arn:aws:sns:$REGION:970061059570:wxp-alerts
REPO=https://github.com/royzzz123/weather-forecast
REF=main
LOG=/var/log/wxp-train.log
RUN=$(date -u +%Y%m%dT%H%MZ)

# hard cap on cost: whatever happens, the instance is gone within an hour
shutdown -h +60

finish() {
  rc=$?
  aws s3 cp $LOG s3://$BUCKET/logs/trainer/$RUN.log --only-show-errors || true
  if [ $rc -ne 0 ]; then
    aws sns publish --region $REGION --topic-arn $TOPIC --subject "wxp: weekly model training failed (rc=$rc)" \
      --message "$(tail -c 3000 $LOG)" > /dev/null || true
  fi
  shutdown -h now
}
trap finish EXIT
exec > >(tee -a $LOG) 2>&1
set -e

echo "== $RUN start"
dnf install -y -q python3.12 python3.12-pip git
python3.12 -m venv /opt/venv
curl -fsSL "${REPO/github.com/raw.githubusercontent.com}/$REF/deploy/aws/trainer-constraints.txt" -o /tmp/constraints.txt
/opt/venv/bin/pip install -q --upgrade pip
/opt/venv/bin/pip install -q -c /tmp/constraints.txt "git+$REPO@$REF"
echo "== app installed: $(/opt/venv/bin/pip show wxp | grep Version) sklearn $(/opt/venv/bin/python -c 'import sklearn; print(sklearn.__version__)')"

mkdir -p /opt/train
aws s3 sync s3://$BUCKET/train-lake /opt/train --only-show-errors
echo "== lake synced: $(du -sh /opt/train | cut -f1)"

# refresh inputs + train; uploads happen below with the instance role
WXP_DATA=/opt/train WXP_ROOT=/opt/train /opt/venv/bin/wxp train-mcp --no-upload 2>&1 \
  | grep -v "Warning\|return (g\|timeseries" | tail -30

V=$(python3 -c 'import json; print(json.load(open("/opt/train/models/mcp_v2.json"))["version"])')
aws s3 cp /opt/train/models/mcp_v2.joblib s3://$BUCKET/models/mcp_v2/$V.joblib --only-show-errors
aws s3 cp /opt/train/models/mcp_v2.joblib s3://$BUCKET/models/mcp_v2.joblib --only-show-errors
aws s3 cp /opt/train/models/mcp_v2.json s3://$BUCKET/models/mcp_v2.json --only-show-errors
echo "== model $V uploaded: $(cat /opt/train/models/mcp_v2.json | tr -d '\n')"

# keep next week incremental: new bronze files and the manifest go back (the warehouse is rebuilt from bronze)
aws s3 sync /opt/train/bronze s3://$BUCKET/train-lake/bronze --only-show-errors
echo "== $RUN done"
