"""
Paper-only exit rules on **option premium** (LTP) for one leg — no broker calls.

Use cases
---------
- **Long** leg (bought CE/PE): premium ↑ = gain. SL on drawdown % from entry, TP on rally %,
  optional **trail** after a minimum profit % (locks in by exiting if premium falls
  `trail_drawdown_from_peak_pct` below the **peak** since arming).
- **Short** leg (sold CE/PE): premium ↓ = gain. Symmetric thresholds on adverse/favorable
  move; trail uses **trough** premium after activation.

All percentages are **of entry premium** (not of underlying spot). Map live LTP into
`prices` yourself or from chain history.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Literal

Side = Literal["long", "short"]


class ExitReason(str, Enum):
    STOP_LOSS = "STOP_LOSS"
    TAKE_PROFIT = "TAKE_PROFIT"
    TRAILING_STOP = "TRAILING_STOP"
    STILL_OPEN = "STILL_OPEN"


@dataclass(frozen=True)
class PaperRiskParams:
    """All values are percentages of **entry premium** (positive numbers)."""

    sl_pct: float = 40.0
    """Long: exit if premium <= entry * (1 - sl_pct/100). Short: exit if premium >= entry * (1 + sl_pct/100)."""

    tp_pct: float = 80.0
    """Long: exit if premium >= entry * (1 + tp_pct/100). Short: exit if premium <= entry * (1 - tp_pct/100)."""

    trail_activate_profit_pct: float = 25.0
    """Minimum unrealized profit % (vs entry) before the trailing stop can arm."""

    trail_drawdown_from_peak_pct: float = 35.0
    """
    After trail is armed: long exits if premium falls this % below the **peak** seen since arming.
    Short exits if premium rises this % above the **trough** seen since arming.
    """


@dataclass
class _LongLegRunner:
    entry: float
    p: PaperRiskParams
    peak: float = 0.0
    trail_armed: bool = False
    exit_reason: ExitReason | None = None
    exit_price: float | None = None
    exit_bar: int | None = None

    def __post_init__(self) -> None:
        if self.entry <= 0:
            raise ValueError("entry premium must be > 0")
        self.peak = float(self.entry)

    def _profit_pct(self, price: float) -> float:
        return (float(price) - self.entry) / self.entry * 100.0

    def step(self, price: float, bar: int) -> ExitReason | None:
        if self.exit_reason is not None:
            return self.exit_reason
        px = float(price)
        sl_line = self.entry * (1.0 - self.p.sl_pct / 100.0)
        tp_line = self.entry * (1.0 + self.p.tp_pct / 100.0)
        if px <= sl_line:
            self._close(ExitReason.STOP_LOSS, px, bar)
            return ExitReason.STOP_LOSS
        if px >= tp_line:
            self._close(ExitReason.TAKE_PROFIT, px, bar)
            return ExitReason.TAKE_PROFIT
        if self._profit_pct(px) >= self.p.trail_activate_profit_pct:
            self.trail_armed = True
        if self.trail_armed:
            self.peak = max(self.peak, px)
            floor = self.peak * (1.0 - self.p.trail_drawdown_from_peak_pct / 100.0)
            if px <= floor:
                self._close(ExitReason.TRAILING_STOP, px, bar)
                return ExitReason.TRAILING_STOP
        return None

    def _close(self, reason: ExitReason, px: float, bar: int) -> None:
        self.exit_reason = reason
        self.exit_price = px
        self.exit_bar = int(bar)


@dataclass
class _ShortLegRunner:
    entry: float
    p: PaperRiskParams
    trough: float = 0.0
    trail_armed: bool = False
    exit_reason: ExitReason | None = None
    exit_price: float | None = None
    exit_bar: int | None = None

    def __post_init__(self) -> None:
        if self.entry <= 0:
            raise ValueError("entry premium must be > 0")
        self.trough = float(self.entry)

    def _profit_pct(self, price: float) -> float:
        # short premium: gain when premium drops
        return (self.entry - float(price)) / self.entry * 100.0

    def step(self, price: float, bar: int) -> ExitReason | None:
        if self.exit_reason is not None:
            return self.exit_reason
        px = float(price)
        sl_line = self.entry * (1.0 + self.p.sl_pct / 100.0)
        tp_line = self.entry * (1.0 - self.p.tp_pct / 100.0)
        if px >= sl_line:
            self._close(ExitReason.STOP_LOSS, px, bar)
            return ExitReason.STOP_LOSS
        if px <= tp_line:
            self._close(ExitReason.TAKE_PROFIT, px, bar)
            return ExitReason.TAKE_PROFIT
        if self._profit_pct(px) >= self.p.trail_activate_profit_pct:
            self.trail_armed = True
        if self.trail_armed:
            self.trough = min(self.trough, px)
            cap = self.trough * (1.0 + self.p.trail_drawdown_from_peak_pct / 100.0)
            if px >= cap:
                self._close(ExitReason.TRAILING_STOP, px, bar)
                return ExitReason.TRAILING_STOP
        return None

    def _close(self, reason: ExitReason, px: float, bar: int) -> None:
        self.exit_reason = reason
        self.exit_price = px
        self.exit_bar = int(bar)


def simulate_premium_series(
    side: Side,
    entry_premium: float,
    prices: list[float],
    params: PaperRiskParams | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """
    Walk a premium series bar-by-bar; stop at first exit (SL, TP, or trail).

    Returns (row_log, summary) where summary includes pnl_pct vs entry for long/short sign.
    """
    p = params or PaperRiskParams()
    runner: _LongLegRunner | _ShortLegRunner
    if side == "long":
        runner = _LongLegRunner(entry=float(entry_premium), p=p)
    else:
        runner = _ShortLegRunner(entry=float(entry_premium), p=p)

    rows: list[dict[str, Any]] = []
    for i, pr in enumerate(prices):
        ex = runner.step(pr, i)
        ref = float(runner.peak) if side == "long" else float(runner.trough)
        rows.append(
            {
                "bar": i,
                "premium": float(pr),
                "trail_armed": bool(runner.trail_armed),
                "ref_extreme": ref,
                "exit": ex.value if ex else None,
            }
        )
        if ex is not None:
            break

    if runner.exit_price is not None:
        last_px = float(runner.exit_price)
    elif prices:
        last_px = float(prices[-1])
    else:
        last_px = float(entry_premium)
    if side == "long":
        pnl_pct = (last_px - float(entry_premium)) / float(entry_premium) * 100.0
    else:
        pnl_pct = (float(entry_premium) - last_px) / float(entry_premium) * 100.0

    summary = {
        "side": side,
        "entry_premium": float(entry_premium),
        "exit_reason": runner.exit_reason.value if runner.exit_reason else ExitReason.STILL_OPEN.value,
        "exit_premium": runner.exit_price,
        "exit_bar": runner.exit_bar,
        "bars_used": len(rows),
        "pnl_pct_vs_entry": round(pnl_pct, 4),
        "params": {
            "sl_pct": p.sl_pct,
            "tp_pct": p.tp_pct,
            "trail_activate_profit_pct": p.trail_activate_profit_pct,
            "trail_drawdown_from_peak_pct": p.trail_drawdown_from_peak_pct,
        },
    }
    return rows, summary


def structure_long_short_legs(structure: str) -> tuple[Literal["long", "short"], Literal["long", "short"]] | None:
    """
    Map unified paper structure to (long_leg_side, short_leg_side) in **premium** terms.

    LONG_CALL_SHORT_PUT  -> long CALL premium, short PUT premium
    LONG_PUT_SHORT_CALL  -> long PUT premium, short CALL premium
    """
    s = (structure or "").strip().upper().replace(" ", "_")
    if s == "LONG_CALL_SHORT_PUT":
        return "long", "short"
    if s == "LONG_PUT_SHORT_CALL":
        return "long", "short"
    return None


if __name__ == "__main__":
    # Long: rally then giveback → trail (floor = 130 * (1 - 0.30) = 91 → 90 exits)
    pr = PaperRiskParams(sl_pct=50, tp_pct=200, trail_activate_profit_pct=20, trail_drawdown_from_peak_pct=30)
    series = [100.0, 105.0, 130.0, 125.0, 90.0]
    rows, sm = simulate_premium_series("long", 100.0, series, pr)
    assert sm["exit_reason"] == ExitReason.TRAILING_STOP.value, sm
    # Short: premium drops then spikes
    series2 = [50.0, 40.0, 35.0, 48.0]
    pr2 = PaperRiskParams(sl_pct=30, tp_pct=50, trail_activate_profit_pct=10, trail_drawdown_from_peak_pct=25)
    _, sm2 = simulate_premium_series("short", 50.0, series2, pr2)
    assert sm2["exit_reason"] == ExitReason.TRAILING_STOP.value, sm2
    print("paper_risk_logic self-check: OK", sm, sm2)
