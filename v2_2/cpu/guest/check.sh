#!/bin/bash
check_cpu() {
    local receipt
    test "$(cat /opt/osworld/cpu-edition)" = "$1"
    for receipt in knossos meeting task2082 workplace rental-phone; do
        test -s "/opt/osworld/$receipt-runtime.json"
    done
    docker compose version
    docker run --rm --network none osworld-workplace-python:20261106 python -c 'import psycopg, fastapi, openpyxl'
    /opt/osworld/eval-venvs/dreamsim/bin/python -c 'import torch; assert torch.version.cuda is None'
    test -x /opt/Slicer/Slicer
    if [[ $1 == cpu-large ]]; then
        for receipt in cfd obs musescore racecar jaamsim; do
            test -s "/opt/osworld/$receipt-runtime.json"
        done
        test -x /opt/osworld/eval-venvs/cad/bin/python
        blender --version | grep 'Blender 5.0.1'
    fi
    df -h /
}
