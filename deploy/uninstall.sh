#!/usr/bin/env bash
# Remove the Gold Detector service and its files from this server.
#   sudo ./deploy/uninstall.sh
set -euo pipefail
APP_NAME="gold-detector"
[[ $EUID -eq 0 ]] || { echo "run with sudo: sudo ./deploy/uninstall.sh" >&2; exit 1; }

read -r -p "Remove the ${APP_NAME} service, /opt/${APP_NAME}, /etc/${APP_NAME}.env and /etc/${APP_NAME}/ (certificates)? [y/N] " ans
[[ "${ans,,}" == "y" ]] || { echo "Cancelled."; exit 0; }

systemctl disable --now "$APP_NAME" 2>/dev/null || true
rm -f "/etc/systemd/system/${APP_NAME}.service"
systemctl daemon-reload
rm -rf "/opt/${APP_NAME}" "/etc/${APP_NAME}"
rm -f "/etc/${APP_NAME}.env" "/etc/letsencrypt/renewal-hooks/deploy/${APP_NAME}.sh"
if command -v tailscale >/dev/null; then tailscale funnel reset >/dev/null 2>&1 || true; fi
if id -u "$APP_NAME" >/dev/null 2>&1; then userdel "$APP_NAME" || true; fi
echo "Gold Detector removed."
echo "Left in place (they may be used by other programs): Tailscale, certbot and any Let's Encrypt"
echo "certificate, and any port you opened in ufw or your provider's firewall."
