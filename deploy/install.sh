#!/usr/bin/env bash
# Gold Detector installer for Ubuntu/Debian servers (any cloud or VPS provider).
#
#   sudo ./deploy/install.sh [options]
#
#   --port N              listen port (default 8000)
#   --auth user:password  require a browser login
#   --domain NAME --email ADDR   free trusted HTTPS certificate from Let's Encrypt
#                         (DNS of NAME must point here and port 80 must be free/open)
#   --cert FILE --key FILE       use your own HTTPS certificate
#   --no-ssl              plain HTTP (not recommended)
#   --no-firewall         do not touch ufw
#
# Default: HTTPS with a self-signed certificate (traffic is encrypted; the browser
# shows a one-time warning you accept). Re-run after `git pull` to update; it is idempotent.
set -euo pipefail

APP_NAME="gold-detector"
PREFIX="/opt/${APP_NAME}"
ENV_FILE="/etc/${APP_NAME}.env"
TLS_DIR="/etc/${APP_NAME}/tls"
UNIT_FILE="/etc/systemd/system/${APP_NAME}.service"
LE_HOOK="/etc/letsencrypt/renewal-hooks/deploy/${APP_NAME}.sh"
SVC_USER="${APP_NAME}"
PORT=""
AUTH=""
FIREWALL=1
SSL_REQ=""      # selfsigned | letsencrypt | custom | off (empty = keep current / default)
DOMAIN=""
EMAIL=""
CERT_SRC=""
KEY_SRC=""

die()  { echo -e "\n\033[1;31mERROR:\033[0m $*" >&2; exit 1; }
info() { echo -e "\033[1;34m==>\033[0m $*"; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --port) PORT="${2:-}"; shift 2 ;;
    --auth) AUTH="${2:-}"; shift 2 ;;
    --domain) DOMAIN="${2:-}"; SSL_REQ="letsencrypt"; shift 2 ;;
    --email) EMAIL="${2:-}"; shift 2 ;;
    --cert) CERT_SRC="${2:-}"; SSL_REQ="custom"; shift 2 ;;
    --key) KEY_SRC="${2:-}"; shift 2 ;;
    --self-signed) SSL_REQ="selfsigned"; shift ;;
    --no-ssl) SSL_REQ="off"; shift ;;
    --no-firewall) FIREWALL=0; shift ;;
    -h|--help) sed -n '2,16p' "$0"; exit 0 ;;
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
if [[ "$SSL_REQ" == "letsencrypt" ]]; then
  [[ "$DOMAIN" =~ ^([A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,}$ ]] || die "--domain must be a domain name like scanner.example.com"
  [[ "$EMAIL" =~ ^[^@[:space:]]+@[^@[:space:]]+\.[^@[:space:]]+$ ]] || die "--domain also needs --email you@example.com (for expiry notices)"
fi
if [[ "$SSL_REQ" == "custom" ]]; then
  [[ -r "$CERT_SRC" && -r "$KEY_SRC" ]] || die "--cert and --key must both point to readable files"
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
REGION=""
if [[ -n "$TOKEN" ]]; then
  PUBLIC_IP="$(curl -fsS -m 2 -H "X-aws-ec2-metadata-token: $TOKEN" \
    "http://169.254.169.254/latest/meta-data/public-ipv4" 2>/dev/null || true)"
  REGION="$(curl -fsS -m 2 -H "X-aws-ec2-metadata-token: $TOKEN" \
    "http://169.254.169.254/latest/meta-data/placement/region" 2>/dev/null || true)"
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
# Optional login for the web UI, format user:password (leave empty for no login)
GD_BASIC_AUTH=${AUTH}
GD_LOG_LEVEL=warning
EOF
else
  info "Keeping existing $ENV_FILE"
  if [[ -n "$PORT" ]]; then set_env GD_PORT "$PORT"; fi
  if [[ -n "$AUTH" ]]; then set_env GD_BASIC_AUTH "$AUTH"; fi
fi
PORT="$(get_env GD_PORT)"
PORT="${PORT:-8000}"

# Port must be free (or already ours).
if ss -ltnH "( sport = :${PORT} )" 2>/dev/null | grep -q .; then
  if ! systemctl is-active --quiet "$APP_NAME"; then
    ss -ltnp "( sport = :${PORT} )" || true
    die "port ${PORT} is already used by another program. Re-run with --port 8090 (or another free port)."
  fi
fi

# ---------------------------------------------------------------- HTTPS / TLS
SSL_MODE="${SSL_REQ:-$(get_env GD_SSL_MODE)}"
SSL_MODE="${SSL_MODE:-selfsigned}"
mkdir -p "$TLS_DIR"
chown root:"$SVC_USER" "/etc/${APP_NAME}" "$TLS_DIR"
chmod 750 "/etc/${APP_NAME}" "$TLS_DIR"
CERT="$TLS_DIR/cert.pem"
KEY="$TLS_DIR/key.pem"

install_pair() { # CERT_FILE KEY_FILE -> TLS_DIR, readable by the service only
  install -m 640 -o root -g "$SVC_USER" "$1" "$CERT"
  install -m 640 -o root -g "$SVC_USER" "$2" "$KEY"
}

case "$SSL_MODE" in
  selfsigned)
    SAN="DNS:localhost,IP:127.0.0.1"
    [[ -n "$PUBLIC_IP" ]] && SAN="IP:${PUBLIC_IP},${SAN}"
    regen=1
    if [[ -f "$CERT" && -f "$KEY" && "$(get_env GD_SSL_MODE)" == "selfsigned" ]] \
       && openssl x509 -in "$CERT" -noout -checkend 2592000 >/dev/null 2>&1; then
      regen=0
      # New public IP? Re-issue so the certificate matches the address you browse to.
      if [[ -n "$PUBLIC_IP" ]] && ! openssl x509 -in "$CERT" -noout -ext subjectAltName 2>/dev/null | grep -q "IP Address:${PUBLIC_IP}"; then regen=1; fi
    fi
    if [[ $regen -eq 1 ]]; then
      info "Creating a self-signed HTTPS certificate (${SAN})"
      tmp="$(mktemp -d)"
      openssl req -x509 -newkey rsa:2048 -nodes -sha256 -days 825 \
        -keyout "$tmp/key.pem" -out "$tmp/cert.pem" \
        -subj "/CN=${PUBLIC_IP:-gold-detector}" -addext "subjectAltName=${SAN}" >/dev/null 2>&1 \
        || die "openssl could not create a certificate"
      install_pair "$tmp/cert.pem" "$tmp/key.pem"
      rm -rf "$tmp"
    else
      info "Keeping existing self-signed certificate"
    fi
    ;;
  letsencrypt)
    [[ -n "$DOMAIN" ]] || DOMAIN="$(get_env GD_SSL_DOMAIN)"
    [[ -n "$DOMAIN" ]] || die "Let's Encrypt mode needs --domain NAME --email ADDR"
    info "Getting a Let's Encrypt certificate for ${DOMAIN}"
    apt-get install -y -qq certbot >/dev/null
    if ss -ltnH "( sport = :80 )" 2>/dev/null | grep -q .; then
      ss -ltnp "( sport = :80 )" || true
      die "port 80 is used by another program (shown above), so certbot cannot verify ${DOMAIN}.
       Use the default self-signed HTTPS (re-run without --domain), or --cert/--key with a certificate you already have."
    fi
    if [[ $FIREWALL -eq 1 ]] && command -v ufw >/dev/null && ufw status 2>/dev/null | grep -q "Status: active"; then
      ufw allow 80/tcp >/dev/null
    fi
    LE_ARGS=(certonly --standalone --non-interactive --agree-tos --keep-until-expiring -d "$DOMAIN")
    if [[ -n "$EMAIL" ]]; then LE_ARGS+=(--email "$EMAIL"); else LE_ARGS+=(--register-unsafely-without-email); fi
    certbot "${LE_ARGS[@]}" || die "certbot failed. Check that ${DOMAIN} points to ${PUBLIC_IP:-this server} and inbound TCP 80 is open in your provider's firewall."
    mkdir -p "$(dirname "$LE_HOOK")"
    cat >"$LE_HOOK" <<EOF
#!/bin/sh
# Copy renewed certificate for Gold Detector and restart it (run by certbot after renewal).
set -e
case " \$RENEWED_DOMAINS " in *" ${DOMAIN} "*) ;; *) [ -n "\$RENEWED_DOMAINS" ] && exit 0 ;; esac
install -m 640 -o root -g ${SVC_USER} /etc/letsencrypt/live/${DOMAIN}/fullchain.pem ${CERT}
install -m 640 -o root -g ${SVC_USER} /etc/letsencrypt/live/${DOMAIN}/privkey.pem ${KEY}
systemctl restart ${APP_NAME}
EOF
    chmod 755 "$LE_HOOK"
    install_pair "/etc/letsencrypt/live/${DOMAIN}/fullchain.pem" "/etc/letsencrypt/live/${DOMAIN}/privkey.pem"
    set_env GD_SSL_DOMAIN "$DOMAIN"
    ;;
  custom)
    if [[ -n "$CERT_SRC" ]]; then
      info "Installing your certificate"
      install_pair "$CERT_SRC" "$KEY_SRC"
    else
      [[ -f "$CERT" && -f "$KEY" ]] || die "custom certificate mode but no files in $TLS_DIR; pass --cert and --key"
      info "Keeping existing custom certificate"
    fi
    ;;
  off)
    info "HTTPS disabled (--no-ssl): traffic will be plain HTTP"
    ;;
  *) die "unknown GD_SSL_MODE '$SSL_MODE' in $ENV_FILE" ;;
esac

set_env GD_SSL_MODE "$SSL_MODE"
if [[ "$SSL_MODE" == "off" ]]; then
  set_env GD_SSL_CERT ""
  set_env GD_SSL_KEY ""
  SCHEME="http"
else
  set_env GD_SSL_CERT "$CERT"
  set_env GD_SSL_KEY "$KEY"
  SCHEME="https"
fi
# Tell browsers to stay on HTTPS only when the certificate is publicly trusted.
if [[ "$SSL_MODE" == "letsencrypt" || "$SSL_MODE" == "custom" ]]; then set_env GD_HSTS 1; else set_env GD_HSTS 0; fi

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
info "Waiting for the service to answer on port ${PORT} (${SCHEME})"
ok=0
for _ in $(seq 1 60); do
  # -k: the local check accepts the self-signed certificate.
  if curl -fsSk "${SCHEME}://127.0.0.1:${PORT}/healthz" >/dev/null 2>&1; then ok=1; break; fi
  sleep 1
done
if [[ $ok -ne 1 ]]; then
  journalctl -u "$APP_NAME" -n 40 --no-pager || true
  die "the service did not start. Logs are shown above."
fi

# ---------------------------------------------------------------- summary
HOST_SHOWN="${PUBLIC_IP:-<your-server-ip>}"
[[ "$SSL_MODE" == "letsencrypt" ]] && HOST_SHOWN="$(get_env GD_SSL_DOMAIN)"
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

LOGIN_NOTE="no login (anyone with the URL can view it; add one with: sudo ./deploy/install.sh --auth user:password)"
[[ -n "$(get_env GD_BASIC_AUTH)" ]] && LOGIN_NOTE="login required (user:password from ${ENV_FILE})"

case "$SSL_MODE" in
  selfsigned)  TLS_NOTE="HTTPS, self-signed certificate. Traffic is encrypted. The browser warns once:
               click 'Advanced' -> 'Proceed'. For a trusted certificate use --domain." ;;
  letsencrypt) TLS_NOTE="HTTPS, trusted Let's Encrypt certificate (renews automatically)." ;;
  custom)      TLS_NOTE="HTTPS, your own certificate." ;;
  off)         TLS_NOTE="plain HTTP, NOT encrypted (re-run without --no-ssl to enable HTTPS)." ;;
esac

echo
echo -e "\033[1;32m============================================================\033[0m"
echo -e "\033[1;32m  Gold Detector is running\033[0m"
echo
echo -e "  Public URL:  \033[1;36m${PUBLIC_URL}\033[0m"
echo    "  On server:   ${SCHEME}://127.0.0.1:${PORT}${URL_PATH}"
if [[ -n "${REGION:-}" ]]; then echo "  Region:      ${REGION}"; fi
echo    "  Security:    ${TLS_NOTE}"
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
