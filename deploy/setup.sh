#!/usr/bin/env bash
# Run once on a fresh Ubuntu/Debian VPS as root, from the repo folder:
#   sudo bash deploy/setup.sh
set -euo pipefail

APP_DIR=/opt/quiz-bot
SRC_DIR="$(cd "$(dirname "$0")/.." && pwd)"

apt-get update -y
apt-get install -y python3 python3-venv python3-pip rsync

id -u quizbot >/dev/null 2>&1 || useradd --system --home "$APP_DIR" --shell /usr/sbin/nologin quizbot

mkdir -p "$APP_DIR/data/uploads"
rsync -a --delete --exclude '.git' --exclude 'venv' --exclude '.env' --exclude 'data' "$SRC_DIR/" "$APP_DIR/"

python3 -m venv "$APP_DIR/venv"
"$APP_DIR/venv/bin/pip" install --upgrade pip
"$APP_DIR/venv/bin/pip" install -r "$APP_DIR/requirements.txt"

if [ ! -f "$APP_DIR/.env" ]; then
  cp "$APP_DIR/.env.example" "$APP_DIR/.env"
  chmod 600 "$APP_DIR/.env"
  echo ">>> Created $APP_DIR/.env from template. Edit it with real values, then re-run this script."
  exit 0
fi

chmod 600 "$APP_DIR/.env"
chown -R quizbot:quizbot "$APP_DIR/data"
cp "$APP_DIR/deploy/quiz-bot.service" /etc/systemd/system/quiz-bot.service
systemctl daemon-reload
systemctl enable quiz-bot
systemctl restart quiz-bot
systemctl --no-pager status quiz-bot || true
