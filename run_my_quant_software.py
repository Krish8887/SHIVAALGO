#!/usr/bin/env python3
"""
My Quant Studio launcher (branded wrapper over Streamlit app).

Run:
  python run_my_quant_software.py
  python run_my_quant_software.py backend

Stop:
  python run_my_quant_software.py stop

Status:
  python run_my_quant_software.py status
"""
from __future__ import annotations

import subprocess
import sys
import webbrowser
import json
from pathlib import Path

from run_streamlit import project_root, read_default_port, resolve_python, stop_streamlit_server


APP_NAME = "My Quant Studio"


def _load_brand_name(root: Path) -> str:
    cfg = root / "software_brand.json"
    if not cfg.is_file():
        return APP_NAME
    try:
        obj = json.loads(cfg.read_text(encoding="utf-8"))
        name = str(obj.get("app_name", "")).strip()
        return name or APP_NAME
    except Exception:
        return APP_NAME


def _listen_pids(port: int) -> list[int]:
    try:
        import platform
    except Exception:
        return []
    if platform.system() == "Windows":
        from run_streamlit import _listen_pids_windows  # type: ignore[attr-defined]

        return _listen_pids_windows(port)
    from run_streamlit import _listen_pids_unix  # type: ignore[attr-defined]

    return _listen_pids_unix(port)


def _print_banner(name: str, port: int) -> None:
    print(f"{name} starting...")
    print(f"Local URL: http://localhost:{port}")
    print("Tip: use `python run_my_quant_software.py stop` to close server.")
    print()


def main() -> int:
    root = project_root()
    argv = sys.argv[1:]
    port = read_default_port(root)
    app_name = _load_brand_name(root)

    if argv and argv[0].lower() in ("stop", "exit", "kill"):
        return stop_streamlit_server(port)

    if argv and argv[0].lower() in ("status",):
        pids = _listen_pids(port)
        if not pids:
            print(f"{app_name}: not running on port {port}.")
            return 0
        print(f"{app_name}: running on port {port}, pids={pids}")
        return 0
    backend_mode = bool(argv and argv[0].lower() in ("backend", "service", "headless"))

    py = resolve_python(root)
    if py is None:
        print("ERROR: Python not found. Install Python or create .venv.")
        return 1

    app = Path(root) / "app.py"
    if not app.is_file():
        print(f"ERROR: app.py not found at {app}")
        return 1

    cmd = [
        str(py),
        "-m",
        "streamlit",
        "run",
        str(app),
        "--server.headless",
        "true" if backend_mode else "false",
        "--server.runOnSave",
        "false",
    ]
    _print_banner(app_name, port)
    if not backend_mode:
        try:
            webbrowser.open(f"http://localhost:{port}")
        except Exception:
            pass
    try:
        return int(subprocess.call(cmd, cwd=str(root)))
    except KeyboardInterrupt:
        print("\nInterrupted (Ctrl+C).")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())

