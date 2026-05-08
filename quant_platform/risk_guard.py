from __future__ import annotations

from dataclasses import dataclass


@dataclass
class RiskState:
    closed_pnl_today_inr: float = 0.0
    open_positions: int = 0
    orders_today: int = 0


@dataclass(frozen=True)
class RiskLimits:
    max_daily_loss_inr: float
    max_open_positions: int
    max_orders_per_day: int
    allow_new_entries: bool


def can_open_new_position(state: RiskState, limits: RiskLimits) -> tuple[bool, str]:
    if not limits.allow_new_entries:
        return False, "new entries disabled by config"
    if state.closed_pnl_today_inr <= -abs(float(limits.max_daily_loss_inr)):
        return False, "daily loss limit breached"
    if state.open_positions >= int(limits.max_open_positions):
        return False, "max open positions reached"
    if state.orders_today >= int(limits.max_orders_per_day):
        return False, "max orders/day reached"
    return True, "ok"

