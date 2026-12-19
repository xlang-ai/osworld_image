#!/bin/bash
set -euo pipefail
base=/opt/osworld/eval-venvs
install_lock() {
    local name=$1 venv=$base/$1
    shift
    # Keep the installed interpreter path used by existing evaluators.
    if [[ $name == vision_eval ]]; then venv=$base/task3_017; fi
    if [[ $name == cad-extra ]]; then
        venv=$base/cad
    else
        uv venv --python "$base/dreamsim/bin/python" "$venv"
    fi
    uv pip install --python "$venv/bin/python" --no-deps --only-binary=:all: --require-hashes --no-compile \
        "$@" -r "offline_desktop_runtime/$name.lock"
    uv pip check --python "$venv/bin/python"
    chmod -R a+rX,go-w "$venv"
}
if [[ $1 == common ]]; then
    install_lock common
else
    install_lock cad-extra
    install_lock vision_eval --extra-index-url https://download.pytorch.org/whl/cpu --index-strategy unsafe-best-match
fi
