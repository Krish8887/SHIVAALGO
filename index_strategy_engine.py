#!/usr/bin/env python3
"""
Separate strategy engine module for index futures/options workflows.

Provides:
1) Option-chain pressure helpers on ATM±N windows
2) Automatic strike pick helper (2 strikes)
3) Profit matrix generator (auto + manual parameterized)
4) 5m first-candle breakout session logic (TradingView-style adaptation)
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pandas as pd


@dataclass
class BreakoutConfig:
    tp_points: float = 50.0
    sl_points: float = 30.0
    session1: str = "09:15-10:30"
    squareoff1: str = "10:30-10:31"
    use_session1: bool = True
    session2: str = "13:15-14:30"
    squareoff2: str = "14:30-14:31"
    use_session2: bool = True
    require_pivot_confirmation: bool = False


def _parse_hhmm(x: str) -> int:
    hh, mm = str(x).split(":")
    return int(hh) * 60 + int(mm)


def _in_session(hhmm: str, window: str) -> bool:
    if "-" not in str(window):
        return False
    a, b = str(window).split("-", 1)
    cur = _parse_hhmm(hhmm)
    st = _parse_hhmm(a)
    en = _parse_hhmm(b)
    if st <= en:
        return st <= cur <= en
    return cur >= st or cur <= en


def build_profit_matrix(
    *,
    entry_premium: float,
    lot_size: int,
    sl_pct: float,
    tp_pct: float,
    trail_start_pct: float,
    trail_giveback_pct: float,
    lock_profit_after_gain_pct: float,
) -> pd.DataFrame:
    """
    Premium-scenario profit matrix for one long option leg.
    """
    e = float(entry_premium)
    lot = max(1, int(lot_size))
    if e <= 0:
        return pd.DataFrame()

    scenarios = [-0.70, -0.50, -0.35, -0.25, -0.10, 0.0, 0.10, 0.20, 0.30, 0.40, 0.60, 0.80, 1.00]
    rows: list[dict[str, Any]] = []
    sl_line = e * (1.0 - float(sl_pct) / 100.0)
    tp_line = e * (1.0 + float(tp_pct) / 100.0)
    tr_arm = e * (1.0 + float(trail_start_pct) / 100.0)
    lock_line = e * (1.0 + float(lock_profit_after_gain_pct) / 100.0) if float(lock_profit_after_gain_pct) > 0 else None
    for s in scenarios:
        px = e * (1.0 + float(s))
        pnl_sh = px - e
        pnl_lot = pnl_sh * lot
        gain_pct = pnl_sh / e * 100.0
        rows.append(
            {
                "premium_move_%": round(s * 100.0, 1),
                "premium_price": round(px, 2),
                "pnl_per_share": round(pnl_sh, 2),
                "pnl_per_lot_inr": round(pnl_lot, 2),
                "gain_%": round(gain_pct, 2),
                "sl_hit": bool(px <= sl_line),
                "tp_hit": bool(px >= tp_line),
                "trail_armed": bool(px >= tr_arm),
                "lock_active": bool(lock_line is not None and px >= float(lock_line)),
            }
        )
    return pd.DataFrame(rows)


def pick_two_strikes_from_window(win: pd.DataFrame, bias: str) -> dict[str, Any]:
    """
    Pick two strikes from ATM window:
    - primary = ATM strike
    - secondary = nearest OTM in bias direction
    """
    if win.empty:
        return {"primary": None, "secondary": None}
    x = win.copy()
    x["strike"] = pd.to_numeric(x["strike"], errors="coerce")
    x = x.dropna(subset=["strike"])
    if x.empty:
        return {"primary": None, "secondary": None}
    atm_row = x.loc[x.get("is_ATM", False) == True].head(1)  # noqa: E712
    if atm_row.empty:
        atm_row = x.iloc[[len(x) // 2]]
    atm_k = float(atm_row.iloc[0]["strike"])
    if "BULLISH" in str(bias).upper():
        otm = x[x["strike"] > atm_k].sort_values("strike").head(1)
    elif "BEARISH" in str(bias).upper():
        otm = x[x["strike"] < atm_k].sort_values("strike", ascending=False).head(1)
    else:
        otm = x.iloc[0:0]
    sec = float(otm.iloc[0]["strike"]) if not otm.empty else None
    return {"primary": atm_k, "secondary": sec}


def evaluate_first_candle_breakout_5m(df_5m: pd.DataFrame, cfg: BreakoutConfig) -> dict[str, Any]:
    """
    TradingView-like first-candle breakout on 5m bars with optional pivot confirmation.
    Returns latest actionable state; does not place orders.
    """
    if df_5m is None or df_5m.empty:
        return {"signal": "NO_DATA", "reason": "empty 5m data"}
    d = df_5m.copy()
    d.columns = [str(c).lower() for c in d.columns]
    need = {"open", "high", "low", "close"}
    if not need.issubset(set(d.columns)):
        return {"signal": "NO_DATA", "reason": "missing OHLC columns"}
    idx = pd.to_datetime(d.index)
    if idx.tz is None:
        idx = idx.tz_localize("UTC").tz_convert("Asia/Kolkata")
    else:
        idx = idx.tz_convert("Asia/Kolkata")
    d["_hhmm"] = [f"{int(t.hour):02d}:{int(t.minute):02d}" for t in idx]

    s_trade: list[str] = []
    s_sq: list[str] = []
    if cfg.use_session1:
        s_trade.append(cfg.session1)
        s_sq.append(cfg.squareoff1)
    if cfg.use_session2:
        s_trade.append(cfg.session2)
        s_sq.append(cfg.squareoff2)

    first_hi: float | None = None
    first_lo: float | None = None
    signal = "HOLD"
    reason = "no breakout"
    for i in range(len(d)):
        hhmm = str(d["_hhmm"].iloc[i])
        in_trade = any(_in_session(hhmm, w) for w in s_trade)
        in_sq = any(_in_session(hhmm, w) for w in s_sq)
        if in_sq:
            signal = "SQUAREOFF"
            reason = f"squareoff window {hhmm}"
            continue
        if not in_trade:
            continue
        if first_hi is None or first_lo is None:
            first_hi = float(d["high"].iloc[i])
            first_lo = float(d["low"].iloc[i])
            continue
        h = float(d["high"].iloc[i])
        l = float(d["low"].iloc[i])
        c = float(d["close"].iloc[i])
        if h > first_hi:
            signal = "BUY_BREAKOUT"
            reason = f"break above first candle high @ {hhmm}"
        elif l < first_lo:
            signal = "SELL_BREAKDOWN"
            reason = f"break below first candle low @ {hhmm}"
        if cfg.require_pivot_confirmation:
            # lightweight proxy: require close aligned with direction
            if signal == "BUY_BREAKOUT" and c <= first_hi:
                signal, reason = "HOLD", f"pivot confirm failed @ {hhmm}"
            if signal == "SELL_BREAKDOWN" and c >= first_lo:
                signal, reason = "HOLD", f"pivot confirm failed @ {hhmm}"
    return {
        "signal": signal,
        "reason": reason,
        "tp_points": float(cfg.tp_points),
        "sl_points": float(cfg.sl_points),
        "session_1": cfg.session1 if cfg.use_session1 else None,
        "session_2": cfg.session2 if cfg.use_session2 else None,
    }

