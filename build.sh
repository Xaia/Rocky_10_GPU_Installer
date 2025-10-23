#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "${SCRIPT_DIR}"

PYTHON_BIN=${PYTHON_BIN:-python3}
VENV_DIR=${VENV_DIR:-.venv-build}
APP_NAME=${APP_NAME:-rocky10-nvidia-installer}

if ! command -v "${PYTHON_BIN}" >/dev/null 2>&1; then
    echo "Error: ${PYTHON_BIN} not found in PATH." >&2
    echo "Install python3.9+ (e.g. sudo dnf install python3 python3-pip python3-tkinter)." >&2
    exit 1
fi

if [ ! -d "${VENV_DIR}" ]; then
    "${PYTHON_BIN}" -m venv "${VENV_DIR}"
fi

# shellcheck disable=SC1090
source "${VENV_DIR}/bin/activate"
trap "deactivate >/dev/null 2>&1 || true" EXIT

python -m pip install --upgrade pip wheel
python -m pip install --upgrade pyinstaller

pyinstaller --clean --noconfirm --windowed --onefile --name "${APP_NAME}" nvidia_installer.py

BINARY_PATH="dist/${APP_NAME}"
if [ -f "${BINARY_PATH}" ]; then
    echo "Build complete: ${BINARY_PATH}"
    echo "Copy to /usr/local/bin or run in place: sudo ./dist/${APP_NAME}"
else
    echo "PyInstaller finished but ${BINARY_PATH} not found." >&2
    exit 2
fi
