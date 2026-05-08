from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
import json


SignalGenerator = Callable[[dict[str, Any]], dict[str, Any]]


@dataclass(frozen=True)
class StrategySpec:
    name: str
    description: str
    generator: SignalGenerator


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    try:
        raw = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    out: list[dict[str, Any]] = []
    for ln in raw.splitlines():
        ln = ln.strip()
        if not ln:
            continue
        try:
            out.append(json.loads(ln))
        except json.JSONDecodeError:
            continue
    return out


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def generate_from_latest_engine_card(context: dict[str, Any]) -> dict[str, Any]:
    journal_path = Path(str(context.get("paper_journal_path", ""))).resolve()
    rows = _read_jsonl(journal_path)
    card: dict[str, Any] | None = None
    for row in reversed(rows):
        if str(row.get("event", "")) == "index_strategy_engine_card":
            card = row
            break
    if card is None:
        return {
            "strategy": "index_engine_card",
            "signal": "HOLD",
            "reason": "no index_strategy_engine_card in journal",
            "generated_at_utc": _iso_now(),
        }

    action = str(card.get("breakout_signal", "HOLD")).upper()
    if action not in ("BUY_BREAKOUT", "SELL_BREAKDOWN", "BUY", "SELL"):
        return {
            "strategy": "index_engine_card",
            "signal": "HOLD",
            "reason": f"engine action not tradable: {action}",
            "generated_at_utc": _iso_now(),
        }
    side = "BUY" if "BUY" in action else "SELL"
    return {
        "strategy": "index_engine_card",
        "signal": side,
        "reason": str(card.get("breakout_reason", "from engine card")),
        "instrument": str(card.get("index_symbol_5m", "^NSEI")),
        "entry_premium_est": float(card.get("entry_premium_est") or 0.0),
        "lot_size": int(card.get("lot_size") or 1),
        "selected_contract_security_id": str(card.get("selected_contract_security_id") or ""),
        "risk": {
            "sl_pct": float(card.get("sl_pct") or 25.0),
            "profit_pct": float(card.get("profit_pct") or 40.0),
            "trail_start_pct": float(card.get("trail_start_pct") or 20.0),
            "trail_giveback_pct": float(card.get("trail_giveback_pct") or 30.0),
            "lock_profit_after_gain_pct": float(card.get("lock_profit_after_gain_pct") or 15.0),
        },
        "generated_at_utc": _iso_now(),
    }


def get_strategy_registry() -> dict[str, StrategySpec]:
    return {
        "index_engine_card": StrategySpec(
            name="index_engine_card",
            description="Use latest index strategy card from paper journal",
            generator=generate_from_latest_engine_card,
        )
    }


def generate_signal(strategy_name: str, context: dict[str, Any]) -> dict[str, Any]:
    reg = get_strategy_registry()
    spec = reg.get(str(strategy_name).strip())
    if spec is None:
        return {
            "strategy": str(strategy_name),
            "signal": "HOLD",
            "reason": "unknown strategy",
            "generated_at_utc": _iso_now(),
        }
    return spec.generator(context)

