#!/usr/bin/env bash
# Gold Detector installer for Ubuntu/Debian servers (any cloud or VPS provider).
#
#   sudo ./deploy/install.sh [options]
#
#   --port N              listen port (default 8000)
#   --auth                require a login page; asks for username and password
#   --auth user:password  same, without asking (change it by running again)
#   --no-auth             remove the login
#   --no-firewall         do not touch ufw
#
# The app speaks plain HTTP. For an encrypted link that also hides the server IP,
# run deploy/tunnel.sh afterwards (Tailscale Funnel provides HTTPS).
# Re-run after `git pull` to update; it is idempotent.
set -euo pipefail

APP_NAME="gold-detector"
PREFIX="/opt/${APP_NAME}"
ENV_FILE="/etc/${APP_NAME}.env"
UNIT_FILE="/etc/systemd/system/${APP_NAME}.service"
SVC_USER="${APP_NAME}"
PORT=""
AUTH=""
NO_AUTH=0
ASK_AUTH=0
FIREWALL=1

die()  { echo -e "\n\033[1;31mERROR:\033[0m $*" >&2; exit 1; }
info() { echo -e "\033[1;34m==>\033[0m $*"; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --port) PORT="${2:-}"; shift 2 ;;
    --auth)
      if [[ -n "${2:-}" && "${2}" != --* ]]; then AUTH="$2"; shift 2; else ASK_AUTH=1; shift; fi ;;
    --no-auth) NO_AUTH=1; shift ;;
    --no-firewall) FIREWALL=0; shift ;;
    -h|--help) sed -n '2,15p' "$0"; exit 0 ;;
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
if [[ ( -n "$AUTH" || $ASK_AUTH -eq 1 ) && $NO_AUTH -eq 1 ]]; then die "use either --auth or --no-auth, not both"; fi

# Ask for the login in the terminal (password is not shown while typing).
if [[ $ASK_AUTH -eq 1 ]]; then
  [[ -t 0 ]] || die "--auth without a value needs an interactive terminal (or use --auth user:password)"
  echo
  echo "Set the login for the Gold Detector web page."
  while true; do
    read -r -p "  Username: " LOGIN_U
    if [[ "$LOGIN_U" =~ ^[A-Za-z0-9._@-]{1,64}$ ]]; then break; fi
    echo "  Use 1-64 letters, digits or . _ @ - (no spaces or ':')."
  done
  while true; do
    read -r -s -p "  Password (hidden): " LOGIN_P; echo
    if [[ ${#LOGIN_P} -lt 8 ]]; then echo "  Use at least 8 characters."; continue; fi
    read -r -s -p "  Repeat password:   " LOGIN_P2; echo
    if [[ "$LOGIN_P" != "$LOGIN_P2" ]]; then echo "  The passwords do not match, try again."; continue; fi
    break
  done
  AUTH="${LOGIN_U}:${LOGIN_P}"
  unset LOGIN_P LOGIN_P2
  echo
fi
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[[ -f "$SRC/gold_detector/server.py" ]] || die "run this from the Gold-Detector repository"

# ---------------------------------------------------------------- packages
info "Installing system packages (python3, venv, curl, rsync, openssl)"
export DEBIAN_FRONTEND=noninteractive
apt-get update -y -qq
apt-get install -y -qq python3 python3-venv python3-pip curl rsync ca-certificates openssl >/dev/null

python3 - <<'PY' || die "Python 3.10 or newer is required (found $(python3 --version 2>&1))"
import sys
sys.exit(0 if sys.version_info >= (3, 10) else 1)
PY
info "Using $(python3 --version)"

# ---------------------------------------------------------------- public IP (detected, never hard-coded)
# Cloud metadata (works on AWS; harmlessly times out elsewhere), then a public IP lookup.
TOKEN="$(curl -fsS -m 2 -X PUT "http://169.254.169.254/latest/api/token" \
  -H "X-aws-ec2-metadata-token-ttl-seconds: 60" 2>/dev/null || true)"
PUBLIC_IP=""
if [[ -n "$TOKEN" ]]; then
  PUBLIC_IP="$(curl -fsS -m 2 -H "X-aws-ec2-metadata-token: $TOKEN" \
    "http://169.254.169.254/latest/meta-data/public-ipv4" 2>/dev/null || true)"
fi
[[ -n "$PUBLIC_IP" ]] || PUBLIC_IP="$(curl -fsS -m 5 https://checkip.amazonaws.com 2>/dev/null | tr -d '[:space:]' || true)"
[[ "$PUBLIC_IP" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]] || PUBLIC_IP=""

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
set_env() { # KEY VALUE: replace or append KEY=VALUE in the env file
  local esc
  esc=$(printf '%s' "$2" | sed 's/[&|\\]/\\&/g')
  if grep -q "^$1=" "$ENV_FILE"; then sed -i "s|^$1=.*|$1=${esc}|" "$ENV_FILE"; else echo "$1=$2" >>"$ENV_FILE"; fi
}
get_env() { grep -E "^$1=" "$ENV_FILE" 2>/dev/null | tail -1 | cut -d= -f2- || true; }

if [[ ! -f "$ENV_FILE" ]]; then
  info "Writing $ENV_FILE"
  install -m 600 -o root -g root /dev/null "$ENV_FILE"
  cat >"$ENV_FILE" <<EOF
# Gold Detector settings. Edit, then: sudo systemctl restart ${APP_NAME}
GD_HOST=0.0.0.0
GD_PORT=${PORT:-8000}
GD_LOG_LEVEL=warning
EOF
else
  info "Keeping existing $ENV_FILE"
  if [[ -n "$PORT" ]]; then set_env GD_PORT "$PORT"; fi
fi

# Login: stored base64-encoded so any password characters are safe in the env file.
OLD_AUTH="$(get_env GD_BASIC_AUTH)"
[[ -z "$AUTH" && -n "$OLD_AUTH" && $NO_AUTH -eq 0 ]] && AUTH="$OLD_AUTH"   # migrate the old setting
sed -i '/^GD_BASIC_AUTH=/d' "$ENV_FILE"
if [[ $NO_AUTH -eq 1 ]]; then
  sed -i '/^GD_AUTH_B64=/d' "$ENV_FILE"
  info "Login removed"
elif [[ -n "$AUTH" ]]; then
  set_env GD_AUTH_B64 "$(printf '%s' "$AUTH" | base64 -w0)"
  info "Login set for user '${AUTH%%:*}'"
fi
# Signing key so logins stay valid across restarts (created once).
[[ -n "$(get_env GD_SESSION_SECRET)" ]] || set_env GD_SESSION_SECRET "$(openssl rand -hex 32)"
PORT="$(get_env GD_PORT)"
PORT="${PORT:-8000}"

# Port must be free (or already ours).
if ss -ltnH "( sport = :${PORT} )" 2>/dev/null | grep -q .; then
  if ! systemctl is-active --quiet "$APP_NAME"; then
    ss -ltnp "( sport = :${PORT} )" || true
    die "port ${PORT} is already used by another program. Re-run with --port 8090 (or another free port)."
  fi
fi

# ---------------------------------------------------------------- remove old built-in SSL (now handled by the tunnel)
for k in GD_SSL_MODE GD_SSL_CERT GD_SSL_KEY GD_SSL_DOMAIN GD_HSTS; do sed -i "/^${k}=/d" "$ENV_FILE"; done
rm -rf "/etc/${APP_NAME}"
rm -f "/etc/letsencrypt/renewal-hooks/deploy/${APP_NAME}.sh"
SCHEME="http"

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
if [[ $FIREWALL -eq 1 && "$(get_env GD_HOST)" != "127.0.0.1" ]] && command -v ufw >/dev/null && ufw status 2>/dev/null | grep -q "Status: active"; then
  info "ufw is active: allowing TCP ${PORT}"
  ufw allow "${PORT}/tcp" >/dev/null
fi

# ---------------------------------------------------------------- wait until healthy
info "Waiting for the service to answer on port ${PORT}"
ok=0
for _ in $(seq 1 60); do
  if curl -fsS "${SCHEME}://127.0.0.1:${PORT}/healthz" >/dev/null 2>&1; then ok=1; break; fi
  sleep 1
done
if [[ $ok -ne 1 ]]; then
  journalctl -u "$APP_NAME" -n 40 --no-pager || true
  die "the service did not start. Logs are shown above."
fi

# ---------------------------------------------------------------- summary
HOST_SHOWN="${PUBLIC_IP:-<your-server-ip>}"
URL_PATH="/"
[[ -n "$(get_env GD_URL_TOKEN)" ]] && URL_PATH="/$(get_env GD_URL_TOKEN)/"
PUBLIC_URL="${SCHEME}://${HOST_SHOWN}:${PORT}${URL_PATH}"
if [[ "$(get_env GD_HOST)" == "127.0.0.1" ]]; then
  # Private mode (deploy/tunnel.sh): the port is closed to the internet.
  TS_NAME="$(tailscale status --json 2>/dev/null | python3 -c 'import json,sys
try: print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))
except Exception: print("")' 2>/dev/null || true)"
  if [[ -n "$TS_NAME" ]]; then
    PUBLIC_URL="https://${TS_NAME}${URL_PATH}   (private Tailscale link, server IP hidden)"
  else
    PUBLIC_URL="none: GD_HOST=127.0.0.1 (localhost only). Run sudo ./deploy/tunnel.sh for a private link."
  fi
fi

LOGIN_NOTE="no login (anyone with the URL can view it; add one with: sudo ./deploy/install.sh --auth)"
if [[ -n "$(get_env GD_AUTH_B64)" ]]; then
  LOGIN_USER="$(get_env GD_AUTH_B64 | base64 -d 2>/dev/null | cut -d: -f1)"
  LOGIN_NOTE="login page, user '${LOGIN_USER}' (remove with: sudo ./deploy/install.sh --no-auth)"
fi

TLS_NOTE="plain HTTP (not encrypted). For an encrypted link that hides the server IP:
               cd ~/Gold-Detector && sudo ./deploy/tunnel.sh"
if [[ "$(get_env GD_HOST)" == "127.0.0.1" ]]; then
  TLS_NOTE="encrypted by Tailscale (HTTPS); the app's port is closed to the internet."
fi

echo
echo -e "\033[1;32m============================================================\033[0m"
echo -e "\033[1;32m  Gold Detector is running\033[0m"
echo
echo -e "  Public URL:  \033[1;36m${PUBLIC_URL}\033[0m"
echo    "  On server:   ${SCHEME}://127.0.0.1:${PORT}${URL_PATH}"
echo    "  Security:    ${TLS_NOTE}"
echo    "  Access:      ${LOGIN_NOTE}"
echo
echo    "  Starts on boot and restarts automatically if it crashes."
if [[ "$(get_env GD_HOST)" != "127.0.0.1" ]]; then
  echo    "  If the URL does not load: allow inbound TCP port ${PORT} in your server"
  echo    "  provider's firewall / security group (source: your IP, or anyone)."
fi
echo
echo    "  Status:   sudo systemctl status ${APP_NAME}"
echo    "  Logs:     sudo journalctl -u ${APP_NAME} -f"
echo    "  Restart:  sudo systemctl restart ${APP_NAME}"
echo    "  Update:   git pull && sudo ./deploy/install.sh"
echo -e "\033[1;32m============================================================\033[0m"
