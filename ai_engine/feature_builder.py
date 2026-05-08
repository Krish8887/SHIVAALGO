#!/usr/bin/env python3
from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd


def _nearest_atm_window(df: pd.DataFrame, wing: int = 5) -> pd.DataFrame:
    x = df.copy()
    x["strike"] = pd.to_numeric(x.get("strike"), errors="coerce")
    x["spot"] = pd.to_numeric(x.get("spot"), errors="coerce")
    x = x.dropna(subset=["strike"])
    if x.empty:
        return x
    spot = float(x["spot"].dropna().median()) if x["spot"].notna().any() else float(x["strike"].median())
    strikes = sorted(x["strike"].unique().tolist())
    idx = min(range(len(strikes)), key=lambda i: abs(float(strikes[i]) - spot))
    lo = max(0, idx - int(wing))
    hi = min(len(strikes), idx + int(wing) + 1)
    picks = set(float(v) for v in strikes[lo:hi])
    return x[x["strike"].isin(picks)].copy()


def _snapshot_features(df_snap: pd.DataFrame) -> dict[str, float]:
    x = _nearest_atm_window(df_snap, wing=5)
    if x.empty:
        return {}
    right = x.get("right", pd.Series("", index=x.index)).astype(str).str.upper().str.strip()
    c = x[right == "C"].copy()
    p = x[right == "P"].copy()

    def _s(df: pd.DataFrame, col: str) -> float:
        return float(pd.to_numeric(df.get(col), errors="coerce").fillna(0.0).sum())

    def _m(df: pd.DataFrame, col: str) -> float:
        ser = pd.to_numeric(df.get(col), errors="coerce").dropna()
        return float(ser.mean()) if not ser.empty else 0.0

    ce_vol = _s(c, "volume")
    pe_vol = _s(p, "volume")
    ce_oi = _s(c, "openInterest")
    pe_oi = _s(p, "openInterest")
    vol_tot = max(ce_vol + pe_vol, 1.0)
    oi_tot = max(ce_oi + pe_oi, 1.0)
    out = {
        "spot": float(pd.to_numeric(x.get("spot"), errors="coerce").dropna().median()) if x["spot"].notna().any() else float(pd.to_numeric(x["strike"], errors="coerce").median()),
        "ce_vol_share": ce_vol / vol_tot,
        "pe_vol_share": pe_vol / vol_tot,
        "ce_oi_share": ce_oi / oi_tot,
        "pe_oi_share": pe_oi / oi_tot,
        "ce_iv_mean": _m(c, "impliedVolatility"),
        "pe_iv_mean": _m(p, "impliedVolatility"),
        "ce_delta_abs_mean": abs(_m(c, "delta")),
        "pe_delta_abs_mean": abs(_m(p, "delta")),
        "ce_gamma_abs_mean": abs(_m(c, "gamma")),
        "pe_gamma_abs_mean": abs(_m(p, "gamma")),
        "ce_theta_mean": _m(c, "theta"),
        "pe_theta_mean": _m(p, "theta"),
        "ce_vega_mean": _m(c, "vega"),
        "pe_vega_mean": _m(p, "vega"),
        "window_rows": float(len(x)),
    }
    out["pressure_diff"] = (out["ce_vol_share"] + out["ce_oi_share"]) - (out["pe_vol_share"] + out["pe_oi_share"])
    return out


def build_training_frame(chain_rows_csv: Path, horizon_steps: int = 3, move_threshold: float = 0.0008) -> pd.DataFrame:
    df = pd.read_csv(chain_rows_csv)
    if df.empty:
        return pd.DataFrame()
    df["snapshot_utc"] = pd.to_datetime(df["snapshot_utc"], errors="coerce", utc=True)
    df = df.dropna(subset=["snapshot_utc"])
    if df.empty:
        return pd.DataFrame()

    rows: list[dict[str, float | int | str]] = []
    for ts, g in df.groupby("snapshot_utc", sort=True):
        feat = _snapshot_features(g)
        if not feat:
            continue
        feat["snapshot_utc"] = str(ts)
        rows.append(feat)
    out = pd.DataFrame(rows).sort_values("snapshot_utc").reset_index(drop=True)
    if out.empty:
        return out
    out["spot_fwd"] = out["spot"].shift(-int(horizon_steps))
    out["ret_fwd"] = out["spot_fwd"] / out["spot"] - 1.0
    out["target"] = np.select(
        [out["ret_fwd"] > move_threshold, out["ret_fwd"] < -move_threshold],
        ["BUY", "SELL"],
        default="HOLD",
    )
    out = out.dropna(subset=["spot_fwd"]).reset_index(drop=True)
    return out


def main() -> int:
    p = argparse.ArgumentParser(description="Build AI feature dataset from chain_rows CSV.")
    p.add_argument("--chain-csv", type=Path, required=True, help="Path to *_chain_rows.csv")
    p.add_argument("--out", type=Path, required=True, help="Output features CSV")
    p.add_argument("--horizon-steps", type=int, default=3, help="Future snapshots ahead for target")
    p.add_argument("--move-threshold", type=float, default=0.0008, help="Spot return threshold for BUY/SELL labels")
    args = p.parse_args()

    f = build_training_frame(args.chain_csv, horizon_steps=int(args.horizon_steps), move_threshold=float(args.move_threshold))
    if f.empty:
        print("No rows produced.")
        return 1
    args.out.parent.mkdir(parents=True, exist_ok=True)
    f.to_csv(args.out, index=False)
    print(f"Saved {len(f)} rows -> {args.out}")
    print("Target counts:", f["target"].value_counts(dropna=False).to_dict())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

