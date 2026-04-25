#!/usr/bin/env bash
# deploy/install_cron.sh
#
# Installs (or replaces) the U-LITS midnight monitoring cron job on the target server.
# Idempotent: running it multiple times will not add duplicate entries.
#
# Usage:
#   APP_DIR=/opt/etag-web-py PYTHON=/opt/etag-web-py/.venv/bin/python bash deploy/install_cron.sh
#
# Environment variables (all have defaults):
#   APP_DIR   — absolute path to the etag-web-py project root
#   PYTHON    — absolute path to the Python interpreter inside the venv
#   LOG_DIR   — directory where cron output logs are written
#   CRON_HOUR — hour (0-23) at which the job fires  (default: 0 = midnight)
#   CRON_MIN  — minute (0-59) at which the job fires (default: 5)

set -euo pipefail

# --------------------------------------------------------------------------
# Defaults (override via environment)
# --------------------------------------------------------------------------
APP_DIR="${APP_DIR:-/opt/etag-web-py}"
PYTHON="${PYTHON:-${APP_DIR}/.venv/bin/python}"
LOG_DIR="${LOG_DIR:-${APP_DIR}/logs}"
CRON_HOUR="${CRON_HOUR:-0}"
CRON_MIN="${CRON_MIN:-5}"
CRON_MARKER="# ulits-midnight-monitoring"

# --------------------------------------------------------------------------
# Validation
# --------------------------------------------------------------------------
if [[ ! -d "${APP_DIR}" ]]; then
    echo "[install_cron] ERROR: APP_DIR does not exist: ${APP_DIR}" >&2
    exit 1
fi

if [[ ! -x "${PYTHON}" ]]; then
    echo "[install_cron] ERROR: Python interpreter not found or not executable: ${PYTHON}" >&2
    exit 1
fi

mkdir -p "${LOG_DIR}"

# --------------------------------------------------------------------------
# Build the cron line
# --------------------------------------------------------------------------
LOG_FILE="${LOG_DIR}/midnight_monitoring.log"
CRON_CMD="cd ${APP_DIR} && ${PYTHON} -m orchestration.run_midnight_monitoring >> ${LOG_FILE} 2>&1"
CRON_LINE="${CRON_MIN} ${CRON_HOUR} * * * ${CRON_CMD} ${CRON_MARKER}"

# --------------------------------------------------------------------------
# Idempotent install: remove any previous entry, then append the new one
# --------------------------------------------------------------------------
TMPFILE="$(mktemp)"
trap 'rm -f "${TMPFILE}"' EXIT

# Export existing crontab (empty is fine if crontab -l exits non-zero)
crontab -l 2>/dev/null | grep -v "${CRON_MARKER}" > "${TMPFILE}" || true

echo "${CRON_LINE}" >> "${TMPFILE}"

crontab "${TMPFILE}"

echo "[install_cron] Cron job installed successfully."
echo "[install_cron] Schedule : ${CRON_MIN} ${CRON_HOUR} * * *  ($(date -d "${CRON_HOUR}:${CRON_MIN}" +"%I:%M %p" 2>/dev/null || echo "${CRON_HOUR}:${CRON_MIN}"))"
echo "[install_cron] Command  : ${CRON_CMD}"
echo "[install_cron] Log file : ${LOG_FILE}"
