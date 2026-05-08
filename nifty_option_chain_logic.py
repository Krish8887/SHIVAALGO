from __future__ import annotations

from dataclasses import dataclass
from datetime import time
from typing import Dict, Tuple

import pandas as pd


@dataclass
class StrategyConfig:
    strike_step: int = 50
    strikes_each_side: int = 5  # ATM +/- 5
    volume_ratio_threshold: float = 1.5
    breakout_lookback_bars: int = 15
    rsi_buy_threshold: float = 50.0
    rsi_sell_threshold: float = 50.0
    score_strong: int = 75
    score_mild: int = 55
    sl_buffer_points: float = 5.0


@dataclass
class Snapshot:
    ts: pd.Timestamp
    ltp: float
    vwap: float
    ema9: float
    ema20: float
    rsi: float
    current_volume: float
    avg20_volume: float
    prev_high: float
    prev_low: float
    option_chain: pd.DataFrame
    # Expected option_chain columns:
    # strike, call_oi, put_oi, call_oi_chg, put_oi_chg, call_vol, put_vol


def compute_atm(ltp: float, strike_step: int = 50) -> int:
    return int(round(float(ltp) / strike_step) * strike_step)


def select_atm_window(df: pd.DataFrame, atm: int, strike_step: int, each_side: int) -> pd.DataFrame:
    lo = atm - each_side * strike_step
    hi = atm + each_side * strike_step
    x = df[(df["strike"] >= lo) & (df["strike"] <= hi)].copy()
    return x.sort_values("strike").reset_index(drop=True)


def _market_regime(ts: pd.Timestamp) -> str:
    t = ts.time()
    if time(9, 15) <= t <= time(10, 30):
        return "open"
    if time(10, 30) < t <= time(13, 30):
        return "mid"
    if time(13, 30) < t <= time(15, 30):
        return "close"
    return "off"


def _safe_div(a: float, b: float) -> float:
    return float(a) / float(b) if float(b) != 0 else 0.0


def _weights(regime: str) -> Dict[str, float]:
    if regime == "open":
        return {"structure": 0.70, "momentum": 0.10, "volume": 0.15, "oi": 0.05}
    if regime == "mid":
        return {"structure": 0.75, "momentum": 0.10, "volume": 0.10, "oi": 0.05}
    if regime == "close":
        return {"structure": 0.65, "momentum": 0.10, "volume": 0.10, "oi": 0.15}
    return {"structure": 0.0, "momentum": 0.0, "volume": 0.0, "oi": 0.0}


def evaluate_signal(s: Snapshot, cfg: StrategyConfig = StrategyConfig()) -> Dict[str, object]:
    atm = compute_atm(s.ltp, cfg.strike_step)
    oc = select_atm_window(s.option_chain, atm, cfg.strike_step, cfg.strikes_each_side)
    if oc.empty:
        return {"action": "WAIT", "reason": "No strikes in ATM window", "score_buy": 0, "score_sell": 0}

    # Aggregates
    call_oi = float(oc["call_oi"].sum())
    put_oi = float(oc["put_oi"].sum())
    call_oi_chg = float(oc["call_oi_chg"].sum())
    put_oi_chg = float(oc["put_oi_chg"].sum())
    call_vol = float(oc["call_vol"].sum())
    put_vol = float(oc["put_vol"].sum())

    pcr = _safe_div(put_oi, call_oi)
    net_oi_delta = put_oi_chg - call_oi_chg
    volume_ratio = _safe_div(s.current_volume, s.avg20_volume)

    near_calls = oc[oc["strike"].between(atm, atm + 2 * cfg.strike_step)]
    near_puts = oc[oc["strike"].between(atm - 2 * cfg.strike_step, atm)]
    short_covering = bool((near_calls["call_oi_chg"] < 0).any()) and (s.ltp > s.prev_high)
    long_unwinding = bool((near_puts["put_oi_chg"] < 0).any()) and (s.ltp < s.prev_low)

    trend_buy = s.ema9 > s.ema20 and s.ltp > s.vwap
    trend_sell = s.ema9 < s.ema20 and s.ltp < s.vwap
    breakout_buy = s.ltp > s.prev_high
    breakout_sell = s.ltp < s.prev_low
    # 3-step confirmation (structure -> break -> hold proxy)
    # hold proxy uses VWAP alignment as a practical retest/hold approximation.
    structure_buy = breakout_buy and trend_buy
    structure_sell = breakout_sell and trend_sell
    momentum_buy = s.rsi > cfg.rsi_buy_threshold
    momentum_sell = s.rsi < cfg.rsi_sell_threshold
    volume_ok = volume_ratio >= cfg.volume_ratio_threshold
    oi_buy = (net_oi_delta > 0) or short_covering or (pcr > 1.0)
    oi_sell = (net_oi_delta < 0) or long_unwinding or (pcr < 0.7)

    w = _weights(_market_regime(s.ts))
    # Convert weighted logic to 100-point scores
    score_buy = 0.0
    score_sell = 0.0
    score_buy += 100 * w["structure"] if structure_buy else 0
    score_buy += 100 * w["momentum"] if momentum_buy else 0
    score_buy += 100 * w["volume"] if volume_ok else 0
    score_buy += 100 * w["oi"] if oi_buy else 0

    score_sell += 100 * w["structure"] if structure_sell else 0
    score_sell += 100 * w["momentum"] if momentum_sell else 0
    score_sell += 100 * w["volume"] if volume_ok else 0
    score_sell += 100 * w["oi"] if oi_sell else 0

    buy_steps = int(trend_buy) + int(breakout_buy) + int(volume_ok)
    sell_steps = int(trend_sell) + int(breakout_sell) + int(volume_ok)

    action = "WAIT"
    if score_buy >= cfg.score_strong and score_buy > score_sell:
        action = "BUY" if buy_steps >= 3 else "WATCH_BUY"
    elif score_sell >= cfg.score_strong and score_sell > score_buy:
        action = "SELL" if sell_steps >= 3 else "WATCH_SELL"
    elif max(score_buy, score_sell) >= cfg.score_mild:
        action = "WATCH_BUY" if score_buy >= score_sell else "WATCH_SELL"

    highest_call_row = oc.loc[oc["call_oi"].idxmax()]
    highest_put_row = oc.loc[oc["put_oi"].idxmax()]
    call_resistance = float(highest_call_row["strike"])
    put_support = float(highest_put_row["strike"])

    stop_loss = None
    target = None
    if action == "BUY":
        stop_loss = min(s.prev_low, s.vwap) - cfg.sl_buffer_points
        target = call_resistance
    elif action == "SELL":
        stop_loss = max(s.prev_high, s.vwap) + cfg.sl_buffer_points
        target = put_support

    return {
        "action": action,
        "structure_buy": structure_buy,
        "structure_sell": structure_sell,
        "trend_buy": trend_buy,
        "trend_sell": trend_sell,
        "breakout_buy": breakout_buy,
        "breakout_sell": breakout_sell,
        "buy_steps": buy_steps,
        "sell_steps": sell_steps,
        "atm": atm,
        "window_strikes": (int(oc["strike"].min()), int(oc["strike"].max())),
        "pcr": round(pcr, 4),
        "net_oi_delta": round(net_oi_delta, 2),
        "volume_ratio": round(volume_ratio, 3),
        "short_covering": short_covering,
        "long_unwinding": long_unwinding,
        "score_buy": round(score_buy, 1),
        "score_sell": round(score_sell, 1),
        "call_resistance": call_resistance,
        "put_support": put_support,
        "stop_loss": stop_loss,
        "target": target,
    }

