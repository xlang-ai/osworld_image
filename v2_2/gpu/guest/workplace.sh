#!/bin/bash
set -euo pipefail
apt-get install -y nginx
systemctl disable --now nginx
docker build -t osworld-workplace-python:20261106 ../../guest/workplace
python3 - <<'PY'
import json,subprocess
from pathlib import Path
p=Path('offline_desktop_runtime/docker-config.json')
d=json.loads(p.read_text())
images=d['preserved_workplace_images']
for name in ['postgres','onlyoffice']:
    subprocess.run(['docker','pull',images[name]],check=True)
tag='osworld-workplace-python:20261106'
# Docker image IDs include build timestamps. Pin the newly built ID for downstream checks.
image=subprocess.check_output(['docker','image','inspect','--format','{{.Id}}',tag],text=True).strip()
subprocess.run(['docker','run','--rm','--network','none',tag,'python','-c','import sqlalchemy, fastapi, psycopg, openpyxl, PIL, pypdf'],check=True)
images['workplace_python']=image
p.write_text(json.dumps(d,indent=2))
Path('/opt/osworld/workplace-runtime.json').write_text(json.dumps(dict(schema='workplace-runtime-1',version=1,python_runtime_image_id=image,postgres_image=images['postgres'],onlyoffice_image=images['onlyoffice'],nginx_default_service_enabled=False)))
PY
