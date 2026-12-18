#!/bin/bash
set -Eeu
trap 'echo "Compatibility check failed on line $LINENO" >&2' ERR
test "$(curl -fsS http://localhost:5000/platform)" = Linux
test "$(systemctl show osworld -p Restart --value)" = always
test "$(node -v)" = v22.16.0
if [[ -n "${EXPECTED_SHOTCUT_REV:-}" ]]; then
    test "$(snap list shotcut | awk 'NR==2 {print $3}')" = "$EXPECTED_SHOTCUT_REV"
else
    test "$(snap list shotcut | awk 'NR==2 {print $2}')" = 26.2.26
fi
command -v certutil xdotool growpart
runuser -u user -- test -w /dev/uinput
pgrep -u user -x orca
runuser -u user -- /opt/osworld/codex-remote/venv/bin/python -c 'import fastapi, httpx, uvicorn, pydantic'
cd /usr/share/xdg-desktop-portal/portals
grep -Fq 'org.freedesktop.impl.portal.FileChooser;' gtk.portal
echo '5f20d37bb29f2784131145d8296167c40e7070f2e62255d3f4d98cd36abc96ee  gnome.portal' | sha256sum -c -
# Exercise local trust provisioning only on the disposable verification clone.
runuser -u user -- bash -eu <<'NSS'
trap 'echo "Probe failed on line $LINENO" >&2' ERR
work=$(mktemp -d)
cd "$work"
trap 'kill "${server:-}" 2>/dev/null || true; rm -rf -- "$work"' EXIT
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -keyout ca.key -out ca.crt -subj /CN=OSWorld-Probe -addext basicConstraints=critical,CA:TRUE 2>ca.log
openssl req -new -newkey rsa:2048 -nodes -keyout site.key -out site.csr -subj /CN=osworld.test 2>key.log
echo 'subjectAltName=DNS:test.osworld.test' >extensions
openssl x509 -req -in site.csr -CA ca.crt -CAkey ca.key -CAcreateserial -out site.crt -days 1 -extfile extensions
echo '<html><body>OSWorld-V21-TLS-OK</body></html>' >index.html
python3 - <<'PY' >server.log 2>&1 &
import http.server, ssl
ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
ctx.load_cert_chain("site.crt", "site.key")
s = http.server.HTTPServer(("127.0.0.1", 18443), http.server.SimpleHTTPRequestHandler)
s.socket = ctx.wrap_socket(s.socket, server_side=True)
s.serve_forever()
PY
server=$!
curl --retry 4 --retry-connrefused --noproxy '*' --resolve test.osworld.test:18443:127.0.0.1 --cacert ca.crt -fsS https://test.osworld.test:18443/
probe() {
    timeout 45 google-chrome --headless=new --disable-gpu --no-first-run --disable-background-networking --no-proxy-server \
      --host-resolver-rules='MAP test.osworld.test 127.0.0.1' --user-data-dir="$PWD/$1" --dump-dom https://test.osworld.test:18443/ >"$1.html" 2>"$1.log"
}
probe before
grep -Eq 'ERR_CERT_AUTHORITY_INVALID|Privacy error' before.html
mkdir -p "$HOME/.pki/nssdb"
if [[ ! -f "$HOME/.pki/nssdb/cert9.db" ]]; then
    certutil -N --empty-password -d "sql:$HOME/.pki/nssdb"
fi
certutil -A -d "sql:$HOME/.pki/nssdb" -n OSWorld-Probe -t 'C,,' -i ca.crt
probe after
grep -q OSWorld-V21-TLS-OK after.html
echo TLS_PASS
NSS
old=$(systemctl show osworld -p MainPID --value)
systemctl kill --kill-who=main --signal=SIGKILL osworld
for attempt in {1..60}; do
    if [[ $(systemctl show osworld -p MainPID --value) != "$old" ]] &&
        curl -fs http://localhost:5000/platform; then
        echo ' OSWorld recovery passed'
        break
    fi
    sleep 1
done
test "$(systemctl show osworld -p MainPID --value)" != "$old"
test "$(curl -fsS http://localhost:5000/platform)" = Linux
# Reacquire the GTK dialog on each upload. Keep the test entirely on localhost.
runuser -u user -- env DISPLAY=:0 XAUTHORITY=/run/user/1000/gdm/Xauthority \
    DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus bash -eu <<'PICKER'
trap 'echo "Probe failed on line $LINENO" >&2' ERR
work=$(mktemp -d)
cd "$work"
trap 'kill "${server:-}" "${chrome:-}" 2>/dev/null || true' EXIT
cat >index.html <<'HTML'
<title>PickerProbe</title>
<input type="file" style="position:fixed; inset:0; width:100%; height:100%"
 onchange="fetch('/'+encodeURIComponent(files[0].name),{method:'POST',body:files[0]})">
HTML
python3 - <<'PY' >server.log 2>&1 &
from http.server import HTTPServer, SimpleHTTPRequestHandler
from pathlib import Path
class Handler(SimpleHTTPRequestHandler):
    def do_POST(self):
        for i in range(2):
            if self.path == f"/Probe%20File%20{i}.txt":
                Path(f"received{i}").write_bytes(self.rfile.read(int(self.headers["Content-Length"])))
        self.send_response(204)
        self.end_headers()
HTTPServer(("127.0.0.1", 18444), Handler).serve_forever()
PY
server=$!
curl --retry 4 --retry-connrefused -fsS http://127.0.0.1:18444/ >/dev/null
google-chrome --no-first-run --no-default-browser-check --disable-background-networking \
    --user-data-dir="$work/browser" --start-maximized http://127.0.0.1:18444/ >chrome.log 2>&1 &
chrome=$!
browser=$(timeout 30 xdotool search --sync --onlyvisible --name PickerProbe | head -1)
for i in 0 1; do
    file="$work/Probe File $i.txt"
    echo "payload $i" >"$file"
    xdotool windowactivate --sync "$browser" sleep 1 mousemove --window "$browser" 300 300 click 1
    dialog=$(timeout 15 xdotool search --sync --onlyvisible --name 'Open File' | head -1)
    pid=$(xdotool getwindowpid "$dialog")
    grep -aq xdg-desktop-portal-gtk "/proc/$pid/cmdline"
    xdotool windowactivate --sync "$dialog" sleep 0.7 key ctrl+l sleep 0.5
    xdotool type --delay 25 "$file"
    xdotool key Return
    sleep 0.5
    if [[ ! -f "received$i" ]] && xdotool search --onlyvisible --name 'Open File' >/dev/null 2>&1; then
        xdotool windowactivate --sync "$dialog" key Return || true
    fi
    for attempt in {1..50}; do
        test -f "received$i" && break
        sleep 0.2
    done
    cmp "$file" "received$i"
    echo "GTK upload $i passed"
done
PICKER
