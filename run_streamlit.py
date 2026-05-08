#!/usr/bin/env python3
"""
External Streamlit launcher (edit this file instead of long .bat scripts).

Run server
----------
  python run_streamlit.py
  python run_streamlit.py -- --server.port 8502

Stop / exit server (kill process listening on port)
---------------------------------------------------
  python run_streamlit.py stop
  python run_streamlit.py exit
  python run_streamlit.py stop --port 8502

Default port: `.streamlit/config.toml` `[server] port`, else **8501**.
On Windows uses **netstat** + **taskkill**; on Unix tries **lsof** + **SIGTERM**.
"""
from __future__ import annotations

import os
import platform
import re
import shutil
import signal
import subprocess
import sys
from pathlib import Path


def project_root() -> Path:
    return Path(__file__).resolve().parent


def read_default_port(root: Path) -> int:
    cfg = root / ".streamlit" / "config.toml"
    if not cfg.is_file():
        return 8501
    for raw in cfg.read_text(encoding="utf-8", errors="replace").splitlines():
        s = raw.split("#")[0].strip()
        if re.match(r"port\s*=", s, re.I):
            try:
                return int(s.split("=", 1)[1].strip())
            except ValueError:
                pass
    return 8501


def resolve_python(root: Path) -> Path | None:
    """Pick interpreter: .venv → py -3 → LocalAppData Python3xx → python on PATH."""
    venv = root / ".venv" / "Scripts" / "python.exe"
    if venv.is_file():
        return venv
    py_launcher = shutil.which("py")
    if py_launcher:
        try:
            out = subprocess.run(
                [py_launcher, "-3", "-c", "import sys; print(sys.executable)"],
                capture_output=True,
                text=True,
                timeout=15,
                cwd=str(root),
            )
            if out.returncode == 0 and out.stdout.strip():
                p = Path(out.stdout.strip())
                if p.is_file():
                    return p
        except (OSError, subprocess.TimeoutExpired, ValueError):
            pass
    local = os.environ.get("LOCALAPPDATA", "")
    if local:
        base = Path(local) / "Programs" / "Python"
        for ver in ("313", "312", "311", "310"):
            cand = base / f"Python{ver}" / "python.exe"
            if cand.is_file():
                return cand
    w = shutil.which("python")
    if w:
        return Path(w)
    return None


def _parse_stop_argv(argv: list[str], default_port: int) -> int:
    port = int(os.environ.get("STREAMLIT_PORT", str(default_port)))
    i = 0
    while i < len(argv):
        if argv[i] == "--port" and i + 1 < len(argv):
            port = int(argv[i + 1])
            i += 2
            continue
        i += 1
    return port


def _listen_pids_windows(port: int) -> list[int]:
    r = subprocess.run(
        ["netstat", "-ano"],
        capture_output=True,
        text=True,
        timeout=45,
        encoding="utf-8",
        errors="replace",
    )
    if r.returncode != 0:
        return []
    suffix = f":{port}"
    pids: set[int] = set()
    for line in r.stdout.splitlines():
        parts = line.split()
        if len(parts) < 5:
            continue
        if parts[1].endswith(suffix) and parts[3].upper() == "LISTENING":
            try:
                pids.add(int(parts[4]))
            except ValueError:
                continue
    return sorted(pids)


def _listen_pids_unix(port: int) -> list[int]:
    exe = shutil.which("lsof")
    if not exe:
        return []
    r = subprocess.run(
        [exe, "-ti", f"TCP:{port}", "-sTCP:LISTEN"],
        capture_output=True,
        text=True,
        timeout=15,
    )
    if r.returncode != 0 or not (r.stdout or "").strip():
        return []
    out: set[int] = set()
    for tok in r.stdout.replace("\n", " ").split():
        try:
            out.add(int(tok.strip()))
        except ValueError:
            pass
    return sorted(out)


def stop_streamlit_server(port: int) -> int:
    """Terminate listener(s) on `port`. Returns 0 if none or success."""
    system = platform.system()
    if system == "Windows":
        pids = _listen_pids_windows(port)
    else:
        pids = _listen_pids_unix(port)

    if not pids:
        print(f"No LISTENING process found on port **{port}** (nothing to stop).")
        return 0

    print(f"Port {port}: PIDs to stop: {pids}")
    if system == "Windows":
        for pid in pids:
            rr = subprocess.run(
                ["taskkill", "/F", "/PID", str(pid)],
                capture_output=True,
                text=True,
                timeout=30,
                encoding="utf-8",
                errors="replace",
            )
            if rr.returncode == 0:
                print(f"  Stopped PID {pid}.")
            else:
                msg = (rr.stderr or rr.stdout or "").strip()
                print(f"  PID {pid}: taskkill failed ({msg or rr.returncode})", file=sys.stderr)
        return 0

    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
            print(f"  Sent SIGTERM to PID {pid}.")
        except ProcessLookupError:
            print(f"  PID {pid} already gone.")
        except PermissionError as e:
            print(f"  PID {pid}: permission denied ({e})", file=sys.stderr)
            return 1
    return 0


def main() -> int:
    root = project_root()
    os.chdir(root)
    argv = sys.argv[1:]

    if argv and argv[0].lower() in ("stop", "exit", "kill"):
        default_p = read_default_port(root)
        port = _parse_stop_argv(argv[1:], default_p)
        print(f"Stop mode — port **{port}** (from args, STREAMLIT_PORT env, or .streamlit/config.toml)\n")
        return stop_streamlit_server(port)

    app = root / "app.py"
    if not app.is_file():
        print(f"ERROR: app.py not found at {app}", file=sys.stderr)
        return 1

    py = resolve_python(root)
    if py is None:
        print(
            "ERROR: Could not find Python. Install from python.org (tick Add to PATH), "
            "or run: py -3 -m venv .venv && .venv\\Scripts\\pip install -r requirements.txt",
            file=sys.stderr,
        )
        return 1

    if argv and argv[0] == "--":
        argv = argv[1:]

    cmd = [str(py), "-m", "streamlit", "run", str(app)] + argv
    print(f"Working dir: {root}")
    print(f"Python:      {py}")
    print(f"Command:     {' '.join(cmd)}")
    print()
    print("Tip: Ctrl+C stops the server, or run:  python run_streamlit.py stop")
    print()
    try:
        return int(subprocess.call(cmd, cwd=str(root)))
    except KeyboardInterrupt:
        # Ctrl+C during subprocess.wait() — Streamlit often already printed "Stopping..."
        print("\nInterrupted (Ctrl+C). If the server is still running, use:  python run_streamlit.py stop")
        return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\nInterrupted (Ctrl+C).")
        raise SystemExit(0)
