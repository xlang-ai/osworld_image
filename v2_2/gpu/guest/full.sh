#!/bin/bash
set -euo pipefail
exec > >(tee -a /var/log/osworld-v22.log) 2>&1
step() {
    echo "Installing $*"
    local tag attempt=1
    tag=$(basename -- "$2")
    if [[ $tag == -I ]]; then tag=$(basename -- "$4"); fi
    while true; do
        if "$@"; then break; fi
        echo "Failed: $tag (attempt $attempt)" >&2
        if (( attempt < 2 )); then
            attempt=$((attempt + 1))
            echo "Retrying $tag in 15s (transient download/network guard)..." >&2
            sleep 15
            continue
        fi
        [[ -f /run/v22-debug ]] || return 1
        # Bounded retry window on a disposable diagnostic builder.
        for ((i=0; i<120; ++i)); do
            [[ ! -f /run/v22-retry ]] || break
            sleep 5
        done
        [[ -f /run/v22-retry ]] || return 1
        rm /run/v22-retry
    done
}
cd /var/tmp/v22/scripts/tools
export DEBIAN_FRONTEND=noninteractive
assets=/var/tmp/v22/assets
step bash ../../guest/isaac.sh
step bash provision_g1_isaac51_runtime.sh g1_isaac51_runtime "$assets/g1"
step bash provision_cascade_runtime.sh cascade_runtime
step bash provision_microduck_runtime.sh microduck_runtime
step bash provision_biopharma_runtime.sh
step bash provision_openfe_runtime.sh
python3 - "$assets" <<'PY'
import json,sys
from pathlib import Path
base=Path(sys.argv[1])
pins=json.loads(Path('racecar_runtime/runtime.json').read_text())
(base/'urls.json').write_text(json.dumps({name:(base/'racecar'/name).as_uri() for name in pins['archives']}))
PY
step bash provision_racecar_runtime.sh racecar_runtime "$assets/urls.json"
step bash ../../guest/compat/install-slicer.sh
