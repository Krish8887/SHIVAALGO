#!/usr/bin/env python3
from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def main() -> int:
    root = Path(__file__).resolve().parent
    launcher = root / "run_my_quant_software.py"
    if not launcher.is_file():
        print(f"Missing launcher: {launcher}")
        return 1
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--onefile",
        "--name",
        "MyQuantStudio",
        "--add-data",
        "software_brand.json;.",
        "run_my_quant_software.py",
    ]
    print("Building EXE...")
    print(" ".join(cmd))
    return int(subprocess.call(cmd, cwd=str(root)))


if __name__ == "__main__":
    raise SystemExit(main())

