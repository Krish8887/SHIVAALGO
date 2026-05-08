from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class QuantConfig:
    project_root: Path
    paper_journal_path: Path
    loop_seconds: float
    max_daily_loss_inr: float
    max_open_positions: int
    max_orders_per_day: int
    allow_new_entries: bool
    strategy_source_event: str


def load_quant_config(project_root: Path | None = None) -> QuantConfig:
    root = Path(project_root) if project_root is not None else Path(__file__).resolve().parents[1]
    journal = root / "paper_journal.jsonl"
    return QuantConfig(
        project_root=root,
        paper_journal_path=journal,
        loop_seconds=float(os.environ.get("QP_LOOP_SECONDS", "15")),
        max_daily_loss_inr=float(os.environ.get("QP_MAX_DAILY_LOSS_INR", "5000")),
        max_open_positions=int(os.environ.get("QP_MAX_OPEN_POSITIONS", "3")),
        max_orders_per_day=int(os.environ.get("QP_MAX_ORDERS_PER_DAY", "20")),
        allow_new_entries=str(os.environ.get("QP_ALLOW_NEW_ENTRIES", "1")).strip() not in ("0", "false", "False"),
        strategy_source_event=str(os.environ.get("QP_STRATEGY_SOURCE_EVENT", "index_strategy_engine_card")),
    )

