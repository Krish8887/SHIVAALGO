#!/usr/bin/env python3
"""
Headless unified screener → CSV (no Streamlit UI).

Schedule examples
-----------------
Windows Task Scheduler: Action = Start a program
  Program:  python
  Arguments: run_unified_headless.py --out unified_last.csv --max 50
  Start in: C:\\Users\\...\\Stock screener

Or loop in a .bat file (see run_unified_loop_example.bat).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path


def main() -> int:
    p = argparse.ArgumentParser(description="Run unified confluence screener and write CSV.")
    p.add_argument(
        "--symbols-file",
        type=Path,
        help="Text file: one Yahoo ticker per line (e.g. RELIANCE.NS). If omitted, uses first --max Nifty 50 names.",
    )
    p.add_argument("--out", type=Path, default=Path("unified_screener_out.csv"), help="Output CSV path")
    p.add_argument("--max", type=int, default=50, help="Max symbols when using default Nifty list")
    p.add_argument("--delay", type=float, default=0.12, help="Delay between Yahoo calls (seconds)")
    args = p.parse_args()

    root = Path(__file__).resolve().parent
    sys.path.insert(0, str(root))

    import app as screener  # noqa: E402

    if args.symbols_file is not None:
        if not args.symbols_file.is_file():
            print(f"Symbols file not found: {args.symbols_file}", file=sys.stderr)
            return 1
        raw = args.symbols_file.read_text(encoding="utf-8", errors="replace")
        names = [ln.strip() for ln in raw.splitlines() if ln.strip()][: args.max]
    else:
        names = list(screener.NIFTY50_YAHOO)[: args.max]

    if not names:
        print("No symbols to scan.", file=sys.stderr)
        return 1

    print(f"Scanning {len(names)} symbols -> {args.out} ...")
    df = screener.run_unified_screener_scan(names, float(args.delay))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(args.out, index=False)
    full = df[df["structure"].isin(["LONG_CALL_SHORT_PUT", "LONG_PUT_SHORT_CALL"])] if "structure" in df.columns else df.iloc[0:0]
    print(f"Done. Rows={len(df)} full matches={len(full)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
