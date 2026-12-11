#!/usr/bin/env bash
# Remove the Gold Detector service and its files from this server.
#   sudo ./deploy/uninstall.sh
set -euo pipefail
APP_NAME="gold-detector"
[[ $EUID -eq 0 ]] || { echo "run with sudo: sudo ./deploy/uninstall.sh" >&2; exit 1; }

read -r -p "Remove the ${APP_NAME} service, /opt/${APP_NAME} and /etc/${APP_NAME}.env? [y/N] " ans
[[ "${ans,,}" == "y" ]] || { echo "Cancelled."; exit 0; }

systemctl disable --now "$APP_NAME" 2>/dev/null || true
rm -f "/etc/systemd/system/${APP_NAME}.service"
systemctl daemon-reload
rm -rf "/opt/${APP_NAME}"
rm -f "/etc/${APP_NAME}.env"
id -u "$APP_NAME" >/dev/null 2>&1 && userdel "$APP_NAME" || true
echo "Gold Detector removed. (If you opened a port in ufw or the AWS security group, close it there.)"
