#!/usr/bin/env bash
set -euo pipefail

# AWS Control Bot (CFBot) — One-command VPS Installer & Safe Updater
#   sudo bash deploy.sh              # Fresh install (if .env missing) OR pull + AST + build + healthcheck + rollback
#   sudo bash deploy.sh --fresh      # Run interactive installer (install.sh)
#   sudo bash deploy.sh --no-docker  # systemd + venv mode (nyepesi kwa RAM ndogo)
#   sudo bash deploy.sh --no-pull    # Skip git pull, deploy current local code

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$APP_DIR"

MODE="auto"
DO_PULL=1
EXTRA_ARGS=()
for arg in "$@"; do
  case "$arg" in
    --fresh|--install) MODE="install" ;;
    --no-docker) MODE="install"; EXTRA_ARGS+=("--no-docker") ;;
    --no-pull) DO_PULL=0 ;;
    -h|--help)
      sed -n '3,7p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    *)
      echo "❌ Chaguo lisilojulikana: $arg (tumia --help)"
      exit 1
      ;;
  esac
done

if [ "$(id -u)" -ne 0 ]; then
  if command -v sudo >/dev/null 2>&1; then
    exec sudo -E bash "${BASH_SOURCE[0]}" "$@"
  fi
  echo "❌ Endesha kama root (sudo bash deploy.sh)"
  exit 1
fi

if [ "$MODE" = "install" ] || [ ! -f "$APP_DIR/.env" ]; then
  echo "==> Hakuna .env (au --fresh/--no-docker imechaguliwa) — inafungua install.sh..."
  exec bash "$APP_DIR/install.sh" "${EXTRA_ARGS[@]}"
fi

if ! command -v docker >/dev/null 2>&1; then
  echo "==> Docker haipo — inasakinisha Docker..."
  curl -fsSL https://get.docker.com | sh
fi
if ! docker info >/dev/null 2>&1; then
  systemctl enable --now docker 2>/dev/null || service docker start
  sleep 2
fi
if ! docker compose version >/dev/null 2>&1; then
  apt-get update -y && apt-get install -y docker-compose-plugin
fi

if [ "$DO_PULL" -eq 1 ] && [ -d "$APP_DIR/.git" ] && git remote get-url origin >/dev/null 2>&1; then
  echo "==> Inavuta mabadiliko ya mwisho kutoka GitHub (git pull --ff-only)..."
  git pull --ff-only || {
    echo "⚠️ git pull imeshindwa. Tumia 'sudo bash deploy.sh --no-pull' kama unataka kuendelea na code ya sasa."
    exit 1
  }
fi

echo "==> [1/4] Python AST syntax check..."
python3 -B -c "import ast, pathlib; [ast.parse(p.read_text(encoding='utf-8'), filename=str(p)) for p in pathlib.Path('src').rglob('*.py')]"

PREV_IMG="$(docker inspect -f '{{.Image}}' cfbot 2>/dev/null || true)"
PREV_ST="$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' cfbot 2>/dev/null || echo 'missing')"
IMG_NAME="$(docker compose config --images 2>/dev/null | head -n1 || echo cfbot-cfbot)"
if [ -n "$PREV_IMG" ] && [ "$PREV_ST" = "healthy" ]; then
  docker tag "$PREV_IMG" cfbot:rollback 2>/dev/null || true
  echo "🧷 Saved rollback tag: cfbot:rollback"
fi

mkdir -p "$APP_DIR/data"
chown -R 1000:1000 "$APP_DIR/data" 2>/dev/null || true

echo "==> [2/4] Building new Docker image (live bot unaffected)..."
docker compose build

echo "==> [3/4] Starting updated cfbot container..."
docker compose up -d --no-build

echo "==> [4/4] Checking container health..."
for _ in $(seq 1 18); do
  ST="$(docker inspect -f '{{.State.Status}}' cfbot 2>/dev/null || echo 'missing')"
  HST="$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' cfbot 2>/dev/null || echo 'missing')"
  RST="$(docker inspect -f '{{.RestartCount}}' cfbot 2>/dev/null || echo '99')"
  if [ "$HST" = "healthy" ]; then
    echo "✅ cfbot is HEALTHY!"
    docker compose ps
    exit 0
  fi
  if [ "$ST" != "running" ] || [ "$RST" != "0" ]; then
    break
  fi
  sleep 5
done

ST="$(docker inspect -f '{{.State.Status}}' cfbot 2>/dev/null || echo 'missing')"
RST="$(docker inspect -f '{{.RestartCount}}' cfbot 2>/dev/null || echo '99')"
if [ "$ST" = "running" ] && [ "$RST" = "0" ]; then
  echo "✅ cfbot is running cleanly (healthcheck still warming up)."
  docker compose ps
  exit 0
fi

echo "❌ cfbot failed (status=${ST}, restarts=${RST}) — rolling back..."
docker compose logs --tail=25 || true
if [ -n "$PREV_IMG" ] && docker image inspect cfbot:rollback >/dev/null 2>&1; then
  docker tag cfbot:rollback "$IMG_NAME"
  docker compose up -d --no-build
  echo "↩️ Rolled back to cfbot:rollback"
fi
exit 1
