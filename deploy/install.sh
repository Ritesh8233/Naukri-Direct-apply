#!/bin/sh
# Run as root on the server after copying code to /opt/job-hunt/code. Safe to re-run.
set -eu
H=/opt/job-hunt
id jobhunt >/dev/null 2>&1 || useradd --system --home-dir $H --shell /usr/sbin/nologin jobhunt
mkdir -p $H/data/resumes/primary $H/data/resumes/generated $H/data/backups $H/data/logs $H/secrets
if [ ! -f $H/secrets/config.env ]; then
  PW=$(python3 -c "import secrets;print(secrets.token_urlsafe(12))")
  HASH=$(python3 -c "import sys;from werkzeug.security import generate_password_hash as g;print(g(sys.argv[1]))" "$PW")
  cat > $H/secrets/config.env <<CFG
# Job Hunt secrets - never commit. chmod 600.
FLASK_SECRET=$(python3 -c "import secrets;print(secrets.token_hex(32))")
CAPTURE_KEY=$(python3 -c "import secrets;print(secrets.token_urlsafe(18))")
DASH_PASSWORD_HASH=$HASH
# Gmail that receives Naukri job alerts (needs 2-Step Verification + an App Password)
GMAIL_USER=
GMAIL_APP_PASSWORD=
CFG
  echo "DASHBOARD PASSWORD (shown once): $PW"
fi
chown -R jobhunt:jobhunt $H/data $H/secrets
chmod 700 $H/secrets $H/data
chmod 600 $H/secrets/config.env
chown -R root:root $H/code
cp $H/code/deploy/job-hunt-web.service $H/code/deploy/job-hunt-daily.service $H/code/deploy/job-hunt-daily.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now job-hunt-web.service job-hunt-daily.timer
systemctl restart job-hunt-web.service
