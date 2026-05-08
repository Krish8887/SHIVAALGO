#!/usr/bin/env python3
from __future__ import annotations

from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd


def load_model_bundle(model_path: Path) -> dict[str, Any] | None:
    if not model_path.is_file():
        return None
    try:
        b = joblib.load(model_path)
        if isinstance(b, dict) and "model" in b and "feature_columns" in b:
            return b
    except Exception:
        return None
    return None


def build_feature_row_from_window(win: pd.DataFrame, pressure: dict[str, Any]) -> dict[str, float]:
    if win is None or win.empty:
        return {}
    x = win.copy()
    x["strike"] = pd.to_numeric(x.get("strike"), errors="coerce")
    x = x.dropna(subset=["strike"])
    if x.empty:
        return {}

    def _sum(col: str) -> float:
        return float(pd.to_numeric(x.get(col), errors="coerce").fillna(0.0).sum())

    def _mean(col: str) -> float:
        s = pd.to_numeric(x.get(col), errors="coerce").dropna()
        return float(s.mean()) if not s.empty else 0.0

    ce_vol = _sum("CE_volume")
    pe_vol = _sum("PE_volume")
    ce_oi = _sum("CE_openInterest")
    pe_oi = _sum("PE_openInterest")
    vol_tot = max(ce_vol + pe_vol, 1.0)
    oi_tot = max(ce_oi + pe_oi, 1.0)
    feat = {
        "ce_vol_share": ce_vol / vol_tot,
        "pe_vol_share": pe_vol / vol_tot,
        "ce_oi_share": ce_oi / oi_tot,
        "pe_oi_share": pe_oi / oi_tot,
        "ce_iv_mean": _mean("CE_impliedVolatility"),
        "pe_iv_mean": _mean("PE_impliedVolatility"),
        "ce_delta_abs_mean": abs(_mean("CE_dhan_delta")),
        "pe_delta_abs_mean": abs(_mean("PE_dhan_delta")),
        "ce_gamma_abs_mean": abs(_mean("CE_dhan_gamma")),
        "pe_gamma_abs_mean": abs(_mean("PE_dhan_gamma")),
        "ce_theta_mean": _mean("CE_dhan_theta"),
        "pe_theta_mean": _mean("PE_dhan_theta"),
        "ce_vega_mean": _mean("CE_dhan_vega"),
        "pe_vega_mean": _mean("PE_dhan_vega"),
        "window_rows": float(len(x)),
        "pressure_diff": float(pressure.get("diff", 0.0)),
    }
    return feat


def predict_signal(bundle: dict[str, Any], feature_row: dict[str, float]) -> dict[str, Any]:
    feat_cols: list[str] = list(bundle["feature_columns"])
    model = bundle["model"]
    inv = dict(bundle.get("label_map_inv") or {0: "SELL", 1: "HOLD", 2: "BUY"})
    x = pd.DataFrame([{c: float(feature_row.get(c, 0.0)) for c in feat_cols}]).replace([np.inf, -np.inf], np.nan).fillna(0.0)
    proba = model.predict_proba(x)[0]
    arg = int(np.argmax(proba))
    return {
        "signal": str(inv.get(arg, "HOLD")),
        "prob_sell": float(proba[0]) if len(proba) > 0 else 0.0,
        "prob_hold": float(proba[1]) if len(proba) > 1 else 0.0,
        "prob_buy": float(proba[2]) if len(proba) > 2 else 0.0,
        "confidence": float(np.max(proba)) if len(proba) else 0.0,
    }

