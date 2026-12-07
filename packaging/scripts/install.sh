#!/usr/bin/env bash
# Install dearsoft-skillsd as a systemd --user service.
set -euo pipefail

DAEMON_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)/daemon"
UNIT_DIR="${HOME}/.config/systemd/user"
BIN_DIR="${HOME}/.local/bin"

echo "Installing dearsoft-skillsd from ${DAEMON_DIR}"
python3 -m pip install --user --upgrade "${DAEMON_DIR}"

mkdir -p "${UNIT_DIR}" "${BIN_DIR}"
cp "${DAEMON_DIR}/../packaging/systemd/dearsoft-skillsd.service" "${UNIT_DIR}/"

systemctl --user daemon-reload
systemctl --user enable --now dearsoft-skillsd.service
systemctl --user status dearsoft-skillsd.service --no-pager || true

echo "Done. Daemon listening on 127.0.0.1:8765"