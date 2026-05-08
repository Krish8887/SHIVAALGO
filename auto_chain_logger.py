#!/usr/bin/env python3
"""
Dhan option-chain snapshot logger (historical builder).

This script polls Dhan `option_chain` at a fixed interval and writes:
- NDJSON raw snapshots (one line per poll)
- Flattened CSV rows (CE/PE per strike per poll)

Usage examples
--------------
python auto_chain_logger.py --security-id 13 --segment IDX_I
python auto_chain_logger.py --security-id 13 --segment IDX_I --expiry auto-nearest --interval 20
python auto_chain_logger.py --security-id 25 --segment NSE_EQ --expiry 2026-05-29 --iterations 100
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import time
import urllib.request
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover
    tomllib = None  # type: ignore[assignment]


MIN_GAP_S = 3.2
SCRIP_MASTER_DETAILED_URL = "https://images.dhan.co/api-data/api-scrip-master-detailed.csv"


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def load_credentials(root: Path) -> tuple[str | None, str | None]:
    cid = (os.environ.get("DHAN_CLIENT_ID") or "").strip()
    tok = (os.environ.get("DHAN_ACCESS_TOKEN") or "").strip()
    if cid and tok:
        return cid, tok
    sec = root / ".streamlit" / "secrets.toml"
    if sec.is_file() and tomllib is not None:
        try:
            d = tomllib.loads(sec.read_text(encoding="utf-8", errors="replace"))
            cid = cid or str(d.get("DHAN_CLIENT_ID", "")).strip()
            tok = tok or str(d.get("DHAN_ACCESS_TOKEN", "")).strip()
        except Exception:
            pass
    if cid and tok:
        return cid, tok
    return None, None


def _norm_symbol(x: Any) -> str:
    s = str(x or "").upper().strip()
    if s.endswith(".NS"):
        s = s[:-3]
    if s.endswith(".BO"):
        s = s[:-3]
    return s


def _load_dhan_scrip_master_df() -> Any:
    try:
        import pandas as pd
    except Exception:
        return None
    try:
        req = urllib.request.Request(
            SCRIP_MASTER_DETAILED_URL,
            headers={"User-Agent": "Mozilla/5.0 (compatible; AutoChainLogger/1.0)"},
        )
        with urllib.request.urlopen(req, timeout=120) as resp:
            raw = resp.read()
        return pd.read_csv(BytesIO(raw), low_memory=False)
    except Exception:
        return None


def resolve_underlying_security_id(symbol: str, segment: str) -> tuple[int | None, str]:
    """
    Resolve Dhan underlying security id from symbol + segment using scrip-master-detailed.
    Works for index/equity underlyings used by `option_chain`.
    """
    try:
        import pandas as pd
    except Exception:
        return None, "pandas unavailable"
    df = _load_dhan_scrip_master_df()
    if df is None or getattr(df, "empty", True):
        return None, "could not load Dhan scrip master detailed CSV"

    seg = str(segment).upper().strip()
    sym = _norm_symbol(symbol)
    if not sym:
        return None, "empty symbol"

    w = df.copy()
    if "SECURITY_ID" not in w.columns:
        return None, "SECURITY_ID column missing in Dhan file"
    for c in ("SYMBOL_NAME", "DISPLAY_NAME", "SEM_CUSTOM_SYMBOL", "TRADING_SYMBOL"):
        if c in w.columns:
            w[c] = w[c].astype(str).str.upper().str.strip()

    cand = w.iloc[0:0]
    seg_try = [seg] if seg != "AUTO_ALL" else ["IDX_I", "NSE_EQ", "BSE_EQ"]
    for seg_i in seg_try:
        cand = w.iloc[0:0]
        if seg_i == "IDX_I":
            wi = w.copy()
            if "SEGMENT" in wi.columns:
                wi = wi.loc[wi["SEGMENT"].astype(str).str.upper().str.strip() == "I"]
            masks: list[Any] = []
            for c in ("SYMBOL_NAME", "DISPLAY_NAME", "SEM_CUSTOM_SYMBOL", "TRADING_SYMBOL"):
                if c in wi.columns:
                    masks.append(wi[c] == sym)
            if masks:
                m = masks[0]
                for mm in masks[1:]:
                    m = m | mm
                cand = wi.loc[m]
        elif seg_i in ("NSE_EQ", "BSE_EQ"):
            wi = w.copy()
            if "SEGMENT" in wi.columns:
                wi = wi.loc[wi["SEGMENT"].astype(str).str.upper().str.strip() == "E"]
            ex = "NSE" if seg_i == "NSE_EQ" else "BSE"
            if "EXCH_ID" in wi.columns:
                wi = wi.loc[wi["EXCH_ID"].astype(str).str.upper().str.strip() == ex]
            masks = []
            for c in ("SEM_CUSTOM_SYMBOL", "TRADING_SYMBOL", "SYMBOL_NAME", "DISPLAY_NAME"):
                if c in wi.columns:
                    masks.append(wi[c] == sym)
            if masks:
                m = masks[0]
                for mm in masks[1:]:
                    m = m | mm
                cand = wi.loc[m]
        if cand.empty:
            continue
        cand = cand.copy()
        cand["SECURITY_ID"] = pd.to_numeric(cand["SECURITY_ID"], errors="coerce")
        cand = cand.dropna(subset=["SECURITY_ID"])
        if cand.empty:
            continue
        sid = int(cand.iloc[0]["SECURITY_ID"])
        return sid, f"resolved security_id={sid} for symbol={sym} segment={seg_i}"
    return None, f"no match for symbol={sym} segment={seg}"


def parse_expiries(resp: dict[str, Any]) -> list[str]:
    if str(resp.get("status", "")).lower() != "success":
        return []
    d = resp.get("data")
    if isinstance(d, list):
        return [str(x) for x in d]
    if isinstance(d, dict) and isinstance(d.get("data"), list):
        return [str(x) for x in d.get("data")]
    return []


def parse_expiry_error(resp: dict[str, Any]) -> str:
    """Human-readable error for failed `expiry_list` payloads."""
    if str(resp.get("status", "")).lower() == "success":
        return ""
    data = resp.get("data")
    if isinstance(data, dict):
        dd = data.get("data")
        if isinstance(dd, dict) and dd:
            msg = "; ".join(str(v) for v in dd.values() if v)
            if msg:
                return msg
        if str(data.get("status", "")).lower() == "failed":
            return str(data)
    return str(resp.get("remarks") or data or "expiry_list failed")


def inner_payload(http_body: Any) -> dict[str, Any]:
    if not isinstance(http_body, dict):
        return {}
    d = http_body.get("data")
    if isinstance(d, dict) and ("oc" in d or "last_price" in d):
        return d
    if "oc" in http_body or "last_price" in http_body:
        return http_body
    return {}


def flatten_rows(snapshot_ts: str, symbol_tag: str, expiry: str, payload: dict[str, Any]) -> list[dict[str, Any]]:
    oc = payload.get("oc")
    if not isinstance(oc, dict):
        return []
    spot = payload.get("last_price")
    out: list[dict[str, Any]] = []
    for k, legs in oc.items():
        if not isinstance(legs, dict):
            continue
        try:
            strike = float(k)
        except Exception:
            continue
        for right_key, leg in (("C", legs.get("ce") or legs.get("CE")), ("P", legs.get("pe") or legs.get("PE"))):
            if not isinstance(leg, dict):
                continue
            g = leg.get("greeks") or {}
            out.append(
                {
                    "snapshot_utc": snapshot_ts,
                    "symbol_tag": symbol_tag,
                    "expiry": expiry,
                    "right": right_key,
                    "strike": strike,
                    "security_id": leg.get("security_id"),
                    "spot": spot,
                    "lastPrice": leg.get("last_price"),
                    "bid": leg.get("top_bid_price"),
                    "ask": leg.get("top_ask_price"),
                    "volume": leg.get("volume"),
                    "openInterest": leg.get("oi"),
                    "impliedVolatility": leg.get("implied_volatility"),
                    "delta": g.get("delta"),
                    "gamma": g.get("gamma"),
                    "theta": g.get("theta"),
                    "vega": g.get("vega"),
                }
            )
    return out


def append_ndjson(path: Path, row: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=True) + "\n")


def append_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = list(rows[0].keys())
    exists = path.is_file() and path.stat().st_size > 0
    with path.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        if not exists:
            w.writeheader()
        w.writerows(rows)


def main() -> int:
    p = argparse.ArgumentParser(description="Log Dhan option-chain snapshots to NDJSON + CSV.")
    p.add_argument("--security-id", type=int, help="Underlying security_id (Dhan).")
    p.add_argument("--symbol", help="Underlying symbol for auto-resolve (e.g. NIFTY, BANKNIFTY, RELIANCE).")
    p.add_argument("--segment", default="IDX_I", help="Underlying segment, e.g. IDX_I / NSE_EQ.")
    p.add_argument(
        "--expiry",
        default="auto-nearest",
        help="Expiry date YYYY-MM-DD or auto-nearest (default).",
    )
    p.add_argument("--interval", type=float, default=20.0, help=f"Seconds between polls (min ~{MIN_GAP_S}).")
    p.add_argument("--iterations", type=int, default=0, help="0 = infinite loop, else stop after N polls.")
    p.add_argument("--out-dir", type=Path, default=Path("chain_logs"), help="Output folder.")
    args = p.parse_args()

    root = Path(__file__).resolve().parent
    cid, tok = load_credentials(root)
    if not cid or not tok:
        print("ERROR: Dhan credentials missing (.streamlit/secrets.toml or DHAN_* env).", file=sys.stderr)
        return 1

    try:
        from dhanhq import dhanhq as DhanHqClient
    except Exception:
        print("ERROR: `dhanhq` package not installed. Run: pip install -r requirements.txt", file=sys.stderr)
        return 1

    if args.security_id is None:
        if not args.symbol:
            print("ERROR: pass either --security-id or --symbol for auto-resolve.", file=sys.stderr)
            return 1
        sid_auto, msg = resolve_underlying_security_id(str(args.symbol), str(args.segment))
        if sid_auto is None:
            print(f"ERROR: auto-resolve failed: {msg}", file=sys.stderr)
            return 1
        print(msg)
        security_id = int(sid_auto)
    else:
        security_id = int(args.security_id)

    cli = DhanHqClient(cid, tok)
    interval = max(float(args.interval), MIN_GAP_S)
    symbol_tag = f"{args.segment}:{security_id}"
    out_dir = (root / args.out_dir).resolve()
    csv_path = out_dir / f"{security_id}_{args.segment}_chain_rows.csv"
    ndjson_path = out_dir / f"{security_id}_{args.segment}_snapshots.jsonl"

    expiry = str(args.expiry).strip()
    if expiry.lower() == "auto-nearest":
        er = cli.expiry_list(int(security_id), str(args.segment))
        expiries = parse_expiries(er)
        if not expiries:
            em = parse_expiry_error(er)
            print(f"ERROR: expiry_list failed for {symbol_tag}: {em}", file=sys.stderr)
            return 1
        expiry = expiries[0]

    print(f"Logging chain for {symbol_tag} expiry={expiry}")
    print(f"Interval={interval:.2f}s iterations={args.iterations or 'infinite'}")
    print(f"NDJSON: {ndjson_path}")
    print(f"CSV:    {csv_path}")
    print("Stop with Ctrl+C.\n")

    i = 0
    while True:
        i += 1
        ts = utc_now_iso()
        try:
            resp = cli.option_chain(int(security_id), str(args.segment), str(expiry))
        except Exception as e:  # noqa: BLE001
            append_ndjson(
                ndjson_path,
                {
                    "snapshot_utc": ts,
                    "symbol_tag": symbol_tag,
                    "expiry": expiry,
                    "status": "exception",
                    "error": str(e),
                },
            )
            print(f"[{i}] exception: {e}")
        else:
            status = str(resp.get("status", "")).lower()
            http_body = resp.get("data")
            payload = inner_payload(http_body)
            rows = flatten_rows(ts, symbol_tag, expiry, payload)
            append_ndjson(
                ndjson_path,
                {
                    "snapshot_utc": ts,
                    "symbol_tag": symbol_tag,
                    "expiry": expiry,
                    "status": status or "unknown",
                    "row_count": len(rows),
                    "spot": payload.get("last_price"),
                    "raw": http_body,
                },
            )
            append_csv(csv_path, rows)
            print(f"[{i}] status={status or 'unknown'} rows={len(rows)} spot={payload.get('last_price')}")

        if args.iterations > 0 and i >= int(args.iterations):
            break
        time.sleep(interval)
    print("Done.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
