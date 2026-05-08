from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import yfinance as yf


@dataclass(frozen=True)
class BacktestConfig:
    symbol: str
    period: str = "3mo"
    interval: str = "15m"
    fast_ema: int = 9
    slow_ema: int = 21
    lot_size: int = 1
    brokerage_per_trade_inr: float = 20.0


def run_ema_backtest(cfg: BacktestConfig) -> tuple[pd.DataFrame, dict[str, Any]]:
    df = yf.download(cfg.symbol, period=cfg.period, interval=cfg.interval, auto_adjust=False, progress=False)
    if df is None or df.empty:
        return pd.DataFrame(), {"error": "no data"}
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = [c[0] if isinstance(c, tuple) else c for c in df.columns]
    req = {"Open", "High", "Low", "Close"}
    if not req.issubset(set(df.columns)):
        return pd.DataFrame(), {"error": f"missing columns: {req - set(df.columns)}"}

    px = pd.to_numeric(df["Close"], errors="coerce")
    out = pd.DataFrame(index=df.index)
    out["close"] = px
    out["ema_fast"] = px.ewm(span=int(cfg.fast_ema), adjust=False).mean()
    out["ema_slow"] = px.ewm(span=int(cfg.slow_ema), adjust=False).mean()
    out["signal"] = np.where(out["ema_fast"] > out["ema_slow"], 1, -1)
    out["signal_shift"] = out["signal"].shift(1).fillna(0)
    out["returns"] = out["close"].pct_change().fillna(0.0)
    out["strategy_returns"] = out["returns"] * out["signal_shift"]
    cost = float(cfg.brokerage_per_trade_inr) / max(float(cfg.lot_size), 1.0) / out["close"].replace(0, np.nan)
    turns = (out["signal_shift"] != out["signal_shift"].shift(1)).astype(float).fillna(0.0)
    out["strategy_returns_net"] = out["strategy_returns"] - (turns * cost.fillna(0.0))
    out["equity_curve"] = (1.0 + out["strategy_returns_net"]).cumprod()
    out = out.dropna(subset=["close"]).copy()

    total = float(out["equity_curve"].iloc[-1] - 1.0) if not out.empty else 0.0
    dd = out["equity_curve"] / out["equity_curve"].cummax() - 1.0 if not out.empty else pd.Series(dtype=float)
    max_dd = float(dd.min()) if not dd.empty else 0.0
    wins = int((out["strategy_returns_net"] > 0).sum())
    losses = int((out["strategy_returns_net"] < 0).sum())
    hit = float(wins / max(wins + losses, 1))
    metrics: dict[str, Any] = {
        "symbol": cfg.symbol,
        "period": cfg.period,
        "interval": cfg.interval,
        "bars": int(len(out)),
        "total_return_pct": round(total * 100.0, 2),
        "max_drawdown_pct": round(max_dd * 100.0, 2),
        "win_rate_pct": round(hit * 100.0, 2),
        "fast_ema": int(cfg.fast_ema),
        "slow_ema": int(cfg.slow_ema),
    }
    return out.reset_index(), metrics


def save_backtest_csv(frame: pd.DataFrame, out_path: Path) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    frame.to_csv(out_path, index=False)
    return out_path

