from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import json

from quant_platform.risk_guard import RiskLimits, RiskState, can_open_new_position


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _append_jsonl(path: Path, row: dict[str, Any]) -> None:
    payload = dict(row)
    payload["saved_at_utc"] = _iso_now()
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(payload, ensure_ascii=True, default=str) + "\n")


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


def risk_state_from_journal(journal_path: Path) -> RiskState:
    rows = _read_jsonl(journal_path)
    today = datetime.now(timezone.utc).date().isoformat()
    closed = 0.0
    open_pos = 0
    orders = 0
    for r in rows:
        ts = str(r.get("saved_at_utc", ""))
        if not ts.startswith(today):
            continue
        ev = str(r.get("event", ""))
        if ev in ("paper_executor_open", "paper_lifecycle_start"):
            orders += 1
            if str(r.get("status", "")).upper() == "OPEN":
                open_pos += 1
        if ev in ("paper_executor_close", "paper_lifecycle_step") and str(r.get("status", "")).upper() == "CLOSED":
            try:
                closed += float(r.get("pnl_inr", 0.0) or 0.0)
            except (TypeError, ValueError):
                pass
    return RiskState(closed_pnl_today_inr=closed, open_positions=open_pos, orders_today=orders)


def route_signal(
    *,
    mode: str,
    signal: dict[str, Any],
    journal_path: Path,
    limits: RiskLimits,
) -> dict[str, Any]:
    trade_signal = str(signal.get("signal", "HOLD")).upper()
    if trade_signal not in ("BUY", "SELL"):
        return {"ok": True, "status": "skipped", "reason": f"non-tradable signal {trade_signal}"}

    state = risk_state_from_journal(journal_path)
    ok, reason = can_open_new_position(state, limits)
    if not ok:
        _append_jsonl(
            journal_path,
            {
                "event": "execution_router_blocked",
                "mode": mode,
                "reason": reason,
                "signal": signal,
                "risk_state": asdict(state),
            },
        )
        return {"ok": False, "status": "blocked", "reason": reason}

    trade_event = {
        "event": "execution_router_order",
        "mode": mode,
        "signal": trade_signal,
        "strategy": signal.get("strategy"),
        "instrument": signal.get("instrument"),
        "entry_premium_est": signal.get("entry_premium_est"),
        "lot_size": signal.get("lot_size", 1),
        "selected_contract_security_id": signal.get("selected_contract_security_id"),
        "risk": signal.get("risk"),
        "status": "OPEN",
    }
    _append_jsonl(journal_path, trade_event)
    if str(mode).lower() == "live":
        # Live order placement is intentionally disabled in this safety-first build.
        _append_jsonl(
            journal_path,
            {
                "event": "execution_router_live_disabled",
                "reason": "live mode disabled in current build; use paper mode",
                "linked_order_signal": trade_signal,
            },
        )
        return {"ok": False, "status": "disabled", "reason": "live mode disabled in current build"}
    return {"ok": True, "status": "paper_order_logged", "reason": "paper order appended"}

