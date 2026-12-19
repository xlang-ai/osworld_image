#!/usr/bin/env bash
# Run as root in the offline clone, inside a copy of the verified bundle.
set -euo pipefail
curl --noproxy '*' --fail --retry 36 --retry-all-errors --retry-delay 2 --max-time 5 \
  http://127.0.0.1:5000/platform
test ! -e /home/oswbuild/.ssh/authorized_keys
test ! -e /etc/sudoers.d/oswbuild
test ! -s /home/ubuntu/.ssh/authorized_keys
python3 -IB verify_web_companion_offline.py --section clone-offline \
  --lockfile web_companion_runtime/base-images.lock.json --require-offline
bash verify_evaluators.sh
df -h /
sha256sum /opt/osworld/{docker-runtime,web-companion-base,web-companion-runtime}.json
pg=postgres:16.10-alpine@sha256:46c937429c57e3820a9d42e180a0f90c4d1600ecdb112eb79a51f0f73a2c582c
cid=$(docker run -d --network none --pull never -e POSTGRES_HOST_AUTH_METHOD=trust "$pg")
trap 'docker rm -fv "$cid" >/dev/null' EXIT
for i in $(seq 1 90);do if docker exec "$cid" pg_isready -U postgres -h 127.0.0.1 >/dev/null 2>&1;then break;fi;sleep 1;done
docker exec "$cid" psql -U postgres -At -v ON_ERROR_STOP=1 -c "show server_version; create table probe(n int); insert into probe values(22);select n from probe;"
py=/opt/osworld/eval-venvs/dreamsim/bin/python
"$py" -IB -m venv smoke-venv
smoke-venv/bin/python -m pip --version
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 "$py" -IB - "$PWD/evaluator" /opt/osworld/eval-venvs/dreamsim/weights <<'PYTHON'
import sys
from pathlib import Path
from PIL import Image,ImageDraw
sys.path.insert(0,sys.argv[1])
from metric.dreamsim_metric import DreamSimDistance
m=DreamSimDistance(Path(sys.argv[2]))
a=Image.new("RGB",(1024,1024),"white")
b=a.copy()
ImageDraw.Draw(b).ellipse((200,200,800,800),fill="black")
same,different=m(a,a),m(a,b)
print("offline DreamSim",same,different)
assert same < 1e-4 < different
PYTHON
