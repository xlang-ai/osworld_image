"""Launch the signed Codex CLI as an owned macOS GUI LaunchAgent.

launchd, not the HTTP server's Python, is the CLI's parent. This changes process
attribution, not permissions: macOS and official CUA still enforce their gates.
Each invocation has its own job, private input/logs, deadline and cancellation.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import plistlib
import re
import signal
import subprocess
import threading
import time
import uuid

CLI = Path(
    "/Applications/ChatGPT.app/Contents/Resources/codex-cli/"
    "CodexCLI.app/Contents/MacOS/codex"
)


def process_snapshot():
    """Read process identities without arguments or credential-bearing env vars."""
    output = subprocess.check_output(
        ["/bin/ps", "-axo", "pid=,ppid=,lstart=,comm="], text=True, timeout=10
    )
    result = {}
    for line in output.splitlines():
        fields = line.split(None, 7)
        if len(fields) == 8:
            result[int(fields[0])] = (int(fields[1]), tuple(fields[2:]))
    return result


def remember_descendants(job, snapshot):
    roots = {
        pid
        for pid, identity in job["children"].items()
        if snapshot.get(pid, (None, None))[1] == identity
    }
    root = job.get("pid")
    if root in snapshot:
        identity = snapshot[root][1]
        if "root_identity" not in job:
            job["root_identity"] = identity
        if job["root_identity"] == identity:
            roots.add(root)
    changed = True
    while changed:
        changed = False
        for pid, (parent, identity) in snapshot.items():
            if parent in roots and pid not in roots:
                roots.add(pid)
                job["children"][pid] = identity
                changed = True


def stop_descendants(job):
    # MCP can create a separate process group. launchd bootout alone then leaves
    # those helpers alive. Only signal descendants observed while the CLI lived,
    # and recheck start time + executable before every signal to reject PID reuse.
    for sig in (signal.SIGTERM, signal.SIGKILL):
        snapshot = process_snapshot()
        remember_descendants(job, snapshot)
        for pid, identity in job["children"].items():
            if snapshot.get(pid, (None, None))[1] == identity:
                try:
                    os.kill(pid, sig)
                except ProcessLookupError:
                    pass
        if sig == signal.SIGTERM:
            time.sleep(0.5)
    remaining = process_snapshot()
    if any(
        remaining.get(pid, (None, None))[1] == ident
        for pid, ident in job["children"].items()
    ):
        raise RuntimeError("Owned Codex helpers have not exited")


def job_state(output: str) -> tuple[bool, int | None]:
    """A registered but not-yet-run job is not a completed process."""
    if re.search(r"^\s*pid = \d+\s*$", output, re.M):
        return False, None
    match = re.search(r"^\s*last exit code = (-?\d+)\s*$", output, re.M)
    if match:
        return True, int(match.group(1))
    return False, None


class LaunchdCodex:
    def __init__(self, directory: Path, timeout_error):
        self.directory = directory
        self.timeout_error = timeout_error
        self.lock = threading.RLock()
        self.active = None

    def _command(self, *args):
        return subprocess.run(
            ["/bin/launchctl", *args], capture_output=True, text=True, timeout=15
        )

    def kill_active(self):
        with self.lock:
            job = self.active
            if job is None:
                return {"ok": True, "killed": False}
            job["cancelled"] = True
            state = self._command("print", job["target"])
            self._remember(job, state.stdout)
            # Bootout is scoped to the exact unique job, never a PID or app name.
            result = self._command("bootout", job["target"])
            # macOS can briefly keep an exiting job registered after bootout.
            for _ in range(25):
                remaining = self._command("print", job["target"])
                if remaining.returncode:
                    break
                time.sleep(0.2)
            stop_descendants(job)
            if remaining.returncode == 0:
                raise RuntimeError("Owned Codex job still registered after bootout")
            # A missing job is safe to report only for launchd's specific message.
            if "Could not find service" not in remaining.stderr:
                raise RuntimeError("Cannot verify owned Codex job removal")
            self.active = None
            return {"ok": True, "killed": result.returncode == 0}

    def _remember(self, job, output):
        match = re.search(r"^\s*pid = (\d+)\s*$", output, re.M)
        if match:
            job["pid"] = int(match.group(1))
        remember_descendants(job, process_snapshot())

    def iter_process(
        self,
        argv,
        cwd,
        env,
        *,
        stdin_text,
        timeout,
        idle_timeout,
        busy=None,
        events=None,
    ):
        if timeout is None or not 0 < timeout <= 7200:
            raise ValueError("Mac model execution requires a bounded deadline")
        with self.lock:
            if self.active is not None:
                raise RuntimeError("Another Codex invocation owns this Mac session")
            invocation = self.directory / ("cli-" + uuid.uuid4().hex)
            invocation.mkdir(mode=0o700)
            prompt = invocation / "stdin.txt"
            prompt.write_text(stdin_text)
            prompt.chmod(0o600)
            for name in ("stdout.jsonl", "stderr.log"):
                (invocation / name).touch(mode=0o600)
            label = "org.osworld.codex-cli." + invocation.name
            target = f"gui/{os.getuid()}/{label}"
            spec = {
                "Label": label,
                "ProgramArguments": [str(CLI), *argv[1:]],
                "WorkingDirectory": cwd,
                "EnvironmentVariables": env,
                "StandardInPath": str(prompt),
                "StandardOutPath": str(invocation / "stdout.jsonl"),
                "StandardErrorPath": str(invocation / "stderr.log"),
                "RunAtLoad": True,
                "KeepAlive": False,
                "AbandonProcessGroup": False,
                "ExitTimeOut": 5,
            }
            plist = invocation / "launch.plist"
            plist.write_bytes(plistlib.dumps(spec))
            plist.chmod(0o600)
            job = {"target": target, "cancelled": False, "children": {}}
            self.active = job
            (invocation / "ownership.json").write_text(
                json.dumps({"target": target, "state": "launch_requested"})
            )
            try:
                result = self._command("bootstrap", f"gui/{os.getuid()}", str(plist))
                if result.returncode:
                    raise RuntimeError("Codex GUI launch failed: " + result.stderr)
            except BaseException:
                self.kill_active()  # Reconcile an ambiguous bootstrap; never retry it.
                raise
        lines = []
        pending = ""
        started = last_activity = time.monotonic()
        try:
            with (invocation / "stdout.jsonl").open(errors="replace") as stream:
                while True:
                    if events is not None:
                        yield from events()
                    if job["cancelled"]:
                        raise RuntimeError("Mac Codex invocation cancelled")
                    state = self._command("print", target)
                    if state.returncode:
                        raise RuntimeError("Owned Codex launchd job disappeared")
                    with self.lock:
                        self._remember(job, state.stdout)
                    finished, exit_code = job_state(state.stdout)
                    chunk = stream.read()
                    if chunk:
                        last_activity = time.monotonic()
                        pending += chunk
                    while "\n" in pending:
                        line, pending = pending.split("\n", 1)
                        lines.append(line + "\n")
                        yield line + "\n"
                    if finished:
                        if pending:
                            lines.append(pending)
                            yield pending
                        if exit_code:
                            error = (invocation / "stderr.log").read_text(
                                errors="replace"
                            )[-12000:]
                            raise subprocess.CalledProcessError(exit_code, argv, error)
                        break
                    now = time.monotonic()
                    if busy is not None and busy():
                        last_activity = now  # an outstanding tool call is not idle
                    if now - started >= timeout:
                        raise self.timeout_error(
                            "Mac Codex deadline exceeded", partial="".join(lines)
                        )
                    if now - last_activity >= idle_timeout:
                        raise self.timeout_error(
                            "Mac Codex idle timeout",
                            partial="".join(lines),
                            kind="idle_timeout",
                        )
                    time.sleep(0.2)
        finally:
            if self.active is job:
                self.kill_active()
