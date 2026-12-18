#!/usr/bin/env bash
set -euo pipefail

if [[ "$(id -u)" -ne 0 ]]; then
    echo "Run this script as root on the OSWorld base VM." >&2
    exit 1
fi

REPO_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
SOURCE_DIR="${REPO_ROOT}/agents/runtime/server"
INSTALL_ROOT="${CODEX_INSTALL_ROOT:-/opt/osworld/codex-remote}"
SERVER_DIR="${INSTALL_ROOT}/server"
VENV_DIR="${INSTALL_ROOT}/venv"
RUN_USER="${CODEX_RUN_USER:-user}"

if [[ ! -d "${SOURCE_DIR}" ]]; then
    echo "Codex server source is missing: ${SOURCE_DIR}" >&2
    exit 1
fi
if ! id "${RUN_USER}" >/dev/null 2>&1; then
    echo "OSWorld desktop user does not exist: ${RUN_USER}" >&2
    exit 1
fi

RUN_HOME="$(getent passwd "${RUN_USER}" | cut -d: -f6)"
as_runtime_user() {
    runuser -u "${RUN_USER}" -- env \
        HOME="${RUN_HOME}" \
        PATH="${RUN_HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin" \
        "$@"
}

apt-get update
DEBIAN_FRONTEND=noninteractive apt-get install -y \
    ca-certificates curl python3 python3-venv

NODE_MAJOR=0
if command -v node >/dev/null 2>&1; then
    NODE_MAJOR="$(node -p 'Number(process.versions.node.split(".")[0])' 2>/dev/null || echo 0)"
fi
if (( NODE_MAJOR < 20 )); then
    curl -fsSL https://deb.nodesource.com/setup_20.x | bash -
    DEBIAN_FRONTEND=noninteractive apt-get install -y nodejs
fi

install -d -m 0755 -o "${RUN_USER}" -g "${RUN_USER}" "${RUN_HOME}/.local"
as_runtime_user npm config set prefix "${RUN_HOME}/.local"
install -d -m 0755 -o "${RUN_USER}" -g "${RUN_USER}" "${INSTALL_ROOT}"
rm -rf "${SERVER_DIR}" "${VENV_DIR}"
install -d -m 0755 -o "${RUN_USER}" -g "${RUN_USER}" "${SERVER_DIR}"
cp "${SOURCE_DIR}/requirements.txt" "${SERVER_DIR}/requirements.txt"
chown -R "${RUN_USER}:${RUN_USER}" "${SERVER_DIR}"

python3 -m venv "${VENV_DIR}"
"${VENV_DIR}/bin/pip" install --no-cache-dir --upgrade pip
"${VENV_DIR}/bin/pip" install --no-cache-dir -r "${SERVER_DIR}/requirements.txt"

"${VENV_DIR}/bin/python" -c 'import fastapi, httpx, uvicorn, pydantic'
echo "Phase server Python environment ready. Staged setup installs the selected harness and CUA versions and starts the server."
