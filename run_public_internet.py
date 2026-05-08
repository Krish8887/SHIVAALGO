#!/usr/bin/env python3
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path


ROOT = Path(__file__).resolve().parent
PORT = 8501
URL_RE = re.compile(r"https://[a-zA-Z0-9\-]+\.trycloudflare\.com")


def _stream_output(prefix: str, pipe, sink: list[str]) -> None:
    try:
        for line in iter(pipe.readline, ""):
            if not line:
                break
            txt = line.rstrip("\n")
            sink.append(txt)
            print(f"[{prefix}] {txt}")
    except Exception:
        pass


def _ensure_cloudflared() -> str | None:
    exe = shutil.which("cloudflared")
    if exe:
        return exe
    local = ROOT / "tools" / "cloudflared.exe"
    if local.is_file():
        return str(local)
    print("cloudflared not found in PATH.")
    print()
    print("Quick setup:")
    print("1) Download cloudflared (Windows amd64):")
    print("   https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/")
    print("2) Install it and ensure `cloudflared` is available in PATH.")
    print("3) Open a new terminal and run again: RUN_PUBLIC_INTERNET.cmd")
    print()
    print("Optional verification command:")
    print("  cloudflared --version")
    print("Fallback: place portable binary at tools\\cloudflared.exe")
    return None


def main() -> int:
    os.chdir(ROOT)
    py = sys.executable
    streamlit_cmd = [py, "-m", "streamlit", "run", "app.py", "--server.address", "127.0.0.1", "--server.port", str(PORT)]
    cf = _ensure_cloudflared()
    if not cf:
        return 1

    print("Starting Shiva Algo Trading server...")
    s_proc = subprocess.Popen(
        streamlit_cmd,
        cwd=str(ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    s_lines: list[str] = []
    t_s = threading.Thread(target=_stream_output, args=("APP", s_proc.stdout, s_lines), daemon=True)
    t_s.start()

    time.sleep(3)
    if s_proc.poll() is not None:
        print("Streamlit failed to start.")
        return int(s_proc.returncode or 1)

    print("Starting Cloudflare quick tunnel...")
    c_proc = subprocess.Popen(
        [cf, "tunnel", "--url", f"http://127.0.0.1:{PORT}"],
        cwd=str(ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    c_lines: list[str] = []
    t_c = threading.Thread(target=_stream_output, args=("TUNNEL", c_proc.stdout, c_lines), daemon=True)
    t_c.start()

    public_url: str | None = None
    for _ in range(60):
        joined = "\n".join(c_lines[-200:])
        m = URL_RE.search(joined)
        if m:
            public_url = m.group(0)
            break
        if c_proc.poll() is not None:
            break
        time.sleep(1)

    if public_url:
        print()
        print("=" * 70)
        print("PUBLIC URL (open in Google/any browser):")
        print(public_url)
        print("=" * 70)
        print("Press Ctrl+C to stop app + tunnel.")
    else:
        print("Could not detect public URL automatically. Check tunnel logs above.")

    try:
        while True:
            if s_proc.poll() is not None:
                print("App process exited.")
                break
            if c_proc.poll() is not None:
                print("Tunnel process exited.")
                break
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nStopping...")
    finally:
        for p in (c_proc, s_proc):
            if p.poll() is None:
                try:
                    p.terminate()
                except Exception:
                    pass
        time.sleep(1)
        for p in (c_proc, s_proc):
            if p.poll() is None:
                try:
                    p.kill()
                except Exception:
                    pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

