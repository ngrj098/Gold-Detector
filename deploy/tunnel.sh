#!/usr/bin/env bash
# Private HTTPS link for Gold Detector that does not reveal the server's IP address,
# using Tailscale Funnel (not Cloudflare).
#
#   sudo ./deploy/tunnel.sh                 # enable (first run prints a Tailscale login link)
#   sudo ./deploy/tunnel.sh --authkey KEY   # enable without the interactive login
#   sudo ./deploy/tunnel.sh --new-link      # change the random part of the link
#   sudo ./deploy/tunnel.sh --off           # disable; app is reachable on its port again
#
# Result: https://gd-<random>.<your-tailnet>.ts.net/<random-token>/
#   * DNS points to Tailscale's relay servers, not to this server.
#   * Trusted HTTPS certificate (issued by Tailscale), no browser warning.
#   * The app listens only on 127.0.0.1, so its port is closed to the internet.
#   * Any path without the random token returns 404.
# Run deploy/install.sh first.
set -euo pipefail

APP_NAME="gold-detector"
ENV_FILE="/etc/${APP_NAME}.env"
AUTHKEY=""
MODE="on"
NEW_LINK=0

die()  { echo -e "\n\033[1;31mERROR:\033[0m $*" >&2; exit 1; }
info() { echo -e "\033[1;34m==>\033[0m $*"; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --authkey) AUTHKEY="${2:-}"; shift 2 ;;
    --new-link) NEW_LINK=1; shift ;;
    --off) MODE="off"; shift ;;
    -h|--help) sed -n '2,19p' "$0"; exit 0 ;;
    *) die "unknown option: $1 (see --help)" ;;
  esac
done
[[ $EUID -eq 0 ]] || die "run with sudo:  sudo ./deploy/tunnel.sh"
[[ -f "$ENV_FILE" ]] || die "Gold Detector is not installed yet. Run: sudo ./deploy/install.sh"
if [[ -n "$AUTHKEY" && ! "$AUTHKEY" =~ ^tskey-[A-Za-z0-9_-]{10,}$ ]]; then
  die "--authkey must be a real Tailscale auth key (tskey-…). Leave it out to sign in through the browser."
fi

set_env() {
  local esc
  esc=$(printf '%s' "$2" | sed 's/[&|\\]/\\&/g')
  if grep -q "^$1=" "$ENV_FILE"; then sed -i "s|^$1=.*|$1=${esc}|" "$ENV_FILE"; else echo "$1=$2" >>"$ENV_FILE"; fi
}
get_env() { grep -E "^$1=" "$ENV_FILE" 2>/dev/null | tail -1 | cut -d= -f2- || true; }
PORT="$(get_env GD_PORT)"; PORT="${PORT:-8000}"

restart_and_wait() {
  local scheme="http"
  [[ -n "$(get_env GD_SSL_CERT)" ]] && scheme="https"
  systemctl restart "$APP_NAME"
  for _ in $(seq 1 60); do
    curl -fsSk "${scheme}://127.0.0.1:${PORT}/healthz" >/dev/null 2>&1 && return 0
    sleep 1
  done
  journalctl -u "$APP_NAME" -n 30 --no-pager || true
  die "the service did not come back up. Logs are shown above."
}

if [[ "$MODE" == "off" ]]; then
  if command -v tailscale >/dev/null; then
    info "Turning off Tailscale Funnel"
    tailscale funnel reset >/dev/null 2>&1 || true
  fi
  set_env GD_HOST 0.0.0.0
  set_env GD_URL_TOKEN ""
  restart_and_wait
  echo "Tunnel off. The app is reachable on port ${PORT} again (re-run deploy/install.sh to print its URL)."
  exit 0
fi

# ---------------------------------------------------------------- Tailscale
if ! command -v tailscale >/dev/null; then
  info "Installing Tailscale (official installer from tailscale.com)"
  curl -fsSL https://tailscale.com/install.sh | sh
fi
systemctl enable --now tailscaled >/dev/null 2>&1 || true

BACKEND_STATE="$(tailscale status --json 2>/dev/null | python3 -c 'import json,sys
try: print(json.load(sys.stdin).get("BackendState",""))
except Exception: print("")' || true)"
if [[ "$BACKEND_STATE" != "Running" ]]; then
  # Only name the machine when this server is joining Tailscale for the first time,
  # so an existing Tailscale setup (e.g. used by another bot) is not renamed.
  HOSTNAME_TS="gd-$(openssl rand -hex 4)"
  UP_ARGS=(--hostname "$HOSTNAME_TS")
  [[ -n "$AUTHKEY" ]] && UP_ARGS+=(--authkey "$AUTHKEY")
  info "Connecting this server to Tailscale as ${HOSTNAME_TS}"
  echo "    If a login link appears below, open it in your browser and sign in (free account)."
  tailscale up "${UP_ARGS[@]}"
else
  info "Tailscale is already connected; keeping its machine name"
fi

# ---------------------------------------------------------------- app: localhost only + random path
TOKEN="$(get_env GD_URL_TOKEN)"
if [[ -z "$TOKEN" || $NEW_LINK -eq 1 ]]; then
  TOKEN="$(openssl rand -base64 24 | tr '+/' '-_' | tr -d '=\n')"
  set_env GD_URL_TOKEN "$TOKEN"
fi
set_env GD_HOST 127.0.0.1
restart_and_wait

if [[ -n "$(get_env GD_SSL_CERT)" ]]; then
  TARGET="https+insecure://127.0.0.1:${PORT}"   # local self-signed hop; the public side uses Tailscale's certificate
else
  TARGET="http://127.0.0.1:${PORT}"
fi

info "Publishing through Tailscale Funnel (public HTTPS on port 443)"
if ! tailscale funnel --bg "$TARGET"; then
  die "Funnel could not start. Open the link Tailscale printed above to allow Funnel for this
       machine (one-time, in the Tailscale admin console), then run this script again."
fi

DNS_NAME="$(tailscale status --json | python3 -c 'import json,sys; print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))')"
[[ -n "$DNS_NAME" ]] || die "could not read this machine's Tailscale name (tailscale status)"

# Check the app answers on the secret path (local hop that Funnel uses).
LOCAL="${TARGET/https+insecure:/https:}"
code="$(curl -sk -o /dev/null -w '%{http_code}' "${LOCAL}/${TOKEN}/" || true)"
[[ "$code" == "200" ]] || die "the app did not answer on its private path (HTTP ${code}). Check: sudo journalctl -u ${APP_NAME} -n 50"
systemctl is-enabled --quiet tailscaled || systemctl enable tailscaled >/dev/null 2>&1 || true

if command -v ufw >/dev/null && ufw status 2>/dev/null | grep -q "Status: active"; then
  ufw delete allow "${PORT}/tcp" >/dev/null 2>&1 || true
fi

echo
echo -e "\033[1;32m============================================================\033[0m"
echo -e "\033[1;32m  Gold Detector private link (server IP not exposed)\033[0m"
echo
echo -e "  URL:  \033[1;36mhttps://${DNS_NAME}/${TOKEN}/\033[0m"
echo
echo    "  * The link resolves to Tailscale's servers, not to this server."
echo    "  * Anyone with the full link can open it; keep it private."
echo    "    New link:  sudo ./deploy/tunnel.sh --new-link    Add a login:  --auth on install.sh"
echo    "  * Port ${PORT} now listens on 127.0.0.1 only. Also remove the port ${PORT}"
echo    "    rule from your provider's firewall."
echo    "  * Survives app restarts and server reboots: same link, nothing to re-run."
echo    "    In https://login.tailscale.com/admin/machines open '${DNS_NAME%%.*}' -> '...' ->"
echo    "    'Disable key expiry', otherwise Tailscale asks you to sign in again after ~180 days."
echo    "  * Turn off:  sudo ./deploy/tunnel.sh --off"
echo -e "\033[1;32m============================================================\033[0m"
