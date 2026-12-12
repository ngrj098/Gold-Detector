#!/usr/bin/env bash
# Gold Detector installer for Ubuntu/Debian servers (any cloud or VPS provider).
#
#   sudo ./deploy/install.sh [--port 8000] [--auth user:password] [--no-firewall]
#
# Re-run it after `git pull` to update. It is idempotent.
# What it does:
#   * installs python3 + venv (apt), creates a locked-down system user `gold-detector`
#   * copies the app to /opt/gold-detector/app and builds /opt/gold-detector/venv
#   * writes /etc/gold-detector.env and a systemd service that starts on boot and
#     restarts automatically after any crash
#   * prints the public URL
set -euo pipefail

APP_NAME="gold-detector"
PREFIX="/opt/${APP_NAME}"
ENV_FILE="/etc/${APP_NAME}.env"
UNIT_FILE="/etc/systemd/system/${APP_NAME}.service"
SVC_USER="${APP_NAME}"
PORT=""
AUTH=""
FIREWALL=1

die()  { echo -e "\n\033[1;31mERROR:\033[0m $*" >&2; exit 1; }
info() { echo -e "\033[1;34m==>\033[0m $*"; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --port) PORT="${2:-}"; shift 2 ;;
    --auth) AUTH="${2:-}"; shift 2 ;;
    --no-firewall) FIREWALL=0; shift ;;
    -h|--help) sed -n '2,14p' "$0"; exit 0 ;;
    *) die "unknown option: $1 (see --help)" ;;
  esac
done

[[ $EUID -eq 0 ]] || die "run with sudo:  sudo ./deploy/install.sh"
if [[ -n "$PORT" ]] && ! [[ "$PORT" =~ ^[0-9]+$ && "$PORT" -ge 1024 && "$PORT" -le 65535 ]]; then
  die "--port must be a number between 1024 and 65535"
fi
if [[ -n "$AUTH" ]] && ! [[ "$AUTH" =~ ^[^:[:space:]]+:[^[:space:]]+$ ]]; then
  die "--auth must look like user:password (no spaces)"
fi

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[[ -f "$SRC/gold_detector/server.py" ]] || die "run this from the Gold-Detector repository"

# ---------------------------------------------------------------- packages
info "Installing system packages (python3, venv, curl, rsync)"
export DEBIAN_FRONTEND=noninteractive
apt-get update -y -qq
apt-get install -y -qq python3 python3-venv python3-pip curl rsync ca-certificates >/dev/null

python3 - <<'PY' || die "Python 3.10 or newer is required (found $(python3 --version 2>&1))"
import sys
sys.exit(0 if sys.version_info >= (3, 10) else 1)
PY
info "Using $(python3 --version)"

# ---------------------------------------------------------------- user + files
if ! id -u "$SVC_USER" >/dev/null 2>&1; then
  info "Creating system user $SVC_USER"
  useradd --system --no-create-home --home-dir "$PREFIX" --shell /usr/sbin/nologin "$SVC_USER"
fi

info "Copying app to $PREFIX/app"
mkdir -p "$PREFIX/app"
rsync -a --delete --exclude '__pycache__' "$SRC/gold_detector" "$SRC/requirements.txt" "$PREFIX/app/"

info "Building Python environment in $PREFIX/venv"
[[ -x "$PREFIX/venv/bin/python" ]] || python3 -m venv "$PREFIX/venv"
"$PREFIX/venv/bin/pip" install -q --upgrade pip
"$PREFIX/venv/bin/pip" install -q -r "$PREFIX/app/requirements.txt"
chown -R root:root "$PREFIX"
chmod -R go-w "$PREFIX"

# ---------------------------------------------------------------- config
if [[ ! -f "$ENV_FILE" ]]; then
  info "Writing $ENV_FILE"
  install -m 600 -o root -g root /dev/null "$ENV_FILE"
  cat >"$ENV_FILE" <<EOF
# Gold Detector settings. Edit, then: sudo systemctl restart ${APP_NAME}
GD_HOST=0.0.0.0
GD_PORT=${PORT:-8000}
# Optional login for the web UI, format user:password (leave empty for no login)
GD_BASIC_AUTH=${AUTH}
GD_LOG_LEVEL=warning
EOF
else
  info "Keeping existing $ENV_FILE"
  [[ -n "$PORT" ]] && sed -i "s/^GD_PORT=.*/GD_PORT=${PORT}/" "$ENV_FILE"
  if [[ -n "$AUTH" ]]; then
    grep -q '^GD_BASIC_AUTH=' "$ENV_FILE" || echo "GD_BASIC_AUTH=" >>"$ENV_FILE"
    AUTH_ESC=$(printf '%s' "$AUTH" | sed 's/[&|\\]/\\&/g')
    sed -i "s|^GD_BASIC_AUTH=.*|GD_BASIC_AUTH=${AUTH_ESC}|" "$ENV_FILE"
  fi
fi
PORT="$(grep -E '^GD_PORT=' "$ENV_FILE" | cut -d= -f2)"
PORT="${PORT:-8000}"

# Port must be free (or already ours).
if ss -ltnH "( sport = :${PORT} )" 2>/dev/null | grep -q .; then
  if ! systemctl is-active --quiet "$APP_NAME"; then
    ss -ltnp "( sport = :${PORT} )" || true
    die "port ${PORT} is already used by another program. Re-run with --port 8090 (or another free port)."
  fi
fi

# ---------------------------------------------------------------- systemd (boot + crash proof)
info "Installing systemd service ${APP_NAME}"
cat >"$UNIT_FILE" <<EOF
[Unit]
Description=Gold Detector - Delta Exchange India vs Bybit options scanner
Documentation=https://github.com/ngrj098/Gold-Detector
Wants=network-online.target
After=network-online.target
# Never stop retrying, however often it crashes.
StartLimitIntervalSec=0

[Service]
Type=simple
User=${SVC_USER}
Group=${SVC_USER}
WorkingDirectory=${PREFIX}/app
EnvironmentFile=${ENV_FILE}
Environment=PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
ExecStart=${PREFIX}/venv/bin/python -m gold_detector.server
Restart=always
RestartSec=3
TimeoutStopSec=20
# Resource limits so it can never starve other programs on the same machine
# (measured use: ~80 MB RAM, a fraction of one vCPU).
Nice=10
CPUWeight=20
CPUQuota=50%
MemoryHigh=300M
MemoryMax=400M
TasksMax=64
# The app writes no files. Logs go to the systemd journal (rotated by journald);
# cap how much this service can log so an error storm cannot flood it.
StandardOutput=journal
StandardError=journal
LogRateLimitIntervalSec=60s
LogRateLimitBurst=300
# Hardening: read-only system, no privilege escalation, private /tmp.
NoNewPrivileges=true
CapabilityBoundingSet=
AmbientCapabilities=
PrivateTmp=true
PrivateDevices=true
ProtectSystem=strict
ProtectHome=true
# Hide every other process (e.g. a trading bot's command line or environment with API keys).
ProtectProc=invisible
# Hide everything else under /opt, /srv, /mnt and /media; only this app's own folder is visible.
TemporaryFileSystem=/opt:ro /srv:ro /mnt:ro /media:ro
BindReadOnlyPaths=${PREFIX}
ProtectKernelTunables=true
ProtectKernelModules=true
ProtectKernelLogs=true
ProtectControlGroups=true
ProtectClock=true
ProtectHostname=true
RestrictNamespaces=true
RestrictRealtime=true
RestrictSUIDSGID=true
LockPersonality=true
UMask=0077

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable "$APP_NAME" >/dev/null 2>&1
systemctl restart "$APP_NAME"

# ---------------------------------------------------------------- firewall (ufw, only if active)
if [[ $FIREWALL -eq 1 ]] && command -v ufw >/dev/null && ufw status 2>/dev/null | grep -q "Status: active"; then
  info "ufw is active: allowing TCP ${PORT}"
  ufw allow "${PORT}/tcp" >/dev/null
fi

# ---------------------------------------------------------------- wait until healthy
info "Waiting for the service to answer on port ${PORT}"
ok=0
for _ in $(seq 1 60); do
  if curl -fsS "http://127.0.0.1:${PORT}/healthz" >/dev/null 2>&1; then ok=1; break; fi
  sleep 1
done
if [[ $ok -ne 1 ]]; then
  journalctl -u "$APP_NAME" -n 40 --no-pager || true
  die "the service did not start. Logs are shown above."
fi

# ---------------------------------------------------------------- public URL
# Cloud metadata (works on AWS; harmlessly times out elsewhere), then a public IP lookup.
TOKEN="$(curl -fsS -m 2 -X PUT "http://169.254.169.254/latest/api/token" \
  -H "X-aws-ec2-metadata-token-ttl-seconds: 60" 2>/dev/null || true)"
PUBLIC_IP=""
if [[ -n "$TOKEN" ]]; then
  PUBLIC_IP="$(curl -fsS -m 2 -H "X-aws-ec2-metadata-token: $TOKEN" \
    "http://169.254.169.254/latest/meta-data/public-ipv4" 2>/dev/null || true)"
  REGION="$(curl -fsS -m 2 -H "X-aws-ec2-metadata-token: $TOKEN" \
    "http://169.254.169.254/latest/meta-data/placement/region" 2>/dev/null || true)"
fi
[[ -n "$PUBLIC_IP" ]] || PUBLIC_IP="$(curl -fsS -m 5 https://checkip.amazonaws.com 2>/dev/null | tr -d '[:space:]' || true)"
[[ -n "$PUBLIC_IP" ]] || PUBLIC_IP="<your-server-ip>"

LOGIN_NOTE="no login (anyone with the URL can view it; add one with: sudo ./deploy/install.sh --auth user:password)"
grep -qE '^GD_BASIC_AUTH=.+' "$ENV_FILE" && LOGIN_NOTE="login required (user:password from ${ENV_FILE})"

echo
echo -e "\033[1;32m============================================================\033[0m"
echo -e "\033[1;32m  Gold Detector is running\033[0m"
echo
echo -e "  Public URL:  \033[1;36mhttp://${PUBLIC_IP}:${PORT}/\033[0m"
echo    "  On server:   http://127.0.0.1:${PORT}/"
[[ -n "${REGION:-}" ]] && echo "  Region:      ${REGION}"
echo    "  Access:      ${LOGIN_NOTE}"
echo
echo    "  Starts on boot and restarts automatically if it crashes."
echo    "  If the URL does not load: allow inbound TCP port ${PORT} in your server"
echo    "  provider's firewall / security group (source: your IP, or anyone)."
echo
echo    "  Status:   sudo systemctl status ${APP_NAME}"
echo    "  Logs:     sudo journalctl -u ${APP_NAME} -f"
echo    "  Restart:  sudo systemctl restart ${APP_NAME}"
echo    "  Update:   git pull && sudo ./deploy/install.sh"
echo -e "\033[1;32m============================================================\033[0m"
