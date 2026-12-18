"""Bounded, attach-only macOS host for the existing Codex HTTP server.

No cloud lifecycle, task setup, evaluator, TCC edits, or alternate CUA driver.
The desktop app must already be installed and its Computer Use authorized.
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import platform
import plistlib
import pwd
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request

# Identity can run from an inline script before any package is uploaded.
if __package__ in (None, "") and "__file__" in globals():
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
ROOT = Path.home() / ".local/share/osworld-mac/codex-agent"
ARTIFACTS = (
    "provenance.json",
    "status.json",
    "events.jsonl",
    "server.log",
    "launch.log",
    "witness.json",
    "work/smoke.png",
)
TASK_ARTIFACTS = tuple(
    n for n in ARTIFACTS if n not in ("witness.json", "work/smoke.png")
) + (
    "quiescence.json",
    "work/initial.png",
    "work/checkpoint.png",
    "work/final.png",
)


def write_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, indent=2) + "\n")
    path.chmod(0o600)


def command(args: list[str]) -> str:
    return subprocess.check_output(args, text=True, timeout=30).strip()


def identity(kind: str = "aws") -> dict:
    if kind not in ("aws", "owned"):
        raise ValueError("Unknown Mac identity kind")
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        raise RuntimeError("Expected an Apple Silicon macOS desktop")
    user = command(["/usr/bin/stat", "-f", "%Su", "/dev/console"])
    if user != command(["/usr/bin/id", "-un"]) or user == "root":
        raise RuntimeError("needs_human: SSH user must own the logged-in GUI session")
    require_unlocked_desktop()
    if kind == "owned":
        hardware = plistlib.loads(
            subprocess.check_output(
                ["/usr/sbin/ioreg", "-a", "-rd1", "-c", "IOPlatformExpertDevice"],
                timeout=10,
            )
        )
        account = pwd.getpwuid(os.getuid())
        return {
            "kind": "owned",
            "platform": "Darwin",
            "architecture": "arm64",
            "hardware_uuid": hardware[0]["IOPlatformUUID"],
            "user": account.pw_name,
            "home": account.pw_dir,
            "desktop_user": user,
            "desktop_unlocked": True,
            "macos": command(["/usr/bin/sw_vers", "-productVersion"]),
        }
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(
        "http://169.254.169.254/latest/api/token",
        method="PUT",
        headers={"X-aws-ec2-metadata-token-ttl-seconds": "60"},
    )
    with opener.open(req, timeout=5) as response:
        token = response.read().decode()
    req = urllib.request.Request(
        "http://169.254.169.254/latest/dynamic/instance-identity/document",
        headers={"X-aws-ec2-metadata-token": token},
    )
    with opener.open(req, timeout=5) as response:
        doc = json.load(response)
    hardware = json.loads(command(["system_profiler", "SPHardwareDataType", "-json"]))
    return {
        "account": doc["accountId"],
        "region": doc["region"],
        "instance_id": doc["instanceId"],
        "instance_type": doc["instanceType"],
        "hardware_uuid": hardware["SPHardwareDataType"][0]["platform_UUID"],
        "desktop_user": user,
        "desktop_unlocked": True,
        "macos": command(["sw_vers", "-productVersion"]),
    }


def require_unlocked_desktop() -> None:
    state = plistlib.loads(
        subprocess.check_output(
            ["/usr/sbin/ioreg", "-a", "-n", "Root", "-d", "1"], timeout=10
        )
    )
    root = state if isinstance(state, dict) else (state[0] if state else {})
    locked = root.get("IOConsoleLocked")
    if locked is not False:
        raise RuntimeError(
            "needs_human: unlock the Mac desktop before starting "
            "the agent (console lock state: " + str(locked) + ")"
        )


def session_path(value: str) -> Path:
    import re

    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", value):
        raise ValueError("Invalid session name")
    path = ROOT / "sessions" / value
    if any(p.is_symlink() for p in [path, *path.parents]):
        raise ValueError("Symlink runtime directory refused")
    return path


def service_lifetime(seconds: int, mode: str = "fixture") -> int:
    """Bound task execution at two hours, with finite setup/collection headroom."""
    if mode not in ("fixture", "task"):
        raise ValueError("Unknown Mac runtime mode")
    limit = 7200 if mode == "task" else 900
    if not 30 <= seconds <= limit:
        raise ValueError(f"Mac {mode} deadline must be 30..{limit} seconds")
    return max(1800, seconds + 900) if mode == "task" else seconds + 180


def prepare(
    session: str,
    seconds: int,
    mode: str = "fixture",
    setup_only: bool = False,
    *,
    identity_kind: str = "aws",
    auth_file: str | None = None,
) -> dict:
    from agents.cua.cua_repl.mac import APP, official_config

    if identity_kind not in ("aws", "owned"):
        raise ValueError("Unknown Mac identity kind")
    service_lifetime(seconds, mode)
    directory = session_path(session)
    # Already-created state is never silently reused or overwritten.
    directory.mkdir(parents=True, mode=0o700)
    (directory / "work").mkdir(mode=0o700)
    (directory / "codex-home").mkdir(mode=0o700)
    # Use the same system interpreter as host preflight for IMDS; the server
    # venv's Python can have different macOS network access/routing behavior.
    observed = json.loads(
        command(
            [
                sys.executable if identity_kind == "owned" else "/usr/bin/python3",
                str(Path(__file__).resolve()),
                "identity",
            ]
            + (["--identity-kind", "owned"] if identity_kind == "owned" else [])
        )
    )
    if setup_only:
        config, provenance = {}, {"setup_only": True, "model_access": "disabled"}
    else:
        auth = Path(auth_file) if auth_file else Path.home() / ".codex/auth.json"
        if (
            not auth.is_absolute()
            or any(p.is_symlink() for p in (auth, *auth.parents))
            or not auth.is_file()
            or auth.stat().st_mode & 0o077
            or auth.stat().st_uid != os.getuid()
        ):
            raise ValueError("Private existing auth.json required")
        config, provenance = official_config()
        shutil.copyfile(auth, directory / "codex-home/auth.json")
        (directory / "codex-home/auth.json").chmod(0o600)
    provenance.update(identity=observed, seconds=seconds, session=session)
    write_json(directory / "provenance.json", provenance)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    spec = {
        "directory": str(directory),
        "port": port,
        "seconds": seconds,
        "mcp": config,
        "mode": mode,
        "setup_only": setup_only,
    }
    write_json(directory / "launch.json", spec)
    label = "org.osworld.codex-smoke." + session
    plist = {
        "Label": label,
        "ProgramArguments": [
            sys.executable,
            str(Path(__file__).resolve()),
            "serve",
            session,
        ],
        "RunAtLoad": True,
        "KeepAlive": False,
        "WorkingDirectory": str(directory),
        "StandardOutPath": str(directory / "launch.log"),
        "StandardErrorPath": str(directory / "launch.log"),
        "EnvironmentVariables": {
            # launchd does not inherit the interactive user's PATH. Verification
            # must resolve the same official app CLI used by the GUI launcher.
            "PATH": str(APP / "Contents/Resources/codex-cli/bin")
            + ":/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"
        },
    }
    plist_path = directory / "launch.plist"
    with plist_path.open("wb") as f:
        plistlib.dump(plist, f)
    plist_path.chmod(0o600)
    # Ambiguous bootstrap is recorded, never automatically retried.
    write_json(directory / "status.json", {"state": "launch_requested", "label": label})
    subprocess.run(
        ["launchctl", "bootstrap", f"gui/{os.getuid()}", str(plist_path)],
        check=True,
        timeout=30,
    )
    return {
        "port": port,
        "directory": str(directory),
        "label": label,
        "provenance": provenance,
    }


def route_allowed(spec: dict, path: str) -> bool:
    return not spec.get("setup_only") or path in (
        "/_mac/identity",
        "/_mac/quiesce",
        "/_mac/finish",
    )


def serve(session: str) -> None:
    directory = session_path(session)
    spec = json.loads((directory / "launch.json").read_text())
    os.umask(0o077)
    lock = (ROOT / "desktop.lock").open("a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        write_json(
            directory / "status.json",
            {"state": "conflict", "reason": "another smoke owns this desktop"},
        )
        return
    os.environ.update(
        CODEX_HOME=str(directory / "codex-home"),
        PHASE_SCAFFOLD="codex",
        PHASE_HTTP_PORT=str(spec["port"]),
        PHASE_HTTP_HOST="127.0.0.1",
        PHASE_LOG_FILE=str(directory / "server.log"),
    )
    from agents.runtime.server import server
    from agents.runtime.server.mac_launch import LaunchdCodex
    from fastapi import Request
    from fastapi.responses import HTMLResponse, JSONResponse
    import uvicorn

    globals()["Request"] = Request
    launcher = LaunchdCodex(directory, server.c.TurnTimeoutError)
    # Mac-only process runner: retain the shared HTTP/config/trace protocol unchanged.
    server.c.iter_process = launcher.iter_process
    server.c.kill_active = launcher.kill_active

    class Trace:
        def __init__(self, app):
            self.app = app

        async def __call__(self, scope, receive, send):
            if scope["type"] == "http" and not route_allowed(
                spec, scope.get("path", "")
            ):
                await JSONResponse(
                    {"error": "Setup-only runtime: model routes disabled"},
                    status_code=403,
                )(scope, receive, send)
                return

            async def capture(message):
                if (
                    scope.get("path") == "/ask"
                    and message["type"] == "http.response.body"
                ):
                    with (directory / "events.jsonl").open("ab") as f:
                        f.write(message.get("body", b""))
                await send(message)

            await self.app(scope, receive, capture)

    @server.app.get("/_mac/identity")
    def info():
        return {
            "session": session,
            "mcp": spec["mcp"],
            "directory": str(directory),
            "mode": spec.get("mode", "fixture"),
            "setup_only": spec.get("setup_only", False),
        }

    @server.app.get("/_mac/fixture", response_class=HTMLResponse)
    def fixture():
        return """<!doctype html><meta charset="utf-8"><title>OSWorld Mac agent smoke</title>
<style>body{font:24px system-ui;max-width:760px;margin:60px auto;background:#eef4fb;color:#172a45}input,button{font:24px system-ui;padding:16px;margin:15px 0}input{width:95%}button{background:#2463eb;color:white;border:0;border-radius:8px}#result{padding:20px;background:white}</style>
<h1>OSWorld Mac agent smoke</h1><p>Click the field, type the requested text, then click Verify.</p>
<input id="entry" placeholder="Type your smoke message here"><button id="verify">Verify</button><div id="result">Waiting for input</div>
<script>let trustedInput=0;entry.addEventListener('input',e=>{if(e.isTrusted)trustedInput++});
verify.addEventListener('click',async e=>{let data={text:entry.value,trusted_input:trustedInput,trusted_click:e.isTrusted};
let r=await fetch('/_mac/witness',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
result.textContent=r.ok?'Verified: '+entry.value:'Failed';});</script>"""

    @server.app.post("/_mac/witness")
    async def witness(request: Request):
        value = await request.json()
        if (
            set(value) != {"text", "trusted_input", "trusted_click"}
            or len(str(value["text"])) > 500
        ):
            raise server.HTTPException(400, "Invalid smoke input")
        write_json(directory / "witness.json", value)
        return {"ok": True}

    app_server = uvicorn.Server(
        uvicorn.Config(
            Trace(server.app), host="127.0.0.1", port=spec["port"], log_level="info"
        )
    )
    stopping = threading.Event()
    desktop_failure = {}

    @server.app.post("/_mac/quiesce")
    def quiesce():
        server.c.kill_active()
        receipt = {
            "session": session,
            "quiescent": launcher.active is None,
            "desktop_failure": dict(desktop_failure),
        }
        write_json(directory / "quiescence.json", receipt)
        return receipt

    @server.app.post("/_mac/finish")
    def finish():
        quiesce()
        stopping.set()
        app_server.should_exit = True
        return {"ok": True}

    def deadline():
        service_seconds = service_lifetime(spec["seconds"], spec.get("mode", "fixture"))
        if not stopping.wait(service_seconds):
            server.c.kill_active()
            app_server.should_exit = True

    threading.Thread(target=deadline, daemon=True).start()

    def monitor_desktop():
        while not stopping.wait(5):
            try:
                require_unlocked_desktop()
            except Exception as error:
                desktop_failure.update(reason="desktop_unavailable", detail=str(error))
                write_json(directory / "desktop_failure.json", desktop_failure)
                server.c.kill_active()
                stopping.set()
                app_server.should_exit = True
                return

    if spec.get("mode") == "task":
        threading.Thread(target=monitor_desktop, daemon=True).start()
    write_json(
        directory / "status.json",
        {"state": "serving", "port": spec["port"], "pid": os.getpid()},
    )
    try:
        app_server.run()
    finally:
        stopping.set()
        server.c.kill_active()
        write_json(
            directory / "status.json",
            {
                "state": "finished",
                "resources_retained": True,
                "quiescent": True,
                "desktop_failure": desktop_failure,
            },
        )
        lock.close()


def collect(session: str) -> dict:
    directory = session_path(session)
    spec = directory / "launch.json"
    mode = json.loads(spec.read_text()).get("mode") if spec.exists() else "fixture"
    allowed = TASK_ARTIFACTS if mode == "task" else ARTIFACTS
    files = {}
    for name in allowed:
        p = directory / name
        if p.is_symlink() or p.parent.is_symlink():
            raise ValueError("Symlink artifact refused")
        if p.is_file():
            files[name] = {
                "sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
                "size": p.stat().st_size,
            }
    return {"files": files, "missing": [n for n in allowed if n not in files]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "action", choices=["identity", "preflight", "prepare", "serve", "collect"]
    )
    parser.add_argument("session", nargs="?", default="")
    parser.add_argument("--seconds", type=int, default=300)
    parser.add_argument("--mode", choices=["fixture", "task"], default="fixture")
    parser.add_argument("--setup-only", action="store_true")
    parser.add_argument("--identity-kind", choices=["aws", "owned"], default="aws")
    parser.add_argument("--auth-file")
    args = parser.parse_args()
    if args.action == "identity":
        result = identity(args.identity_kind)
    elif args.action == "preflight":
        from agents.cua.cua_repl.mac import official_config

        result = identity(args.identity_kind)
        official_config()
    elif args.action == "prepare":
        result = prepare(
            args.session,
            args.seconds,
            args.mode,
            args.setup_only,
            identity_kind=args.identity_kind,
            auth_file=args.auth_file,
        )
    elif args.action == "collect":
        result = collect(args.session)
    else:
        serve(args.session)
        result = {"stopped": True}
    print(json.dumps(result))
