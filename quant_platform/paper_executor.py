#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

if __package__ is None or __package__ == "":
    # Support direct execution: python quant_platform/paper_executor.py
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from quant_platform.config import QuantConfig, load_quant_config
from quant_platform.risk_guard import RiskLimits, RiskState, can_open_new_position


def _today_utc() -> str:
    return datetime.now(timezone.utc).date().isoformat()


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


def _append_jsonl(path: Path, row: dict[str, Any]) -> None:
    payload = dict(row)
    payload["saved_at_utc"] = datetime.now(timezone.utc).isoformat()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(payload, ensure_ascii=True, default=str) + "\n")


def _risk_state_from_journal(rows: list[dict[str, Any]]) -> RiskState:
    d = _today_utc()
    closed = 0.0
    open_pos = 0
    orders = 0
    for r in rows:
        ts = str(r.get("saved_at_utc", ""))
        if not ts.startswith(d):
            continue
        ev = str(r.get("event", ""))
        if ev in ("paper_lifecycle_start", "paper_executor_open"):
            orders += 1
            if str(r.get("status", "")).upper() == "OPEN":
                open_pos += 1
        if ev in ("paper_lifecycle_step", "paper_executor_close"):
            if str(r.get("status", "")).upper() == "CLOSED":
                try:
                    closed += float(r.get("pnl_inr", 0.0) or 0.0)
                except (TypeError, ValueError):
                    pass
    return RiskState(closed_pnl_today_inr=closed, open_positions=open_pos, orders_today=orders)


def _latest_strategy_card(rows: list[dict[str, Any]], source_event: str) -> dict[str, Any] | None:
    for r in reversed(rows):
        if str(r.get("event", "")) == source_event:
            return r
    return None


def _has_open_executor_position(rows: list[dict[str, Any]]) -> bool:
    for r in reversed(rows):
        ev = str(r.get("event", ""))
        if ev == "paper_executor_close":
            return False
        if ev == "paper_executor_open" and str(r.get("status", "")).upper() == "OPEN":
            return True
    return False


def _build_open_event(card: dict[str, Any]) -> dict[str, Any]:
    return {
        "event": "paper_executor_open",
        "status": "OPEN",
        "source_event": card.get("event"),
        "index_symbol_5m": card.get("index_symbol_5m") or card.get("yahoo_symbol"),
        "breakout_signal": card.get("breakout_signal") or card.get("action"),
        "entry_premium_est": card.get("entry_premium_est"),
        "lot_size": card.get("lot_size", 1),
        "sl_pct": card.get("sl_pct", 25.0),
        "profit_pct": card.get("profit_pct", 40.0),
        "trail_start_pct": card.get("trail_start_pct", 20.0),
        "trail_giveback_pct": card.get("trail_giveback_pct", 30.0),
        "lock_profit_after_gain_pct": card.get("lock_profit_after_gain_pct", 15.0),
        "selected_contract_security_id": card.get("selected_contract_security_id"),
    }


def run_executor(cfg: QuantConfig, once: bool = False) -> int:
    limits = RiskLimits(
        max_daily_loss_inr=cfg.max_daily_loss_inr,
        max_open_positions=cfg.max_open_positions,
        max_orders_per_day=cfg.max_orders_per_day,
        allow_new_entries=cfg.allow_new_entries,
    )
    print("Quant paper executor started.")
    print("Config:", asdict(cfg))
    while True:
        rows = _read_jsonl(cfg.paper_journal_path)
        state = _risk_state_from_journal(rows)
        card = _latest_strategy_card(rows, cfg.strategy_source_event)
        already_open = _has_open_executor_position(rows)

        if card is None:
            print("[loop] no strategy card found")
        elif already_open:
            print("[loop] executor position already open, waiting close workflow")
        else:
            ok, reason = can_open_new_position(state, limits)
            if not ok:
                _append_jsonl(
                    cfg.paper_journal_path,
                    {
                        "event": "paper_executor_blocked",
                        "reason": reason,
                        "risk_state": asdict(state),
                    },
                )
                print(f"[loop] entry blocked: {reason}")
            else:
                ev = _build_open_event(card)
                _append_jsonl(cfg.paper_journal_path, ev)
                print("[loop] paper_executor_open appended")

        if once:
            return 0
        time.sleep(max(1.0, float(cfg.loop_seconds)))


def main() -> int:
    p = argparse.ArgumentParser(description="Quant paper executor (risk-guarded, paper-only).")
    p.add_argument("--once", action="store_true", help="Run one loop and exit")
    args = p.parse_args()
    cfg = load_quant_config()
    return run_executor(cfg, once=bool(args.once))


if __name__ == "__main__":
    raise SystemExit(main())

