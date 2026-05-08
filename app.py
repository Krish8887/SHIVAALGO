"""
India NSE/BSE F&O screener — single file.

Vendored **Trail** logic (same folder): `smc_supply_demand_fvg_30s.py` (RF + supply/demand + optional FVG),
`nifty_option_chain_logic.py` (ATM chain score). Wired in the **15m SMC** and **F&O** tabs.

Scope (read this first)
-----------------------
- **Indian markets only:** equities / indices as **Yahoo** `.NS` / `^NSEI` / `^NSEBANK`, and **DhanHQ** (`dhanhq`) for NSE-style option chain & orders you enable in-UI.
- **Not in this project:** Delta **Exchange** (crypto), **BTCUSD**, perpetuals, or `api.india.delta.exchange`. Those belong to a **separate** bot/repo — do not merge crypto keys here.
- **Naming:** **Dhan** = Dhan Securities broker SDK. It is **unrelated** to “Delta Exchange” (crypto).

Watchlist default: **Nifty 50** (50 `.NS` tickers) + optional index presets.
Chain: **DhanHQ** by default **or** Yahoo (yfinance). AUTO CE/PE heuristics on the loaded chain.
Tab **India VIX · VWAP (multi)** batches **^INDIAVIX** + session VWAP/tags for many underlyings (options/futures = same symbols).

Run: streamlit run app.py
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from math import erf, exp, log, pi, sqrt
from typing import Any, Callable
import uuid

import numpy as np
import pandas as pd
import streamlit as st
import yfinance as yf

try:
    import plotly.graph_objects as go
except ImportError:
    go = None  # type: ignore[misc, assignment]

try:
    from dhanhq import dhanhq as DhanHqClient
except ImportError:
    DhanHqClient = None  # type: ignore[misc, assignment]

try:
    from zoneinfo import ZoneInfo
except ImportError:
    ZoneInfo = None  # type: ignore[misc, assignment]

try:
    from nifty_option_chain_logic import Snapshot, StrategyConfig, evaluate_signal as trail_evaluate_signal
except ImportError:
    Snapshot = None  # type: ignore[misc, assignment]
    StrategyConfig = None  # type: ignore[misc, assignment]
    trail_evaluate_signal = None  # type: ignore[misc, assignment]

try:
    from smc_supply_demand_fvg_30s import SMCInputs, run_smc_supply_demand_fvg_30s as trail_run_smc_supply_demand_fvg
except ImportError:
    SMCInputs = None  # type: ignore[misc, assignment]
    trail_run_smc_supply_demand_fvg = None  # type: ignore[misc, assignment]

try:
    from index_strategy_engine import (
        BreakoutConfig,
        build_profit_matrix as engine_build_profit_matrix,
        evaluate_first_candle_breakout_5m as engine_eval_breakout_5m,
        pick_two_strikes_from_window as engine_pick_two_strikes,
    )
except ImportError:
    BreakoutConfig = None  # type: ignore[misc, assignment]
    engine_build_profit_matrix = None  # type: ignore[misc, assignment]
    engine_eval_breakout_5m = None  # type: ignore[misc, assignment]
    engine_pick_two_strikes = None  # type: ignore[misc, assignment]

try:
    from ai_engine.infer_xgb import (
        build_feature_row_from_window as ai_build_feature_row_from_window,
        load_model_bundle as ai_load_model_bundle,
        predict_signal as ai_predict_signal,
    )
except ImportError:
    ai_build_feature_row_from_window = None  # type: ignore[misc, assignment]
    ai_load_model_bundle = None  # type: ignore[misc, assignment]
    ai_predict_signal = None  # type: ignore[misc, assignment]

try:
    from quant_platform.backtest_engine import BacktestConfig, run_ema_backtest, save_backtest_csv
    from quant_platform.config import load_quant_config
    from quant_platform.execution_router import route_signal
    from quant_platform.risk_guard import RiskLimits
    from quant_platform.strategy_registry import generate_signal, get_strategy_registry
except ImportError:
    BacktestConfig = None  # type: ignore[misc, assignment]
    run_ema_backtest = None  # type: ignore[misc, assignment]
    save_backtest_csv = None  # type: ignore[misc, assignment]
    load_quant_config = None  # type: ignore[misc, assignment]
    route_signal = None  # type: ignore[misc, assignment]
    RiskLimits = None  # type: ignore[misc, assignment]
    generate_signal = None  # type: ignore[misc, assignment]
    get_strategy_registry = None  # type: ignore[misc, assignment]

# Policy: Indian cash/F&O data only (Yahoo + optional DhanHQ). No Delta **Exchange** (crypto/BTC) SDK or API.
INDIA_MARKETS_ONLY: bool = True
APP_BRAND_FILE: Path = Path(__file__).resolve().parent / "software_brand.json"
APP_BRAND_DEFAULTS: dict[str, Any] = {
    "app_name": "My Quant Studio",
    "app_caption": "Personal AI trading software - paper first, risk guarded",
    "require_login": True,
    "login_password": "1234",
    "logo_text": "MQS",
    "brand_color": "#2E86DE",
    "logo_path": "assets/logo.png",
    "favicon_path": "assets/favicon.png",
    "require_license_approval": True,
    "license_store_path": "licenses/approved_licenses.json",
    "show_splash": True,
    "splash_blocking": True,
    "splash_title": "Welcome to My Quant Studio",
    "splash_note": "AI-powered paper-first trading platform",
}

# Indices / macro (Yahoo)
INDIA_INDICES_DEFAULT = [
    "^NSEI",
    "^NSEBANK",
    "INR=X",
]

# India VIX (NSE-calculated index; we read the level from Yahoo — we do not replicate NSE’s internal VIX formula here)
INDIA_VIX_YAHOO: str = "^INDIAVIX"

# Long-form **Workflow · Risk** copy for the dedicated Streamlit tab (English only).
WORKFLOW_RISK_STREAMLIT_DOC: str = """
## How this project is structured

```mermaid
flowchart TD
  subgraph feeds["Data feeds"]
    YF["Yahoo Finance\n(equities .NS, ^NSEI, chains)"]
    DH["DhanHQ (dhanhq)\n(chain, LTP, optional orders)"]
  end
  subgraph ui["Streamlit UI tabs"]
    WL["Watchlist / runner"]
    SMC["15m SMC scan"]
    FO["F and O chain\nAUTO CE/PE + Trail score"]
    VV["India VIX + VWAP multi"]
    UN["Unified screener\n15m confluence"]
    PP["Paper journal"]
  end
  subgraph auto["Optional AUTO no silent broker orders"]
    FR["Unified: st.fragment\nperiodic scan"]
    HD["Headless:\nrun_unified_headless.py → CSV"]
    PJ["Paper journal\non full match (opt.)"]
  end
  YF --> WL
  YF --> SMC
  YF --> FO
  YF --> VV
  YF --> UN
  DH --> FO
  UN --> FR
  UN --> PJ
  UN --> HD
  FO --> BO["You confirm Dhan order in app"]
```

### Manual mode (default)
- **Every** meaningful refresh is a **button you press**: watchlist **Run**, SMC **Run 15m scan**, VIX+VWAP **Run multi-engine**, F&O **Load chain + run AUTO**, Unified **Run unified screener**, Paper **Run signals + save journal**.
- **Live money:** only the **F&O** tab’s **Dhan order** form — and only after you type **PLACE** and acknowledge; the app **never** auto-sends orders when a signal fires.

### Auto mode (optional, still on Streamlit or CLI)
| Where | What runs automatically | What it does **not** do |
|-------|-------------------------|-------------------------|
| **Unified** tab | Checkbox **Auto-refresh this scan** (needs Streamlit **≥ 1.33**, `st.fragment`) | Re-runs the unified Yahoo scan on a timer; shows table + optional paper journal lines. **No** Dhan orders. |
| **Scheduler / bot host** | `python run_unified_headless.py …` | Writes **CSV** for Task Scheduler / cron. **No** UI, **no** broker orders from that script. |
| **F&O “AUTO”** | Heuristic tags on **CE** and **PE** after you click **Load chain** | Labels only — **not** linked to auto-ordering. |

### Risk management **shown in this app**
- **F&O tab → Profit matrix** expander: plan **max loss (SL budget)**, **take-profit**, **trailing giveback**, lot size from **NSE contract file** or **Dhan id** — *simulation only*; you attach real SL/TP in your broker terminal.
- **India VIX · VWAP** tab: use **VIX** as **regime** context with VWAP tags — not a stop-loss engine.
- **Trail option-chain score** (F&O expander): second opinion from **OI / volume / structure** math — not a guarantee.
- **Disclaimers baked in:** Yahoo can **lag or throttle**; Dhan has **rate limits** (~1 request / 3s on chain); **STT, margin, assignment** are on you; this is **not** investment advice.

### Typical flow (stocks / index → options)
1. **Unified** or **15m SMC** → bias / confluence on the **underlying** (Yahoo 15m).
2. **F&O** → same underlying → load chain → **AUTO** / Trail → pick strikes → **manual** order if you agree.
3. **Paper** tab or **Unified** optional journal → research log only unless you trade for real in the broker.
"""


# --- UI copy (English only) ---
RUNNER_BANNER: str = "\n".join(
    [
        "============================================================",
        " INDIA SCREENER — STREAMLIT (Yahoo + DhanHQ) | NO DELTA EXCHANGE",
        "============================================================",
        "  DATA FEEDS: Yahoo Finance (watchlist / SMC / Yahoo chain)",
        "  DHANHQ: {dhan_line}",
        "  PAPER / UI: {paper_line}",
        "------------------------------------------------------------",
        "  Symbol (Yahoo): {sym}  |  Chart focus: {tf}",
        "  [S/D · FVG · SMC] Tab: **15m S/D · FVG · SMC** — zones + FVG/IFVG + BOS + sweep + vol impulse → BUY/SELL/NEUTRAL",
        "  [CHAIN · AUTO] Tab: **NSE F&O chain** — Yahoo or Dhan chain, AUTO CE/PE, profit matrix, optional Dhan place_order",
        "  [WATCHLIST] Tab: **India watchlist** — Nifty 50 snapshot + optional NSE lot column",
        "  [VIX+VWAP] Tab: **India VIX · VWAP (multi)** — ^INDIAVIX + batch VWAP/tags for many underlyings",
        "  [PAPER] Tab: **Paper 1-lot (CALL/PUT vertical)** — journal from core SMC signals",
        "  [UNIFIED] Tab: **Unified live screener** — SMC+VWAP+pivot+Fib+volume confluence → CALL/PUT structure",
        "  [WORKFLOW] Tab: **Workflow · Risk** — AUTO vs MANUAL map + on-screen risk checklist",
        "------------------------------------------------------------",
        "  MODES: **MANUAL** = every Run / Load / Fetch click | **AUTO** = Unified fragment + headless CSV (no silent broker orders)",
        "  SCOPE LOCK: India cash/index/F&O style only — NOT api.india.delta.exchange — NOT BTCUSD.P",
        "  TIP: Set Dhan secrets → F&O tab → Fetch expiries → Load chain + run AUTO",
        "============================================================",
    ]
)

UI_LABELS: dict[str, str] = {
    "app_title": "India NSE / BSE F&O screener (auto CE & PE)",
    "app_caption": (
        "**India only** — Yahoo + **DhanHQ (`dhanhq`)** for stocks/indices & NSE-style options. "
        "**Not** Delta Exchange / **not** crypto (e.g. BTCUSD). **Dhan** (broker) ≠ **Delta Exchange** (crypto). "
        "**AUTO** = heuristic BUY/SELL/HOLD on CE/PE from the loaded chain. "
        "Not advice: STT, margin, and Dhan rate limits (~**1 req / 3s** on chain APIs) are on you."
    ),
    "help_sub": "Help",
    "scope_ok": "**India scope:** Yahoo + DhanHQ only. **No Delta Exchange** (crypto) — not imported, not called.",
    "dhan_help": (
        "**Dhan:** *client id* + *access token*; **security id** + **segment** (`IDX_I`, `NSE_EQ`, …) — `dhanhq` **expiry_list**, **option_chain**, **ticker_data**. "
        "**Yahoo:** Nifty 50 as `SYMBOL.NS`, **^NSEI** / **^NSEBANK**."
    ),
    "secrets_help": (
        "**Dhan:** `.streamlit/secrets.toml` or env — auto-loaded; sidebar overrides if filled. **Not** Delta Exchange."
    ),
    "tab_dash": "India runner (bot-style view)",
    "tab_fut": "India watchlist / futures",
    "tab_smc": "15m S/D · FVG · SMC",
    "tab_opt": "NSE F&O chain + AUTO CE/PE",
    "tab_vv": "India VIX · VWAP (multi)",
    "tab_paper": "Paper 1-lot (CALL/PUT vertical)",
    "tab_workflow": "Workflow · Risk",
    "wf_sub": "Project structure, AUTO vs MANUAL, and on-screen risk tools",
    "wf_cap": "Everything below stays inside **Streamlit** (or the optional headless CSV script). **Live orders** = only your confirmed Dhan actions in the F&O tab.",
    "wf_sidebar_modes": (
        "**MANUAL (default):** each **Run / Load / Fetch** button. **AUTO:** Unified tab **fragment** scan (Streamlit ≥1.33) "
        "or `run_unified_headless.py` → CSV. **Neither** auto-places broker orders."
    ),
    "wf_sidebar_risk": (
        "**On-screen risk:** **F&O → Profit matrix** (SL/TP/trailing sim). **Regime:** VIX+VWAP tab. "
        "**Limits:** Yahoo delay; Dhan ~1 req/3s. **Not** advice."
    ),
    "theme_bg_label": "Streamlit background",
    "theme_light": "Light (white)",
    "theme_dark": "Dark",
    "main_exp_extra": "Extra hints (workflow)",
    "unified_exp_presets": "Symbol list presets (optional)",
    "unified_exp_auto": "Auto-refresh & paper journal (optional)",
    "fo_exp_chain_filters": "Chain filters & Trail Yahoo context (optional)",
    "opt_exp_dhan_doc": "About Dhan API (optional read)",
    "sidebar_exp_conn": "Dhan / secrets reference (optional read)",
    "fut_sub": "Watchlist / snapshot (Yahoo)",
    "fut_cap": "Default = **all Nifty 50** `.NS` tickers. NSE may rebalance.",
    "smc_warn": (
        "Uses **Yahoo 15-minute** OHLCV only — **not** footprint or broker smart-money. "
        "BUY/SELL/NEUTRAL is a **score**, not advice."
    ),
    "opt_sub": "NSE F&O chain + automatic CE / PE",
    "runner_sub": "India runner view — bot-style banner (Streamlit)",
    "runner_cap": (
        "Same *layout* as a console bot. **No** 3s background daemon here — use buttons to refresh. **No Delta / no BTC.**"
    ),
    "dash_hero": "Hero symbol (Yahoo)",
    "dash_paper": "Paper / research mindset",
    "metric_dhan": "Dhan API",
    "metric_tf": "Chart TF",
    "metric_paper": "Paper mindset",
    "on": "on",
    "off": "off",
    "yes": "yes",
    "no": "no",
    "runner_hi_note": "This app uses **English only** for labels and help text.",
    "vv_sub": "India VIX + multi-symbol VWAP engine",
    "vv_cap": (
        "**India VIX** = latest **^INDIAVIX** from Yahoo (NSE index; we do not recompute the exchange formula). "
        "**VWAP** = session typical-price × volume per **IST** day; **zero-volume** → mean typical price fallback. "
        "Use on **underlyings** (`.NS`, `^NSEI`); F&O legs use the **F&O** tab."
    ),
    "vv_run": "Run multi-engine (VIX + VWAP)",
    "vv_dl": "Download multi-engine CSV",
    "dhan_ok_line": "connected (dhanhq ready)",
    "dhan_bad_line": "not configured — add secrets or sidebar Dhan fields",
    "dash_tf": "Primary chart TF you care about",
    "runner_banner": RUNNER_BANNER,
    "runner_paper_yes": "Research-only flow — you click Run / Load; no 3s host loop in Streamlit",
    "runner_paper_no": "Live tools still require you to confirm orders in-app",
    "fut_btn_n50": "Fill Nifty 50 ({n})",
    "fut_btn_idx": "Fill indices only",
    "fut_btn_mix": "Fill Nifty 50 + indices",
    "fut_uploader": "Upload .txt / .csv watchlist (optional)",
    "fut_sym_label": "Symbols (one per line)",
    "fut_merged": "Merged **{n}** unique symbols.",
    "fut_run": "Run screen",
    "fut_fetch": "Fetching...",
    "smc_sub": "15m supply/demand, FVG / IFVG, smart-money heuristics",
    "smc_cap": "**Scope:** Indian `.NS` / index symbols on Yahoo — **not** BTC or Delta Exchange crypto APIs.",
    "smc_cap2": (
        "Every symbol runs **smc_15m_signal**. New sessions default to full **Nifty 50**; use **Reset list** if list is short. "
        "Yahoo may throttle — raise delay for 50 names."
    ),
    "smc_reset": "Reset list to all Nifty 50 ({n})",
    "smc_sym_label": "Symbols (one per line, .NS)",
    "smc_mx": "Max symbols to scan (from top of list)",
    "smc_delay": "Delay between Yahoo calls (seconds)",
    "smc_run": "Run 15m S/D + FVG + SMC scan",
    "smc_prog": "15m scan…",
    "smc_dl": "Download 15m SMC CSV",
    "smc_bad_cap": "Symbols with missing 15m data:",
    "vv_sym_label": "Symbols (one per line) — Nifty 50 + indices preset",
    "vv_iv": "Intraday interval for VWAP",
    "vv_pd": "Lookback period",
    "vv_mx": "Max symbols (from top)",
    "vv_dly": "Delay between Yahoo calls (s)",
    "vv_prog": "Multi-engine…",
    "vv_metric_vix": "India VIX (^INDIAVIX)",
    "vv_metric_src": "VIX source",
    "vv_src_daily": "Yahoo daily",
    "vv_hint": "Use VIX as **regime** context with VWAP tags in the table below.",
    "vv_bad_sym": "Symbols with errors:",
    "profit_expander": "Profit matrix: CE/PE, BUY/SELL, lot, SL, TP, trailing, reach-profit (planning)",
    "chain_src_label": "Chain source",
    "chain_dhan": "DhanHQ (dhanhq library)",
    "chain_yahoo": "Yahoo (yfinance)",
    "footer_run": "Run: `pip install -r requirements.txt` then `streamlit run app.py`",
    "tab_unified": "Unified live screener",
    "unified_sub": "Multi-factor confluence (15m Yahoo)",
    "unified_cap": (
        "**How it works:** one **15m** bar series per **any Yahoo symbol** (Nifty 50 **.NS** stocks, **^NSEI** / **^NSEBANK** indices, or other tickers Yahoo serves intraday for). "
        "**SMC** (S/D, FVG, BOS, sweep, volume impulse) must read **BUY** or **SELL**. "
        "Then **all four** checks must agree: **VWAP** (above / below), **prior IST-day pivot P** (above / below), "
        "**Fib** swing mid (price on bullish vs bearish side of the swing midpoint), **volume** (last bar vs 20-bar mean ≥ 1.0×). "
        "If everything aligns → **LONG_CALL_SHORT_PUT** (bull) or **LONG_PUT_SHORT_CALL** (bear). Otherwise **NO_TRADE** or **WATCH** (4/5 hits). "
        "**Index futures** contracts are best on **Dhan**; Yahoo is often **cash/index or equity** only — paste symbols you know have 15m data. "
        "**Instant BUY/SELL here** = **green banners + optional paper journal** on full match — **not** silent live broker orders (use **F&O** tab to place real trades manually). "
        "**Option chains** are not bulk-fetched — open **F&O** for strikes on the same underlying."
    ),
    "unified_syms": "Symbols (one Yahoo ticker per line)",
    "unified_max": "Max symbols (from top of list)",
    "unified_delay": "Delay between symbols (seconds)",
    "unified_run": "Run unified screener",
    "unified_prog": "Unified scan…",
    "unified_auto_cb": "Auto-refresh this scan (in-tab, Streamlit fragment)",
    "unified_auto_sec": "Seconds between automatic scans",
    "unified_auto_note": "Headless scheduling: run `python run_unified_headless.py --help` from the project folder (Task Scheduler / cron).",
    "unified_fragment_missing": "Upgrade Streamlit to **>=1.33** for auto-refresh, or use the headless script instead.",
    "unified_preset_n50": "Fill list: Nifty 50 (.NS)",
    "unified_preset_idx_n50": "Fill: indices + Nifty 50",
    "unified_preset_idx": "Fill: indices only",
    "unified_preset_cap": "Presets for **stocks + indices**; add futures-style tickers only if Yahoo returns 15m bars for them.",
    "unified_auto_paper_cb": "On full match: write paper journal immediately (deduped)",
    "unified_auto_paper_help": "Each **LONG_CALL_SHORT_PUT** / **LONG_PUT_SHORT_CALL** row can append to `paper_journal.jsonl` as soon as a scan finishes (manual or auto-refresh).",
    "unified_dedupe_min": "Journal dedupe window (minutes; 0 = log on every scan)",
    "trail_smc_exp": "Trail SMC engine (range filter + supply/demand touches — vendored)",
    "trail_smc_sym": "Yahoo symbol",
    "trail_smc_tf": "Chart interval for Trail run (Yahoo intraday)",
    "trail_smc_go": "Run Trail SMC on this symbol",
    "trail_smc_note": "Separate from the 15m scan above: uses **Trail** `run_smc_supply_demand_fvg_30s` on the fetched OHLCV series.",
    "trail_yahoo_ctx_label": "Yahoo symbol for Trail chain score (VWAP / EMA / RSI context)",
    "trail_yahoo_ctx_help": "Match your option **underlying** (e.g. **^NSEI** with Dhan Nifty, **RELIANCE.NS** for Reliance options).",
    "trail_opt_exp": "Trail option-chain score (ATM regime)",
    "trail_opt_miss": "Trail chain modules unavailable — add `nifty_option_chain_logic.py` next to `app.py`.",
    "trail_opt_ctx": "Could not load Yahoo context for Trail score — check the Yahoo context symbol.",
    "trail_opt_err": "Trail score error",
}


def ui_t(key: str) -> str:
    return UI_LABELS.get(key, key)




# Nifty 50 — NSE symbols (snapshot; index membership can change — verify on NSE if needed)
NIFTY50_NSE: tuple[str, ...] = (
    "ADANIENT",
    "ADANIPORTS",
    "APOLLOHOSP",
    "ASIANPAINT",
    "AXISBANK",
    "BAJAJ-AUTO",
    "BAJFINANCE",
    "BAJAJFINSV",
    "BEL",
    "BHARTIARTL",
    "CIPLA",
    "COALINDIA",
    "DRREDDY",
    "EICHERMOT",
    "ETERNAL",
    "GRASIM",
    "HCLTECH",
    "HDFCBANK",
    "HDFCLIFE",
    "HINDALCO",
    "HINDUNILVR",
    "ICICIBANK",
    "INDIGO",
    "INFY",
    "ITC",
    "JIOFIN",
    "JSWSTEEL",
    "KOTAKBANK",
    "LT",
    "M&M",
    "MARUTI",
    "MAXHEALTH",
    "NESTLEIND",
    "NTPC",
    "ONGC",
    "POWERGRID",
    "RELIANCE",
    "SBILIFE",
    "SHRIRAMFIN",
    "SBIN",
    "SUNPHARMA",
    "TCS",
    "TATACONSUM",
    "TMPV",
    "TATASTEEL",
    "TECHM",
    "TITAN",
    "TRENT",
    "ULTRACEMCO",
    "WIPRO",
)

NIFTY50_YAHOO: list[str] = [f"{s}.NS" for s in NIFTY50_NSE]


# --- NSE session (IST) ---


def nse_session_timing() -> str:
    if ZoneInfo is None:
        return "Use NSE cash 9:15-15:30 IST for the cleanest chain reads."
    now = datetime.now(ZoneInfo("Asia/Kolkata"))
    if now.weekday() >= 5:
        return "Weekend: NSE closed - chain marks stale until next session."
    h = now.hour + now.minute / 60.0
    if h < 9.0:
        return "Before 9:00 IST: wait for pre-open / cash open."
    if h < 9.25:
        return "Pre-open 9:00-9:15 IST: indicative only."
    if h < 10.0:
        return "Open 9:15-10:00 IST: high volume; good for flow, watch spikes."
    if h < 14.5:
        return "Mid 10:00-14:30 IST: tighter spreads; solid for IV vs peers."
    if h <= 15.5:
        return "Last hour 14:30-15:30 IST: positioning into close."
    return "After close: illiquid - refresh next RTH."


# --- Chain metrics & scoring (merged from former signals.py) ---


def _num(s: pd.Series) -> pd.Series:
    return pd.to_numeric(s, errors="coerce")


def _median_iv(df: pd.DataFrame) -> float | None:
    if df.empty or "impliedVolatility" not in df.columns:
        return None
    v = _num(df["impliedVolatility"]).dropna()
    v = v[v > 0]
    if v.empty:
        return None
    return float(v.median())


def _nearest_strike(strikes: pd.Series, spot: float) -> float | None:
    if strikes.empty or spot <= 0:
        return None
    u = strikes.unique()
    if len(u) == 0:
        return None
    return float(min(u, key=lambda x: abs(float(x) - spot)))


def _atm_iv_for_side(side_df: pd.DataFrame, spot: float) -> float | None:
    if side_df.empty or spot <= 0 or "strike" not in side_df.columns:
        return None
    k = _nearest_strike(_num(side_df["strike"]), spot)
    if k is None:
        return None
    sub = side_df[_num(side_df["strike"]) == k]
    if sub.empty:
        sub = side_df.iloc[(side_df["strike"].astype(float) - k).abs().argsort()[:3]]
    return _median_iv(sub)


@dataclass
class ChainMetrics:
    spot: float | None
    median_iv: float | None
    atm_call_iv: float | None
    atm_put_iv: float | None
    call_volume: int
    put_volume: int
    flow_ratio: float
    otm_put_iv: float | None
    otm_call_iv: float | None
    skew_put_minus_call: float | None


def compute_chain_metrics(full: pd.DataFrame, spot: float | None) -> ChainMetrics:
    if full.empty:
        return ChainMetrics(None, None, None, None, 0, 0, 1.0, None, None, None)
    df = full.copy()
    df["volume"] = _num(df.get("volume", 0)).fillna(0).astype(int)
    df["strike"] = _num(df.get("strike", 0))
    if "right" in df.columns:
        is_c = df["right"] == "C"
    elif "type" in df.columns:
        is_c = df["type"].astype(str).str.lower().str.startswith("call")
    else:
        is_c = pd.Series(False, index=df.index)
    calls = df[is_c.fillna(False)]
    puts = df[~is_c.fillna(False)]
    cv = int(calls["volume"].sum()) if not calls.empty else 0
    pv = int(puts["volume"].sum()) if not puts.empty else 0
    fr = cv / max(pv, 1)
    med = _median_iv(df)
    sp = float(spot) if spot is not None and spot > 0 else None
    atm_c = _atm_iv_for_side(calls, sp) if sp else None
    atm_p = _atm_iv_for_side(puts, sp) if sp else None
    otm_p = _median_iv(puts[puts["strike"] < sp * 0.98]) if sp else None
    otm_c = _median_iv(calls[calls["strike"] > sp * 1.02]) if sp else None
    sk = (otm_p - otm_c) if (otm_p is not None and otm_c is not None) else None
    return ChainMetrics(sp, med, atm_c, atm_p, cv, pv, fr, otm_p, otm_c, sk)


def _score_buy_call(m: ChainMetrics) -> float:
    s = 0.0
    if m.median_iv is None:
        return 0.0
    if m.atm_call_iv is not None:
        if m.atm_call_iv < m.median_iv * 1.05:
            s += 0.45
        elif m.atm_call_iv > m.median_iv * 1.18:
            s -= 0.55
    if m.flow_ratio > 1.12:
        s += 0.25
    elif m.flow_ratio < 0.72:
        s -= 0.2
    if m.skew_put_minus_call is not None and m.skew_put_minus_call > 0.04:
        s -= 0.1
    return max(-1.0, min(1.0, s))


def _score_sell_call(m: ChainMetrics) -> float:
    s = 0.0
    if m.median_iv is None:
        return 0.0
    if m.atm_call_iv is not None:
        if m.atm_call_iv > m.median_iv * 1.1:
            s += 0.5
        elif m.atm_call_iv < m.median_iv * 0.92:
            s -= 0.45
    if m.flow_ratio < 0.85:
        s += 0.15
    return max(-1.0, min(1.0, s))


def _score_buy_put(m: ChainMetrics) -> float:
    s = 0.0
    if m.median_iv is None:
        return 0.0
    if m.atm_put_iv is not None:
        if m.atm_put_iv < m.median_iv * 1.08:
            s += 0.35
        elif m.atm_put_iv > m.median_iv * 1.22:
            s -= 0.4
    if m.flow_ratio < 0.88:
        s += 0.35
    elif m.flow_ratio > 1.25:
        s -= 0.2
    if m.skew_put_minus_call is not None and m.skew_put_minus_call > 0.05:
        s += 0.15
    return max(-1.0, min(1.0, s))


def _score_sell_put(m: ChainMetrics) -> float:
    s = 0.0
    if m.median_iv is None:
        return 0.0
    if m.atm_put_iv is not None:
        if m.median_iv * 1.06 < m.atm_put_iv < m.median_iv * 1.32:
            s += 0.45
        elif m.atm_put_iv >= m.median_iv * 1.35:
            s -= 0.35
        elif m.atm_put_iv < m.median_iv * 0.95:
            s -= 0.35
    if m.flow_ratio > 1.15:
        s += 0.1
    return max(-1.0, min(1.0, s))


def _label(score: float) -> str:
    if score >= 0.38:
        return "more favorable (heuristic)"
    if score <= -0.38:
        return "less favorable (heuristic)"
    return "neutral / mixed"


def build_playbook_table(m: ChainMetrics) -> list[dict[str, Any]]:
    return [
        {
            "Position": "Buy CE (long call)",
            "Versus this chain": _label(_score_buy_call(m)),
            "Logic": "Softer ATM call IV vs median + call volume not weak vs puts.",
        },
        {
            "Position": "Sell CE (short call)",
            "Versus this chain": _label(_score_sell_call(m)),
            "Logic": "Richer call IV vs median; premium-selling context (naked short = high risk).",
        },
        {
            "Position": "Buy PE (long put)",
            "Versus this chain": _label(_score_buy_put(m)),
            "Logic": "Put flow + skew; very rich put IV = expensive hedge / late chase risk.",
        },
        {
            "Position": "Sell PE (short put)",
            "Versus this chain": _label(_score_sell_put(m)),
            "Logic": "Elevated but not blow-off put IV often matches income-seller talk; extremes unfavorable.",
        },
    ]


def _format_metrics_line(m: ChainMetrics) -> str:
    parts = []
    if m.spot:
        parts.append(f"Spot ~ {m.spot:.2f} INR")
    if m.median_iv is not None:
        parts.append(f"chain median IV ~ {m.median_iv * 100:.1f}%")
    if m.atm_call_iv is not None:
        parts.append(f"ATM-ish CE IV ~ {m.atm_call_iv * 100:.1f}%")
    if m.atm_put_iv is not None:
        parts.append(f"ATM-ish PE IV ~ {m.atm_put_iv * 100:.1f}%")
    parts.append(f"CE/PE volume ratio ~ {m.flow_ratio:.2f}")
    if m.skew_put_minus_call is not None:
        parts.append(f"OTM skew (put IV - call IV) ~ {m.skew_put_minus_call * 100:.1f} vol pts")
    return " | ".join(parts) if parts else "Not enough IV/spot on this chain for skew read."


def compute_option_playbook(full: pd.DataFrame, spot: float | None) -> dict[str, Any]:
    m = compute_chain_metrics(full, spot)
    return {
        "metrics": m,
        "session": nse_session_timing(),
        "metrics_line": _format_metrics_line(m),
        "table": build_playbook_table(m),
    }


def _index_chain_window_around_atm(calls: pd.DataFrame, puts: pd.DataFrame, spot: float | None, wing: int = 5) -> pd.DataFrame:
    """
    Build CE/PE rows around ATM: ITM `wing` + OTM `wing` (+ ATM if available).
    Output contains one row per strike with CE/PE metrics side-by-side.
    """
    if calls.empty and puts.empty:
        return pd.DataFrame()
    c = calls.copy()
    p = puts.copy()
    c["strike"] = pd.to_numeric(c.get("strike"), errors="coerce")
    p["strike"] = pd.to_numeric(p.get("strike"), errors="coerce")
    c = c.dropna(subset=["strike"])
    p = p.dropna(subset=["strike"])
    all_strikes = pd.concat([c["strike"], p["strike"]], ignore_index=True).dropna().sort_values().unique().tolist()
    if not all_strikes:
        return pd.DataFrame()
    sp = float(spot) if spot is not None and float(spot) > 0 else float(np.median(all_strikes))
    atm = float(min(all_strikes, key=lambda x: abs(float(x) - sp)))
    idx = int(min(range(len(all_strikes)), key=lambda i: abs(float(all_strikes[i]) - sp)))
    lo = max(0, idx - int(wing))
    hi = min(len(all_strikes), idx + int(wing) + 1)
    picks = [float(x) for x in all_strikes[lo:hi]]

    csub = c[c["strike"].isin(picks)].copy()
    psub = p[p["strike"].isin(picks)].copy()
    keep = ["strike", "contractSymbol", "lastPrice", "bid", "ask", "volume", "openInterest", "impliedVolatility", "dhan_delta", "dhan_gamma", "dhan_theta", "dhan_vega"]
    csub = csub[[k for k in keep if k in csub.columns]].copy()
    psub = psub[[k for k in keep if k in psub.columns]].copy()
    csub = csub.rename(columns={k: f"CE_{k}" for k in csub.columns if k != "strike"})
    psub = psub.rename(columns={k: f"PE_{k}" for k in psub.columns if k != "strike"})
    out = pd.merge(pd.DataFrame({"strike": picks}), csub, on="strike", how="left")
    out = pd.merge(out, psub, on="strike", how="left")
    out["spot_ref"] = sp
    out["atm_strike"] = atm
    out["is_ATM"] = (out["strike"] == atm)
    out["moneyness_label"] = np.where(out["strike"] < atm, "ITM band", np.where(out["strike"] > atm, "OTM band", "ATM"))
    return out.sort_values("strike").reset_index(drop=True)


def _index_pressure_summary(win: pd.DataFrame) -> dict[str, Any]:
    if win.empty:
        return {
            "bias": "HOLD",
            "call_score": 0.0,
            "put_score": 0.0,
            "reason": "No window rows.",
        }

    def _sum(col: str) -> float:
        return float(pd.to_numeric(win.get(col), errors="coerce").fillna(0).sum())

    ce_vol = _sum("CE_volume")
    pe_vol = _sum("PE_volume")
    ce_oi = _sum("CE_openInterest")
    pe_oi = _sum("PE_openInterest")
    ce_abs_delta = float(pd.to_numeric(win.get("CE_dhan_delta"), errors="coerce").abs().fillna(0).mean())
    pe_abs_delta = float(pd.to_numeric(win.get("PE_dhan_delta"), errors="coerce").abs().fillna(0).mean())
    ce_abs_gamma = float(pd.to_numeric(win.get("CE_dhan_gamma"), errors="coerce").abs().fillna(0).mean())
    pe_abs_gamma = float(pd.to_numeric(win.get("PE_dhan_gamma"), errors="coerce").abs().fillna(0).mean())

    vol_total = max(ce_vol + pe_vol, 1.0)
    oi_total = max(ce_oi + pe_oi, 1.0)
    call_score = (ce_vol / vol_total) * 0.45 + (ce_oi / oi_total) * 0.35 + min(ce_abs_delta + ce_abs_gamma, 1.0) * 0.20
    put_score = (pe_vol / vol_total) * 0.45 + (pe_oi / oi_total) * 0.35 + min(pe_abs_delta + pe_abs_gamma, 1.0) * 0.20
    diff = call_score - put_score
    if diff > 0.08:
        bias = "BULLISH_CALL_PRESSURE"
    elif diff < -0.08:
        bias = "BEARISH_PUT_PRESSURE"
    else:
        bias = "NEUTRAL_MIXED"
    reason = (
        f"CE(vol={ce_vol:,.0f}, OI={ce_oi:,.0f}, |delta|+|gamma|~{ce_abs_delta + ce_abs_gamma:.2f}) vs "
        f"PE(vol={pe_vol:,.0f}, OI={pe_oi:,.0f}, |delta|+|gamma|~{pe_abs_delta + pe_abs_gamma:.2f})."
    )
    return {
        "bias": bias,
        "call_score": float(call_score),
        "put_score": float(put_score),
        "reason": reason,
        "diff": float(diff),
    }


def compute_auto_nse_ce_pe(m: ChainMetrics) -> dict[str, Any]:
    """
    Single automatic read per side: BUY / SELL / HOLD for CE and PE from the same scores.
    Threshold: need clear margin between buy-score and sell-score.
    """
    bce, sce = _score_buy_call(m), _score_sell_call(m)
    bpe, spe = _score_buy_put(m), _score_sell_put(m)
    thr = 0.12

    def pick(buy: float, sell: float, tag: str) -> dict[str, Any]:
        diff_buy = buy - sell
        diff_sell = sell - buy
        if diff_buy > thr:
            return {
                "action": "BUY",
                "tag": tag,
                "en": f"AUTO: BUY {tag}",
                "why": f"Buy-score beats sell-score by {diff_buy:.2f} (IV/flow/skew mix).",
                "buy": buy,
                "sell": sell,
            }
        if diff_sell > thr:
            return {
                "action": "SELL",
                "tag": tag,
                "en": f"AUTO: SELL {tag} (write premium)",
                "why": f"Sell-score beats buy-score by {diff_sell:.2f} (richer IV vs peers / flow).",
                "buy": buy,
                "sell": sell,
            }
        return {
            "action": "HOLD",
            "tag": tag,
            "en": f"AUTO: HOLD {tag} (no clear edge)",
            "why": f"Buy vs sell scores too close (CE buy {buy:.2f} vs sell {sell:.2f}).",
            "buy": buy,
            "sell": sell,
        }

    ce = pick(bce, sce, "CE")
    pe = pick(bpe, spe, "PE")
    return {"CE": ce, "PE": pe, "metrics": m}


def attach_row_playbook_hints(screened: pd.DataFrame, full: pd.DataFrame, spot: float | None) -> pd.DataFrame:
    if screened.empty:
        out = screened.copy()
        out["playbook_hint"] = pd.Series(dtype=object)
        return out
    out = screened.copy()
    if "right" in full.columns:
        med_c = _median_iv(full[full["right"] == "C"])
        med_p = _median_iv(full[full["right"] == "P"])
    elif "type" in full.columns:
        cmask = full["type"].astype(str).str.lower().str.startswith("call")
        med_c = _median_iv(full[cmask])
        med_p = _median_iv(full[~cmask])
    else:
        med_c, med_p = None, None

    hints: list[str] = []
    for _, row in out.iterrows():
        typ = str(row.get("type", "")).lower()
        is_call = row.get("right") == "C" or typ.startswith("call")
        iv = row.get("impliedVolatility")
        ivf = float(iv) if iv is not None and pd.notna(iv) else None
        vol = int(pd.to_numeric(row.get("volume"), errors="coerce") or 0)
        oi = int(pd.to_numeric(row.get("openInterest"), errors="coerce") or 0)
        k = float(row.get("strike") or 0)
        peer_med = med_c if is_call else med_p
        side = "CE" if is_call else "PE"
        parts: list[str] = []
        if ivf is not None and peer_med is not None and peer_med > 0:
            if ivf > peer_med * 1.12:
                parts.append(f"{side} IV rich vs chain peers -> short premium often discussed")
            elif ivf < peer_med * 0.9:
                parts.append(f"{side} IV cheap vs peers -> long / vol buy often discussed")
            else:
                parts.append(f"{side} IV near peer median")
        if oi > 0 and vol > oi * 1.5:
            parts.append("volume >> OI -> flow")
        if spot and spot > 0:
            if is_call and k > spot * 1.02:
                parts.append("OTM CE")
            if (not is_call) and k < spot * 0.98:
                parts.append("OTM PE")
        hints.append(" | ".join(parts) if parts else "no strong peer tag")
    out["playbook_hint"] = hints
    return out


def attach_auto_columns(screened: pd.DataFrame, auto: dict[str, Any]) -> pd.DataFrame:
    if screened.empty:
        x = screened.copy()
        x["AUTO_CE"] = pd.Series(dtype=object)
        x["AUTO_PE"] = pd.Series(dtype=object)
        return x
    out = screened.copy()
    cee = auto["CE"]["en"] + " | " + auto["CE"]["why"]
    pee = auto["PE"]["en"] + " | " + auto["PE"]["why"]
    out["AUTO_CE"] = cee
    out["AUTO_PE"] = pee
    out["NSE_side"] = out["right"].map({"C": "CE", "P": "PE"})
    return out


# --- Black-Scholes & screening ---


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + erf(x / sqrt(2.0)))


def _norm_pdf_bs(x: float) -> float:
    return exp(-0.5 * x * x) / sqrt(2.0 * pi)


def years_to_expiry(expiry_str: str) -> float:
    try:
        y, m, d = (int(p) for p in expiry_str.strip().split("-")[:3])
        exp_d = date(y, m, d)
    except (ValueError, TypeError):
        return 1.0 / 365.0
    days = (exp_d - date.today()).days
    return max(days, 1) / 365.0


def bs_greeks(
    spot: float,
    strike: float,
    t_years: float,
    rate: float,
    div_yield: float,
    iv: float,
    is_call: bool,
) -> tuple[float, float, float, float] | None:
    if spot <= 0 or strike <= 0 or iv <= 0 or t_years <= 0:
        return None
    s = iv * sqrt(t_years)
    if s <= 0:
        return None
    d1 = (log(spot / strike) + (rate - div_yield + 0.5 * iv * iv) * t_years) / s
    d2 = d1 - iv * sqrt(t_years)
    disc_s = exp(-div_yield * t_years)
    disc_k = exp(-rate * t_years)
    pdf1 = _norm_pdf_bs(d1)
    if is_call:
        delta = disc_s * _norm_cdf(d1)
        theta_raw = (
            -spot * pdf1 * iv / (2.0 * sqrt(t_years))
            - rate * strike * disc_k * _norm_cdf(d2)
            + div_yield * spot * disc_s * _norm_cdf(d1)
        )
    else:
        delta = disc_s * (_norm_cdf(d1) - 1.0)
        theta_raw = (
            -spot * pdf1 * iv / (2.0 * sqrt(t_years))
            + rate * strike * disc_k * _norm_cdf(-d2)
            - div_yield * spot * disc_s * _norm_cdf(-d1)
        )
    gamma = disc_s * pdf1 / (spot * iv * sqrt(t_years))
    vega = spot * disc_s * pdf1 * sqrt(t_years) / 100.0
    theta = theta_raw / 365.0
    return float(delta), float(gamma), float(vega), float(theta)


def parse_watchlist_upload(uploaded: Any) -> list[str]:
    if uploaded is None:
        return []
    raw = uploaded.getvalue().decode("utf-8", errors="replace")
    out: list[str] = []
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "," in line:
            line = line.split(",", 1)[0].strip().strip('"').strip("'")
        sym = line.upper()
        if sym:
            out.append(sym)
    seen: set[str] = set()
    deduped: list[str] = []
    for s in out:
        if s not in seen:
            seen.add(s)
            deduped.append(s)
    return deduped


@st.cache_data(ttl=300, show_spinner=False)
def fetch_futures_row(symbol: str) -> dict[str, Any]:
    try:
        t = yf.Ticker(symbol)
        hist = t.history(period="5d", auto_adjust=True)
        if hist.empty:
            return {"symbol": symbol, "error": "no data"}
        last = float(hist["Close"].iloc[-1])
        prev = float(hist["Close"].iloc[-2]) if len(hist) > 1 else last
        chg_pct = (last / prev - 1.0) * 100.0 if prev else 0.0
        vol = int(hist["Volume"].iloc[-1]) if "Volume" in hist.columns else None
        name = getattr(t, "info", None) or {}
        long_name = name.get("longName") or name.get("shortName") or ""
        return {
            "symbol": symbol,
            "name": long_name,
            "last": last,
            "chg_pct": chg_pct,
            "volume": vol,
            "error": None,
        }
    except Exception as e:  # noqa: BLE001
        return {"symbol": symbol, "error": str(e)}


@st.cache_data(ttl=300, show_spinner=False)
def load_option_chain(symbol: str, expiry: str) -> tuple[pd.DataFrame, pd.DataFrame] | None:
    try:
        t = yf.Ticker(symbol.upper().strip())
        chain = t.option_chain(expiry)
        calls = chain.calls.copy()
        puts = chain.puts.copy()
        calls["right"] = "C"
        puts["right"] = "P"
        return calls, puts
    except Exception:
        return None


@st.cache_data(ttl=600, show_spinner=False)
def list_option_expiries(symbol: str) -> tuple[list[str], str | None]:
    try:
        t = yf.Ticker(symbol.upper().strip())
        return list(t.options), None
    except Exception as e:
        return [], str(e)


def parse_option_expiry(expiry_str: str) -> date | None:
    """Parse Yahoo / Dhan / common NSE expiry labels to a calendar date."""
    ts = pd.to_datetime(str(expiry_str).strip(), errors="coerce", dayfirst=True)
    if pd.isna(ts):
        return None
    return ts.date()


def first_day_next_calendar_month(today: date) -> date:
    if today.month == 12:
        return date(today.year + 1, 1, 1)
    return date(today.year, today.month + 1, 1)


def pick_auto_expiry(expiries: list[str], mode: str, today: date | None = None) -> str | None:
    """
    Auto-roll expiries without manual picks.
    - Nearest future: first expiry with date >= today (front contract as time passes).
    - Next calendar month: earliest expiry on/after the 1st of next month; falls back to nearest future.
    """
    today = today or date.today()
    parsed: list[tuple[date, str]] = []
    for e in expiries:
        d = parse_option_expiry(e)
        if d is not None:
            parsed.append((d, e))
    if not parsed:
        return expiries[0] if expiries else None
    future = [(d, e) for d, e in parsed if d >= today]
    if not future:
        return max(parsed, key=lambda x: x[0])[1]
    if mode == "Auto — nearest future":
        return min(future, key=lambda x: x[0])[1]
    if mode == "Auto — first on/after next calendar month":
        b = first_day_next_calendar_month(today)
        nm = [(d, e) for d, e in future if d >= b]
        if nm:
            return min(nm, key=lambda x: x[0])[1]
        return min(future, key=lambda x: x[0])[1]
    return min(future, key=lambda x: x[0])[1]


def nse_symbol_from_yahoo_under(yahoo_sym: str) -> str | None:
    """Map Yahoo underlying to NSE contract-file ticker (best-effort)."""
    u = str(yahoo_sym).upper().strip()
    if u == "^NSEI":
        return "NIFTY"
    if u == "^NSEBANK":
        return "BANKNIFTY"
    if u.endswith(".NS"):
        return u[:-3]
    if u.startswith("^"):
        return None
    return u


@st.cache_data(ttl=21600, show_spinner=False)
def load_nse_fo_lot_map() -> tuple[dict[str, int], str | None]:
    """
    NSE equity/index F&O market lot from latest available **NSE_FO_contract_ddmmyyyy.csv.gz**
    on archives (lots change — refresh is cached ~6h).
    """
    ua = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    for i in range(0, 75):
        d = date.today() - timedelta(days=i)
        tag = d.strftime("%d%m%Y")
        url = f"https://archives.nseindia.com/content/fo/NSE_FO_contract_{tag}.csv.gz"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": ua})
            with urllib.request.urlopen(req, timeout=25) as resp:
                raw = resp.read()
            df = pd.read_csv(BytesIO(gzip.decompress(raw)), low_memory=False)
            if "TckrSymb" not in df.columns or "NewBrdLotQty" not in df.columns:
                continue
            ot = df.get("OptnTp")
            if ot is None:
                continue
            mask = ot.astype(str).str.upper().isin(("CE", "PE"))
            sub = df.loc[mask, ["TckrSymb", "NewBrdLotQty"]].copy()
            sub["TckrSymb"] = sub["TckrSymb"].astype(str).str.strip().str.upper()
            sub["NewBrdLotQty"] = pd.to_numeric(sub["NewBrdLotQty"], errors="coerce").fillna(0).astype(int)
            sub = sub[sub["NewBrdLotQty"] > 0]
            if sub.empty:
                continue
            mp = sub.groupby("TckrSymb", sort=False)["NewBrdLotQty"].first().to_dict()
            return {str(k).upper(): int(v) for k, v in mp.items()}, None
        except (urllib.error.HTTPError, urllib.error.URLError, OSError, ValueError, EOFError):
            continue
    return {}, "NSE contract lot file not reachable — lot column will be blank."


def lot_for_underlying(yahoo_or_nse: str, lot_map: dict[str, int]) -> int | None:
    nse = nse_symbol_from_yahoo_under(yahoo_or_nse)
    if not nse:
        nse = str(yahoo_or_nse).upper().strip()
    return lot_map.get(nse)


DHAN_SCRIP_MASTER_DETAILED_URL = "https://images.dhan.co/api-data/api-scrip-master-detailed.csv"


@st.cache_data(ttl=21600, show_spinner=False)
def load_dhan_scrip_master_detailed_df() -> pd.DataFrame | None:
    """Public Dhan instrument file (same URL as `dhanhq.dhanhq.DETAILED_CSV_URL`). Used for F&O lot sizes."""
    try:
        req = urllib.request.Request(
            DHAN_SCRIP_MASTER_DETAILED_URL,
            headers={"User-Agent": "Mozilla/5.0 (compatible; StockScreener/1.0)"},
        )
        with urllib.request.urlopen(req, timeout=120) as resp:
            raw = resp.read()
        return pd.read_csv(BytesIO(raw), low_memory=False)
    except Exception:
        return None


def dhan_lot_for_security_id(security_id: int) -> int | None:
    """
    Resolve **market lot** from the detailed scrip file: index via SYMBOL_NAME + F&O display prefix;
    single-name equity via FNO `UNDERLYING_SECURITY_ID` match.
    """
    df = load_dhan_scrip_master_detailed_df()
    if df is None or df.empty:
        return None
    sid = int(security_id)
    base = df.loc[df["SECURITY_ID"] == sid]
    if base.empty:
        return None
    pref_i = base.loc[base["SEGMENT"] == "I"]
    if not pref_i.empty:
        sym = str(pref_i.iloc[0].get("SYMBOL_NAME") or "").strip().upper()
        if sym:
            dfo = df.loc[
                (df["SEGMENT"] == "D")
                & (df["OPTION_TYPE"].astype(str).str.upper().isin(("CE", "PE")))
                & (df["DISPLAY_NAME"].astype(str).str.upper().str.startswith(sym + " "))
            ]
            if not dfo.empty:
                v = pd.to_numeric(dfo["LOT_SIZE"], errors="coerce").dropna()
                if not v.empty:
                    return int(v.iloc[0])
    dfo_eq = df.loc[
        (df["SEGMENT"] == "D")
        & (df["OPTION_TYPE"].astype(str).str.upper().isin(("CE", "PE")))
        & (pd.to_numeric(df["UNDERLYING_SECURITY_ID"], errors="coerce") == float(sid))
    ]
    if not dfo_eq.empty:
        v = pd.to_numeric(dfo_eq["LOT_SIZE"], errors="coerce").dropna()
        if not v.empty:
            return int(v.iloc[0])
    return None


def _extract_dhan_ltp_from_feed_data(data: Any) -> float | None:
    keys = ("LTP", "ltp", "last_price", "LastTradePrice", "last_traded_price")
    if data is None:
        return None
    if isinstance(data, dict):
        for k in keys:
            if k in data:
                try:
                    x = float(data[k])
                    if x > 0:
                        return x
                except (TypeError, ValueError):
                    pass
        for v in data.values():
            got = _extract_dhan_ltp_from_feed_data(v)
            if got is not None:
                return got
    if isinstance(data, list):
        for item in data:
            got = _extract_dhan_ltp_from_feed_data(item)
            if got is not None:
                return got
    return None


def dhan_fetch_underlying_ltp(client: Any, segment: str, security_id: int) -> float | None:
    """`dhanhq.dhanhq.ticker_data` → POST /v2/marketfeed/ltp (requires valid access token)."""
    dhan_wait_rate_limit()
    resp = client.ticker_data({str(segment): [int(security_id)]})
    if str(resp.get("status", "")).lower() != "success":
        return None
    return _extract_dhan_ltp_from_feed_data(resp.get("data"))


def dhan_underlying_ltp_cached(client_id: str, access_token: str, segment: str, security_id: int) -> float | None:
    """Short session cache to limit Dhan calls on Streamlit rerenders (~25s per underlying)."""
    if DhanHqClient is None:
        return None
    key_tup = ("dhan_ui_ltp", str(segment), int(security_id))
    now = time.monotonic()
    cache = st.session_state.get("_dhan_ltp_sess")
    if not isinstance(cache, dict):
        cache = {}
        st.session_state["_dhan_ltp_sess"] = cache
    ent = cache.get(key_tup)
    if ent is not None and now - float(ent.get("t", 0)) < 25.0:
        v = ent.get("v")
        try:
            return float(v) if v is not None else None
        except (TypeError, ValueError):
            return None
    v: float | None = None
    try:
        cli = DhanHqClient(str(client_id).strip(), str(access_token).strip())
        v = dhan_fetch_underlying_ltp(cli, segment, security_id)
    except Exception:
        v = None
    cache[key_tup] = {"t": now, "v": v}
    return v


def resolve_chain_lot(
    yahoo_under: str,
    use_dhan_chain: bool,
    dhan_nse_symbol: str,
    lot_map: dict[str, int],
    dhan_underlying_security_id: int | None = None,
) -> int | None:
    """Lot: Dhan scrip-master by security id, else NSE contract CSV by manual NSE symbol, else Yahoo symbol map."""
    if use_dhan_chain and dhan_underlying_security_id is not None:
        dl = dhan_lot_for_security_id(int(dhan_underlying_security_id))
        if dl is not None and dl > 0:
            return dl
    if use_dhan_chain:
        s = str(dhan_nse_symbol or "").strip().upper()
        return lot_map.get(s) if s else None
    return lot_for_underlying(yahoo_under, lot_map)


def screen_options(
    calls: pd.DataFrame,
    puts: pd.DataFrame,
    min_vol: int,
    min_oi: int,
    strike_low: float | None,
    strike_high: float | None,
    spot: float | None,
    moneyness_pct: float | None,
) -> pd.DataFrame:
    df = pd.concat([calls, puts], ignore_index=True)
    if df.empty:
        return df
    for col in ("volume", "openInterest"):
        if col not in df.columns:
            df[col] = 0
    df["volume"] = pd.to_numeric(df["volume"], errors="coerce").fillna(0).astype(int)
    df["openInterest"] = pd.to_numeric(df["openInterest"], errors="coerce").fillna(0).astype(int)
    mask = (df["volume"] >= min_vol) & (df["openInterest"] >= min_oi)
    if strike_low is not None:
        mask &= df["strike"] >= strike_low
    if strike_high is not None:
        mask &= df["strike"] <= strike_high
    if spot is not None and spot > 0 and moneyness_pct is not None and moneyness_pct > 0:
        lo = spot * (1 - moneyness_pct / 100.0)
        hi = spot * (1 + moneyness_pct / 100.0)
        mask &= (df["strike"] >= lo) & (df["strike"] <= hi)
    out = df.loc[mask].copy()
    out["type"] = out["right"].map({"C": "Call (CE)", "P": "Put (PE)"})
    sort_cols = [c for c in ("volume", "openInterest", "impliedVolatility") if c in out.columns]
    if sort_cols:
        out = out.sort_values(sort_cols[0], ascending=False)
    return out


def chain_volume_baseline(full: pd.DataFrame) -> dict[str, float]:
    if full.empty or "volume" not in full.columns:
        return {"median_vol": 0.0, "p90_vol": 0.0}
    v = pd.to_numeric(full["volume"], errors="coerce").fillna(0)
    pos = v[v > 0]
    if pos.empty:
        return {"median_vol": 0.0, "p90_vol": 0.0}
    return {"median_vol": float(pos.median()), "p90_vol": float(pos.quantile(0.9))}


def annotate_unusual(
    df: pd.DataFrame,
    median_vol: float,
    p90_vol: float,
    vol_oi_min: float,
    vol_vs_median_mult: float,
    use_p90: bool,
) -> pd.DataFrame:
    out = df.copy()
    vol = pd.to_numeric(out.get("volume"), errors="coerce").fillna(0)
    oi = pd.to_numeric(out.get("openInterest"), errors="coerce").fillna(0)
    oi_safe = oi.clip(lower=1)
    out["vol_oi_ratio"] = (vol / oi_safe).astype(float)
    parts: list[pd.Series] = []
    if vol_oi_min > 0:
        parts.append(out["vol_oi_ratio"] >= float(vol_oi_min))
    if vol_vs_median_mult > 0 and median_vol > 0:
        parts.append(vol >= float(median_vol) * float(vol_vs_median_mult))
    if use_p90 and p90_vol > 0:
        parts.append(vol >= float(p90_vol))
    if not parts:
        out["unusual"] = False
    else:
        mask = parts[0]
        for p in parts[1:]:
            mask = mask | p
        out["unusual"] = mask
    return out


def _add_bs_fixed(
    df: pd.DataFrame,
    spot: float | None,
    expiry_str: str,
    rate: float,
    div_yield: float,
) -> pd.DataFrame:
    if spot is None or spot <= 0:
        return df
    t = years_to_expiry(expiry_str)
    rd, rg, rv, rt = [], [], [], []
    for _, row in df.iterrows():
        iv = row.get("impliedVolatility")
        iv_f = float(iv) if iv is not None and pd.notna(iv) else None
        k = float(row["strike"])
        typ = str(row.get("type", "")).lower()
        is_call = row.get("right") == "C" or typ.startswith("call")
        if iv_f is None or iv_f <= 0:
            rd.append(None)
            rg.append(None)
            rv.append(None)
            rt.append(None)
            continue
        g = bs_greeks(spot, k, t, rate, div_yield, iv_f, is_call)
        if g is None:
            rd.append(None)
            rg.append(None)
            rv.append(None)
            rt.append(None)
        else:
            d, ga, v, th = g
            rd.append(d)
            rg.append(ga)
            rv.append(v)
            rt.append(th)
    out = df.copy()
    out["bs_delta"] = rd
    out["bs_gamma"] = rg
    out["bs_vega"] = rv
    out["bs_theta"] = rt
    return out


def add_bs_columns(
    df: pd.DataFrame,
    spot: float | None,
    expiry_str: str,
    rate: float,
    div_yield: float,
) -> pd.DataFrame:
    return _add_bs_fixed(df, spot, expiry_str, rate, div_yield)


@st.cache_data(ttl=120, show_spinner=False)
def last_close_equity(symbol: str) -> float | None:
    try:
        t = yf.Ticker(symbol.upper().strip())
        hist = t.history(period="5d", auto_adjust=True)
        if hist.empty:
            return None
        return float(hist["Close"].iloc[-1])
    except Exception:
        return None


# --- DhanHQ (Dhan) option chain --- https://dhanhq.co/docs/v2/option-chain

DHAN_CHAIN_MIN_GAP = 3.1


def resolve_dhan_credentials(client_id_ui: str, access_token_ui: str) -> tuple[str | None, str | None]:
    """
    Load Dhan **client id** + **access token** for all `dhanhq` data calls.
    Precedence: non-empty **sidebar fields** override **`.streamlit/secrets.toml`**, then **`DHAN_*` env**.
    """
    cid = ""
    tok = ""
    try:
        cid = str(st.secrets.get("DHAN_CLIENT_ID", "")).strip()  # type: ignore[attr-defined]
        tok = str(st.secrets.get("DHAN_ACCESS_TOKEN", "")).strip()  # type: ignore[attr-defined]
    except Exception:
        pass
    cid = cid or (os.environ.get("DHAN_CLIENT_ID") or "").strip()
    tok = tok or (os.environ.get("DHAN_ACCESS_TOKEN") or "").strip()
    ui_c = (client_id_ui or "").strip()
    ui_t = (access_token_ui or "").strip()
    cid = ui_c or cid
    tok = ui_t or tok
    if cid and tok:
        return cid, tok
    return None, None


def dhan_credential_source_hint(client_id_ui: str, access_token_ui: str) -> str:
    """Short label for UI: where keys came from (never prints secrets)."""
    cid, tok = resolve_dhan_credentials(client_id_ui, access_token_ui)
    if not cid or not tok:
        return "Not loaded — copy `secrets.toml.example` → `.streamlit/secrets.toml`, or set `DHAN_CLIENT_ID` / `DHAN_ACCESS_TOKEN`, or use the form."
    ui_c = (client_id_ui or "").strip()
    ui_t = (access_token_ui or "").strip()
    if ui_c or ui_t:
        return "Using **sidebar** values (any filled field overrides secrets/env)."
    has_s = False
    try:
        has_s = bool(st.secrets.get("DHAN_CLIENT_ID")) and bool(st.secrets.get("DHAN_ACCESS_TOKEN"))  # type: ignore[attr-defined]
    except Exception:
        pass
    has_e = bool((os.environ.get("DHAN_CLIENT_ID") or "").strip()) and bool((os.environ.get("DHAN_ACCESS_TOKEN") or "").strip())
    if has_s:
        return "Using **`.streamlit/secrets.toml`** (`DHAN_CLIENT_ID`, `DHAN_ACCESS_TOKEN`). All Dhan data calls go through **dhanhq**."
    if has_e:
        return "Using **`DHAN_CLIENT_ID` / `DHAN_ACCESS_TOKEN` environment variables**. All Dhan data calls go through **dhanhq**."
    return "Credentials resolved (mixed sources). Dhan data uses **dhanhq**."


def dhan_wait_rate_limit() -> None:
    if "dhan_last_api_ts" not in st.session_state:
        st.session_state.dhan_last_api_ts = 0.0
    elapsed = time.monotonic() - float(st.session_state.dhan_last_api_ts)
    if elapsed < DHAN_CHAIN_MIN_GAP:
        time.sleep(DHAN_CHAIN_MIN_GAP - elapsed)
    st.session_state.dhan_last_api_ts = time.monotonic()


def dhan_place_order_live(
    client_id: str,
    access_token: str,
    *,
    security_id: str | int,
    exchange_segment: str,
    transaction_type: str,
    quantity: int,
    order_type: str,
    product_type: str,
    price: float,
    trigger_price: float = 0.0,
) -> dict[str, Any]:
    """Thin wrapper around `dhanhq.dhanhq.place_order` (real orders — caller must validate inputs)."""
    if DhanHqClient is None:
        return {"status": "failure", "remarks": "dhanhq package not installed", "data": ""}
    dhan_wait_rate_limit()
    cli = DhanHqClient(str(client_id).strip(), str(access_token).strip())
    return cli.place_order(
        str(security_id).strip(),
        str(exchange_segment).strip(),
        str(transaction_type).strip(),
        int(quantity),
        str(order_type).strip(),
        str(product_type).strip(),
        float(price),
        trigger_price=float(trigger_price),
    )


def dhan_parse_expiry_list(resp: dict[str, Any]) -> tuple[list[str], str | None]:
    if str(resp.get("status", "")).lower() != "success":
        rmk = resp.get("remarks")
        data = resp.get("data")
        if isinstance(data, dict):
            dd = data.get("data")
            if isinstance(dd, dict) and dd:
                # Dhan sometimes returns {"806":"Data APIs not Subscribed"} in failed payload.
                _msg = "; ".join(str(v) for v in dd.values() if v)
                if _msg:
                    return [], f"Dhan expiry_list failed: {_msg}"
            if str(data.get("status", "")).lower() == "failed":
                return [], f"Dhan expiry_list failed: {data}"
        return [], str(rmk or data or "Dhan expiry_list failed")
    root = resp.get("data")
    if isinstance(root, list):
        return [str(x) for x in root], None
    if isinstance(root, dict):
        inner = root.get("data")
        if isinstance(inner, list):
            return [str(x) for x in inner], None
    return [], "Unexpected Dhan expiry_list response shape"


def dhan_try_expiry_list_auto_segments(cli: Any, security_id: int, segment_pick: str) -> tuple[list[str], str, str | None]:
    """Try one segment or auto-try common segments; return (expiries, resolved_segment, error)."""
    seg_pick = str(segment_pick).strip().upper()
    segs = [seg_pick] if seg_pick != "AUTO_ALL" else ["IDX_I", "NSE_EQ", "NSE_FNO", "BSE_EQ"]
    last_err: str | None = None
    for seg in segs:
        try:
            dhan_wait_rate_limit()
            exr = cli.expiry_list(int(security_id), str(seg))
            exp_list, ex_err = dhan_parse_expiry_list(exr)
        except Exception as e:  # noqa: BLE001
            last_err = str(e)
            continue
        if not ex_err and exp_list:
            return exp_list, seg, None
        if ex_err:
            last_err = ex_err
    return [], (segs[0] if segs else seg_pick), last_err or "No expiries found."


def dhan_try_option_chain_auto_segments(
    cli: Any, security_id: int, segment_pick: str, expiry: str
) -> tuple[pd.DataFrame, pd.DataFrame, float | None, str, str | None]:
    """Try one segment or auto-try common segments; return (calls, puts, spot, resolved_segment, error)."""
    seg_pick = str(segment_pick).strip().upper()
    segs = [seg_pick] if seg_pick != "AUTO_ALL" else ["IDX_I", "NSE_EQ", "NSE_FNO", "BSE_EQ"]
    last_err: str | None = None
    for seg in segs:
        try:
            dhan_wait_rate_limit()
            raw = cli.option_chain(int(security_id), str(seg), str(expiry))
            calls, puts, spot_dhan, chain_err = dhan_option_chain_to_frames(raw)
        except Exception as e:  # noqa: BLE001
            last_err = str(e)
            continue
        if chain_err:
            last_err = chain_err
            continue
        if not calls.empty or not puts.empty:
            return calls, puts, spot_dhan, seg, None
        last_err = "No CE/PE rows on this segment."
    return pd.DataFrame(), pd.DataFrame(), None, (segs[0] if segs else seg_pick), last_err or "No chain rows found."


def _dhan_inner_chain_payload(http_body: Any) -> dict[str, Any]:
    if not isinstance(http_body, dict):
        return {}
    d = http_body.get("data")
    if isinstance(d, dict) and ("oc" in d or "last_price" in d):
        return d
    if "oc" in http_body or "last_price" in http_body:
        return http_body
    return {}


def normalize_dhan_iv(iv: Any) -> float | None:
    if iv is None or (isinstance(iv, float) and pd.isna(iv)):
        return None
    try:
        x = float(iv)
    except (TypeError, ValueError):
        return None
    if x <= 0:
        return None
    if x > 1.5:
        return x / 100.0
    return x


def dhan_leg_row(strike: float, leg: dict[str, Any], right: str) -> dict[str, Any]:
    g = leg.get("greeks") or {}
    iv = normalize_dhan_iv(leg.get("implied_volatility"))
    return {
        "contractSymbol": str(leg.get("security_id", "")),
        "strike": float(strike),
        "lastPrice": leg.get("last_price"),
        "bid": leg.get("top_bid_price"),
        "ask": leg.get("top_ask_price"),
        "change": None,
        "percentChange": None,
        "volume": int(leg.get("volume") or 0),
        "openInterest": int(leg.get("oi") or 0),
        "impliedVolatility": iv,
        "right": right,
        "dhan_delta": g.get("delta"),
        "dhan_gamma": g.get("gamma"),
        "dhan_theta": g.get("theta"),
        "dhan_vega": g.get("vega"),
    }


def dhan_option_chain_to_frames(resp: dict[str, Any]) -> tuple[pd.DataFrame, pd.DataFrame, float | None, str | None]:
    if str(resp.get("status", "")).lower() != "success":
        return pd.DataFrame(), pd.DataFrame(), None, str(resp.get("remarks") or "Dhan option_chain HTTP/API failure")
    http_body = resp.get("data")
    inner = _dhan_inner_chain_payload(http_body)
    oc = inner.get("oc")
    if not isinstance(oc, dict):
        return pd.DataFrame(), pd.DataFrame(), None, "No option chain (oc) in Dhan response — check security id & segment."
    lp = inner.get("last_price")
    try:
        spot = float(lp) if lp is not None else None
    except (TypeError, ValueError):
        spot = None
    rows_c: list[dict[str, Any]] = []
    rows_p: list[dict[str, Any]] = []
    for strike_key, legs in oc.items():
        if not isinstance(legs, dict):
            continue
        try:
            strike = float(strike_key)
        except (TypeError, ValueError):
            continue
        ce = legs.get("ce") or legs.get("CE")
        pe = legs.get("pe") or legs.get("PE")
        if isinstance(ce, dict):
            rows_c.append(dhan_leg_row(strike, ce, "C"))
        if isinstance(pe, dict):
            rows_p.append(dhan_leg_row(strike, pe, "P"))
    return pd.DataFrame(rows_c), pd.DataFrame(rows_p), spot, None


# --- India VIX (read-through) + IST session VWAP (multi-symbol engine helpers) ---


@st.cache_data(ttl=120, show_spinner=False)
def fetch_india_vix_snapshot() -> dict[str, Any]:
    """Latest **India VIX** level from Yahoo `^INDIAVIX` (exchange publishes the index; this is not a re-calculation)."""
    out: dict[str, Any] = {"ticker": INDIA_VIX_YAHOO, "last": None, "chg_1d_pct": None, "error": None}
    try:
        t = yf.Ticker(INDIA_VIX_YAHOO)
        h = t.history(period="30d", interval="1d", auto_adjust=False)
        if h is None or h.empty or "Close" not in h.columns:
            out["error"] = "no India VIX history"
            return out
        cl = pd.to_numeric(h["Close"], errors="coerce").dropna()
        if cl.empty:
            out["error"] = "no India VIX closes"
            return out
        last = float(cl.iloc[-1])
        out["last"] = last
        if len(cl) >= 2:
            prev = float(cl.iloc[-2])
            if prev:
                out["chg_1d_pct"] = (last / prev - 1.0) * 100.0
    except Exception as e:  # noqa: BLE001
        out["error"] = str(e)
    return out


def add_ist_session_vwap(ohlcv: pd.DataFrame) -> pd.DataFrame:
    """
    Session-anchored **VWAP** per **IST calendar day**: sum(typical_price × volume) / sum(volume).
    If Yahoo returns **zero volume** (common on index intraday), falls back to **cumulative mean typical price**
    (equal weight per bar — not exchange VWAP, but stable for dashboards).
    """
    if ohlcv.empty:
        return ohlcv
    d = ohlcv.copy()
    orig_index = pd.to_datetime(d.index)
    d.columns = [str(c).lower() for c in d.columns]
    need = ("high", "low", "close", "volume")
    if not all(c in d.columns for c in need):
        return pd.DataFrame()
    idx = orig_index
    if idx.tz is None:
        idx = idx.tz_localize("UTC")
    idx_ist = idx.tz_convert("Asia/Kolkata")
    d = d.set_index(idx_ist)
    for c in need:
        d[c] = pd.to_numeric(d[c], errors="coerce")
    d = d.dropna(subset=["high", "low", "close"]).copy()
    d["volume"] = d["volume"].fillna(0.0).astype(float)
    typ = (d["high"] + d["low"] + d["close"]) / 3.0
    d["_day"] = d.index.date
    chunks: list[pd.DataFrame] = []
    for _, g in d.groupby("_day"):
        g = g.sort_index()
        tp = typ.loc[g.index]
        vol = g["volume"]
        if float(vol.sum()) > 1e-12:
            pv = (tp * vol).cumsum()
            cv = vol.cumsum().replace(0.0, np.nan)
            vwap_s = pv / cv
        else:
            vwap_s = tp.expanding().mean()
        gc = g.copy()
        gc["vwap"] = vwap_s.values
        chunks.append(gc.drop(columns=["_day"], errors="ignore"))
    return pd.concat(chunks).sort_index()


@st.cache_data(ttl=120, show_spinner=False)
def fetch_yahoo_intraday(symbol: str, interval: str, period: str) -> pd.DataFrame:
    sym = str(symbol).upper().strip()
    try:
        t = yf.Ticker(sym)
        df = t.history(period=period, interval=interval, auto_adjust=False)
        return df if df is not None else pd.DataFrame()
    except Exception:
        return pd.DataFrame()


def _ohlcv_lower_columns(df: pd.DataFrame) -> pd.DataFrame:
    d = df.copy()
    d.columns = [str(c).lower() for c in d.columns]
    return d


def _trail_rsi_wilder_last(close: pd.Series, length: int = 14) -> float:
    if close.empty or len(close) < length + 1:
        return 50.0
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)
    alpha = 1.0 / float(length)
    ag = gain.ewm(alpha=alpha, min_periods=length, adjust=False).mean()
    al = loss.ewm(alpha=alpha, min_periods=length, adjust=False).mean()
    rs = ag / al.replace(0.0, np.nan)
    rsi = 100.0 - (100.0 / (1.0 + rs))
    v = float(rsi.iloc[-1])
    return v if np.isfinite(v) else 50.0


def trail_option_chain_dataframe(calls: pd.DataFrame, puts: pd.DataFrame) -> pd.DataFrame:
    """Strike-level OI/volume table for Trail `evaluate_signal` (OI change summed if present, else 0)."""

    def _side(df: pd.DataFrame, prefix: str) -> pd.DataFrame:
        if df.empty or "strike" not in df.columns:
            return pd.DataFrame(columns=["strike", f"{prefix}_oi", f"{prefix}_vol", f"{prefix}_oi_chg"])
        x = df.copy()
        x["strike"] = pd.to_numeric(x["strike"], errors="coerce")
        x = x.dropna(subset=["strike"])
        if x.empty:
            return pd.DataFrame(columns=["strike", f"{prefix}_oi", f"{prefix}_vol", f"{prefix}_oi_chg"])
        oi_col = "openInterest" if "openInterest" in x.columns else None
        if oi_col is None:
            return pd.DataFrame(columns=["strike", f"{prefix}_oi", f"{prefix}_vol", f"{prefix}_oi_chg"])
        chg_col = None
        for cand in ("openInterestchange", "changeInOpenInterest", "chnginOi", "changeinOpenInterest"):
            if cand in x.columns:
                chg_col = cand
                break
        g = x.groupby("strike", as_index=False)[oi_col].sum().rename(columns={oi_col: f"{prefix}_oi"})
        v = x.groupby("strike", as_index=False)["volume"].sum().rename(columns={"volume": f"{prefix}_vol"})
        out = g.merge(v, on="strike", how="outer")
        if chg_col is not None:
            c = x.groupby("strike", as_index=False)[chg_col].sum().rename(columns={chg_col: f"{prefix}_oi_chg"})
            out = out.merge(c, on="strike", how="outer")
        else:
            out[f"{prefix}_oi_chg"] = 0.0
        return out.fillna(0.0)

    ca = _side(calls, "call")
    pa = _side(puts, "put")
    cols = ["strike", "call_oi", "put_oi", "call_oi_chg", "put_oi_chg", "call_vol", "put_vol"]
    if ca.empty and pa.empty:
        return pd.DataFrame(columns=cols)
    if ca.empty:
        base = pa.copy()
        base["call_oi"] = 0.0
        base["call_vol"] = 0.0
        base["call_oi_chg"] = 0.0
        return base[cols]
    if pa.empty:
        base = ca.copy()
        base["put_oi"] = 0.0
        base["put_vol"] = 0.0
        base["put_oi_chg"] = 0.0
        return base[cols]
    merged = ca.merge(pa, on="strike", how="outer").sort_values("strike").fillna(0.0)
    for c in cols:
        if c not in merged.columns:
            merged[c] = 0.0
    return merged[cols]


def trail_underlying_snapshot_fields(yahoo_sym: str) -> dict[str, Any] | None:
    """Yahoo intraday → fields required by Trail `Snapshot` (IST VWAP via existing helper)."""
    sym = str(yahoo_sym).upper().strip()
    if not sym:
        return None
    interval, period, _ = chart_tf_to_yahoo_params("5m")
    raw = fetch_yahoo_intraday(sym, interval, period)
    if raw is None or raw.empty:
        return None
    dd = _ohlcv_lower_columns(raw)
    need = ("open", "high", "low", "close", "volume")
    if not all(c in dd.columns for c in need):
        return None
    for c in need:
        dd[c] = pd.to_numeric(dd[c], errors="coerce")
    dd = dd.dropna(subset=["high", "low", "close"]).copy()
    dd["volume"] = dd["volume"].fillna(0.0)
    if len(dd) < 25:
        return None
    ts = dd.index[-1]
    if not isinstance(ts, pd.Timestamp):
        ts = pd.Timestamp(ts)
    ltp = float(dd["close"].iloc[-1])
    vwdf = add_ist_session_vwap(dd)
    if vwdf.empty or "vwap" not in vwdf.columns:
        vwap_val = ltp
    else:
        vwap_val = float(pd.to_numeric(vwdf["vwap"], errors="coerce").iloc[-1])
    close = dd["close"]
    ema9 = float(close.ewm(span=9, adjust=False).mean().iloc[-1])
    ema20 = float(close.ewm(span=20, adjust=False).mean().iloc[-1])
    rsi = _trail_rsi_wilder_last(close, 14)
    vol = dd["volume"].astype(float)
    cur_v = float(vol.iloc[-1])
    tail = vol.iloc[-21:-1] if len(vol) >= 21 else vol.iloc[:-1]
    avg20 = float(tail.mean()) if len(tail) else cur_v
    if not np.isfinite(avg20) or avg20 <= 0:
        avg20 = cur_v if cur_v > 0 else 1.0
    prior = prior_ist_daily_hlc_for_pivots(dd)
    if prior is None:
        ph, pl = float(dd["high"].tail(20).max()), float(dd["low"].tail(20).min())
    else:
        ph, pl, _ = prior
    return {
        "ts": ts,
        "ltp": ltp,
        "vwap": vwap_val,
        "ema9": ema9,
        "ema20": ema20,
        "rsi": rsi,
        "current_volume": cur_v,
        "avg20_volume": avg20,
        "prev_high": float(ph),
        "prev_low": float(pl),
    }


def trail_evaluate_option_chain_loaded(
    calls: pd.DataFrame,
    puts: pd.DataFrame,
    yahoo_context_sym: str,
    ltp_override: float | None = None,
) -> dict[str, Any] | None:
    """Run Trail `evaluate_signal` on merged CE/PE legs + Yahoo-derived underlying snapshot."""
    if trail_evaluate_signal is None or Snapshot is None or StrategyConfig is None:
        return None
    oc = trail_option_chain_dataframe(calls, puts)
    if oc.empty:
        return None
    u = trail_underlying_snapshot_fields(yahoo_context_sym)
    if u is None:
        return None
    if ltp_override is not None and float(ltp_override) > 0:
        u["ltp"] = float(ltp_override)
    snap = Snapshot(
        ts=u["ts"],
        ltp=float(u["ltp"]),
        vwap=float(u["vwap"]),
        ema9=float(u["ema9"]),
        ema20=float(u["ema20"]),
        rsi=float(u["rsi"]),
        current_volume=float(u["current_volume"]),
        avg20_volume=float(u["avg20_volume"]),
        prev_high=float(u["prev_high"]),
        prev_low=float(u["prev_low"]),
        option_chain=oc,
    )
    return trail_evaluate_signal(snap, StrategyConfig())


def trail_run_smc_on_symbol(yahoo_sym: str, chart_tf: str) -> tuple[pd.DataFrame | None, str | None]:
    """Fetch Yahoo intraday OHLCV and run Trail `run_smc_supply_demand_fvg_30s` (same core as Desktop/Trail)."""
    if trail_run_smc_supply_demand_fvg is None or SMCInputs is None:
        return None, "Trail SMC module missing — add `smc_supply_demand_fvg_30s.py` next to `app.py`."
    sym = str(yahoo_sym).upper().strip()
    if not sym:
        return None, "Empty symbol."
    interval, period, cap_note = chart_tf_to_yahoo_params(str(chart_tf).strip().lower())
    raw = fetch_yahoo_intraday(sym, interval, period)
    if raw is None or raw.empty:
        return None, "No Yahoo intraday data for this symbol/interval."
    dd = _ohlcv_lower_columns(raw)
    need = ("open", "high", "low", "close", "volume")
    if not all(c in dd.columns for c in need):
        return None, "Intraday frame missing OHLCV columns."
    for c in need:
        dd[c] = pd.to_numeric(dd[c], errors="coerce")
    dd = dd.dropna(subset=["open", "high", "low", "close"]).copy()
    dd["volume"] = dd["volume"].fillna(0.0)
    if len(dd) < 130:
        return None, f"Need more bars for Trail warmup (have {len(dd)}). Try **15m** / **1h** or a longer Yahoo period."
    try:
        out = trail_run_smc_supply_demand_fvg(dd, SMCInputs())
    except Exception as e:  # noqa: BLE001
        return None, str(e)
    note = cap_note or ""
    return out, note


def chart_tf_to_yahoo_params(tf: str) -> tuple[str, str, str | None]:
    """
    Map dashboard chart TF → yfinance `interval` + `period`.
    Yahoo has no native **3m** intraday; we use **5m** and optionally show a caption.
    """
    t = str(tf).strip().lower()
    if t == "1m":
        return "1m", "7d", None
    if t == "3m":
        return "5m", "60d", "Yahoo Finance has **no native 3m** intraday; chart uses **5m** bars."
    if t == "5m":
        return "5m", "60d", None
    if t == "15m":
        return "15m", "60d", None
    if t == "1h":
        return "60m", "730d", None
    return "15m", "60d", None


def atr_last(d: pd.DataFrame, period: int = 14) -> float | None:
    """Last ATR(period) on Wilder smoothing of true range."""
    if d.empty or len(d) < period + 2:
        return None
    dd = d.copy()
    dd.columns = [str(x).lower() for x in dd.columns]
    if not all(c in dd.columns for c in ("high", "low", "close")):
        return None
    h = pd.to_numeric(dd["high"], errors="coerce")
    l = pd.to_numeric(dd["low"], errors="coerce")
    c = pd.to_numeric(dd["close"], errors="coerce")
    prev = c.shift(1)
    tr = pd.concat([(h - l), (h - prev).abs(), (l - prev).abs()], axis=1).max(axis=1)
    out = tr.ewm(alpha=1.0 / period, min_periods=period, adjust=False).mean()
    v = float(out.iloc[-1])
    return v if np.isfinite(v) else None


def prior_ist_daily_hlc_for_pivots(dd: pd.DataFrame) -> tuple[float, float, float] | None:
    """
    Prior **IST calendar session** high / low / close for classical pivot math.
    Uses the **previous** completed day in the series when at least two IST days exist.
    """
    if dd.empty:
        return None
    d2 = dd.copy()
    d2.columns = [str(c).lower() for c in d2.columns]
    if not all(c in d2.columns for c in ("high", "low", "close")):
        return None
    idx = pd.to_datetime(d2.index)
    if idx.tz is None:
        idx = idx.tz_localize("UTC").tz_convert("Asia/Kolkata")
    else:
        idx = idx.tz_convert("Asia/Kolkata")
    d2["_day"] = idx.date
    daily = d2.groupby("_day", sort=True).agg(high=("high", "max"), low=("low", "min"), close=("close", "last"))
    if daily.empty:
        return None
    row = daily.iloc[-2] if len(daily) >= 2 else daily.iloc[-1]
    return float(row["high"]), float(row["low"]), float(row["close"])


def classical_floor_pivots(ph: float, pl: float, pc: float) -> dict[str, float]:
    """Standard floor-trader pivots from prior session H/L/C."""
    p = (ph + pl + pc) / 3.0
    h_l = ph - pl
    return {
        "P": p,
        "R1": 2.0 * p - pl,
        "S1": 2.0 * p - ph,
        "R2": p + h_l,
        "S2": p - h_l,
        "R3": ph + 2.0 * (p - pl),
        "S3": pl - 2.0 * (ph - p),
    }


def swing_range_fibonacci(dd: pd.DataFrame, lookback: int = 96) -> tuple[float, float, list[tuple[str, float]]] | None:
    """
    **Swing pivot logic:** within the last `lookback` bars, take the bar with the **lowest low**
    and the bar with the **highest high** as range anchors, then classic **Fib retracement grid**
    between them: 0%, 23.6%, 38.2%, 50%, 61.8%, 78.6%, 100% as prices **L + r·(H−L)**.
    """
    if dd.empty or len(dd) < 8:
        return None
    w = dd.tail(min(lookback, len(dd))).copy()
    w.columns = [str(c).lower() for c in w.columns]
    if not all(c in w.columns for c in ("high", "low")):
        return None
    lo = pd.to_numeric(w["low"], errors="coerce")
    hi = pd.to_numeric(w["high"], errors="coerce")
    if lo.isna().all() or hi.isna().all():
        return None
    ilab = lo.idxmin()
    ihab = hi.idxmax()
    L = float(lo.loc[ilab])
    H = float(hi.loc[ihab])
    if not np.isfinite(L) or not np.isfinite(H) or abs(H - L) < 1e-9 * max(1.0, abs(H)):
        return None
    span = H - L
    ratios: list[tuple[str, float]] = [
        ("Fib 0%", 0.0),
        ("Fib 23.6%", 0.236),
        ("Fib 38.2%", 0.382),
        ("Fib 50%", 0.5),
        ("Fib 61.8%", 0.618),
        ("Fib 78.6%", 0.786),
        ("Fib 100%", 1.0),
    ]
    levels: list[tuple[str, float]] = [(name, L + r * span) for name, r in ratios]
    return L, H, levels


def make_candle_vwap_fib_pivot_figure(d: pd.DataFrame, title: str) -> Any:
    """Candles + session VWAP + Fibonacci (swing range) + classical pivots (prior IST day H/L/C)."""
    if go is None or d.empty or len(d) < 10:
        return None
    dd = d.copy()
    dd.columns = [str(c).lower() for c in dd.columns]
    need = ("open", "high", "low", "close")
    if not all(c in dd.columns for c in need):
        return None
    for c in need:
        dd[c] = pd.to_numeric(dd[c], errors="coerce")
    dd = dd.dropna(subset=list(need))
    if dd.empty:
        return None
    idx = pd.to_datetime(dd.index)
    if idx.tz is None:
        idx = idx.tz_localize("UTC").tz_convert("Asia/Kolkata")
    else:
        idx = idx.tz_convert("Asia/Kolkata")
    x = idx
    x_vals = idx.to_list()
    if not x_vals:
        return None
    x0, x1 = x_vals[0], x_vals[-1]

    fig = go.Figure()
    fig.add_trace(
        go.Candlestick(
            x=x,
            open=dd["open"],
            high=dd["high"],
            low=dd["low"],
            close=dd["close"],
            name="OHLC",
            increasing_line_color="#7ecf7e",
            decreasing_line_color="#f0a0a8",
            increasing_fillcolor="#b8e8b8",
            decreasing_fillcolor="#f5d0d4",
            whiskerwidth=0.8,
        )
    )
    if "vwap" in dd.columns:
        vw = pd.to_numeric(dd["vwap"], errors="coerce")
        fig.add_trace(
            go.Scatter(
                x=x,
                y=vw,
                name="Session VWAP",
                line=dict(width=1.4, color="#ffaa00"),
                opacity=0.95,
            )
        )

    fib_pack = swing_range_fibonacci(dd, lookback=min(120, len(dd)))
    if fib_pack is not None:
        _sw_lo, _sw_hi, fib_levels = fib_pack
        for name, yv in fib_levels:
            fig.add_trace(
                go.Scatter(
                    x=[x0, x1],
                    y=[yv, yv],
                    mode="lines",
                    name=name,
                    line=dict(width=1.0, dash="dot", color="rgba(180,190,210,0.55)"),
                    showlegend=True,
                )
            )

    phlc = prior_ist_daily_hlc_for_pivots(dd)
    if phlc is not None:
        ph, pl, pc = phlc
        piv = classical_floor_pivots(ph, pl, pc)
        pivot_styles: list[tuple[str, float, str]] = [
            ("Pivot P", piv["P"], "#dda0dd"),
            ("R1", piv["R1"], "#ffb3b3"),
            ("R2", piv["R2"], "#ff9999"),
            ("R3", piv["R3"], "#ff8080"),
            ("S1", piv["S1"], "#b3f0b3"),
            ("S2", piv["S2"], "#99e699"),
            ("S3", piv["S3"], "#80d980"),
        ]
        for name, yv, col in pivot_styles:
            fig.add_trace(
                go.Scatter(
                    x=[x0, x1],
                    y=[yv, yv],
                    mode="lines",
                    name=name,
                    line=dict(width=1.2, dash="dash", color=col),
                    opacity=0.85,
                )
            )

    fig.update_layout(
        title=title,
        height=600,
        template="plotly_dark",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0, font=dict(size=10)),
        margin=dict(l=48, r=24, t=56, b=40),
    )
    fig.update_xaxes(rangeslider_visible=False, title_text="IST (Yahoo bar timestamps)")
    fig.update_yaxes(title_text="Price")
    return fig


def multi_engine_row(
    symbol: str,
    interval: str,
    period: str,
    vix_level: float | None,
) -> dict[str, Any]:
    """One symbol: last close, session VWAP (IST), % vs VWAP, simple engine tag vs India VIX."""
    sym = str(symbol).upper().strip()
    row: dict[str, Any] = {
        "symbol": sym,
        "last": None,
        "vwap": None,
        "vs_vwap_pct": None,
        "bars": 0,
        "engine_tag": None,
        "error": None,
        "india_vix": vix_level,
    }
    df = fetch_yahoo_intraday(sym, interval, period)
    if df.empty:
        row["error"] = "no intraday data"
        return row
    d = add_ist_session_vwap(df)
    if d.empty or "vwap" not in d.columns:
        row["error"] = "vwap failed"
        return row
    d.columns = [str(c).lower() for c in d.columns]
    last = float(d["close"].iloc[-1])
    vw = float(d["vwap"].iloc[-1])
    if np.isnan(vw) or vw == 0:
        row["error"] = "vwap nan"
        row["bars"] = int(len(d))
        return row
    row["last"] = last
    row["vwap"] = vw
    row["vs_vwap_pct"] = (last / vw - 1.0) * 100.0
    row["bars"] = int(len(d))
    tags: list[str] = []
    if last > vw:
        tags.append("above_VWAP")
    elif last < vw:
        tags.append("below_VWAP")
    else:
        tags.append("at_VWAP")
    if vix_level is not None:
        if vix_level >= 22.0:
            tags.append("VIX_high")
        elif vix_level <= 14.0:
            tags.append("VIX_low")
        else:
            tags.append("VIX_mid")
    row["engine_tag"] = "+".join(tags)
    return row


# --- 15m supply/demand, FVG / IFVG, simplified SMC (heuristic; not order-flow) ---


@st.cache_data(ttl=180, show_spinner=False)
def fetch_15m_bars(symbol: str) -> pd.DataFrame:
    """Yahoo 15m candles; depth varies by symbol and Yahoo limits."""
    sym = symbol.upper().strip()
    for period in ("14d", "10d", "7d", "5d", "1mo"):
        try:
            t = yf.Ticker(sym)
            df = t.history(period=period, interval="15m", auto_adjust=False)
            if df is not None and len(df) >= 32:
                return df
        except Exception:
            continue
    return pd.DataFrame()


def _ohlcv_lower(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df
    d = df.copy()
    d.columns = [str(c).lower() for c in d.columns]
    need = ("open", "high", "low", "close", "volume")
    if not all(c in d.columns for c in need):
        return pd.DataFrame()
    for c in need:
        d[c] = pd.to_numeric(d[c], errors="coerce")
    d = d.dropna(subset=["open", "high", "low", "close"]).copy()
    d["volume"] = d["volume"].fillna(0)
    return d


def _hhmm_to_minutes(x: str | None) -> int | None:
    s = str(x or "").strip()
    if not s:
        return None
    try:
        hh, mm = s.split(":")
        h = int(hh)
        m = int(mm)
        if h < 0 or h > 23 or m < 0 or m > 59:
            return None
        return h * 60 + m
    except Exception:
        return None


def _last_bar_ist_hhmm(d: pd.DataFrame) -> str | None:
    if d.empty:
        return None
    try:
        idx = pd.to_datetime(d.index)
        t = idx[-1]
        if getattr(t, "tzinfo", None) is None:
            t = t.tz_localize("UTC").tz_convert("Asia/Kolkata")
        else:
            t = t.tz_convert("Asia/Kolkata")
        return f"{int(t.hour):02d}:{int(t.minute):02d}"
    except Exception:
        return None


def _time_in_window(hhmm: str | None, start_hhmm: str | None, end_hhmm: str | None) -> bool:
    cur = _hhmm_to_minutes(hhmm)
    stt = _hhmm_to_minutes(start_hhmm)
    end = _hhmm_to_minutes(end_hhmm)
    if cur is None or stt is None or end is None:
        return True
    if stt <= end:
        return stt <= cur <= end
    # overnight window support (e.g., 22:00 → 02:00)
    return cur >= stt or cur <= end


def _volume_direction_last_vs_mean(d: pd.DataFrame, look: int = 20) -> tuple[float | None, str]:
    vr = _volume_ratio_last_vs_mean(d, int(look))
    if vr is None:
        return None, "unknown"
    if vr >= 1.05:
        return vr, "increase"
    if vr <= 0.95:
        return vr, "decrease"
    return vr, "flat"


def _signal_filter_cfg_from_state() -> dict[str, Any]:
    enabled = bool(st.session_state.get("sig_time_filter_on", False))
    start = str(st.session_state.get("sig_time_start", "09:15"))
    end = str(st.session_state.get("sig_time_end", "15:30"))
    vol_mode = str(st.session_state.get("sig_volume_mode", "increase")).strip().lower()
    if vol_mode not in ("increase", "decrease", "any"):
        vol_mode = "increase"
    try:
        look = int(st.session_state.get("sig_volume_lookback", 20))
    except (TypeError, ValueError):
        look = 20
    look = max(5, min(200, look))
    return {"enabled": enabled, "start": start, "end": end, "volume_mode": vol_mode, "volume_lookback": look}


def nearest_sd_zones(d: pd.DataFrame, tail: int = 64) -> tuple[float, float, float]:
    """Rolling supply/demand proxy: recent swing high band = supply, swing low = demand."""
    t = d.tail(min(tail, len(d)))
    demand = float(t["low"].min())
    supply = float(t["high"].max())
    last = float(d["close"].iloc[-1])
    return demand, supply, last


def last_displacement_fvg(d: pd.DataFrame) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """
    3-candle FVG (ICT-style): bull if low[t] > high[t-2]; bear if high[t] < low[t-2].
    Returns most recent (scanning from the end) bull and bear gaps with gap bounds.
    """
    n = len(d)
    if n < 5:
        return None, None
    bull: dict[str, Any] | None = None
    bear: dict[str, Any] | None = None
    hi = d["high"].values
    lo = d["low"].values
    for t in range(n - 1, 3, -1):
        if bull is None and float(lo[t]) > float(hi[t - 2]):
            bull = {"gap_lo": float(hi[t - 2]), "gap_hi": float(lo[t]), "idx": t}
        if bear is None and float(hi[t]) < float(lo[t - 2]):
            bear = {"gap_lo": float(hi[t]), "gap_hi": float(lo[t - 2]), "idx": t}
        if bull is not None and bear is not None:
            break
    return bull, bear


def ifvg_comment(d: pd.DataFrame, bull: dict[str, Any] | None, bear: dict[str, Any] | None) -> str:
    """Very rough IFVG: price reclaims through a recent gap boundary (inverse of prior bias)."""
    if d.empty:
        return "-"
    c = float(d["close"].iloc[-1])
    parts: list[str] = []
    if bear and c > bear["gap_hi"]:
        parts.append("IFVG-ish: close above bearish FVG top (failed lower distribution)")
    if bull and c < bull["gap_lo"]:
        parts.append("IFVG-ish: close below bullish FVG bottom (failed higher distribution)")
    return " | ".join(parts) if parts else "-"


def bos_bias(d: pd.DataFrame, win: int = 48) -> str:
    """Simplified BOS: break of prior window high/low."""
    if len(d) < win + 2:
        return "n/a"
    tail = d.iloc[-(win + 1) : -1]
    last_hi = float(tail["high"].max())
    last_lo = float(tail["low"].min())
    c = float(d["close"].iloc[-1])
    h1 = float(d["high"].iloc[-1])
    l1 = float(d["low"].iloc[-1])
    if h1 > last_hi and c > last_hi:
        return "BOS↑ (broke prior range high)"
    if l1 < last_lo and c < last_lo:
        return "BOS↓ (broke prior range low)"
    return "no clean BOS in window"


def liquidity_sweep_note(d: pd.DataFrame, look: int = 12) -> str:
    """Liquidity grab proxy: wick beyond recent minor high/low then close back inside range."""
    if len(d) < look + 3:
        return "-"
    box_hi = float(d["high"].iloc[-(look + 2) : -2].max())
    box_lo = float(d["low"].iloc[-(look + 2) : -2].min())
    prev = d.iloc[-2]
    last = d.iloc[-1]
    if float(prev["low"]) < box_lo and float(last["close"]) > box_lo:
        return "Sweep↓ then reclaim (buy-side interest)"
    if float(prev["high"]) > box_hi and float(last["close"]) < box_hi:
        return "Sweep↑ then reject (sell-side interest)"
    return "-"


def institution_volume_proxy(d: pd.DataFrame, bars: int = 16) -> tuple[str, float]:
    """Signed volume impulse: sum((close-open)*volume) — coarse 'smart money' pressure."""
    t = d.tail(min(bars, len(d)))
    imp = float(((t["close"] - t["open"]) * t["volume"]).sum())
    if imp > 0:
        return "buying pressure", imp
    if imp < 0:
        return "selling pressure", imp
    return "balanced", imp


def smc_15m_signal(
    symbol: str,
    df_15m: pd.DataFrame | None = None,
    *,
    time_start_hhmm: str | None = None,
    time_end_hhmm: str | None = None,
    volume_mode: str = "increase",
    volume_lookback: int = 20,
) -> dict[str, Any]:
    """If `df_15m` is passed (raw Yahoo 15m OHLCV), skips an extra network fetch."""
    raw = df_15m if df_15m is not None else fetch_15m_bars(symbol)
    d = _ohlcv_lower(raw)
    out: dict[str, Any] = {"symbol": symbol.upper().strip(), "error": None}
    if d.empty or len(d) < 32:
        out["error"] = "no 15m data"
        return out

    bar_hhmm = _last_bar_ist_hhmm(d)
    time_ok = _time_in_window(bar_hhmm, time_start_hhmm, time_end_hhmm)
    vr_smc, vdir = _volume_direction_last_vs_mean(d, max(5, int(volume_lookback)))
    vmode = str(volume_mode or "increase").strip().lower()
    if vmode not in ("increase", "decrease", "any"):
        vmode = "increase"
    if vmode == "any":
        volume_gate_ok = True
    elif vmode == "decrease":
        volume_gate_ok = vdir == "decrease"
    else:
        volume_gate_ok = vdir == "increase"

    demand, supply, last = nearest_sd_zones(d)
    bull_fvg, bear_fvg = last_displacement_fvg(d)
    ifvg = ifvg_comment(d, bull_fvg, bear_fvg)
    bos = bos_bias(d)
    sweep = liquidity_sweep_note(d)
    inst, imp = institution_volume_proxy(d)

    score = 0
    reasons: list[str] = []

    # Demand / supply location
    mid = (supply + demand) / 2.0 if supply > demand else last
    if last <= demand + (mid - demand) * 0.35:
        score += 1
        reasons.append("price in lower value / near demand")
    elif last >= supply - (supply - mid) * 0.35:
        score -= 1
        reasons.append("price in upper value / near supply")

    if bull_fvg and last >= bull_fvg["gap_lo"]:
        score += 1
        reasons.append("price at/above last bull FVG (discount / continuation context)")
    if bear_fvg and last <= bear_fvg["gap_hi"]:
        score -= 1
        reasons.append("price at/below last bear FVG (premium / continuation context)")

    if "BOS↑" in bos:
        score += 1
        reasons.append(bos)
    elif "BOS↓" in bos:
        score -= 1
        reasons.append(bos)

    if "buying pressure" in inst:
        score += 1
        reasons.append(f"15m vol impulse: {inst}")
    elif "selling pressure" in inst:
        score -= 1
        reasons.append(f"15m vol impulse: {inst}")

    if "Sweep↓" in sweep:
        score += 1
        reasons.append(sweep)
    elif "Sweep↑" in sweep:
        score -= 1
        reasons.append(sweep)

    if "IFVG-ish: close above bearish" in ifvg:
        score += 1
        reasons.append("IFVG (inverse bear gap)")
    if "IFVG-ish: close below bullish" in ifvg:
        score -= 1
        reasons.append("IFVG (inverse bull gap)")

    if score >= 2:
        bias = "BUY"
    elif score <= -2:
        bias = "SELL"
    else:
        bias = "NEUTRAL"

    if not time_ok:
        bias = "NEUTRAL"
        reasons.append(
            f"time filter blocked: last bar {bar_hhmm or '-'} outside {time_start_hhmm or '--:--'}-{time_end_hhmm or '--:--'} IST"
        )
    if not volume_gate_ok:
        bias = "NEUTRAL"
        reasons.append(f"volume filter blocked: mode={vmode}, got {vdir} (ratio={vr_smc:.3f})" if vr_smc is not None else f"volume filter blocked: mode={vmode}, volume data unavailable")

    out.update(
        {
            "15m_bias": bias,
            "15m_score": score,
            "last_15m": last,
            "demand_zone": demand,
            "supply_zone": supply,
            "fvg_bull": f"{bull_fvg['gap_lo']:.2f}-{bull_fvg['gap_hi']:.2f}" if bull_fvg else "-",
            "fvg_bear": f"{bear_fvg['gap_lo']:.2f}-{bear_fvg['gap_hi']:.2f}" if bear_fvg else "-",
            "ifvg_note": ifvg,
            "bos": bos,
            "liquidity_sweep": sweep,
            "inst_proxy": inst,
            "inst_impulse": round(imp, 0),
            "signal_time_ist": bar_hhmm,
            "time_window_ok": bool(time_ok),
            "volume_ratio_15m": round(vr_smc, 3) if vr_smc is not None else None,
            "volume_direction_15m": vdir,
            "volume_gate_ok": bool(volume_gate_ok),
            "logic": "; ".join(reasons) if reasons else "no strong confluence",
        }
    )
    return out


def _volume_ratio_last_vs_mean(d: pd.DataFrame, look: int = 20) -> float | None:
    """Last bar volume divided by mean of prior bars in the window (simple participation spike)."""
    if d.empty or len(d) < 3:
        return None
    dd = d.copy()
    dd.columns = [str(c).lower() for c in dd.columns]
    if "volume" not in dd.columns:
        return None
    v = pd.to_numeric(dd["volume"], errors="coerce").fillna(0.0)
    tail = v.tail(min(look, len(v)))
    if len(tail) < 2:
        return None
    last = float(tail.iloc[-1])
    prev = tail.iloc[:-1]
    mu = float(prev.mean())
    if mu < 1e-9:
        return None
    return last / mu


def unified_confluence_screen_row(yahoo_sym: str, signal_filters: dict[str, Any] | None = None) -> dict[str, Any]:
    """
    Single-row **screener**: combines **15m SMC** (same engine as `smc_15m_signal`) with **IST session VWAP**,
    **prior-day pivot P**, **swing Fib midpoint**, and **volume vs 20-bar mean**.
    Full match → **LONG_CALL_SHORT_PUT** (bull) or **LONG_PUT_SHORT_CALL** (bear), per your vertical rules.
    Option **chain** data is not bulk-pulled (use the F&O tab per symbol).
    """
    sym = str(yahoo_sym).upper().strip()
    out: dict[str, Any] = {
        "yahoo_symbol": sym,
        "timeframe": "15m",
        "structure": "NO_TRADE",
        "confluence_tier": "none",
        "smc_bias": None,
        "above_vwap": None,
        "pivot_p": None,
        "above_pivot_p": None,
        "fib_mid": None,
        "fib_bull_side": None,
        "volume_ratio": None,
        "volume_ok": None,
        "option_chain_note": "Chain/AUTO: use F&O tab for this underlying (not bulk in screener).",
        "15m_score": None,
        "smc_logic": None,
        "error": None,
    }
    raw = fetch_15m_bars(sym)
    d = _ohlcv_lower(raw)
    if d.empty or len(d) < 32:
        out["error"] = "no 15m data"
        return out

    sf = signal_filters or {}
    smc = smc_15m_signal(
        sym,
        df_15m=raw,
        time_start_hhmm=(sf.get("start") if sf.get("enabled") else None),
        time_end_hhmm=(sf.get("end") if sf.get("enabled") else None),
        volume_mode=str(sf.get("volume_mode", "increase")),
        volume_lookback=int(sf.get("volume_lookback", 20)),
    )
    out["smc_bias"] = smc.get("15m_bias")
    out["15m_score"] = smc.get("15m_score")
    out["smc_logic"] = (str(smc.get("logic") or "")[:220] + "…") if len(str(smc.get("logic") or "")) > 220 else smc.get("logic")
    if smc.get("error"):
        out["error"] = smc.get("error")
        return out

    dv = add_ist_session_vwap(raw)
    if dv.empty or "vwap" not in dv.columns:
        out["error"] = "vwap failed"
        return out
    dv.columns = [str(c).lower() for c in dv.columns]
    last = float(pd.to_numeric(dv["close"], errors="coerce").iloc[-1])
    vwap = float(pd.to_numeric(dv["vwap"], errors="coerce").iloc[-1])
    if not np.isfinite(last) or not np.isfinite(vwap):
        out["error"] = "bad last/vwap"
        return out

    above_vwap = last > vwap
    out["above_vwap"] = above_vwap

    phlc = prior_ist_daily_hlc_for_pivots(d)
    pivot_bull = False
    pivot_bear = False
    p_p: float | None = None
    if phlc:
        piv = classical_floor_pivots(float(phlc[0]), float(phlc[1]), float(phlc[2]))
        p_p = float(piv["P"])
        out["pivot_p"] = p_p
        pivot_bull = last >= p_p
        pivot_bear = last < p_p
    out["above_pivot_p"] = pivot_bull if phlc else None

    fib_bull_side = False
    fib_bear_side = False
    mid: float | None = None
    fib_pack = swing_range_fibonacci(d, lookback=min(96, len(d)))
    if fib_pack:
        L, H, _lvls = fib_pack
        mid = L + 0.5 * (H - L)
        out["fib_mid"] = mid
        fib_bull_side = last >= mid
        fib_bear_side = last < mid
    out["fib_bull_side"] = fib_bull_side if fib_pack else None

    vr = _volume_ratio_last_vs_mean(d, int(sf.get("volume_lookback", 20)))
    out["volume_ratio"] = round(vr, 3) if vr is not None else None
    vmode = str(sf.get("volume_mode", "increase")).strip().lower()
    if vmode == "decrease":
        vol_ok = vr is not None and vr <= 0.95
    elif vmode == "any":
        vol_ok = vr is not None
    else:
        vol_ok = vr is not None and vr >= 1.05
    out["volume_ok"] = vol_ok

    smc_buy = str(smc.get("15m_bias")) == "BUY"
    smc_sell = str(smc.get("15m_bias")) == "SELL"

    have_pivot = phlc is not None
    have_fib = fib_pack is not None

    bull_checks = [
        smc_buy,
        above_vwap,
        pivot_bull if have_pivot else False,
        fib_bull_side if have_fib else False,
        vol_ok,
    ]
    bear_checks = [
        smc_sell,
        not above_vwap,
        pivot_bear if have_pivot else False,
        fib_bear_side if have_fib else False,
        vol_ok,
    ]
    bull_hits = int(sum(bool(x) for x in bull_checks))
    bear_hits = int(sum(bool(x) for x in bear_checks))

    # Full structure = **all five**: SMC direction, VWAP side, pivot P, Fib mid-plane, volume spike (pivot+Fib data must exist).
    full_bull = (
        have_pivot
        and have_fib
        and smc_buy
        and above_vwap
        and pivot_bull
        and fib_bull_side
        and vol_ok
    )
    full_bear = (
        have_pivot
        and have_fib
        and smc_sell
        and (not above_vwap)
        and pivot_bear
        and fib_bear_side
        and vol_ok
    )
    if full_bull:
        out["structure"] = "LONG_CALL_SHORT_PUT"
        out["confluence_tier"] = "full"
    elif full_bear:
        out["structure"] = "LONG_PUT_SHORT_CALL"
        out["confluence_tier"] = "full"
    elif bull_hits == 4 and smc_buy:
        out["structure"] = "WATCH_BULL"
        out["confluence_tier"] = "partial"
    elif bear_hits == 4 and smc_sell:
        out["structure"] = "WATCH_BEAR"
        out["confluence_tier"] = "partial"
    else:
        out["confluence_tier"] = "none"
    return out


def run_unified_screener_scan(
    names: list[str],
    delay_s: float,
    progress_cb: Callable[[float, str], None] | None = None,
    signal_filters: dict[str, Any] | None = None,
) -> pd.DataFrame:
    """Run `unified_confluence_screen_row` for each symbol (used by UI and headless CLI)."""
    rows: list[dict[str, Any]] = []
    n = max(len(names), 1)
    for i, s in enumerate(names):
        rows.append(unified_confluence_screen_row(s, signal_filters=signal_filters))
        if progress_cb is not None:
            progress_cb((i + 1) / n, s)
        time.sleep(max(0.0, float(delay_s)))
    return pd.DataFrame(rows)


# --- Paper journal: same core SMC signal for any Yahoo symbol with 15m data (stocks, indices, futures if available) ---
PAPER_JOURNAL_FILE: Path = Path(__file__).resolve().parent / "paper_journal.jsonl"


def core_unified_signal_row(yahoo_sym: str, signal_filters: dict[str, Any] | None = None) -> dict[str, Any]:
    """
    Core = `smc_15m_signal` (15m Yahoo). Paper options framing (not broker orders):
    - **Bullish** (SMC BUY): **long 1 lot CALL** + **short 1 lot PUT** (synthetic vertical-style).
    - **Bearish** (SMC SELL): **long 1 lot PUT** + **short 1 lot CALL**.
    - **Neutral**: no legs.
    """
    s = str(yahoo_sym).strip()
    sf = signal_filters or {}
    row: dict[str, Any] = dict(
        smc_15m_signal(
            s,
            time_start_hhmm=(sf.get("start") if sf.get("enabled") else None),
            time_end_hhmm=(sf.get("end") if sf.get("enabled") else None),
            volume_mode=str(sf.get("volume_mode", "increase")),
            volume_lookback=int(sf.get("volume_lookback", 20)),
        )
    )
    row["yahoo_symbol"] = s
    bias = str(row.get("15m_bias") or "NEUTRAL").upper()
    if bias == "BUY":
        row["paper_market_bias"] = "BULLISH"
        row["paper_long_leg"] = "CALL"
        row["paper_short_leg"] = "PUT"
        row["paper_structure"] = "LONG_CALL_SHORT_PUT"
    elif bias == "SELL":
        row["paper_market_bias"] = "BEARISH"
        row["paper_long_leg"] = "PUT"
        row["paper_short_leg"] = "CALL"
        row["paper_structure"] = "LONG_PUT_SHORT_CALL"
    else:
        row["paper_market_bias"] = "NEUTRAL"
        row["paper_long_leg"] = "NONE"
        row["paper_short_leg"] = "NONE"
        row["paper_structure"] = "NO_TRADE"
    row["paper_lots_per_leg"] = 1
    u = s.upper()
    if "FUT" in u or "FUTURES" in u or "-I.NS" in u or "1!" in u:
        row["instrument_guess"] = "future_or_continuous"
    else:
        row["instrument_guess"] = "spot_or_index"
    return row


def append_paper_journal(event: dict[str, Any]) -> None:
    """Append one JSON line (durable log; file is gitignored)."""
    payload = dict(event)
    payload["saved_at_utc"] = datetime.now(timezone.utc).isoformat()
    path = PAPER_JOURNAL_FILE
    line = json.dumps(payload, ensure_ascii=False, default=str) + "\n"
    with open(path, "a", encoding="utf-8") as f:
        f.write(line)


def read_paper_journal_tail(max_lines: int = 500) -> list[dict[str, Any]]:
    path = PAPER_JOURNAL_FILE
    if not path.is_file():
        return []
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return []
    lines = [ln for ln in raw.splitlines() if ln.strip()]
    out: list[dict[str, Any]] = []
    for ln in lines[-max_lines:]:
        try:
            out.append(json.loads(ln))
        except json.JSONDecodeError:
            continue
    return list(reversed(out))


def _unified_result_columns() -> list[str]:
    return [
        "yahoo_symbol",
        "structure",
        "confluence_tier",
        "smc_bias",
        "above_vwap",
        "pivot_p",
        "above_pivot_p",
        "fib_mid",
        "fib_bull_side",
        "volume_ratio",
        "volume_ok",
        "15m_score",
        "error",
    ]


def _unified_hit_banners(dfu: pd.DataFrame) -> None:
    """Prominent BUY/SELL-style callout as soon as a scan shows full confluence rows."""
    if dfu.empty or "structure" not in dfu.columns:
        return
    hits = dfu[dfu["structure"].isin(["LONG_CALL_SHORT_PUT", "LONG_PUT_SHORT_CALL"])]
    if hits.empty:
        return
    st.markdown("#### Match — action (same bar rules as F&O vertical)")
    for _, r in hits.iterrows():
        sym = str(r.get("yahoo_symbol") or "").strip()
        stx = str(r.get("structure") or "")
        if stx == "LONG_CALL_SHORT_PUT":
            st.success(
                f"**BUY / BULL** — `{sym}`: full confluence → **long CALL + short PUT** (1-lot style). "
                f"Open **F&O** tab → same underlying → pick expiry/strikes."
            )
        elif stx == "LONG_PUT_SHORT_CALL":
            st.success(
                f"**SELL / BEAR** — `{sym}`: full confluence → **long PUT + short CALL** (1-lot style). "
                f"Open **F&O** tab → same underlying → pick expiry/strikes."
            )


def _unified_maybe_auto_journal_full_matches(dfu: pd.DataFrame, *, source: str) -> None:
    """Optional immediate paper log when unified screener hits full structure (dedupe by symbol+side)."""
    if not bool(st.session_state.get("unified_auto_paper_full")):
        return
    if dfu is None or dfu.empty or "structure" not in dfu.columns:
        return
    try:
        dedup_min = float(st.session_state.get("unified_paper_dedupe_min", 30.0))
    except (TypeError, ValueError):
        dedup_min = 30.0
    now = time.time()
    sig_ts: dict[str, float] = st.session_state.setdefault("_unified_paper_sig_ts", {})
    hits = dfu[dfu["structure"].isin(["LONG_CALL_SHORT_PUT", "LONG_PUT_SHORT_CALL"])]
    lot_map, lot_err = load_nse_fo_lot_map()
    for _, r in hits.iterrows():
        sym = str(r.get("yahoo_symbol") or "").strip()
        stx = str(r.get("structure") or "")
        if not sym or not stx:
            continue
        sig = f"{sym}|{stx}"
        prev_t = float(sig_ts.get(sig, 0.0))
        if dedup_min > 0.0 and (now - prev_t) < dedup_min * 60.0:
            continue
        sig_ts[sig] = now
        lot_sh = lot_for_underlying(sym, lot_map)
        lot_resolved = lot_sh is not None and int(lot_sh) > 0
        if not lot_resolved:
            lot_sh = 1
        bias = "BULLISH" if stx == "LONG_CALL_SHORT_PUT" else "BEARISH"
        journal = {
            "event": "unified_confluence_full_match_auto",
            "scan_source": str(source),
            "yahoo_symbol": sym,
            "nse_underlying": nse_symbol_from_yahoo_under(sym),
            "structure": stx,
            "paper_structure": stx,
            "paper_market_bias": bias,
            "paper_long_leg": "CALL" if stx == "LONG_CALL_SHORT_PUT" else "PUT",
            "paper_short_leg": "PUT" if stx == "LONG_CALL_SHORT_PUT" else "CALL",
            "paper_lots_per_leg": 1,
            "confluence_tier": r.get("confluence_tier"),
            "smc_bias": r.get("smc_bias"),
            "above_vwap": r.get("above_vwap"),
            "volume_ratio": r.get("volume_ratio"),
            "15m_score": r.get("15m_score"),
            "lot_size_shares": int(lot_sh),
            "lot_from_nse_csv": lot_resolved,
            "lot_map_error": lot_err,
            "note": "From unified screener — execute legs manually on broker; optional chain on F&O tab.",
        }
        append_paper_journal(journal)


def _render_unified_dataframe(dfu: pd.DataFrame, download_key: str = "unified_dl") -> None:
    _unified_hit_banners(dfu)
    show = [c for c in _unified_result_columns() if c in dfu.columns]
    st.dataframe(dfu[show], width="stretch", height=520, hide_index=True)
    hits = dfu[dfu["structure"].isin(["LONG_CALL_SHORT_PUT", "LONG_PUT_SHORT_CALL"])] if "structure" in dfu.columns else pd.DataFrame()
    st.caption(f"Full matches this run: **{len(hits)}** / {len(dfu)}")
    st.download_button(
        "Download unified screener CSV",
        dfu.to_csv(index=False).encode("utf-8"),
        file_name="unified_screener.csv",
        mime="text/csv",
        key=download_key,
    )


def render_unified_screener_tab() -> None:
    st.subheader(ui_t("unified_sub"))
    def _set_unified_symbols(lines: list[str]) -> None:
        # Use button callbacks so state changes happen in Streamlit's event phase.
        st.session_state["unified_syms_txt"] = "\n".join(lines)

    with st.expander("Unified screener — how it works (read once)", expanded=False):
        st.caption(ui_t("unified_cap"))
        st.caption(ui_t("unified_auto_note"))
    syms = st.text_area(
        ui_t("unified_syms"),
        value="\n".join(NIFTY50_YAHOO[:15]),
        height=240,
        key="unified_syms_txt",
    )
    with st.expander(ui_t("unified_exp_presets"), expanded=False):
        st.caption(ui_t("unified_preset_cap"))
        pr1, pr2, pr3 = st.columns(3)
        with pr1:
            st.button(
                ui_t("unified_preset_n50"),
                key="unified_fill_n50",
                on_click=_set_unified_symbols,
                args=(list(NIFTY50_YAHOO),),
            )
        with pr2:
            st.button(
                ui_t("unified_preset_idx_n50"),
                key="unified_fill_idx_n50",
                on_click=_set_unified_symbols,
                args=(list(INDIA_INDICES_DEFAULT) + list(NIFTY50_YAHOO),),
            )
        with pr3:
            st.button(
                ui_t("unified_preset_idx"),
                key="unified_fill_idx",
                on_click=_set_unified_symbols,
                args=(list(INDIA_INDICES_DEFAULT),),
            )
    mx_u = st.slider(ui_t("unified_max"), 1, 120, 40, key="unified_mx")
    dly_u = st.slider(ui_t("unified_delay"), 0.06, 0.55, 0.14, key="unified_dly")

    _frag = getattr(st, "fragment", None)
    with st.expander(ui_t("unified_exp_auto"), expanded=False):
        st.checkbox(ui_t("unified_auto_paper_cb"), value=False, key="unified_auto_paper_full", help=ui_t("unified_auto_paper_help"))
        st.number_input(
            ui_t("unified_dedupe_min"),
            min_value=0,
            max_value=1440,
            value=30,
            step=5,
            key="unified_paper_dedupe_min",
            help="Avoid duplicate journal lines while auto-refresh runs every few minutes.",
        )
        if _frag is not None:
            _u_auto_on = st.checkbox(ui_t("unified_auto_cb"), value=False, key="unified_auto_on")
            if _u_auto_on:
                st.number_input(
                    ui_t("unified_auto_sec"),
                    min_value=60,
                    max_value=3600,
                    value=300,
                    step=30,
                    key="unified_auto_sec",
                )

    if _frag is None:
        st.info(ui_t("unified_fragment_missing"))

    if _frag is not None:
        auto_on = bool(st.session_state.get("unified_auto_on"))
        auto_sec = int(st.session_state.get("unified_auto_sec", 300) or 300)

        @_frag(run_every=timedelta(seconds=max(60, auto_sec)))
        def _unified_auto_fragment() -> None:
            if not bool(st.session_state.get("unified_auto_on")):
                return
            txt = str(st.session_state.get("unified_syms_txt", ""))
            names = [x.strip() for x in txt.splitlines() if x.strip()][: int(st.session_state.get("unified_mx", 40))]
            dly = float(st.session_state.get("unified_dly", 0.14))
            if not names:
                st.warning("Add at least one symbol for auto-scan.")
                return
            sig_cfg = _signal_filter_cfg_from_state()
            with st.spinner(ui_t("unified_prog")):
                df = run_unified_screener_scan(names, dly, signal_filters=sig_cfg)
            st.session_state["_unified_last"] = df
            _unified_maybe_auto_journal_full_matches(df, source="fragment_auto")
            st.caption(f"Auto-scan rows: **{len(df)}**")
            _render_unified_dataframe(df, download_key="unified_dl_auto")

        if auto_on:
            _unified_auto_fragment()

    if st.button(ui_t("unified_run"), type="primary", key="unified_run_btn"):
        names = [x.strip() for x in str(st.session_state.get("unified_syms_txt", "")).splitlines() if x.strip()][
            : int(mx_u)
        ]
        prog = st.progress(0.0, text=ui_t("unified_prog"))
        sig_cfg = _signal_filter_cfg_from_state()
        st.session_state["_unified_last"] = run_unified_screener_scan(
            names,
            float(dly_u),
            lambda p, t: prog.progress(p, text=t),
            signal_filters=sig_cfg,
        )
        prog.empty()
        _u_last = st.session_state.get("_unified_last")
        if isinstance(_u_last, pd.DataFrame):
            _unified_maybe_auto_journal_full_matches(_u_last, source="manual_button")

    dfu = st.session_state.get("_unified_last")
    if isinstance(dfu, pd.DataFrame) and not dfu.empty:
        if not (getattr(st, "fragment", None) is not None and st.session_state.get("unified_auto_on")):
            _render_unified_dataframe(dfu)


def render_paper_trading_core_tab() -> None:
    st.markdown("### Paper trading — 1 lot per leg (core `smc_15m_signal`)")
    st.caption(
        "Mapping: **Bullish** (SMC **BUY**) → **long 1 lot CALL** + **short 1 lot PUT**. "
        "**Bearish** (SMC **SELL**) → **long 1 lot PUT** + **short 1 lot CALL**. "
        "**Neutral** → **NO_TRADE**. "
        "Lot size for notional estimate from NSE F&O CSV when available; otherwise quantity **1** placeholder. "
        f"Append-only log: `{PAPER_JOURNAL_FILE.name}`."
    )

    with st.expander("Paper leg exits — SL / TP / trailing on **premium** (logic only, no broker)", expanded=False):
        try:
            from paper_risk_logic import PaperRiskParams, simulate_premium_series, structure_long_short_legs
        except ImportError:
            st.warning("`paper_risk_logic.py` not found next to `app.py`.")
        else:
            st.caption(
                "Rules live in **`paper_risk_logic.py`**: stop-loss and take-profit are % moves from **entry premium**; "
                "trailing arms after **trail activate profit %**, then exits on giveback from **peak** (long) or **trough** (short)."
            )
            _prs = structure_long_short_legs("LONG_CALL_SHORT_PUT")
            st.caption(
                f"Example structure mapping: LONG_CALL_SHORT_PUT → long leg = {_prs[0]!s} premium, short leg = {_prs[1]!s} premium."
            )
            _side = st.radio("Simulated leg", ["long", "short"], horizontal=True, key="paper_risk_side")
            _entry = st.number_input("Entry premium", min_value=0.01, value=100.0, step=1.0, key="paper_risk_entry")
            _c1, _c2, _c3, _c4 = st.columns(4)
            with _c1:
                _sl = st.number_input("SL %", 0.0, 500.0, 40.0, key="paper_risk_sl")
            with _c2:
                _tp = st.number_input("TP %", 0.0, 500.0, 80.0, key="paper_risk_tp")
            with _c3:
                _tact = st.number_input("Trail arm ≥ profit %", 0.0, 500.0, 25.0, key="paper_risk_tact")
            with _c4:
                _td = st.number_input("Trail giveback %", 0.0, 500.0, 35.0, key="paper_risk_td")
            _prem_txt = st.text_area(
                "Premium LTPs after entry (one per line)",
                value="100\n105\n130\n125\n90",
                height=120,
                key="paper_risk_series",
            )
            if st.button("Run premium simulation", key="paper_risk_run"):
                _prices: list[float] = []
                for _ln in _prem_txt.splitlines():
                    _ln = _ln.strip()
                    if not _ln:
                        continue
                    try:
                        _prices.append(float(_ln))
                    except ValueError:
                        st.error(f"Not a number: {_ln!r}")
                        _prices = []
                        break
                if _prices:
                    _params = PaperRiskParams(
                        sl_pct=float(_sl),
                        tp_pct=float(_tp),
                        trail_activate_profit_pct=float(_tact),
                        trail_drawdown_from_peak_pct=float(_td),
                    )
                    _rows, _sum = simulate_premium_series(
                        "long" if _side == "long" else "short",
                        float(_entry),
                        _prices,
                        _params,
                    )
                    st.dataframe(pd.DataFrame(_rows), width="stretch", hide_index=True)
                    st.json(_sum)

            st.divider()
            st.markdown("**Dhan — poll option LTP** (builds a short premium series; **paper only**, no orders)")
            st.caption(
                "Uses **sidebar Dhan** client id + token (same as **F&O** tab). Copy **security_id** from the loaded "
                "chain row (`contractSymbol` in the table). Each sample waits **~3.2s** for Dhan rate limits — "
                "this is not intraday history, only a few live ticks."
            )
            try:
                from paper_risk_dhan import poll_option_ltp_series
            except ImportError:
                st.caption("`paper_risk_dhan.py` not found next to `app.py`.")
            else:
                _dseg = st.selectbox(
                    "Dhan segment",
                    ["NSE_FNO", "IDX_I", "NSE_EQ", "BSE_EQ", "BSE_FNO"],
                    index=0,
                    key="paper_risk_dhan_seg",
                )
                _dsid = st.number_input(
                    "Option `security_id` (integer from Dhan chain)",
                    min_value=1,
                    value=1,
                    step=1,
                    key="paper_risk_dhan_sid",
                )
                _dn = st.slider("LTP samples", 2, 25, 5, key="paper_risk_dhan_n")
                _dextra = st.slider("Extra seconds between samples", 0.0, 30.0, 0.0, key="paper_risk_dhan_gap")
                _d_first = st.checkbox(
                    "Use **first** polled LTP as **entry premium** (for Poll→simulate)",
                    value=True,
                    key="paper_risk_dhan_first_entry",
                )
                _dcid_d, _dtok_d = resolve_dhan_credentials(
                    str(st.session_state.get("dhan_cid_in", "")),
                    str(st.session_state.get("dhan_tok_in", "")),
                )
                if not _dcid_d or not _dtok_d:
                    st.info("Add **Dhan client id** + **access token** in the sidebar (**F&O** section) or `.streamlit/secrets.toml`.")
                _est_s = float(_dn) * (3.2 + float(_dextra))
                st.caption(f"Approx. wait: **~{_est_s:.0f}s** for {_dn} samples (rate limit + extra gap).")

                if st.button("Poll Dhan LTPs → fill premium list", key="paper_risk_dhan_poll"):
                    if not _dcid_d or not _dtok_d:
                        st.error("Dhan credentials missing.")
                    else:
                        with st.spinner(f"Polling {_dn} LTPs (~{_est_s:.0f}s)…"):
                            _plist, _perr = poll_option_ltp_series(
                                _dcid_d,
                                _dtok_d,
                                str(_dseg),
                                int(_dsid),
                                n_samples=int(_dn),
                                extra_gap_s=float(_dextra),
                            )
                        if _plist:
                            st.session_state["paper_risk_series"] = "\n".join(str(x) for x in _plist)
                            if _d_first:
                                st.session_state["paper_risk_entry"] = float(_plist[0])
                            if _perr:
                                st.warning(f"Partial series ({len(_plist)} pts): {_perr}")
                            else:
                                st.success(f"Filled **{len(_plist)}** LTPs — adjust SL/TP % if needed, then **Run premium simulation**.")
                            st.rerun()
                        else:
                            st.error(_perr or "No LTP returned — check security_id and segment.")

                if st.button("Poll Dhan **then** run simulation", key="paper_risk_dhan_poll_sim"):
                    if not _dcid_d or not _dtok_d:
                        st.error("Dhan credentials missing.")
                    else:
                        with st.spinner(f"Polling {_dn} LTPs (~{_est_s:.0f}s)…"):
                            _plist2, _perr2 = poll_option_ltp_series(
                                _dcid_d,
                                _dtok_d,
                                str(_dseg),
                                int(_dsid),
                                n_samples=int(_dn),
                                extra_gap_s=float(_dextra),
                            )
                        if not _plist2:
                            st.error(_perr2 or "No LTP returned.")
                        else:
                            if _perr2:
                                st.warning(f"Partial series: {_perr2}")
                            _entry_eff = float(_plist2[0]) if _d_first else float(_entry)
                            _params2 = PaperRiskParams(
                                sl_pct=float(_sl),
                                tp_pct=float(_tp),
                                trail_activate_profit_pct=float(_tact),
                                trail_drawdown_from_peak_pct=float(_td),
                            )
                            _rows2, _sum2 = simulate_premium_series(
                                "long" if _side == "long" else "short",
                                _entry_eff,
                                _plist2,
                                _params2,
                            )
                            st.markdown("**Poll + simulation**")
                            st.dataframe(pd.DataFrame(_plist2, columns=["polled_ltp"]), width="stretch", hide_index=True)
                            st.caption(f"Entry premium used: **{_entry_eff}**")
                            st.dataframe(pd.DataFrame(_rows2), width="stretch", hide_index=True)
                            st.json(_sum2)

            st.divider()
            st.markdown("**Chain logger viewer** (`chain_logs`) — filters, trend charts, CSV export")
            _logs_dir = Path(__file__).resolve().parent / "chain_logs"
            _csv_logs = sorted(_logs_dir.glob("*_chain_rows.csv"), key=lambda p: p.stat().st_mtime, reverse=True) if _logs_dir.is_dir() else []
            if not _csv_logs:
                st.caption("No chain logs found yet. Run `auto_chain_logger.py` first.")
            else:
                _pick = st.selectbox(
                    "Logged chain file",
                    _csv_logs,
                    index=0,
                    key="paper_chain_log_file",
                    format_func=lambda p: p.name,
                )
                try:
                    _dfc = pd.read_csv(_pick)
                except Exception as _e:  # noqa: BLE001
                    st.error(f"Could not read {_pick.name}: {_e}")
                else:
                    _need = {"snapshot_utc", "right", "strike", "lastPrice"}
                    if _dfc.empty or not _need.issubset(set(_dfc.columns)):
                        st.warning("Selected log has no required columns (`snapshot_utc`, `right`, `strike`, `lastPrice`).")
                    else:
                        _dfc["snapshot_utc"] = pd.to_datetime(_dfc["snapshot_utc"], errors="coerce", utc=True)
                        _dfc["lastPrice"] = pd.to_numeric(_dfc["lastPrice"], errors="coerce")
                        _dfc["strike"] = pd.to_numeric(_dfc["strike"], errors="coerce")
                        _dfc["spot"] = pd.to_numeric(_dfc.get("spot"), errors="coerce")
                        _dfc["openInterest"] = pd.to_numeric(_dfc.get("openInterest"), errors="coerce")
                        _dfc["volume"] = pd.to_numeric(_dfc.get("volume"), errors="coerce")
                        _dfc["right"] = _dfc["right"].astype(str).str.upper().str.strip()
                        _dfc = _dfc.dropna(subset=["snapshot_utc", "lastPrice", "strike"])
                        if _dfc.empty:
                            st.info("No valid rows after cleanup.")
                        else:
                            _latest_ts = _dfc["snapshot_utc"].max()
                            _earliest_ts = _dfc["snapshot_utc"].min()
                            _latest_day = _latest_ts.date()
                            _days_back = st.slider("History window (days back from latest)", 0, 30, 2, key="paper_chain_days")
                            _start_ts = pd.Timestamp(_latest_day, tz="UTC") - pd.Timedelta(days=int(_days_back))
                            _flt = _dfc[_dfc["snapshot_utc"] >= _start_ts].copy()
                            if _flt.empty:
                                st.info("No rows in selected date window.")
                            else:
                                _latest = _flt[_flt["snapshot_utc"] == _flt["snapshot_utc"].max()].copy()
                                _spot = pd.to_numeric(_latest.get("spot"), errors="coerce").dropna().median() if "spot" in _latest.columns else np.nan
                                if pd.isna(_spot):
                                    _spot = _latest["strike"].median()
                                _latest["dist_atm"] = (_latest["strike"] - float(_spot)).abs()
                                _k_default = sorted(_latest.sort_values("dist_atm")["strike"].dropna().unique().tolist())[:4]
                                _strikes_all = sorted(_flt["strike"].dropna().unique().tolist())
                                _pick_strikes = st.multiselect(
                                    "Strike filter (empty = auto-ATM set)",
                                    _strikes_all,
                                    default=_k_default,
                                    key="paper_chain_strikes",
                                )
                                _rights = st.multiselect("Right", ["C", "P"], default=["C", "P"], key="paper_chain_rights")
                                _view = _flt[_flt["right"].isin(_rights)].copy()
                                if _pick_strikes:
                                    _view = _view[_view["strike"].isin([float(x) for x in _pick_strikes])]
                                else:
                                    _view = _view[_view["strike"].isin(_k_default)]
                                if _view.empty:
                                    st.info("No rows after strike/right filters.")
                                else:
                                    _c1, _c2, _c3 = st.columns(3)
                                    with _c1:
                                        st.metric("Earliest", str(_earliest_ts))
                                    with _c2:
                                        st.metric("Latest", str(_latest_ts))
                                    with _c3:
                                        st.metric("Approx spot", f"{float(_spot):,.2f}")
                                    _latest_view = _view[_view["snapshot_utc"] == _latest_ts].copy()
                                    _show_cols = [c for c in ["snapshot_utc", "right", "strike", "security_id", "lastPrice", "bid", "ask", "volume", "openInterest"] if c in _latest_view.columns]
                                    st.dataframe(
                                        _latest_view[_show_cols].sort_values(["right", "strike"]),
                                        width="stretch",
                                        hide_index=True,
                                        height=220,
                                    )
                                    _view["series"] = _view["right"] + "@" + _view["strike"].map(lambda x: f"{float(x):.0f}")
                                    _view = _view.sort_values("snapshot_utc")
                                    _lp = _view.pivot_table(index="snapshot_utc", columns="series", values="lastPrice", aggfunc="last").tail(240)
                                    st.markdown("Premium trend")
                                    if not _lp.empty:
                                        st.line_chart(_lp, height=220)
                                    _oi = _view.pivot_table(index="snapshot_utc", columns="series", values="openInterest", aggfunc="last").tail(240)
                                    _vol = _view.pivot_table(index="snapshot_utc", columns="series", values="volume", aggfunc="last").tail(240)
                                    st.markdown("OI trend")
                                    if not _oi.empty:
                                        st.line_chart(_oi, height=180)
                                    st.markdown("Volume trend")
                                    if not _vol.empty:
                                        st.line_chart(_vol, height=180)
                                    st.download_button(
                                        "Download filtered chain slice (CSV)",
                                        data=_view.to_csv(index=False).encode("utf-8"),
                                        file_name=f"{_pick.stem}_filtered.csv",
                                        mime="text/csv",
                                        key="paper_chain_dl_csv",
                                    )

    with st.expander("Paper automation lifecycle (entry → SL/TP/trailing/lock)", expanded=False):
        st.caption("Use latest engine/analyzer output, then update with current premium to auto-check exit rules.")
        auto_journal = st.checkbox("Auto-save lifecycle updates to paper journal", value=True, key="paper_auto_lifecycle_journal")
        if "paper_auto_pos" not in st.session_state:
            st.session_state["paper_auto_pos"] = {}

        src_opts = ["Use latest engine card", "Use latest analyzer plan", "Manual setup"]
        src_pick = st.selectbox("Position source", src_opts, key="paper_auto_src")
        seed: dict[str, Any] = {}
        if src_pick == "Use latest engine card":
            seed = dict(st.session_state.get("idx_engine_last") or {})
        elif src_pick == "Use latest analyzer plan":
            _tail = read_paper_journal_tail(60)
            _cand = next((x for x in _tail if str(x.get("event")) in ("index_chain_analyzer_plan", "index_strategy_engine_card")), {})
            seed = dict(_cand or {})

        _entry = float(seed.get("entry_premium_est") or st.session_state.get("paper_auto_entry", 100.0))
        _lot = int(seed.get("lot_size") or st.session_state.get("paper_auto_lot", 1))
        _sl = float(seed.get("sl_pct") or st.session_state.get("paper_auto_sl", 25.0))
        _tp = float(seed.get("profit_pct") or st.session_state.get("paper_auto_tp", 40.0))
        _trs = float(seed.get("trail_start_pct") or st.session_state.get("paper_auto_trs", 20.0))
        _trg = float(seed.get("trail_giveback_pct") or st.session_state.get("paper_auto_trg", 30.0))
        _lock = float(seed.get("lock_profit_after_gain_pct") or st.session_state.get("paper_auto_lock", 15.0))
        _cid = str(seed.get("selected_contract_security_id") or "")

        a1, a2, a3, a4 = st.columns(4)
        with a1:
            _entry = st.number_input("Entry premium", min_value=0.01, value=float(_entry), step=0.05, key="paper_auto_entry")
        with a2:
            _lot = st.number_input("Lot size", min_value=1, value=int(_lot), step=1, key="paper_auto_lot")
        with a3:
            _sl = st.number_input("SL %", min_value=0.0, max_value=95.0, value=float(_sl), step=1.0, key="paper_auto_sl")
        with a4:
            _tp = st.number_input("TP %", min_value=1.0, max_value=500.0, value=float(_tp), step=1.0, key="paper_auto_tp")
        b1, b2, b3 = st.columns(3)
        with b1:
            _trs = st.number_input("Trail start %", min_value=1.0, max_value=500.0, value=float(_trs), step=1.0, key="paper_auto_trs")
        with b2:
            _trg = st.number_input("Trail giveback %", min_value=1.0, max_value=95.0, value=float(_trg), step=1.0, key="paper_auto_trg")
        with b3:
            _lock = st.number_input("Lock after gain %", min_value=0.0, max_value=300.0, value=float(_lock), step=1.0, key="paper_auto_lock")
        _cseg = st.selectbox("Contract segment (for Dhan LTP)", ["NSE_FNO", "IDX_I", "NSE_EQ", "BSE_EQ"], index=0, key="paper_auto_seg")
        _cid = st.text_input("Contract security_id (for Dhan LTP)", value=_cid, key="paper_auto_cid")

        if st.button("Start / reset paper position", key="paper_auto_start"):
            st.session_state["paper_auto_pos"] = {
                "status": "OPEN",
                "entry": float(_entry),
                "lot_size": int(_lot),
                "sl_pct": float(_sl),
                "tp_pct": float(_tp),
                "trail_start_pct": float(_trs),
                "trail_giveback_pct": float(_trg),
                "lock_after_gain_pct": float(_lock),
                "peak_price": float(_entry),
                "trail_armed": False,
                "lock_floor_price": None,
                "contract_segment": str(_cseg),
                "contract_security_id": str(_cid).strip(),
            }
            if auto_journal:
                append_paper_journal({"event": "paper_lifecycle_start", **st.session_state["paper_auto_pos"]})
            st.success("Paper position started.")

        _p = dict(st.session_state.get("paper_auto_pos") or {})
        if _p:
            st.json(_p)
            _cur = st.number_input("Current premium (manual tick)", min_value=0.0, value=float(_p.get("entry", 0.0)), step=0.05, key="paper_auto_cur")
            _dcid, _dtok = resolve_dhan_credentials(
                str(st.session_state.get("dhan_cid_in", "")),
                str(st.session_state.get("dhan_tok_in", "")),
            )
            if st.button("Fetch one Dhan LTP tick", key="paper_auto_fetch_ltp"):
                if not _dcid or not _dtok:
                    st.error("Dhan credentials missing.")
                else:
                    try:
                        from paper_risk_dhan import fetch_ltp_once
                    except ImportError:
                        st.error("`paper_risk_dhan.py` missing.")
                    else:
                        sid_txt = str(_p.get("contract_security_id") or "").strip()
                        if not sid_txt.isdigit():
                            st.error("Set numeric contract security_id first.")
                        else:
                            ltp, err_l = fetch_ltp_once(_dcid, _dtok, str(_p.get("contract_segment", "NSE_FNO")), int(sid_txt))
                            if ltp is None:
                                st.error(err_l or "No LTP")
                            else:
                                st.session_state["paper_auto_cur"] = float(ltp)
                                st.success(f"Latest LTP: {ltp}")
                                st.rerun()

            if st.button("Apply lifecycle step", key="paper_auto_step"):
                if str(_p.get("status")) != "OPEN":
                    st.info("Position is closed. Reset/start to open again.")
                else:
                    entry = float(_p.get("entry", 0.0))
                    cur = float(st.session_state.get("paper_auto_cur", _cur))
                    peak = float(_p.get("peak_price", entry))
                    peak = max(peak, cur)
                    gain_pct = ((cur - entry) / entry * 100.0) if entry > 0 else 0.0
                    sl_line = entry * (1.0 - float(_p.get("sl_pct", 25.0)) / 100.0)
                    tp_line = entry * (1.0 + float(_p.get("tp_pct", 40.0)) / 100.0)
                    trail_start = float(_p.get("trail_start_pct", 20.0))
                    trail_give = float(_p.get("trail_giveback_pct", 30.0))
                    lock_after = float(_p.get("lock_after_gain_pct", 15.0))
                    trail_armed = bool(_p.get("trail_armed", False)) or (gain_pct >= trail_start)
                    trail_floor = peak * (1.0 - trail_give / 100.0) if trail_armed else None
                    lock_floor = _p.get("lock_floor_price")
                    if gain_pct >= lock_after and entry > 0 and lock_after > 0:
                        lock_floor = max(float(lock_floor or 0.0), entry * (1.0 + lock_after / 100.0))

                    exit_reason = ""
                    if cur <= sl_line:
                        exit_reason = "STOP_LOSS"
                    elif cur >= tp_line:
                        exit_reason = "TARGET_HIT"
                    elif trail_floor is not None and cur <= float(trail_floor):
                        exit_reason = "TRAILING_STOP"
                    elif lock_floor is not None and cur <= float(lock_floor):
                        exit_reason = "LOCK_PROFIT_EXIT"

                    _p["peak_price"] = peak
                    _p["trail_armed"] = trail_armed
                    _p["lock_floor_price"] = lock_floor
                    _p["last_premium"] = cur
                    _p["gain_pct"] = round(gain_pct, 3)
                    _p["pnl_inr"] = round((cur - entry) * int(_p.get("lot_size", 1)), 2)
                    _p["trail_floor_price"] = round(float(trail_floor), 3) if trail_floor is not None else None
                    if exit_reason:
                        _p["status"] = "CLOSED"
                        _p["exit_reason"] = exit_reason
                    st.session_state["paper_auto_pos"] = _p
                    if auto_journal:
                        append_paper_journal({"event": "paper_lifecycle_step", **_p})
                    if exit_reason:
                        st.success(f"Paper position closed: {exit_reason}")
                    else:
                        st.info("Lifecycle updated (position still OPEN).")
                    st.rerun()

    syms_in = st.text_area(
        "Underlyings (one Yahoo ticker per line, e.g. ^NSEI, RELIANCE.NS)",
        value="^NSEI\nRELIANCE.NS",
        height=200,
        key="paper_syms_in",
    )
    delay_p = st.slider("Delay between Yahoo 15m pulls (s)", 0.08, 0.45, 0.12, key="paper_delay")

    if st.button("Run signals + save journal (1 lot long + 1 lot short per side)", type="primary", key="paper_run_save"):
        lot_map, lot_err = load_nse_fo_lot_map()
        names = [x.strip() for x in syms_in.splitlines() if x.strip()]
        sig_cfg = _signal_filter_cfg_from_state()
        prog = st.progress(0.0, text="Paper scan…")
        for i, sym in enumerate(names):
            row = core_unified_signal_row(sym, signal_filters=sig_cfg)
            lot_sh = lot_for_underlying(sym, lot_map)
            lot_resolved = lot_sh is not None and int(lot_sh) > 0
            if not lot_resolved:
                lot_sh = 1
            last_px = row.get("last_15m")
            try:
                notional = float(last_px) * float(lot_sh) if last_px is not None else None
            except (TypeError, ValueError):
                notional = None
            journal = {
                "event": "paper_options_vertical_1lot_per_leg",
                "yahoo_symbol": sym,
                "nse_underlying": nse_symbol_from_yahoo_under(sym),
                "instrument_guess": row.get("instrument_guess"),
                "paper_market_bias": row.get("paper_market_bias"),
                "paper_structure": row.get("paper_structure"),
                "paper_long_leg": row.get("paper_long_leg"),
                "paper_short_leg": row.get("paper_short_leg"),
                "paper_lots_per_leg": row.get("paper_lots_per_leg"),
                "15m_bias": row.get("15m_bias"),
                "lot_size_shares": int(lot_sh),
                "lot_from_nse_csv": lot_resolved,
                "lot_map_error": lot_err,
                "last_15m": last_px,
                "15m_score": row.get("15m_score"),
                "logic": row.get("logic"),
                "smc_error": row.get("error"),
                "approx_notional_inr": round(notional, 2) if notional is not None else None,
            }
            append_paper_journal(journal)
            prog.progress((i + 1) / max(len(names), 1), text=sym)
            time.sleep(float(delay_p))
        prog.empty()
        st.success(f"Appended **{len(names)}** row(s) to `{PAPER_JOURNAL_FILE.name}`.")

    st.divider()
    tail = read_paper_journal_tail(400)
    st.markdown("**Paper lifecycle summary (latest events)**")
    _life = [x for x in tail if str(x.get("event", "")).startswith("paper_lifecycle_")]
    if not _life:
        st.caption("No lifecycle events yet. Use Paper automation lifecycle section.")
    else:
        dfl = pd.DataFrame(_life)
        keep_l = [
            c
            for c in (
                "saved_at_utc",
                "event",
                "status",
                "entry",
                "last_premium",
                "gain_pct",
                "pnl_inr",
                "exit_reason",
                "lot_size",
                "sl_pct",
                "tp_pct",
                "trail_start_pct",
                "trail_giveback_pct",
                "lock_after_gain_pct",
                "contract_security_id",
            )
            if c in dfl.columns
        ]
        st.dataframe(dfl[keep_l], width="stretch", hide_index=True, height=220)

    st.divider()
    st.markdown("**Recent journal (newest first)**")
    if PAPER_JOURNAL_FILE.is_file():
        st.download_button(
            "Download full journal file (`paper_journal.jsonl`)",
            data=PAPER_JOURNAL_FILE.read_bytes(),
            file_name="paper_journal.jsonl",
            mime="application/x-ndjson",
            key="paper_dl_jsonl",
        )
    if not tail:
        st.info("No journal lines yet — run the button above.")
    else:
        dfj = pd.DataFrame(tail)
        st_struct = dfj["paper_structure"] if "paper_structure" in dfj.columns else pd.Series(np.nan, index=dfj.index)
        st_struct = st_struct.replace("", np.nan)
        if "paper_instruction" in dfj.columns:
            _m_ins = {
                "LONG_1_LOT_CE": "LONG_CALL_SHORT_PUT",
                "LONG_1_LOT_PE": "LONG_PUT_SHORT_CALL",
                "NO_OPTION_LEG": "NO_TRADE",
            }
            from_ins = dfj["paper_instruction"].astype(str).str.strip().map(_m_ins).replace("", np.nan)
            st_struct = st_struct.fillna(from_ins)
        if "paper_call_put" in dfj.columns:
            cp = dfj["paper_call_put"].astype(str).str.strip().str.upper()
            from_cp = cp.map(
                {"CALL": "LONG_CALL_SHORT_PUT", "PUT": "LONG_PUT_SHORT_CALL", "NO_TRADE": "NO_TRADE", "NONE": "NO_TRADE"}
            )
            st_struct = st_struct.fillna(from_cp)
        dfj["paper_structure"] = st_struct
        _bias_map = {
            "LONG_CALL_SHORT_PUT": "BULLISH",
            "LONG_PUT_SHORT_CALL": "BEARISH",
            "NO_TRADE": "NEUTRAL",
            "NAN": "NEUTRAL",
        }
        psu = dfj["paper_structure"].astype(str).str.strip().str.upper()
        mb = psu.map(_bias_map).fillna("NEUTRAL")
        if "paper_market_bias" in dfj.columns:
            dfj["paper_market_bias"] = dfj["paper_market_bias"].fillna(mb)
        else:
            dfj["paper_market_bias"] = mb
        long_guess = psu.map(
            {"LONG_CALL_SHORT_PUT": "CALL", "LONG_PUT_SHORT_CALL": "PUT", "NO_TRADE": "NONE"}
        ).fillna("NONE")
        short_guess = psu.map(
            {"LONG_CALL_SHORT_PUT": "PUT", "LONG_PUT_SHORT_CALL": "CALL", "NO_TRADE": "NONE"}
        ).fillna("NONE")
        if "paper_long_leg" in dfj.columns:
            dfj["paper_long_leg"] = dfj["paper_long_leg"].fillna(long_guess)
        else:
            dfj["paper_long_leg"] = long_guess
        if "paper_short_leg" in dfj.columns:
            dfj["paper_short_leg"] = dfj["paper_short_leg"].fillna(short_guess)
        else:
            dfj["paper_short_leg"] = short_guess
        if "paper_lots_per_leg" not in dfj.columns:
            dfj["paper_lots_per_leg"] = 1
        prefer = [
            "saved_at_utc",
            "yahoo_symbol",
            "paper_market_bias",
            "paper_structure",
            "paper_long_leg",
            "paper_short_leg",
            "paper_lots_per_leg",
            "lot_size_shares",
            "lot_from_nse_csv",
            "15m_bias",
            "last_15m",
            "15m_score",
            "approx_notional_inr",
            "smc_error",
        ]
        cols = [c for c in prefer if c in dfj.columns] + [c for c in dfj.columns if c not in prefer]
        st.dataframe(dfj[cols], width="stretch", height=420, hide_index=True)


def _prm_intrinsic_ce(s: np.ndarray, k: float) -> np.ndarray:
    return np.maximum(s - float(k), 0.0)


def _prm_intrinsic_pe(s: np.ndarray, k: float) -> np.ndarray:
    return np.maximum(float(k) - s, 0.0)


def _prm_pnl_expiry_intrinsic(
    spot: np.ndarray,
    strike: float,
    is_call: bool,
    is_long: bool,
    prem_per_share: float,
    qty_shares: int,
) -> np.ndarray:
    """P&L in INR if option value = intrinsic only (expiry-style), vs premium paid/received at entry."""
    intr = _prm_intrinsic_ce(spot, strike) if is_call else _prm_intrinsic_pe(spot, strike)
    sign = 1.0 if is_long else -1.0
    return sign * (intr - float(prem_per_share)) * float(qty_shares)


def _prm_pnl_delta_linear(
    spot: np.ndarray,
    spot0: float,
    delta_per_share: float,
    qty_shares: int,
    is_long: bool,
) -> np.ndarray:
    """First-order mark: P&L ≈ qty * dir * delta * (S-S0) from entry (ignores gamma/theta)."""
    sign = 1.0 if is_long else -1.0
    return float(qty_shares) * sign * float(delta_per_share) * (spot - float(spot0))


def _prm_trailing_exit_series(pnl: np.ndarray, start_profit_inr: float, giveback_inr: float) -> np.ndarray:
    """
    One-pass trail along scenarios (low spot → high): arm when P&L first reaches `start_profit_inr`,
    then if P&L falls more than `giveback_inr` below the running peak, lock exit at peak−giveback.
    """
    n = len(pnl)
    out = np.array(pnl, dtype=float, copy=True)
    if giveback_inr <= 0 or start_profit_inr <= 0:
        return out
    peak = -float("inf")
    armed = False
    exit_level: float | None = None
    for i in range(n):
        p = float(pnl[i])
        if exit_level is not None:
            out[i:] = exit_level
            break
        if not armed:
            if p >= start_profit_inr:
                armed = True
                peak = p
        else:
            peak = max(peak, p)
            if p < peak - float(giveback_inr):
                exit_level = peak - float(giveback_inr)
                out[i:] = exit_level
                break
    return out


def render_profit_risk_matrix_section() -> None:
    """Streamlit UI: CE/PE, long/short, lot, SL/TP, trailing, reach-profit highlight (planning models)."""
    st.markdown(
        "**Profit & risk matrix (planning)** — expiry-style **intrinsic** P&L plus optional **delta** line. "
        "Does **not** place broker SL/TP/trailing orders; use your terminal for that."
    )
    c1, c2 = st.columns(2)
    with c1:
        right = st.radio("Option type", ["CE (Call)", "PE (Put)"], horizontal=True, key="prm_right")
    with c2:
        side = st.radio("Position", ["BUY (Long)", "SELL (Short)"], horizontal=True, key="prm_side")
    is_call = right.startswith("CE")
    is_long = side.startswith("BUY")

    r1, r2, r3 = st.columns(3)
    with r1:
        spot0 = st.number_input("Reference spot (₹)", min_value=1.0, value=24500.0, step=50.0, key="prm_spot0")
    with r2:
        strike = st.number_input("Strike (₹)", min_value=1.0, value=24500.0, step=50.0, key="prm_k")
    with r3:
        prem = st.number_input("Entry premium (₹/share)", min_value=0.0, value=150.0, step=1.0, key="prm_prem")

    l1, l2, l3 = st.columns(3)
    with l1:
        lot_sh = st.number_input("Quantity (shares)", min_value=1, value=65, step=1, key="prm_lotsh")
    with l2:
        nse_sym = st.text_input("NSE symbol for auto lot (optional)", value="", key="prm_nse", placeholder="NIFTY / RELIANCE")
    with l3:
        dhan_sid_lot = st.number_input("Dhan underlying id for lot (0=skip)", min_value=0, value=0, step=1, key="prm_dhan_sid")

    b1, b2 = st.columns(2)
    with b1:
        if st.button("Apply lot from NSE contract file", key="prm_lot_nse"):
            sym = (nse_sym or "").strip().upper()
            if sym:
                lm, _ = load_nse_fo_lot_map()
                q = lm.get(sym)
                if q:
                    st.session_state.prm_lotsh = int(q)
                    st.rerun()
                else:
                    st.warning("Symbol not found in latest NSE contract file.")
    with b2:
        if st.button("Apply lot from Dhan scrip file", key="prm_lot_dhan"):
            ds = int(st.session_state.get("prm_dhan_sid", 0) or 0)
            if ds > 0:
                q = dhan_lot_for_security_id(ds)
                if q:
                    st.session_state.prm_lotsh = int(q)
                    st.rerun()
                else:
                    st.warning("Could not resolve lot for that security id.")
            else:
                st.warning("Set **Dhan underlying id for lot** > 0.")

    st.divider()
    spot_band_pct = st.slider("Spot scenario range (± % around reference)", 1, 25, 8, key="prm_rng")
    npts = st.slider("Number of scenario points", 9, 35, 17, key="prm_npts")
    dlt = st.number_input(
        "Delta (₹ P&L per +₹1 spot move, per share, optional linear leg)",
        min_value=-2.0,
        max_value=2.0,
        value=0.45,
        step=0.05,
        help="Rough; long ITM call often <1. Use 0 to hide delta column.",
        key="prm_delta",
    )

    st.subheader("Risk targets (INR on full position)")
    t1, t2, t3, t4 = st.columns(4)
    with t1:
        sl_inr = st.number_input("Max loss (SL budget) ₹", min_value=0.0, value=50000.0, step=1000.0, key="prm_sl")
    with t2:
        tp_inr = st.number_input("Take-profit target ₹", min_value=0.0, value=75000.0, step=1000.0, key="prm_tp")
    with t3:
        reach_inr = st.number_input("Highlight **reach profit** at ≥ ₹", min_value=0.0, value=50000.0, step=1000.0, key="prm_reach")
    with t4:
        trail_start = st.number_input("Trailing: arm after +₹ profit", min_value=0.0, value=30000.0, step=1000.0, key="prm_ts")
    giveback = st.number_input(
        "Trailing: giveback from peak (₹) before exit in sim column",
        min_value=0.0,
        value=15000.0,
        step=1000.0,
        key="prm_gb",
    )

    if st.button("Build matrix", type="primary", key="prm_build"):
        pct = float(spot_band_pct) / 100.0
        spots = np.linspace(float(spot0) * (1.0 - pct), float(spot0) * (1.0 + pct), int(npts))
        pnl_i = _prm_pnl_expiry_intrinsic(spots, float(strike), is_call, is_long, float(prem), int(lot_sh))
        if abs(float(dlt)) > 1e-9:
            pnl_d = _prm_pnl_delta_linear(spots, float(spot0), float(dlt), int(lot_sh), is_long)
        else:
            pnl_d = np.full_like(spots, np.nan, dtype=float)
        pnl_tr = _prm_trailing_exit_series(pnl_i, float(trail_start), float(giveback))

        cols_m: dict[str, Any] = {
            "spot": np.round(spots, 2),
            "spot_chg_%": np.round((spots / float(spot0) - 1.0) * 100.0, 2),
            "pnl_expiry_intrinsic_₹": np.round(pnl_i, 0),
            "trail_exit_sim_₹": np.round(pnl_tr, 0),
        }
        if not np.all(np.isnan(pnl_d)):
            cols_m["pnl_delta_linear_₹"] = np.round(pnl_d, 0)
        df = pd.DataFrame(cols_m)
        df["vs_SL"] = df["pnl_expiry_intrinsic_₹"] <= -float(sl_inr) if sl_inr > 0 else False
        df["hit_TP"] = df["pnl_expiry_intrinsic_₹"] >= float(tp_inr) if tp_inr > 0 else False
        df["reach_profit"] = df["pnl_expiry_intrinsic_₹"] >= float(reach_inr) if reach_inr > 0 else False

        st.session_state["_prm_last_df"] = df
        st.session_state["_prm_meta"] = {
            "right": right,
            "side": side,
            "spot0": spot0,
            "strike": strike,
            "prem": prem,
            "lot": lot_sh,
        }
        st.session_state["_prm_reach"] = float(reach_inr)

    df_show = st.session_state.get("_prm_last_df")
    if isinstance(df_show, pd.DataFrame) and not df_show.empty:
        meta = st.session_state.get("_prm_meta") or {}
        reach_v = float(st.session_state.get("_prm_reach") or 0.0)
        st.caption(f"Last built: **{meta.get('right')}** / **{meta.get('side')}** · K={meta.get('strike')} · lot={meta.get('lot')} shares · prem={meta.get('prem')} ₹/sh")

        def _prm_style_bool_block(df: pd.DataFrame) -> pd.DataFrame:
            """Light red (vs SL) and light green (TP / reach) for boolean tick columns in the profit matrix."""
            css = pd.DataFrame("", index=df.index, columns=df.columns)
            if "vs_SL" in df.columns:
                m = df["vs_SL"].astype(bool)
                css.loc[m, "vs_SL"] = "background-color: #ffe0e0; color: #8b2a2a; font-weight: 600;"
            for col in ("hit_TP", "reach_profit"):
                if col not in df.columns:
                    continue
                m = df[col].astype(bool)
                css.loc[m, col] = "background-color: #dff5df; color: #2d5a2d; font-weight: 600;"
            return css

        sty_df = df_show.style.apply(_prm_style_bool_block, axis=None)
        st.dataframe(sty_df, width="stretch", height=420, hide_index=True)
        hi = df_show.loc[df_show["reach_profit"], "spot"]
        if not hi.empty:
            st.success(
                f"**Reach-profit** (intrinsic leg ≥ ₹{reach_v:,.0f}) first hits around spot **{float(hi.iloc[0]):,.2f}** "
                f"(model is simplified)."
            )
        st.caption(
            "SL/TP flags use the **intrinsic** column vs your INR targets. **trail_exit_sim_₹** is a one-pass peak/giveback toy model, not exchange trailing."
        )


def render_india_runner_dashboard() -> None:
    """
    Bot-style status banner in Streamlit (like a terminal header), India-only — no Delta Exchange.
    """
    st.subheader(ui_t("runner_sub"))
    st.caption(ui_t("runner_cap"))

    dc, dt = resolve_dhan_credentials(
        str(st.session_state.get("dhan_cid_in", "")),
        str(st.session_state.get("dhan_tok_in", "")),
    )
    dhan_line = ui_t("dhan_ok_line") if (dc and dt) else ui_t("dhan_bad_line")

    sym = st.text_input(
        ui_t("dash_hero"),
        value=str(st.session_state.get("und_in", "^NSEI")),
        key="dash_hero_sym",
        help="Example: ^NSEI, ^NSEBANK, RELIANCE.NS",
    ).strip()
    tf = st.selectbox(ui_t("dash_tf"), ["1m", "3m", "5m", "15m", "1h"], index=3, key="dash_tf")
    paper_mindset = st.checkbox(
        ui_t("dash_paper"),
        value=True,
        key="dash_paper_mindset",
    )

    m1, m2, m3 = st.columns(3)
    with m1:
        st.metric(ui_t("metric_dhan"), ui_t("on") if (dc and dt) else ui_t("off"))
    with m2:
        st.metric(ui_t("metric_tf"), tf)
    with m3:
        st.metric(ui_t("metric_paper"), ui_t("yes") if paper_mindset else ui_t("no"))

    paper_line = ui_t("runner_paper_yes") if paper_mindset else ui_t("runner_paper_no")
    banner = ui_t("runner_banner").format(dhan_line=dhan_line, paper_line=paper_line, sym=sym, tf=tf)
    st.code(banner, language="text")
    st.caption(ui_t("runner_hi_note"))

    with st.expander("Candlestick chart + VWAP + Fibonacci + pivots (Plotly — zoom/pan)", expanded=False):
        st.caption(
            "**Fibonacci:** swing range on the last ~120 bars — lowest low ↔ highest high as anchors, standard retracement levels. "
            "**Pivots:** classical **P / R1–R3 / S1–S3** from **prior IST session** daily H/L/C (second-last calendar day when two+ days exist). "
            "**VWAP** = same IST session logic as the VIX·VWAP engine. Data: **Yahoo** OHLC."
        )
        if go is None:
            st.warning("Install **plotly** for charts: `pip install plotly` (see `requirements.txt`).")
        else:
            y_iv, y_period, y_note = chart_tf_to_yahoo_params(tf)
            if y_note:
                st.caption(y_note)
            if st.button("Load / refresh chart", type="secondary", key="dash_chart_btn"):
                raw_c = fetch_yahoo_intraday(sym, y_iv, y_period)
                if raw_c is None or raw_c.empty:
                    st.warning("No intraday data returned — check symbol or try another timeframe.")
                else:
                    d_c = add_ist_session_vwap(raw_c)
                    if d_c.empty:
                        st.warning("Could not compute VWAP for this series.")
                    else:
                        d_c.columns = [str(c).lower() for c in d_c.columns]
                        last_px = float(d_c["close"].iloc[-1]) if "close" in d_c.columns else float("nan")
                        vw_px = float(d_c["vwap"].iloc[-1]) if "vwap" in d_c.columns else float("nan")
                        atr_v = atr_last(d_c, 14)
                        c1, c2, c3, c4 = st.columns(4)
                        c1.metric("Last", f"{last_px:,.2f}" if np.isfinite(last_px) else "—")
                        c2.metric("VWAP", f"{vw_px:,.2f}" if np.isfinite(vw_px) else "—")
                        c3.metric("ATR(14)", f"{atr_v:,.2f}" if atr_v is not None else "—")
                        c4.metric("Bars", str(len(d_c)))
                        ttl = f"{sym} · Yahoo {y_iv} · {y_period} (VWAP + Fib + pivots)"
                        fig = make_candle_vwap_fib_pivot_figure(d_c, ttl)
                        if fig is None:
                            st.warning("Not enough OHLC rows to plot.")
                        else:
                            st.plotly_chart(fig, width="stretch", key="dash_plotly_candles")


def render_india_vix_vwap_multi_engine() -> None:
    """Streamlit tab: India VIX level + batch IST VWAP / tags for many underlyings (options/futures context = same symbols)."""
    st.subheader(ui_t("vv_sub"))
    st.caption(ui_t("vv_cap"))

    vx = fetch_india_vix_snapshot()
    c1, c2, c3 = st.columns(3)
    with c1:
        if vx.get("error"):
            st.metric(ui_t("vv_metric_vix"), "—")
            st.caption(vx["error"])
        else:
            st.metric(
                ui_t("vv_metric_vix"),
                f"{float(vx['last']):.2f}" if vx.get("last") is not None else "—",
                delta=f"{float(vx['chg_1d_pct']):+.2f}%" if vx.get("chg_1d_pct") is not None else None,
            )
    with c2:
        st.metric(ui_t("vv_metric_src"), ui_t("vv_src_daily"))
    with c3:
        st.caption(ui_t("vv_hint"))

    st.divider()
    sym_txt = st.text_area(
        ui_t("vv_sym_label"),
        value="\n".join(INDIA_INDICES_DEFAULT[:2] + NIFTY50_YAHOO[:10]),
        height=220,
        key="vv_syms",
    )
    iv = st.selectbox(ui_t("vv_iv"), ["1m", "3m", "5m", "15m", "30m", "60m"], index=2, key="vv_iv")
    pd_ = st.selectbox(ui_t("vv_pd"), ["5d", "10d", "14d", "30d"], index=1, key="vv_pd")
    mx = st.slider(ui_t("vv_mx"), 1, 60, 25, key="vv_mx")
    dly = st.slider(ui_t("vv_dly"), 0.03, 0.35, 0.1, key="vv_dly")

    if st.button(ui_t("vv_run"), type="primary", key="vv_run"):
        syms = [x.strip() for x in sym_txt.splitlines() if x.strip()][: int(mx)]
        vix_lv = float(vx["last"]) if vx.get("last") is not None and not vx.get("error") else None
        rows: list[dict[str, Any]] = []
        prog = st.progress(0.0, text=ui_t("vv_prog"))
        for i, s in enumerate(syms):
            rows.append(multi_engine_row(s, str(iv), str(pd_), vix_lv))
            prog.progress((i + 1) / max(len(syms), 1), text=s)
            time.sleep(float(dly))
        prog.empty()
        st.session_state["_vv_last"] = pd.DataFrame(rows)

    out = st.session_state.get("_vv_last")
    if isinstance(out, pd.DataFrame) and not out.empty and "error" in out.columns:
        ok = out[out["error"].isna()].copy()
        bad = out[out["error"].notna()].copy()
        if not ok.empty:
            show_cols = [
                c
                for c in ("symbol", "last", "vwap", "vs_vwap_pct", "engine_tag", "india_vix", "bars")
                if c in ok.columns
            ]
            st.dataframe(ok[show_cols], width="stretch", height=480, hide_index=True)
            st.download_button(
                ui_t("vv_dl"),
                ok.to_csv(index=False).encode("utf-8"),
                file_name="india_vix_vwap_multi_engine.csv",
                mime="text/csv",
                key="vv_dl",
            )
        if not bad.empty:
            st.caption(ui_t("vv_bad_sym"))
            st.dataframe(bad[["symbol", "error"]], width="stretch", hide_index=True)


def inject_streamlit_background_theme(mode: str) -> None:
    """
    In-app **Light (white)** vs **Dark** page chrome.
    **Dark** applies a broad CSS layer so most widgets match (Streamlit + Base Web).
    Note: Plotly charts keep their own template; Arrow dataframes may still use a light grid in some builds.
    """
    m = str(mode or "").strip()
    is_dark = m == ui_t("theme_dark") or m.lower() == "dark"
    if is_dark:
        css = """
<style>
    /* Shell */
    .stApp, div[data-testid="stAppViewContainer"], section[data-testid="stAppViewContainer"] > div {
        background-color: #0e1117 !important;
        color: #e6edf3 !important;
    }
    header[data-testid="stHeader"] {
        background-color: #0e1117 !important;
        border-bottom: 1px solid #30363d !important;
    }
    div[data-testid="stToolbar"] {
        background-color: #0e1117 !important;
    }
    section[data-testid="stSidebar"], section[data-testid="stSidebar"] > div {
        background-color: #161b22 !important;
        color: #e6edf3 !important;
    }
    .main .block-container, section.main {
        background-color: #0e1117 !important;
        color: #e6edf3 !important;
    }
    /* Typography */
    .main .stMarkdown, .main .stMarkdown p, .main .stMarkdown li, .main .stMarkdown span,
    .stCaption, [data-testid="stCaptionContainer"] {
        color: #c9d1d9 !important;
    }
    .main h1, .main h2, .main h3, .main h4 {
        color: #f0f6fc !important;
    }
    a, a:visited { color: #58a6ff !important; }
    pre, code {
        background-color: #161b22 !important;
        color: #e6edf3 !important;
        border: 1px solid #30363d !important;
    }
    /* Metrics */
    div[data-testid="stMetric"] label { color: #8b949e !important; }
    div[data-testid="stMetric"] div[data-testid="stMetricValue"] { color: #f0f6fc !important; }
    /* Tabs */
    [data-testid="stTabs"] [data-baseweb="tab-list"] { background-color: #161b22 !important; }
    [data-testid="stTabs"] button, [data-testid="stTabs"] [role="tab"] {
        color: #e6edf3 !important;
        background-color: transparent !important;
    }
    [data-testid="stTabs"] [aria-selected="true"] {
        color: #58a6ff !important;
        border-bottom-color: #58a6ff !important;
    }
    /* Expanders */
    details {
        background-color: #161b22 !important;
        border: 1px solid #30363d !important;
        border-radius: 6px !important;
    }
    summary, summary span, summary p {
        color: #f0f6fc !important;
    }
    /* Alerts */
    div[data-testid="stAlert"] {
        background-color: #21262d !important;
        color: #e6edf3 !important;
        border: 1px solid #30363d !important;
    }
    /* Form controls (Base Web) */
    div[data-baseweb="select"] > div, div[data-baseweb="input"] > div, div[data-baseweb="textarea"] > div {
        background-color: #21262d !important;
        border-color: #30363d !important;
        color: #f0f6fc !important;
    }
    input, textarea {
        background-color: #21262d !important;
        color: #f0f6fc !important;
        border-color: #30363d !important;
    }
    label, [data-baseweb="radio"] label, [data-baseweb="checkbox"] label {
        color: #c9d1d9 !important;
    }
    /* Sliders */
    div[data-testid="stSlider"] { color: #e6edf3 !important; }
    div[data-testid="stSlider"] [data-baseweb="slider"] [role="slider"] {
        background-color: #58a6ff !important;
    }
    /* Buttons (keep visible contrast) */
    div[data-testid="column"] button[kind="secondary"], button[kind="secondary"] {
        background-color: #21262d !important;
        color: #e6edf3 !important;
        border: 1px solid #30363d !important;
    }
    /* HTML / styled tables inside app */
    div[data-testid="stHtml"] table {
        background-color: #161b22 !important;
        color: #e6edf3 !important;
    }
    div[data-testid="stHtml"] th, div[data-testid="stHtml"] td {
        border-color: #30363d !important;
        color: #e6edf3 !important;
    }
    /* Dataframe / table containers (outer chrome) */
    [data-testid="stDataFrame"], [data-testid="stTable"], div[data-testid="stDataFrame"] > div {
        background-color: #161b22 !important;
    }
</style>
"""
    else:
        css = """
<style>
    .stApp, div[data-testid="stAppViewContainer"] {
        background-color: #ffffff !important;
    }
    section[data-testid="stSidebar"] > div {
        background-color: #f6f8fa !important;
    }
    .main .block-container {
        color: #1f2328;
    }
</style>
"""
    st.markdown(css, unsafe_allow_html=True)


def render_workflow_risk_tab() -> None:
    """Streamlit tab: architecture, AUTO vs MANUAL, and where risk tools live."""
    st.subheader(ui_t("wf_sub"))
    st.caption(ui_t("wf_cap"))
    st.markdown(WORKFLOW_RISK_STREAMLIT_DOC)
    st.divider()
    st.markdown("### Before you size up (checklist)")
    st.markdown(
        "- Set **max loss per trade and per day** in your **broker** (this app does not push SL/TP to the exchange).\n"
        "- Reconcile **lot × premium** in **F&O → Profit matrix** (planning numbers only).\n"
        "- Glance **India VIX · VWAP** for session / volatility context.\n"
        "- Respect **Dhan rate limits** and Yahoo throttling when scanning many symbols."
    )


def load_app_brand() -> dict[str, Any]:
    out = dict(APP_BRAND_DEFAULTS)
    if APP_BRAND_FILE.is_file():
        try:
            obj = json.loads(APP_BRAND_FILE.read_text(encoding="utf-8"))
            if isinstance(obj, dict):
                out.update(obj)
        except Exception:
            pass
    return out


def save_app_brand(brand: dict[str, Any]) -> tuple[bool, str]:
    try:
        APP_BRAND_FILE.write_text(json.dumps(brand, ensure_ascii=False, indent=2), encoding="utf-8")
        return True, f"Saved to `{APP_BRAND_FILE.name}`"
    except Exception as ex:
        return False, f"Failed to save brand config: {ex}"


def _device_fingerprint() -> str:
    raw = f"{uuid.getnode()}|{os.environ.get('COMPUTERNAME', '')}|{os.name}|{sys.platform}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _license_store_path(brand: dict[str, Any]) -> Path:
    rel = str(brand.get("license_store_path", "licenses/approved_licenses.json")).strip() or "licenses/approved_licenses.json"
    return Path(__file__).resolve().parent / rel


def _load_license_store(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {"licenses": []}
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(obj, dict) and isinstance(obj.get("licenses"), list):
            return obj
    except Exception:
        pass
    return {"licenses": []}


def _save_license_store(path: Path, store: dict[str, Any]) -> tuple[bool, str]:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(store, ensure_ascii=False, indent=2), encoding="utf-8")
        return True, "saved"
    except Exception as ex:  # noqa: BLE001
        return False, str(ex)


def ensure_license_approved(brand: dict[str, Any]) -> bool:
    if not bool(brand.get("require_license_approval", True)):
        return True
    if st.session_state.get("_my_quant_license_ok") is True:
        return True
    store_path = _license_store_path(brand)
    store = _load_license_store(store_path)
    st.title(str(brand.get("app_name", "Shiva Algo Trading")))
    st.caption("License approval required")
    key = st.text_input("Enter approved license key", value="", key="my_quant_license_key")
    if st.button("Activate License", type="primary", key="my_quant_license_activate_btn"):
        key_in = str(key).strip().upper()
        if not key_in:
            st.error("Enter license key.")
            return False
        licenses = list(store.get("licenses") or [])
        lic_idx = next((i for i, x in enumerate(licenses) if str(x.get("license_key", "")).upper() == key_in), -1)
        if lic_idx < 0:
            st.error("License not approved.")
            return False
        lic = dict(licenses[lic_idx])
        if str(lic.get("status", "")).upper() != "ACTIVE":
            st.error("License is not active.")
            return False
        exp = str(lic.get("expires_at_utc", ""))
        if exp:
            try:
                exp_dt = datetime.fromisoformat(exp.replace("Z", "+00:00"))
                if datetime.now(timezone.utc) > exp_dt:
                    st.error("License expired.")
                    return False
            except Exception:
                pass
        dev = _device_fingerprint()
        devices = list(lic.get("devices") or [])
        max_dev = int(lic.get("max_devices") or 1)
        if dev not in devices:
            if len(devices) >= max_dev:
                st.error("Device limit reached for this license.")
                return False
            devices.append(dev)
            lic["devices"] = devices
            licenses[lic_idx] = lic
            store["licenses"] = licenses
            ok, msg = _save_license_store(store_path, store)
            if not ok:
                st.error(f"Activation failed to persist: {msg}")
                return False
        st.session_state["_my_quant_license_ok"] = True
        st.success("License activated successfully.")
        st.rerun()
    st.info("Ask admin for approved license key.")
    return False


def ensure_login(brand: dict[str, Any]) -> bool:
    if not bool(brand.get("require_login", True)):
        return True
    expected = str(brand.get("login_password", "")).strip()
    if not expected:
        return True
    if st.session_state.get("_my_quant_logged_in") is True:
        return True
    st.title(str(brand.get("app_name", "My Quant Studio")))
    st.caption("Login required")
    pwd = st.text_input("Enter password", type="password", key="my_quant_login_pwd")
    if st.button("Login", type="primary", key="my_quant_login_btn"):
        if str(pwd).strip() == expected:
            st.session_state["_my_quant_logged_in"] = True
            st.success("Login success")
            st.rerun()
        else:
            st.error("Invalid password")
    st.info("Change password in `software_brand.json`.")
    return False


def render_password_change_panel(brand: dict[str, Any]) -> None:
    with st.expander("Security - Change Login Password", expanded=False):
        st.caption("Update software login password from UI.")
        old_pwd = st.text_input("Current password", type="password", key="brand_pwd_old")
        new_pwd = st.text_input("New password", type="password", key="brand_pwd_new")
        new_pwd2 = st.text_input("Confirm new password", type="password", key="brand_pwd_new2")
        if st.button("Update Password", key="brand_pwd_update_btn"):
            current = str(brand.get("login_password", "")).strip()
            if not current:
                st.error("Current password is empty in config. Set one in config first.")
                return
            if str(old_pwd).strip() != current:
                st.error("Current password is incorrect.")
                return
            np = str(new_pwd).strip()
            np2 = str(new_pwd2).strip()
            if len(np) < 4:
                st.error("New password must be at least 4 characters.")
                return
            if np != np2:
                st.error("New password and confirm password do not match.")
                return
            updated = dict(brand)
            updated["login_password"] = np
            ok, msg = save_app_brand(updated)
            if not ok:
                st.error(msg)
                return
            st.success("Password updated successfully. Use new password on next login.")
            st.caption(msg)


def render_exit_software_panel() -> None:
    with st.expander("Exit Software", expanded=False):
        st.caption("Safely stop local server and exit software.")
        confirm = st.text_input('Type "EXIT" to enable shutdown', value="", key="brand_exit_confirm")
        if st.button("Exit Now", key="brand_exit_now_btn", disabled=str(confirm).strip().upper() != "EXIT"):
            try:
                proc = subprocess.Popen(
                    [sys.executable, "run_my_quant_software.py", "stop"],
                    cwd=str(Path(__file__).resolve().parent),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                _ = proc  # keep explicit for lint clarity
                st.success("Shutdown command sent. You can close this browser tab.")
            except Exception as ex:  # noqa: BLE001
                st.error(f"Failed to trigger exit: {ex}")


def render_brand_sidebar(brand: dict[str, Any]) -> None:
    logo = str(brand.get("logo_text", "MQS")).strip() or "MQS"
    name = str(brand.get("app_name", "My Quant Studio")).strip() or "My Quant Studio"
    cap = str(brand.get("app_caption", "")).strip()
    color = str(brand.get("brand_color", "#2E86DE")).strip() or "#2E86DE"
    logo_path = Path(__file__).resolve().parent / str(brand.get("logo_path", "assets/logo.png"))
    if logo_path.is_file():
        st.image(str(logo_path), width=140)
    st.markdown(
        f"""
<div style="padding:10px 12px;border-radius:10px;border:1px solid #30363d;margin-bottom:10px;">
  <div style="display:flex;align-items:center;gap:10px;">
    <div style="width:34px;height:34px;border-radius:8px;background:{color};color:white;display:flex;align-items:center;justify-content:center;font-weight:700;">
      {logo}
    </div>
    <div>
      <div style="font-weight:700;">{name}</div>
      <div style="opacity:0.8;font-size:12px;">{cap}</div>
    </div>
  </div>
</div>
""",
        unsafe_allow_html=True,
    )


def render_brand_splash_once(brand: dict[str, Any]) -> None:
    if not bool(brand.get("show_splash", True)):
        return
    if bool(st.session_state.get("_my_quant_splash_seen", False)):
        return
    title = str(brand.get("splash_title", "Welcome to My Quant Studio")).strip()
    note = str(brand.get("splash_note", "AI-powered paper-first trading platform")).strip()
    color = str(brand.get("brand_color", "#2E86DE")).strip() or "#2E86DE"
    is_blocking = bool(brand.get("splash_blocking", True))
    st.markdown(
        f"""
<div style="padding:14px 16px;border-radius:12px;border:1px solid {color};background:linear-gradient(90deg, {color}22, transparent);margin-bottom:12px;">
  <div style="font-size:18px;font-weight:700;">{title}</div>
  <div style="opacity:0.9;">{note}</div>
</div>
""",
        unsafe_allow_html=True,
    )
    if is_blocking:
        if st.button("Continue to Dashboard", type="primary", key="my_quant_splash_continue_btn"):
            st.session_state["_my_quant_splash_seen"] = True
            st.rerun()
        st.stop()
    st.session_state["_my_quant_splash_seen"] = True


def render_my_ai_platform_tab() -> None:
    st.subheader("My AI Platform (Beta)")
    st.caption("Own AlgoTest-style stack: strategy registry + execution router + backtest + paper automation.")
    if any(x is None for x in (BacktestConfig, run_ema_backtest, save_backtest_csv, load_quant_config, route_signal, RiskLimits, generate_signal, get_strategy_registry)):
        st.error("Quant platform modules not available. Check `quant_platform/` imports.")
        return

    cfg = load_quant_config(Path(__file__).resolve().parent)
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Loop (sec)", f"{float(cfg.loop_seconds):.0f}")
    c2.metric("Daily loss cap", f"₹{float(cfg.max_daily_loss_inr):,.0f}")
    c3.metric("Max open positions", f"{int(cfg.max_open_positions)}")
    c4.metric("Max orders/day", f"{int(cfg.max_orders_per_day)}")

    with st.expander("Automation controls", expanded=True):
        once_col, loop_col = st.columns(2)
        with once_col:
            if st.button("Run paper executor once", key="my_ai_exec_once_btn"):
                proc = subprocess.run(
                    [sys.executable, "-m", "quant_platform.paper_executor", "--once"],
                    cwd=str(Path(__file__).resolve().parent),
                    capture_output=True,
                    text=True,
                    timeout=120,
                )
                st.code((proc.stdout or "").strip() or "(no stdout)")
                if proc.returncode != 0:
                    st.error((proc.stderr or "").strip() or f"executor failed ({proc.returncode})")
        with loop_col:
            st.info("For always-on mode run: `RUN_QUANT_PAPER_AUTOMATION.bat` in project root.")

    with st.expander("Strategy registry + execution router", expanded=True):
        reg = get_strategy_registry() or {}
        names = list(reg.keys())
        if not names:
            st.warning("No strategy registered.")
        else:
            strat = st.selectbox("Strategy", names, index=0, key="my_ai_strategy_name")
            mode = st.radio("Route mode", ["paper", "live"], horizontal=True, key="my_ai_route_mode")
            if st.button("Generate + Route Signal", type="primary", key="my_ai_route_signal_btn"):
                signal = generate_signal(strat, {"paper_journal_path": str(cfg.paper_journal_path)})
                limits = RiskLimits(
                    max_daily_loss_inr=float(cfg.max_daily_loss_inr),
                    max_open_positions=int(cfg.max_open_positions),
                    max_orders_per_day=int(cfg.max_orders_per_day),
                    allow_new_entries=bool(cfg.allow_new_entries),
                )
                routed = route_signal(
                    mode=str(mode).lower(),
                    signal=signal,
                    journal_path=Path(cfg.paper_journal_path),
                    limits=limits,
                )
                st.markdown("**Signal**")
                st.json(signal)
                st.markdown("**Router result**")
                st.json(routed)

    with st.expander("Backtest engine (EMA crossover baseline)", expanded=True):
        b1, b2, b3, b4, b5 = st.columns(5)
        bt_symbol = b1.text_input("Symbol", value="^NSEI", key="my_ai_bt_symbol")
        bt_period = b2.selectbox("Period", ["1mo", "3mo", "6mo", "1y"], index=1, key="my_ai_bt_period")
        bt_interval = b3.selectbox("Interval", ["5m", "15m", "30m", "1h", "1d"], index=1, key="my_ai_bt_interval")
        bt_fast = int(b4.number_input("Fast EMA", min_value=3, max_value=50, value=9, step=1, key="my_ai_bt_fast"))
        bt_slow = int(b5.number_input("Slow EMA", min_value=5, max_value=200, value=21, step=1, key="my_ai_bt_slow"))
        if bt_fast >= bt_slow:
            st.warning("Fast EMA should be lower than Slow EMA.")
        if st.button("Run Backtest", key="my_ai_bt_run_btn", disabled=bt_fast >= bt_slow):
            bt_cfg = BacktestConfig(
                symbol=str(bt_symbol).strip(),
                period=str(bt_period),
                interval=str(bt_interval),
                fast_ema=bt_fast,
                slow_ema=bt_slow,
            )
            bt_frame, bt_metrics = run_ema_backtest(bt_cfg)
            if not bt_metrics or bt_metrics.get("error"):
                st.error(str(bt_metrics.get("error", "Backtest failed")))
            else:
                st.json(bt_metrics)
                show_cols = [c for c in ("Datetime", "close", "ema_fast", "ema_slow", "signal", "equity_curve") if c in bt_frame.columns]
                st.dataframe(bt_frame[show_cols].tail(300), width="stretch", height=320, hide_index=True)
                out_path = Path(__file__).resolve().parent / "backtests" / "ema_last_run.csv"
                save_backtest_csv(bt_frame, out_path)
                st.success(f"Saved backtest: `{out_path.name}`")

    with st.expander("AI retrain pipeline (XGBoost + TensorFlow phase)", expanded=True):
        r1, r2, r3 = st.columns(3)
        chain_glob = r1.text_input("Chain file glob", value="chain_logs/*_chain_rows.csv", key="my_ai_retrain_glob")
        min_rows = int(r2.number_input("Min rows", min_value=50, max_value=500000, value=300, step=50, key="my_ai_retrain_min_rows"))
        out_dir = r3.text_input("Output dir", value="ai_engine/models", key="my_ai_retrain_out")
        h1, h2, h3 = st.columns(3)
        horizon_steps = int(h1.number_input("Horizon steps", min_value=1, max_value=50, value=3, step=1, key="my_ai_retrain_horizon"))
        move_threshold = float(h2.number_input("Move threshold", min_value=0.0001, max_value=0.05, value=0.0008, step=0.0001, format="%.4f", key="my_ai_retrain_move"))
        enable_tf = bool(h3.checkbox("Enable TensorFlow phase", value=True, key="my_ai_retrain_enable_tf"))
        t1, t2 = st.columns(2)
        tf_epochs = int(t1.number_input("TF epochs", min_value=1, max_value=300, value=20, step=1, key="my_ai_retrain_tf_epochs"))
        tf_batch = int(t2.number_input("TF batch size", min_value=8, max_value=512, value=32, step=8, key="my_ai_retrain_tf_batch"))
        if st.button("Run Retrain Pipeline", type="primary", key="my_ai_retrain_run_btn"):
            cmd = [
                sys.executable,
                "-m",
                "ai_engine.retrain_pipeline",
                "--chain-glob",
                str(chain_glob),
                "--out-dir",
                str(out_dir),
                "--horizon-steps",
                str(horizon_steps),
                "--move-threshold",
                str(move_threshold),
                "--min-rows",
                str(min_rows),
                "--tf-epochs",
                str(tf_epochs),
                "--tf-batch-size",
                str(tf_batch),
            ]
            if enable_tf:
                cmd.append("--enable-tf")
            proc = subprocess.run(
                cmd,
                cwd=str(Path(__file__).resolve().parent),
                capture_output=True,
                text=True,
                timeout=1800,
            )
            if proc.stdout:
                st.code(proc.stdout.strip())
            if proc.returncode != 0:
                st.error((proc.stderr or "").strip() or f"retrain failed ({proc.returncode})")
            else:
                st.success("Retrain pipeline completed. Check `ai_engine/models` for latest manifest and model files.")


def build_advanced_profit_matrix_from_plan(plan: dict[str, Any]) -> pd.DataFrame:
    """Advanced profit matrix: SL/TP + reach-profit milestones + trailing stop outcomes."""
    entry = float(plan.get("entry_premium_est") or 0.0)
    lot = int(plan.get("lot_size") or 1)
    sl_price = plan.get("sl_price")
    tp_price = plan.get("profit_target_price")
    tr_start_pct = float(plan.get("trail_start_pct") or 20.0)
    tr_give_pct = float(plan.get("trail_giveback_pct") or 30.0)
    lock_after_pct = float(plan.get("lock_profit_after_gain_pct") or 15.0)
    if entry <= 0 or lot <= 0:
        return pd.DataFrame()

    def _row(scenario: str, exit_price: float, note: str) -> dict[str, Any]:
        pnl_u = float(exit_price - entry)
        return {
            "scenario": scenario,
            "entry": round(entry, 2),
            "exit": round(float(exit_price), 2),
            "pnl_per_unit": round(pnl_u, 2),
            "lot_size": int(lot),
            "pnl_total": round(pnl_u * lot, 2),
            "note": note,
        }

    rows: list[dict[str, Any]] = []
    if sl_price is not None:
        rows.append(_row("Hard SL hit", float(sl_price), "Direct stop-loss exit."))
    if tp_price is not None:
        rows.append(_row("Full TP hit", float(tp_price), "Direct take-profit exit."))

    tp_ref = float(tp_price) if tp_price is not None else float(entry * 1.4)
    move = max(tp_ref - entry, 0.01)
    for lv in (0.25, 0.50, 0.75, 1.00):
        px = entry + move * lv
        rows.append(_row(f"Reach profit {int(lv * 100)}%", px, "Milestone reach-profit booking reference."))

    trail_arm = entry * (1.0 + tr_start_pct / 100.0)
    peak_assumed = max(trail_arm, tp_ref)
    trail_stop_from_peak = peak_assumed * (1.0 - tr_give_pct / 100.0)
    lock_floor = entry * (1.0 + lock_after_pct / 100.0) if lock_after_pct > 0 else entry
    exit_trail = max(trail_stop_from_peak, lock_floor)
    rows.append(
        _row(
            "Trailing profit exit",
            exit_trail,
            f"Trail armed at +{tr_start_pct:.1f}%, giveback {tr_give_pct:.1f}% from assumed peak.",
        )
    )
    rows.append(
        _row(
            "Trailing SL + lock floor",
            lock_floor,
            f"Lock floor after +{lock_after_pct:.1f}% gain; protects minimum booked profit.",
        )
    )
    return pd.DataFrame(rows)


def advanced_profit_summary_from_plan(plan: dict[str, Any]) -> dict[str, Any]:
    pm = build_advanced_profit_matrix_from_plan(plan)
    if pm.empty:
        return {}
    out: dict[str, Any] = {}
    try:
        r25 = pm.loc[pm["scenario"] == "Reach profit 25%"].head(1)
        r50 = pm.loc[pm["scenario"] == "Reach profit 50%"].head(1)
        tr = pm.loc[pm["scenario"] == "Trailing profit exit"].head(1)
        lk = pm.loc[pm["scenario"] == "Trailing SL + lock floor"].head(1)
        sl = pm.loc[pm["scenario"] == "Hard SL hit"].head(1)
        if not r25.empty:
            out["reach25_pnl"] = float(r25.iloc[0]["pnl_total"])
        if not r50.empty:
            out["reach50_pnl"] = float(r50.iloc[0]["pnl_total"])
        if not tr.empty:
            out["trail_exit_pnl"] = float(tr.iloc[0]["pnl_total"])
        if not lk.empty:
            out["lock_floor_pnl"] = float(lk.iloc[0]["pnl_total"])
        if not sl.empty:
            out["sl_pnl"] = float(sl.iloc[0]["pnl_total"])
    except Exception:
        return {}
    return out


def render_index_futures_auto_manual_tab() -> None:
    st.subheader("Index Futures - Auto / Manual")
    st.caption("Separate page for index option-chain reading, signal detection, and paper execution workflow.")
    if DhanHqClient is None:
        st.error("Package `dhanhq` is not installed. Run `pip install dhanhq`.")
        return

    cid, tok = resolve_dhan_credentials(
        str(st.session_state.get("dhan_cid_in", "")),
        str(st.session_state.get("dhan_tok_in", "")),
    )
    if not cid or not tok:
        st.warning("Dhan credentials are required. Fill sidebar Dhan login or `.streamlit/secrets.toml`.")
        return
    cli = DhanHqClient(cid, tok)
    presets: dict[str, dict[str, Any]] = {
        "NIFTY": {"sid": 13, "seg": "IDX_I", "yahoo": "^NSEI"},
        "BANKNIFTY": {"sid": 25, "seg": "IDX_I", "yahoo": "^NSEBANK"},
        "FINNIFTY": {"sid": 27, "seg": "IDX_I", "yahoo": "^NSEFIN"},
        "MIDCPNIFTY": {"sid": 442, "seg": "IDX_I", "yahoo": "^NSEMDCP"},
        "SENSEX": {"sid": 51, "seg": "BSE_EQ", "yahoo": "^BSESN"},
        "BANKEX": {"sid": 69, "seg": "BSE_EQ", "yahoo": "^BSEBANK"},
    }

    m0, m1, m2, m3, m4, m5 = st.columns(6)
    risk_mode = m0.selectbox("Risk mode", ["PERCENT", "POINTS"], index=0, key="if_am_risk_mode")
    wing = int(m1.slider("ATM wing", min_value=3, max_value=8, value=5, step=1, key="if_am_wing"))
    if str(risk_mode).upper() == "POINTS":
        sl_points = float(m2.number_input("SL points", min_value=0.1, value=20.0, step=1.0, key="if_am_sl_points"))
        tp_points = float(m3.number_input("TP points", min_value=0.1, value=30.0, step=1.0, key="if_am_tp_points"))
        sl_pct = 0.0
        tp_pct = 0.0
    else:
        sl_pct = float(m2.number_input("SL %", min_value=1.0, value=25.0, step=1.0, key="if_am_sl"))
        tp_pct = float(m3.number_input("TP %", min_value=1.0, value=40.0, step=1.0, key="if_am_tp"))
        sl_points = 0.0
        tp_points = 0.0
    tr_start = float(m4.number_input("Trail start %", min_value=1.0, value=20.0, step=1.0, key="if_am_trs"))
    tr_give = float(m5.number_input("Trail giveback %", min_value=1.0, value=30.0, step=1.0, key="if_am_trg"))
    l1, l2, l3 = st.columns(3)
    lock_after = float(l1.number_input("Lock profit after gain %", min_value=0.0, value=15.0, step=1.0, key="if_am_lock"))
    lot_override = int(l2.number_input("Lot size override (0 = auto)", min_value=0, value=0, step=1, key="if_am_lot_override"))
    mode = l3.radio("Mode", ["AUTO", "MANUAL"], horizontal=True, key="if_am_mode")

    def _build_plan(win: pd.DataFrame, pressure: dict[str, Any], lot_size: int) -> dict[str, Any]:
        atm_row = win.loc[win["is_ATM"] == True].head(1)  # noqa: E712
        if atm_row.empty:
            atm_row = win.iloc[[len(win) // 2]]
        atm = atm_row.iloc[0]
        bias = str(pressure.get("bias", "NEUTRAL_MIXED"))
        if bias == "BULLISH_CALL_PRESSURE":
            leg, side = "CE", "BUY"
            entry = float(pd.to_numeric(atm.get("CE_lastPrice"), errors="coerce") or 0.0)
            sec_id = str(atm.get("CE_contractSymbol") or "")
        elif bias == "BEARISH_PUT_PRESSURE":
            leg, side = "PE", "BUY"
            entry = float(pd.to_numeric(atm.get("PE_lastPrice"), errors="coerce") or 0.0)
            sec_id = str(atm.get("PE_contractSymbol") or "")
        else:
            leg, side, entry, sec_id = "NONE", "HOLD", 0.0, ""
        if entry > 0:
            if str(risk_mode).upper() == "POINTS":
                _sl_pts = max(0.01, float(sl_points))
                _tp_pts = max(0.01, float(tp_points))
                sl_price = round(max(0.05, entry - _sl_pts), 2)
                tp_price = round(entry + _tp_pts, 2)
                sl_pct_eff = float((_sl_pts / max(entry, 0.01)) * 100.0)
                tp_pct_eff = float((_tp_pts / max(entry, 0.01)) * 100.0)
            else:
                sl_price = round(entry * (1.0 - sl_pct / 100.0), 2)
                tp_price = round(entry * (1.0 + tp_pct / 100.0), 2)
                sl_pct_eff = float(sl_pct)
                tp_pct_eff = float(tp_pct)
        else:
            sl_price = None
            tp_price = None
            sl_pct_eff = float(sl_pct if str(risk_mode).upper() != "POINTS" else 0.0)
            tp_pct_eff = float(tp_pct if str(risk_mode).upper() != "POINTS" else 0.0)
        return {
            "bias": bias,
            "action": f"{side}_{leg}" if leg != "NONE" else "HOLD",
            "selected_strike": float(atm.get("strike")),
            "selected_contract_security_id": sec_id or None,
            "entry_premium_est": entry if entry > 0 else None,
            "lot_size": int(max(1, lot_size)),
            "risk_mode": str(risk_mode).upper(),
            "sl_pct": sl_pct_eff,
            "sl_price": sl_price,
            "profit_pct": tp_pct_eff,
            "profit_target_price": tp_price,
            "sl_points": float(sl_points) if str(risk_mode).upper() == "POINTS" else None,
            "tp_points": float(tp_points) if str(risk_mode).upper() == "POINTS" else None,
            "trail_start_pct": tr_start,
            "trail_giveback_pct": tr_give,
            "lock_profit_after_gain_pct": lock_after,
        }

    def _analyze_one(tag: str) -> tuple[dict[str, Any] | None, pd.DataFrame, dict[str, Any], str | None]:
        meta = presets[tag]
        sid = int(meta["sid"])
        seg = str(meta["seg"])
        exps, seg_exp, ex_err = dhan_try_expiry_list_auto_segments(cli, sid, seg)
        if ex_err or not exps:
            return None, pd.DataFrame(), {}, ex_err or "No expiries found"
        expiry = str(exps[0])
        calls, puts, spot_dhan, seg_chain, chain_err = dhan_try_option_chain_auto_segments(cli, sid, seg_exp, expiry)
        if chain_err:
            return None, pd.DataFrame(), {}, chain_err
        win = _index_chain_window_around_atm(calls, puts, spot_dhan, wing=wing)
        if win.empty:
            return None, pd.DataFrame(), {}, "No ATM window rows"
        prs = _index_pressure_summary(win)
        lot_sz = 1
        if lot_override > 0:
            lot_sz = int(lot_override)
        else:
            lm, _ = load_nse_fo_lot_map()
            lot_auto = lot_for_underlying(tag, lm)
            if lot_auto and int(lot_auto) > 0:
                lot_sz = int(lot_auto)
        plan = _build_plan(win, prs, lot_sz)
        plan["expiry"] = expiry
        plan["segment_used"] = seg_chain
        plan["yahoo_symbol"] = str(meta["yahoo"])
        return plan, win, prs, None

    if mode == "AUTO":
        picks = st.multiselect("Indices for auto scan", list(presets.keys()), default=list(presets.keys()), key="if_am_auto_picks")
        a1, a2 = st.columns(2)
        auto_paper = a1.checkbox("Auto start paper lifecycle for actionable signals", value=False, key="if_am_auto_paper")
        save_auto = a2.checkbox("Save auto signals to paper journal", value=True, key="if_am_save_journal")
        with st.expander("Live auto-order (Dhan) - guarded", expanded=False):
            st.error("Live orders place real trades in your account. Keep OFF unless fully tested.")
            lg1, lg2, lg3 = st.columns(3)
            live_enabled = lg1.checkbox("Enable LIVE auto-order", value=False, key="if_am_live_enabled")
            live_product = lg2.selectbox("Product", ["MARGIN", "INTRADAY"], index=0, key="if_am_live_product")
            live_order_type = lg3.selectbox("Order type", ["MARKET", "LIMIT"], index=0, key="if_am_live_order_type")
            lx1, lx2, lx3 = st.columns(3)
            live_limit_price = float(
                lx1.number_input("Limit price (for LIMIT)", min_value=0.0, value=0.0, step=0.05, format="%.2f", key="if_am_live_limit")
            )
            live_max_orders = int(lx2.number_input("Max live orders per run", min_value=1, max_value=20, value=2, step=1, key="if_am_live_max_orders"))
            live_max_entry = float(
                lx3.number_input("Max entry premium", min_value=0.0, value=500.0, step=1.0, format="%.2f", key="if_am_live_max_entry")
            )
            live_ack = st.checkbox("I understand this sends REAL broker orders.", value=False, key="if_am_live_ack")
            live_phrase = st.text_input('Type EXACTLY "LIVE AUTO" to confirm', value="", key="if_am_live_phrase")
        if st.button("Run AUTO index scan", type="primary", key="if_am_auto_run"):
            rows: list[dict[str, Any]] = []
            live_placed = 0
            live_guard_ok = bool(live_enabled and live_ack and str(live_phrase).strip() == "LIVE AUTO")
            for tag in picks:
                plan, _win, prs, err = _analyze_one(str(tag))
                if err:
                    rows.append({"index": tag, "action": "ERROR", "reason": err})
                    continue
                assert plan is not None
                row = {
                    "index": tag,
                    "action": plan.get("action"),
                    "bias": plan.get("bias"),
                    "selected_strike": plan.get("selected_strike"),
                    "entry_premium_est": plan.get("entry_premium_est"),
                    "lot_size": plan.get("lot_size"),
                    "contract_security_id": plan.get("selected_contract_security_id"),
                    "reason": str(prs.get("reason", "")),
                }
                row.update(advanced_profit_summary_from_plan(plan))
                rows.append(row)
                if save_auto:
                    append_paper_journal(
                        {
                            "event": "index_future_auto_signal",
                            "scan_source": "index_futures_auto_manual_tab",
                            "index_tag": str(tag),
                            **plan,
                            "pressure_reason": str(prs.get("reason", "")),
                        }
                    )
                if live_guard_ok:
                    act = str(plan.get("action", "")).upper()
                    sec_id = str(plan.get("selected_contract_security_id") or "")
                    entry = float(plan.get("entry_premium_est") or 0.0)
                    qty = int(plan.get("lot_size") or 1)
                    if live_placed >= int(live_max_orders):
                        rows[-1]["live_order"] = "SKIP_MAX_ORDERS"
                    elif act == "HOLD":
                        rows[-1]["live_order"] = "SKIP_HOLD"
                    elif not sec_id:
                        rows[-1]["live_order"] = "SKIP_NO_SECURITY_ID"
                    elif entry <= 0:
                        rows[-1]["live_order"] = "SKIP_NO_ENTRY_PREMIUM"
                    elif live_max_entry > 0 and entry > float(live_max_entry):
                        rows[-1]["live_order"] = "SKIP_MAX_PREMIUM"
                    else:
                        tx_type = "BUY" if "BUY" in act else "SELL"
                        px = float(live_limit_price) if str(live_order_type).upper() == "LIMIT" else 0.0
                        try:
                            resp = dhan_place_order_live(
                                cid,
                                tok,
                                security_id=sec_id,
                                exchange_segment="NSE_FNO",
                                transaction_type=tx_type,
                                quantity=max(1, qty),
                                order_type=str(live_order_type).upper(),
                                product_type=str(live_product).upper(),
                                price=px,
                            )
                        except Exception as ex:  # noqa: BLE001
                            rows[-1]["live_order"] = f"ERROR: {ex}"
                        else:
                            r_status = str(resp.get("status", "")).lower()
                            if r_status == "success":
                                live_placed += 1
                                rows[-1]["live_order"] = "PLACED"
                            else:
                                rows[-1]["live_order"] = "FAILED"
                            append_paper_journal(
                                {
                                    "event": "index_future_live_order_attempt",
                                    "scan_source": "index_futures_auto_manual_tab",
                                    "index_tag": str(tag),
                                    "signal_action": act,
                                    "security_id": sec_id,
                                    "qty": int(max(1, qty)),
                                    "tx_type": tx_type,
                                    "order_type": str(live_order_type).upper(),
                                    "product_type": str(live_product).upper(),
                                    "price": float(px),
                                    "broker_status": str(resp.get("status", "")),
                                    "broker_response": resp,
                                }
                            )
                if auto_paper and str(plan.get("action", "")).upper() != "HOLD" and float(plan.get("entry_premium_est") or 0.0) > 0:
                    st.session_state["paper_auto_pos"] = {
                        "status": "OPEN",
                        "entry": float(plan["entry_premium_est"]),
                        "lot_size": int(plan["lot_size"]),
                        "sl_pct": float(plan["sl_pct"]),
                        "tp_pct": float(plan["profit_pct"]),
                        "trail_start_pct": float(plan["trail_start_pct"]),
                        "trail_giveback_pct": float(plan["trail_giveback_pct"]),
                        "lock_after_gain_pct": float(plan["lock_profit_after_gain_pct"]),
                        "peak_price": float(plan["entry_premium_est"]),
                        "trail_armed": False,
                        "lock_floor_price": None,
                        "contract_segment": "NSE_FNO",
                        "contract_security_id": str(plan.get("selected_contract_security_id") or ""),
                    }
                    append_paper_journal({"event": "paper_lifecycle_start", "scan_source": "index_auto_page", **st.session_state["paper_auto_pos"]})
            out = pd.DataFrame(rows)
            st.dataframe(out, width="stretch", hide_index=True, height=340)
            if live_guard_ok:
                st.success(f"AUTO scan completed. Live orders placed: {live_placed}")
            elif bool(live_enabled):
                st.warning('Live auto-order was enabled but confirmation was incomplete. Type "LIVE AUTO" and tick acknowledgment.')
            else:
                st.success("AUTO scan completed.")
    else:
        tag = st.selectbox("Index", list(presets.keys()), index=0, key="if_am_manual_pick")
        if st.button("Run MANUAL analyze", type="primary", key="if_am_manual_run"):
            plan, win, prs, err = _analyze_one(str(tag))
            if err:
                st.error(err)
            elif plan is not None:
                st.markdown("**Pressure summary**")
                st.json(prs)
                st.markdown("**Signal plan**")
                st.json(plan)
                cols_show = [
                    c
                    for c in (
                        "strike",
                        "moneyness_label",
                        "is_ATM",
                        "CE_lastPrice",
                        "CE_volume",
                        "CE_openInterest",
                        "PE_lastPrice",
                        "PE_volume",
                        "PE_openInterest",
                    )
                    if c in win.columns
                ]
                st.dataframe(win[cols_show], width="stretch", hide_index=True, height=320)
                if float(plan.get("entry_premium_est") or 0.0) > 0:
                    pm_adv = build_advanced_profit_matrix_from_plan(plan)
                    if not pm_adv.empty:
                        st.markdown("**Advanced profit matrix (reach + trailing + lock)**")
                        st.dataframe(pm_adv, width="stretch", hide_index=True, height=280)
                if engine_build_profit_matrix is not None and float(plan.get("entry_premium_est") or 0.0) > 0:
                    pm = engine_build_profit_matrix(
                        entry_premium=float(plan["entry_premium_est"]),
                        lot_size=int(plan["lot_size"]),
                        sl_pct=float(plan["sl_pct"]),
                        tp_pct=float(plan["profit_pct"]),
                        trail_start_pct=float(plan["trail_start_pct"]),
                        trail_giveback_pct=float(plan["trail_giveback_pct"]),
                        lock_profit_after_gain_pct=float(plan["lock_profit_after_gain_pct"]),
                    )
                    st.markdown("**Base profit matrix**")
                    st.dataframe(pm, width="stretch", hide_index=True, height=220)
                with st.expander("Manual LIVE order (Dhan) - guarded", expanded=False):
                    st.error("This sends a real broker order.")
                    mg1, mg2, mg3 = st.columns(3)
                    man_live_enabled = mg1.checkbox("Enable manual live order", value=False, key="if_am_man_live_enabled")
                    man_live_product = mg2.selectbox("Product", ["MARGIN", "INTRADAY"], index=0, key="if_am_man_live_product")
                    man_live_order_type = mg3.selectbox("Order type", ["MARKET", "LIMIT"], index=0, key="if_am_man_live_ot")
                    mg4, mg5 = st.columns(2)
                    man_live_limit = float(
                        mg4.number_input("Limit price (if LIMIT)", min_value=0.0, value=0.0, step=0.05, format="%.2f", key="if_am_man_live_px")
                    )
                    man_live_max_entry = float(
                        mg5.number_input("Max entry premium", min_value=0.0, value=500.0, step=1.0, format="%.2f", key="if_am_man_live_maxp")
                    )
                    man_live_ack = st.checkbox("I understand this is REAL trading.", value=False, key="if_am_man_live_ack")
                    man_live_phrase = st.text_input('Type EXACTLY "MANUAL LIVE"', value="", key="if_am_man_live_phrase")
                    if st.button("Place MANUAL LIVE order now", key="if_am_manual_live_place_btn"):
                        act = str(plan.get("action", "")).upper()
                        sec_id = str(plan.get("selected_contract_security_id") or "")
                        entry = float(plan.get("entry_premium_est") or 0.0)
                        qty = int(plan.get("lot_size") or 1)
                        if not man_live_enabled:
                            st.warning("Enable manual live order first.")
                        elif not (man_live_ack and str(man_live_phrase).strip() == "MANUAL LIVE"):
                            st.warning('Confirmation incomplete. Tick checkbox and type "MANUAL LIVE".')
                        elif act == "HOLD":
                            st.warning("Current plan is HOLD - no live order.")
                        elif not sec_id:
                            st.warning("Missing contract security id.")
                        elif entry <= 0:
                            st.warning("Invalid entry premium.")
                        elif man_live_max_entry > 0 and entry > float(man_live_max_entry):
                            st.warning("Entry premium exceeds configured max.")
                        else:
                            tx_type = "BUY" if "BUY" in act else "SELL"
                            px = float(man_live_limit) if str(man_live_order_type).upper() == "LIMIT" else 0.0
                            try:
                                resp = dhan_place_order_live(
                                    cid,
                                    tok,
                                    security_id=sec_id,
                                    exchange_segment="NSE_FNO",
                                    transaction_type=tx_type,
                                    quantity=max(1, qty),
                                    order_type=str(man_live_order_type).upper(),
                                    product_type=str(man_live_product).upper(),
                                    price=px,
                                )
                            except Exception as ex:  # noqa: BLE001
                                st.error(f"Order failed: {ex}")
                            else:
                                append_paper_journal(
                                    {
                                        "event": "index_future_manual_live_order_attempt",
                                        "scan_source": "index_futures_auto_manual_tab",
                                        "index_tag": str(tag),
                                        "signal_action": act,
                                        "security_id": sec_id,
                                        "qty": int(max(1, qty)),
                                        "tx_type": tx_type,
                                        "order_type": str(man_live_order_type).upper(),
                                        "product_type": str(man_live_product).upper(),
                                        "price": float(px),
                                        "broker_status": str(resp.get("status", "")),
                                        "broker_response": resp,
                                    }
                                )
                                if str(resp.get("status", "")).lower() == "success":
                                    st.success("Manual LIVE order placed successfully.")
                                else:
                                    st.error("Manual LIVE order failed. Check broker response below.")
                                st.json(resp)
                if st.button("Start paper lifecycle from MANUAL plan", key="if_am_manual_start_paper"):
                    if str(plan.get("action", "")).upper() == "HOLD" or float(plan.get("entry_premium_est") or 0.0) <= 0:
                        st.warning("No actionable entry from current signal.")
                    else:
                        st.session_state["paper_auto_pos"] = {
                            "status": "OPEN",
                            "entry": float(plan["entry_premium_est"]),
                            "lot_size": int(plan["lot_size"]),
                            "sl_pct": float(plan["sl_pct"]),
                            "tp_pct": float(plan["profit_pct"]),
                            "trail_start_pct": float(plan["trail_start_pct"]),
                            "trail_giveback_pct": float(plan["trail_giveback_pct"]),
                            "lock_after_gain_pct": float(plan["lock_profit_after_gain_pct"]),
                            "peak_price": float(plan["entry_premium_est"]),
                            "trail_armed": False,
                            "lock_floor_price": None,
                            "contract_segment": "NSE_FNO",
                            "contract_security_id": str(plan.get("selected_contract_security_id") or ""),
                        }
                        append_paper_journal({"event": "paper_lifecycle_start", "scan_source": "index_manual_page", **st.session_state["paper_auto_pos"]})
                        st.success("Paper lifecycle started from manual plan.")


def render_universal_chart_trade_tab() -> None:
    st.subheader("Universal Chart + Trade")
    st.caption("View chart for any stock/index symbol, then place paper/live trade with manual control.")

    p1, p2, p3, p4 = st.columns(4)
    default_syms = ["^NSEI", "^NSEBANK", "RELIANCE.NS", "TCS.NS", "HDFCBANK.NS", "INFY.NS"]
    sym = p1.selectbox("Quick symbol", default_syms, index=0, key="uct_quick_sym")
    sym_custom = p2.text_input("Custom Yahoo symbol", value="", key="uct_custom_sym", placeholder="e.g. SBIN.NS / ^BSESN")
    interval = p3.selectbox("Interval", ["1m", "3m", "5m", "15m", "30m", "1h", "1d"], index=3, key="uct_interval")
    period = p4.selectbox("Period", ["1d", "5d", "1mo", "3mo", "6mo", "1y"], index=2, key="uct_period")
    ysym = str(sym_custom).strip() or str(sym).strip()

    if st.button("Load Chart", type="primary", key="uct_load_chart_btn"):
        raw = fetch_yahoo_intraday(ysym, str(interval), str(period))
        if raw is None or raw.empty:
            st.error("No chart data for this symbol/interval.")
        else:
            d = add_ist_session_vwap(raw)
            fig = make_candle_vwap_fib_pivot_figure(d, f"{ysym} ({interval}/{period})")
            if fig is None:
                st.warning("Chart could not be generated for this data.")
            else:
                st.plotly_chart(fig, width="stretch", key="uct_plotly_chart")
                st.dataframe(d.tail(120), width="stretch", height=260, hide_index=True)

    st.markdown("### Trade controls (paper + live)")
    t1, t2, t3, t4, t5 = st.columns(5)
    security_id = t1.text_input("Contract/Instrument security id", value="", key="uct_sec_id", placeholder="Dhan security id")
    exch_seg = t2.selectbox("Exchange segment", ["NSE_FNO", "NSE_EQ", "IDX_I", "BSE_EQ", "BSE_FNO"], index=0, key="uct_seg")
    side = t3.radio("Side", ["BUY", "SELL"], horizontal=True, key="uct_side")
    qty = int(t4.number_input("Quantity", min_value=1, value=1, step=1, key="uct_qty"))
    order_type = t5.selectbox("Order type", ["MARKET", "LIMIT"], index=0, key="uct_ot")
    u1, u2, u3, u4 = st.columns(4)
    product_type = u1.selectbox("Product", ["MARGIN", "INTRADAY"], index=0, key="uct_pt")
    limit_px = float(u2.number_input("Limit price (if LIMIT)", min_value=0.0, value=0.0, step=0.05, format="%.2f", key="uct_px"))
    lot_size = int(u3.number_input("Paper lot size", min_value=1, value=1, step=1, key="uct_paper_lot"))
    entry_premium = float(u4.number_input("Paper entry premium", min_value=0.0, value=0.0, step=0.05, format="%.2f", key="uct_paper_entry"))

    pbtn1, pbtn2 = st.columns(2)
    if pbtn1.button("Start PAPER trade lifecycle", key="uct_start_paper_btn"):
        if entry_premium <= 0:
            st.warning("Set paper entry premium > 0.")
        else:
            st.session_state["paper_auto_pos"] = {
                "status": "OPEN",
                "entry": float(entry_premium),
                "lot_size": int(lot_size),
                "sl_pct": 25.0,
                "tp_pct": 40.0,
                "trail_start_pct": 20.0,
                "trail_giveback_pct": 30.0,
                "lock_after_gain_pct": 15.0,
                "peak_price": float(entry_premium),
                "trail_armed": False,
                "lock_floor_price": None,
                "contract_segment": str(exch_seg),
                "contract_security_id": str(security_id).strip(),
            }
            append_paper_journal(
                {
                    "event": "paper_lifecycle_start",
                    "scan_source": "universal_chart_trade_tab",
                    "yahoo_symbol": ysym,
                    "trade_side": str(side),
                    **st.session_state["paper_auto_pos"],
                }
            )
            st.success("Paper trade lifecycle started.")

    if pbtn2.button("Place LIVE order (guarded)", key="uct_live_order_btn"):
        cid, tok = resolve_dhan_credentials(
            str(st.session_state.get("dhan_cid_in", "")),
            str(st.session_state.get("dhan_tok_in", "")),
        )
        if not cid or not tok:
            st.error("Dhan credentials missing.")
        elif not str(security_id).strip():
            st.error("Security id is required for live order.")
        elif str(order_type).upper() == "LIMIT" and float(limit_px) <= 0:
            st.error("Set valid limit price for LIMIT order.")
        else:
            px = float(limit_px) if str(order_type).upper() == "LIMIT" else 0.0
            try:
                resp = dhan_place_order_live(
                    cid,
                    tok,
                    security_id=str(security_id).strip(),
                    exchange_segment=str(exch_seg),
                    transaction_type=str(side).upper(),
                    quantity=max(1, int(qty)),
                    order_type=str(order_type).upper(),
                    product_type=str(product_type).upper(),
                    price=float(px),
                )
            except Exception as ex:  # noqa: BLE001
                st.error(f"Live order failed: {ex}")
            else:
                append_paper_journal(
                    {
                        "event": "universal_live_order_attempt",
                        "scan_source": "universal_chart_trade_tab",
                        "yahoo_symbol": ysym,
                        "security_id": str(security_id).strip(),
                        "exchange_segment": str(exch_seg),
                        "side": str(side).upper(),
                        "quantity": int(max(1, int(qty))),
                        "order_type": str(order_type).upper(),
                        "product_type": str(product_type).upper(),
                        "price": float(px),
                        "broker_status": str(resp.get("status", "")),
                        "broker_response": resp,
                    }
                )
                if str(resp.get("status", "")).lower() == "success":
                    st.success("Live order placed.")
                else:
                    st.error("Live order failed. Check broker response.")
                st.json(resp)

    st.markdown("### Trade journal chart view")
    tail = read_paper_journal_tail(600)
    chart_syms: list[str] = []
    for ev in tail:
        for k in ("yahoo_symbol", "index_symbol_5m"):
            v = str(ev.get(k) or "").strip()
            if v and v not in chart_syms:
                chart_syms.append(v)
    if not chart_syms:
        st.caption("No trade symbols found in journal yet.")
    else:
        j_sym = st.selectbox("Trade symbol from journal", chart_syms, index=0, key="uct_journal_sym")
        j_int = st.selectbox("Journal chart interval", ["5m", "15m", "30m", "1h", "1d"], index=1, key="uct_journal_int")
        j_per = st.selectbox("Journal chart period", ["5d", "1mo", "3mo", "6mo", "1y"], index=1, key="uct_journal_per")
        if st.button("Show trade symbol chart", key="uct_journal_chart_btn"):
            rj = fetch_yahoo_intraday(j_sym, j_int, j_per)
            if rj is None or rj.empty:
                st.warning("No chart data for selected trade symbol.")
            else:
                dj = add_ist_session_vwap(rj)
                fj = make_candle_vwap_fib_pivot_figure(dj, f"{j_sym} ({j_int}/{j_per})")
                if fj is not None:
                    st.plotly_chart(fj, width="stretch", key="uct_journal_plotly")


def main() -> None:
    brand = load_app_brand()
    app_name = str(brand.get("app_name", "My Quant Studio"))
    app_caption = str(brand.get("app_caption", ""))
    icon_path = Path(__file__).resolve().parent / str(brand.get("favicon_path", "assets/favicon.png"))
    if icon_path.is_file():
        st.set_page_config(page_title=app_name, page_icon=str(icon_path), layout="wide")
    else:
        st.set_page_config(page_title=app_name, layout="wide")
    if not ensure_login(brand):
        return
    if not ensure_license_approved(brand):
        return

    with st.sidebar:
        render_brand_sidebar(brand)
        render_password_change_panel(brand)
        render_exit_software_panel()
        st.radio(
            ui_t("theme_bg_label"),
            (ui_t("theme_light"), ui_t("theme_dark")),
            horizontal=True,
            key="streamlit_bg_mode",
            help="Main area + sidebar shell. Restart not required.",
        )
        st.subheader(ui_t("help_sub"))
        if INDIA_MARKETS_ONLY:
            st.success(ui_t("scope_ok"))
        with st.expander(ui_t("sidebar_exp_conn"), expanded=False):
            st.caption(ui_t("dhan_help"))
            st.caption(ui_t("secrets_help"))
        with st.expander(ui_t("tab_workflow"), expanded=False):
            st.markdown(ui_t("wf_sidebar_modes"))
            st.markdown("---")
            st.markdown(ui_t("wf_sidebar_risk"))
            st.caption("Full diagram + tables: open the **Workflow · Risk** tab.")
        with st.expander("Signal timing / volume filter (SMC + Unified + Paper)", expanded=False):
            st.checkbox("Enable time window filter", value=False, key="sig_time_filter_on")
            st.text_input("Start (IST, HH:MM)", value="09:15", key="sig_time_start")
            st.text_input("End (IST, HH:MM)", value="15:30", key="sig_time_end")
            st.selectbox(
                "Volume condition",
                ["increase", "decrease", "any"],
                index=0,
                key="sig_volume_mode",
                help="increase = last 15m volume > recent mean, decrease = below mean, any = no direction gate.",
            )
            st.number_input("Volume lookback bars (15m)", min_value=5, max_value=200, value=20, step=1, key="sig_volume_lookback")
            st.caption("Applied to S/D + FVG + IFVG + volume-based BUY/SELL gating in 15m signals.")

    inject_streamlit_background_theme(str(st.session_state.get("streamlit_bg_mode", ui_t("theme_light"))))
    render_brand_splash_once(brand)

    st.title(app_name)
    st.caption(app_caption or ui_t("app_caption"))
    with st.expander(ui_t("main_exp_extra"), expanded=False):
        st.caption(
            "**Workflow · Risk** tab + sidebar: project map, **MANUAL vs AUTO** modes, "
            "and where **SL/TP planning** (profit matrix) lives."
        )

    tab_dash, tab_fut, tab_smc, tab_opt, tab_vv, tab_unified, tab_workflow, tab_paper, tab_ai_platform, tab_idx_auto, tab_uct = st.tabs(
        [
            ui_t("tab_dash"),
            ui_t("tab_fut"),
            ui_t("tab_smc"),
            ui_t("tab_opt"),
            ui_t("tab_vv"),
            ui_t("tab_unified"),
            ui_t("tab_workflow"),
            ui_t("tab_paper"),
            "My AI Platform",
            "Index Futures Auto/Manual",
            "Universal Chart + Trade",
        ]
    )

    with tab_dash:
        render_india_runner_dashboard()

    with tab_fut:
        st.subheader(ui_t("fut_sub"))
        st.caption(f"{ui_t('fut_cap')} ({len(NIFTY50_YAHOO)} Nifty 50)")
        b1, b2, b3 = st.columns(3)
        with b1:
            if st.button(ui_t("fut_btn_n50").format(n=len(NIFTY50_YAHOO)), key="wl_n50"):
                st.session_state.fut_symbols_in = "\n".join(NIFTY50_YAHOO)
                st.rerun()
        with b2:
            if st.button(ui_t("fut_btn_idx"), key="wl_idx"):
                st.session_state.fut_symbols_in = "\n".join(INDIA_INDICES_DEFAULT)
                st.rerun()
        with b3:
            if st.button(ui_t("fut_btn_mix"), key="wl_mix"):
                st.session_state.fut_symbols_in = "\n".join(INDIA_INDICES_DEFAULT + NIFTY50_YAHOO)
                st.rerun()
        up = st.file_uploader(ui_t("fut_uploader"), type=["txt", "csv"], key="fut_watch")
        file_syms = parse_watchlist_upload(up) if up is not None else []
        raw = st.text_area(
            ui_t("fut_sym_label"),
            value="\n".join(NIFTY50_YAHOO),
            height=280,
            key="fut_symbols_in",
        )
        merged: list[str] = []
        seen_m: set[str] = set()
        for s in file_syms + [x.strip() for x in raw.splitlines() if x.strip()]:
            if s not in seen_m:
                seen_m.add(s)
                merged.append(s)
        if file_syms:
            st.caption(ui_t("fut_merged").format(n=len(merged)))
        if st.button(ui_t("fut_run"), type="primary", key="run_fut"):
            rows = []
            prog = st.progress(0.0, text=ui_t("fut_fetch"))
            for i, sym in enumerate(merged):
                rows.append(fetch_futures_row(sym))
                prog.progress((i + 1) / max(len(merged), 1))
                time.sleep(0.04)
            prog.empty()
            res = pd.DataFrame(rows)
            ok = res[res["error"].isna()].copy()
            bad = res[res["error"].notna()]
            if not ok.empty:
                lot_map_wl, lot_wl_err = load_nse_fo_lot_map()
                ok["nse_lot"] = ok["symbol"].map(lambda s: lot_for_underlying(str(s), lot_map_wl))
                ok["fo_notional_inr"] = pd.to_numeric(ok["last"], errors="coerce") * pd.to_numeric(
                    ok["nse_lot"], errors="coerce"
                )
                ok["last"] = ok["last"].map(lambda x: f"{x:,.4f}" if pd.notna(x) else "")
                ok["chg_pct"] = ok["chg_pct"].map(lambda x: f"{x:+.2f}%" if pd.notna(x) else "")
                ok["volume"] = ok["volume"].map(lambda x: f"{x:,}" if pd.notna(x) and x is not None else "")
                ok["nse_lot"] = ok["nse_lot"].map(
                    lambda x: f"{int(x):,}" if pd.notna(x) and x is not None and float(x) > 0 else "—"
                )
                ok["fo_notional_inr"] = ok["fo_notional_inr"].map(
                    lambda x: f"₹{x:,.0f}" if pd.notna(x) and float(x) > 0 else "—"
                )
                if lot_wl_err:
                    st.caption(f"F&O lots (NSE contract file): {lot_wl_err}")
                st.dataframe(
                    ok[["symbol", "name", "last", "chg_pct", "volume", "nse_lot", "fo_notional_inr"]],
                    width="stretch",
                    hide_index=True,
                )
            if not bad.empty:
                st.dataframe(bad[["symbol", "error"]], width="stretch", hide_index=True)

    with tab_smc:
        st.subheader(ui_t("smc_sub"))
        st.caption(ui_t("smc_cap"))
        st.warning(ui_t("smc_warn"))
        st.caption(ui_t("smc_cap2"))
        with st.expander(ui_t("trail_smc_exp"), expanded=False):
            st.caption(ui_t("trail_smc_note"))
            t_sym = st.text_input(ui_t("trail_smc_sym"), value="^NSEI", key="trail_smc_yahoo_sym")
            t_tf = st.selectbox(ui_t("trail_smc_tf"), ["1m", "3m", "5m", "15m", "1h"], index=3, key="trail_smc_chart_tf")
            if st.button(ui_t("trail_smc_go"), key="trail_smc_run_btn"):
                t_out, t_note = trail_run_smc_on_symbol(t_sym, t_tf)
                if t_note:
                    st.caption(t_note)
                if t_out is None:
                    st.warning(t_note or "Trail SMC: no output.")
                else:
                    buys = int(t_out["buy_signal"].fillna(False).sum()) if "buy_signal" in t_out.columns else 0
                    sells = int(t_out["sell_signal"].fillna(False).sum()) if "sell_signal" in t_out.columns else 0
                    st.metric("Trail buy_signal bars", buys)
                    st.metric("Trail sell_signal bars", sells)
                    tcols = [
                        c
                        for c in (
                            "buy_signal",
                            "sell_signal",
                            "supply_line",
                            "demand_line",
                            "up_fvg",
                            "dn_fvg",
                            "longCondition",
                            "shortCondition",
                            "close",
                        )
                        if c in t_out.columns
                    ]
                    if tcols:
                        st.dataframe(t_out[tcols].tail(80), width="stretch", height=360, hide_index=True)
        if "smc_syms" not in st.session_state:
            st.session_state.smc_syms = "\n".join(NIFTY50_YAHOO)
        if st.button(ui_t("smc_reset").format(n=len(NIFTY50_YAHOO)), key="smc_n50"):
            st.session_state.smc_syms = "\n".join(NIFTY50_YAHOO)
            st.rerun()
        smc_syms = st.text_area(
            ui_t("smc_sym_label"),
            height=260,
            key="smc_syms",
        )
        _n50 = len(NIFTY50_YAHOO)
        mx = st.slider(
            ui_t("smc_mx"),
            1,
            max(120, _n50),
            _n50,
            help="Caps how many lines are processed; increase if you paste a longer custom list.",
        )
        delay_s = st.slider(ui_t("smc_delay"), 0.05, 0.5, 0.12)
        if st.button(ui_t("smc_run"), type="primary", key="run_smc"):
            syms = [x.strip() for x in smc_syms.splitlines() if x.strip()][:mx]
            sig_cfg = _signal_filter_cfg_from_state()
            rows_out: list[dict[str, Any]] = []
            prog = st.progress(0.0, text=ui_t("smc_prog"))
            for i, sym in enumerate(syms):
                rows_out.append(
                    smc_15m_signal(
                        sym,
                        time_start_hhmm=(sig_cfg.get("start") if sig_cfg.get("enabled") else None),
                        time_end_hhmm=(sig_cfg.get("end") if sig_cfg.get("enabled") else None),
                        volume_mode=str(sig_cfg.get("volume_mode", "increase")),
                        volume_lookback=int(sig_cfg.get("volume_lookback", 20)),
                    )
                )
                prog.progress((i + 1) / max(len(syms), 1), text=sym)
                time.sleep(float(delay_s))
            prog.empty()
            df_s = pd.DataFrame(rows_out)
            if not df_s.empty and df_s["error"].notna().any():
                bad_s = df_s[df_s["error"].notna()]
                ok_s = df_s[df_s["error"].isna()]
            else:
                bad_s = pd.DataFrame()
                ok_s = df_s
            show = [
                "symbol",
                "signal_time_ist",
                "time_window_ok",
                "15m_bias",
                "15m_score",
                "last_15m",
                "demand_zone",
                "supply_zone",
                "fvg_bull",
                "fvg_bear",
                "ifvg_note",
                "bos",
                "liquidity_sweep",
                "inst_proxy",
                "inst_impulse",
                "volume_ratio_15m",
                "volume_direction_15m",
                "volume_gate_ok",
                "logic",
            ]
            if not ok_s.empty:
                cols = [c for c in show if c in ok_s.columns]
                st.dataframe(ok_s[cols], width="stretch", height=420, hide_index=True)
                st.download_button(
                    ui_t("smc_dl"),
                    ok_s.to_csv(index=False).encode("utf-8"),
                    file_name="smc_15m_scan.csv",
                    mime="text/csv",
                )
            if not bad_s.empty:
                st.caption(ui_t("smc_bad_cap"))
                st.dataframe(bad_s[["symbol", "error"]], width="stretch", hide_index=True)

    with tab_opt:
        st.subheader(ui_t("opt_sub"))
        with st.expander(ui_t("profit_expander"), expanded=False):
            render_profit_risk_matrix_section()
        chain_pick = st.radio(
            ui_t("chain_src_label"),
            (0, 1),
            horizontal=True,
            format_func=lambda i: ui_t("chain_dhan") if i == 0 else ui_t("chain_yahoo"),
            key="chain_pick",
        )
        use_dhan = int(chain_pick) == 0

        und = "^NSEI"
        spot: float | None = None
        expiries: list[str] = []
        err: str | None = None
        dhan_label = ""
        d_sid = 0

        if use_dhan:
            with st.expander(ui_t("opt_exp_dhan_doc"), expanded=False):
                st.markdown(
                    "Uses the **`dhanhq`** client: `expiry_list`, `option_chain`, `ticker_data` (LTP), plus Dhan’s public **scrip-master-detailed** CSV for **lot size**. "
                    "See [Dhan instruments](https://dhanhq.co/docs/instruments/) and [option chain](https://dhanhq.co/docs/v2/option-chain)."
                )
            if DhanHqClient is None:
                st.error("Package **dhanhq** not installed. Run: `pip install dhanhq`")
            _hint_c = str(st.session_state.get("dhan_cid_in", ""))
            _hint_t = str(st.session_state.get("dhan_tok_in", ""))
            _cid_ok, _tok_ok = resolve_dhan_credentials(_hint_c, _hint_t)
            if _cid_ok and _tok_ok:
                st.success("**Dhan API** is configured — expiries, option chain, and LTP use your token via **`dhanhq`**.")
            else:
                st.warning("**Dhan API** not configured yet — add keys so this tab can pull live data.")
            st.caption(dhan_credential_source_hint(_hint_c, _hint_t))
            with st.expander("Dhan login (optional if using secrets.toml or env)", expanded=not bool(_cid_ok and _tok_ok)):
                d_cid = st.text_input(
                    "Client ID (optional)",
                    key="dhan_cid_in",
                    help="Leave empty to use only `.streamlit/secrets.toml` or `DHAN_CLIENT_ID`.",
                )
                d_tok = st.text_input(
                    "Access token (optional)",
                    type="password",
                    key="dhan_tok_in",
                    help="Leave empty to use only `DHAN_ACCESS_TOKEN` in secrets or env.",
                )
            index_presets: dict[str, tuple[int, str]] = {
                "Manual": (int(st.session_state.get("dhan_underlying_sid", 13) or 13), str(st.session_state.get("dhan_underlying_seg", "IDX_I") or "IDX_I")),
                "NIFTY": (13, "IDX_I"),
                "BANKNIFTY": (25, "IDX_I"),
                "FINNIFTY": (27, "IDX_I"),
                "MIDCPNIFTY": (442, "IDX_I"),
            }

            if "dhan_underlying_sid" not in st.session_state:
                st.session_state["dhan_underlying_sid"] = 13
            if "dhan_underlying_seg" not in st.session_state:
                st.session_state["dhan_underlying_seg"] = "IDX_I"

            def _apply_dhan_underlying_preset() -> None:
                p = str(st.session_state.get("dhan_index_preset", "Manual"))
                sid, seg = index_presets.get(p, index_presets["Manual"])
                st.session_state["dhan_underlying_sid"] = int(sid)
                st.session_state["dhan_underlying_seg"] = str(seg)

            st.selectbox(
                "Quick index preset",
                list(index_presets.keys()),
                index=1,
                key="dhan_index_preset",
                on_change=_apply_dhan_underlying_preset,
                help="Auto-fills Security ID + segment for common index underlyings.",
            )

            d_sid = int(
                st.number_input(
                    "Underlying Security ID",
                    min_value=1,
                    step=1,
                    key="dhan_underlying_sid",
                    help="Auto-filled by preset; you can still edit manually.",
                )
            )
            d_seg = st.selectbox(
                "Underlying segment",
                ["AUTO_ALL", "IDX_I", "NSE_EQ", "BSE_EQ", "NSE_FNO"],
                key="dhan_underlying_seg",
                help="AUTO_ALL tries IDX_I/NSE_EQ/NSE_FNO/BSE_EQ automatically; or pick a fixed segment manually.",
            )
            dhan_label = f"dhan_{d_sid}_{d_seg}"

            bf1, bf2 = st.columns(2)
            with bf1:
                fetch_dhan = st.button("Fetch expiries from Dhan", key="dhan_fetch_exp", type="primary")
            with bf2:
                test_dhan = st.button("Test Dhan API (expiry_list)", key="dhan_test_conn")
            if DhanHqClient is not None and (fetch_dhan or test_dhan):
                cid, tok = resolve_dhan_credentials(d_cid, d_tok)
                if not cid or not tok:
                    st.error("Add **Client ID** + **Access token** in secrets, env, or the expander above.")
                else:
                    try:
                        cli = DhanHqClient(cid, tok)
                        exp_list, seg_used, ex_err = dhan_try_expiry_list_auto_segments(cli, int(d_sid), str(d_seg))
                        if ex_err:
                            st.error(ex_err)
                        elif test_dhan:
                            st.success(
                                f"Connection OK — `expiry_list` returned **{len(exp_list)}** expiries "
                                f"on segment **{seg_used}** (list not saved until you click **Fetch expiries**)."
                            )
                        else:
                            st.session_state["dhan_expiries"] = exp_list
                            st.session_state["dhan_seg_resolved"] = seg_used
                            st.success(
                                f"Got **{len(exp_list)}** expiries on segment **{seg_used}** "
                                f"(respect ~{DHAN_CHAIN_MIN_GAP:.0f}s between Dhan calls)."
                            )
                    except Exception as e:  # noqa: BLE001
                        st.error(str(e))

            expiries = list(st.session_state.get("dhan_expiries") or [])
            if not expiries:
                st.info("Click **Fetch expiries from Dhan**, then pick an expiry and load the chain.")
            st.text_input(
                "Fallback NSE symbol for lot (optional)",
                value="",
                key="dhan_lot_sym",
                help="Normally **lot is resolved from Dhan’s scrip file** using your security id. "
                "If that fails, set e.g. **RELIANCE** to read lot from the NSE contract CSV instead.",
            )
            c2, c3 = st.columns(2)
            with c2:
                _cid_u, _tok_u = resolve_dhan_credentials(
                    str(st.session_state.get("dhan_cid_in", "")),
                    str(st.session_state.get("dhan_tok_in", "")),
                )
                _ltp_ui: float | None = None
                if DhanHqClient is not None and _cid_u and _tok_u:
                    if str(d_seg).upper() == "AUTO_ALL":
                        _segs_try = [str(st.session_state.get("dhan_seg_resolved", "")).upper(), "IDX_I", "NSE_EQ", "NSE_FNO", "BSE_EQ"]
                        for _sg in [s for s in _segs_try if s]:
                            _ltp_ui = dhan_underlying_ltp_cached(_cid_u, _tok_u, _sg, d_sid)
                            if _ltp_ui is not None:
                                break
                    else:
                        _ltp_ui = dhan_underlying_ltp_cached(_cid_u, _tok_u, d_seg, d_sid)
                st.metric(
                    "Underlying LTP (`ticker_data`)",
                    f"{_ltp_ui:,.2f}" if _ltp_ui is not None else "—",
                )
            with c3:
                st.caption(nse_session_timing())

            with st.expander("Place **buy / sell** on Dhan (`place_order`) — real orders", expanded=False):
                st.error(
                    "**Live trading.** Wrong security id / quantity / segment can buy or sell the **wrong** contract. "
                    "Use the **contractSymbol** column from the loaded chain table as the option’s **security id** "
                    "(not the underlying id above unless you mean spot). Not financial advice."
                )
                with st.form("dhan_place_order_form"):
                    st.caption(
                        "After **Load chain + run AUTO**, copy **contractSymbol** for the CE/PE row you want — that value is the Dhan **securityId**."
                    )
                    o_sid = st.number_input(
                        "Contract security ID (integer)",
                        min_value=1,
                        value=1,
                        step=1,
                        help="From chain table column contractSymbol.",
                    )
                    o_seg = st.selectbox(
                        "Order exchange segment",
                        ["NSE_FNO", "NSE_EQ", "BSE_EQ", "BSE_FNO", "NSE_CURRENCY", "IDX_I"],
                        index=0,
                    )
                    o_side = st.radio("Side", ["BUY", "SELL"], horizontal=True)
                    o_qty = st.number_input(
                        "Quantity (Dhan units — must match lot rules for that contract)",
                        min_value=1,
                        value=1,
                        step=1,
                    )
                    o_ot = st.selectbox("Order type", ["MARKET", "LIMIT"], index=0)
                    o_px = st.number_input(
                        "Price (use **0** for MARKET; limit price for LIMIT)",
                        min_value=0.0,
                        value=0.0,
                        step=0.05,
                        format="%.2f",
                    )
                    o_pt = st.selectbox(
                        "Product type",
                        ["MARGIN", "INTRADAY"],
                        index=0,
                        help="MARGIN ≈ carry/NRML style; INTRADAY ≈ MIS per Dhan product codes.",
                    )
                    o_ack = st.checkbox("I understand this sends a **real** order from my Dhan account.")
                    o_confirm = st.text_input('Type **PLACE** to confirm (capital letters)', value="")
                    submitted = st.form_submit_button(
                        "Submit order to Dhan",
                        type="primary",
                        disabled=not (o_ack and o_confirm.strip() == "PLACE"),
                    )
                if submitted and o_ack and o_confirm.strip() == "PLACE":
                    _ocid, _otok = resolve_dhan_credentials(
                        str(st.session_state.get("dhan_cid_in", "")),
                        str(st.session_state.get("dhan_tok_in", "")),
                    )
                    if not _ocid or not _otok:
                        st.error("Configure Dhan credentials first (secrets, env, or sidebar).")
                    elif o_ot == "MARKET" and float(o_px) != 0.0:
                        st.warning("For MARKET orders, set price to **0**.")
                    elif o_ot == "LIMIT" and float(o_px) <= 0:
                        st.warning("For LIMIT orders, set a **positive** limit price.")
                    else:
                        try:
                            resp_o = dhan_place_order_live(
                                _ocid,
                                _otok,
                                security_id=int(o_sid),
                                exchange_segment=str(o_seg),
                                transaction_type=str(o_side),
                                quantity=int(o_qty),
                                order_type=str(o_ot),
                                product_type=str(o_pt),
                                price=float(o_px) if o_ot == "LIMIT" else 0.0,
                            )
                            if str(resp_o.get("status", "")).lower() == "success":
                                st.success(f"Dhan response: **success** — `{resp_o.get('data')}`")
                            else:
                                st.error(f"Dhan response: **{resp_o.get('status')}** — `{resp_o.get('remarks')}` / `{resp_o.get('data')}`")
                        except Exception as ex:  # noqa: BLE001
                            st.error(str(ex))
        else:
            if "und_in" not in st.session_state:
                st.session_state.und_in = "RELIANCE.NS"
            n50_pick = st.selectbox(
                "Nifty 50 quick pick (then apply)",
                ["—"] + sorted(NIFTY50_YAHOO),
                key="n50_under_pick",
            )
            if st.button("Apply Nifty pick to underlying", key="n50_apply_under", disabled=n50_pick == "—"):
                st.session_state.und_in = n50_pick
                st.rerun()
            und = st.text_input(
                "Yahoo underlying (.NS)",
                key="und_in",
                help="Any Nifty 50 name as SYMBOL.NS, or index ^NSEI / ^NSEBANK.",
            ).upper().strip()
            expiries, err = list_option_expiries(und)
            if err:
                st.error(f"Expiries: {err}")
            elif not expiries:
                st.error("No expiries — check Yahoo symbol (try ^NSEI or ^NSEBANK).")
            else:
                c2, c3 = st.columns(2)
                with c2:
                    spot = last_close_equity(und)
                    st.metric("Last close (INR)", f"{spot:,.2f}" if spot else "-")
                with c3:
                    st.caption(nse_session_timing())

        expiry = ""
        if expiries:
            st.markdown("**Expiry selection**")
            roll = st.radio(
                "Roll mode",
                (
                    "Manual pick",
                    "Auto — nearest future",
                    "Auto — first on/after next calendar month",
                ),
                index=1,
                horizontal=True,
                key="exp_roll_mode",
                help="Auto modes pick from the exchange/Yahoo list using calendar dates — they roll forward as time passes without editing.",
            )
            if roll == "Manual pick":
                exp_key = "exp_dhan" if use_dhan else "exp_yahoo"
                expiry = st.selectbox("Contract expiry", expiries, key=exp_key)
            else:
                expiry = pick_auto_expiry(expiries, roll) or expiries[0]
                st.caption(f"Active expiry: **{expiry}** — _{roll}_")

        chain_ready = bool(expiries) and (not use_dhan or (use_dhan and DhanHqClient is not None))
        if not chain_ready:
            with st.expander("Second strategy engine module (5m breakout + pivot + 2 strikes)", expanded=False):
                st.info(
                    "This module appears after chain data is loaded. Steps: fetch expiries → pick expiry → "
                    "**Load chain + run AUTO**."
                )
                st.caption("Engine is intentionally disabled until CE/PE chain rows are available.")
        if not use_dhan and err:
            pass
        elif not use_dhan and not expiries:
            pass
        elif chain_ready:
            with st.expander(ui_t("fo_exp_chain_filters"), expanded=False):
                st.caption("Defaults work for a quick load; open here to narrow strikes or set Trail Yahoo context.")
                min_vol = st.number_input("Min volume", min_value=0, value=50, step=25)
                min_oi = st.number_input("Min OI", min_value=0, value=200, step=50)
                c6, c7 = st.columns(2)
                with c6:
                    strike_low = st.number_input("Min strike (0=any)", min_value=0.0, value=0.0, step=1.0)
                with c7:
                    strike_high = st.number_input("Max strike (0=any)", min_value=0.0, value=0.0, step=1.0)
                m_pct = st.slider("Strike band +/- % around spot (0=off)", 0, 50, 0)
                trail_ctx_sym = st.text_input(
                    ui_t("trail_yahoo_ctx_label"),
                    value=str(st.session_state.get("und_in", "^NSEI") or "^NSEI").upper(),
                    key="trail_yahoo_ctx",
                    help=ui_t("trail_yahoo_ctx_help"),
                )

            with st.expander("Unusual activity filters"):
                en_unusual = st.checkbox("Mark unusual", value=True, key="en_u")
                vol_oi_min = st.number_input("Min vol/OI", min_value=0.0, value=0.0, step=0.25)
                vol_med_mult = st.number_input("Vol vs chain median x", min_value=0.0, value=3.0, step=0.5)
                use_p90 = st.checkbox("P90 vol flag", value=False)

            with st.expander("Black-Scholes (model)"):
                do_bs = st.checkbox("Add BS greeks", value=False)
                r_pct = st.number_input("Risk-free % (India rough)", value=6.5, step=0.25, format="%.2f")
                q_pct = st.number_input("Div yield %", value=0.0, step=0.1, format="%.2f")

            if st.button("Load chain + run AUTO", type="primary", key="run_opt"):
                calls = pd.DataFrame()
                puts = pd.DataFrame()
                spot_for: float | None = spot
                chain_err: str | None = None

                if use_dhan:
                    cid, tok = resolve_dhan_credentials(
                        str(st.session_state.get("dhan_cid_in", "")),
                        str(st.session_state.get("dhan_tok_in", "")),
                    )
                    if not cid or not tok:
                        st.error("Dhan: missing client id or access token.")
                    elif not expiries:
                        st.error("Fetch Dhan expiries first.")
                    elif DhanHqClient is None:
                        st.error("pip install dhanhq")
                    else:
                        try:
                            cli = DhanHqClient(cid, tok)
                            calls, puts, spot_dhan, seg_used, chain_err = dhan_try_option_chain_auto_segments(
                                cli, int(d_sid), str(d_seg), str(expiry)
                            )
                            if chain_err:
                                st.error(chain_err)
                            elif calls.empty and puts.empty:
                                st.error("Dhan returned no CE/PE rows for this request.")
                            else:
                                st.session_state["dhan_seg_resolved"] = seg_used
                                if str(d_seg).upper() == "AUTO_ALL":
                                    st.caption(f"Resolved segment for chain load: **{seg_used}**")
                                spot_for = spot_dhan if spot_dhan is not None else spot_for
                        except Exception as e:  # noqa: BLE001
                            st.error(f"Dhan option_chain: {e}")
                else:
                    loaded = load_option_chain(und, expiry)
                    if loaded is None:
                        st.error("Yahoo chain failed - try another ticker/expiry.")
                    else:
                        calls, puts = loaded

                if (not calls.empty) or (not puts.empty):
                    full_chain = pd.concat([calls, puts], ignore_index=True)
                    for col in ("volume", "openInterest"):
                        if col not in full_chain.columns:
                            full_chain[col] = 0
                    baseline = chain_volume_baseline(full_chain)
                    if spot_for is None:
                        spot_for = spot
                    lot_map, lot_map_err = load_nse_fo_lot_map()
                    lot_sz = resolve_chain_lot(
                        und,
                        use_dhan,
                        str(st.session_state.get("dhan_lot_sym", "")),
                        lot_map,
                        int(d_sid) if use_dhan else None,
                    )
                    pb = compute_option_playbook(full_chain, spot_for)
                    auto = compute_auto_nse_ce_pe(pb["metrics"])

                    st.divider()
                    st.subheader("AUTOMATIC (this expiry chain only)")
                    if lot_map_err:
                        st.caption(f"NSE lot file: {lot_map_err}")
                    lmx1, lmx2 = st.columns(2)
                    with lmx1:
                        st.metric(
                            "F&O lot (Dhan scrip / NSE CSV)",
                            f"{lot_sz:,}" if lot_sz is not None else "—",
                        )
                    with lmx2:
                        if lot_sz is not None and spot_for is not None and float(spot_for) > 0:
                            st.metric(
                                "Approx cash notional / lot",
                                f"₹{float(lot_sz) * float(spot_for):,.0f}",
                            )
                        else:
                            st.metric("Approx cash notional / lot", "—")
                    st.error(
                        "IMPORTANT: Heuristic only — **not** Dhan or NSE advice, **not** auto-orders. "
                        "Dhan IV/greeks are exchange-side; AUTO tags still use the app's simple rules."
                    )
                    ac1, ac2 = st.columns(2)
                    with ac1:
                        ce = auto["CE"]
                        if ce["action"] == "BUY":
                            st.success(f"### {ce['en']}\n\n{ce['why']}")
                        elif ce["action"] == "SELL":
                            st.warning(f"### {ce['en']}\n\n{ce['why']}")
                        else:
                            st.info(f"### {ce['en']}\n\n{ce['why']}")
                    with ac2:
                        pe = auto["PE"]
                        if pe["action"] == "BUY":
                            st.success(f"### {pe['en']}\n\n{pe['why']}")
                        elif pe["action"] == "SELL":
                            st.warning(f"### {pe['en']}\n\n{pe['why']}")
                        else:
                            st.info(f"### {pe['en']}\n\n{pe['why']}")

                    st.caption(f"Session: {pb['session']}")
                    st.caption(pb["metrics_line"])
                    with st.expander("Detailed playbook table"):
                        st.dataframe(pd.DataFrame(pb["table"]), width="stretch", hide_index=True)

                    with st.expander("Index option chain analyzer (ATM ± 5 strikes, CE+PE, paper plan)", expanded=True):
                        wing = int(
                            st.slider(
                                "Window size around ATM (strikes each side)",
                                min_value=3,
                                max_value=8,
                                value=5,
                                key="idx_chain_wing",
                                help="5 means ATM + 5 ITM + 5 OTM (up to 11 strikes total).",
                            )
                        )
                        win = _index_chain_window_around_atm(calls, puts, spot_for, wing=wing)
                        if win.empty:
                            st.info("Not enough chain rows for ATM window analysis.")
                        else:
                            prs = _index_pressure_summary(win)
                            r1, r2, r3 = st.columns(3)
                            with r1:
                                st.metric("Chain pressure bias", prs["bias"])
                            with r2:
                                st.metric("Call pressure score", f"{float(prs['call_score']):.3f}")
                            with r3:
                                st.metric("Put pressure score", f"{float(prs['put_score']):.3f}")
                            st.caption(prs["reason"])
                            with st.expander("AI score panel (Phase A: XGBoost)", expanded=False):
                                st.caption(
                                    "Train offline first using `ai_engine/feature_builder.py` + `ai_engine/train_xgb.py`, then load model here for live inference."
                                )
                                _root = Path(__file__).resolve().parent
                                _default_chain = str(_root / "chain_logs" / "13_IDX_I_chain_rows.csv")
                                _default_feat = str(_root / "ai_engine" / "data" / "features.csv")
                                _default_metrics = str(_root / "ai_engine" / "models" / "xgb_signal_model.joblib.metrics.json")
                                model_path_txt = st.text_input(
                                    "Model bundle path",
                                    value=str(_root / "ai_engine" / "models" / "xgb_signal_model.joblib"),
                                    key="ai_model_path",
                                )
                                with st.expander("One-click build + train (Phase A.1)", expanded=False):
                                    chain_csv_txt = st.text_input("Chain rows CSV path", value=_default_chain, key="ai_chain_csv_path")
                                    features_csv_txt = st.text_input("Features output CSV path", value=_default_feat, key="ai_features_out_path")
                                    metrics_json_txt = st.text_input("Metrics JSON path", value=_default_metrics, key="ai_metrics_path")
                                    _h1, _h2, _h3 = st.columns(3)
                                    with _h1:
                                        horizon_steps = st.number_input("Horizon steps", min_value=1, max_value=50, value=3, step=1, key="ai_horizon_steps")
                                    with _h2:
                                        move_thr = st.number_input("Move threshold", min_value=0.0001, max_value=0.05, value=0.0008, step=0.0001, format="%.4f", key="ai_move_thr")
                                    with _h3:
                                        min_rows = st.number_input("Min rows to train", min_value=50, max_value=50000, value=300, step=10, key="ai_min_rows")
                                    if st.button("Build features", key="ai_build_features_btn"):
                                        cmd = [
                                            sys.executable,
                                            str(_root / "ai_engine" / "feature_builder.py"),
                                            "--chain-csv",
                                            str(chain_csv_txt),
                                            "--out",
                                            str(features_csv_txt),
                                            "--horizon-steps",
                                            str(int(horizon_steps)),
                                            "--move-threshold",
                                            str(float(move_thr)),
                                        ]
                                        try:
                                            rr = subprocess.run(cmd, cwd=str(_root), capture_output=True, text=True, timeout=180)
                                        except Exception as ex:  # noqa: BLE001
                                            st.error(f"Feature build failed: {ex}")
                                        else:
                                            if rr.returncode == 0:
                                                st.success("Features built successfully.")
                                            else:
                                                st.error("Feature build failed.")
                                            if rr.stdout.strip():
                                                st.code(rr.stdout.strip())
                                            if rr.stderr.strip():
                                                st.code(rr.stderr.strip())
                                    if st.button("Train XGBoost model", key="ai_train_model_btn"):
                                        cmd = [
                                            sys.executable,
                                            str(_root / "ai_engine" / "train_xgb.py"),
                                            "--features-csv",
                                            str(features_csv_txt),
                                            "--model-out",
                                            str(model_path_txt),
                                            "--metrics-out",
                                            str(metrics_json_txt),
                                            "--min-rows",
                                            str(int(min_rows)),
                                        ]
                                        try:
                                            rr = subprocess.run(cmd, cwd=str(_root), capture_output=True, text=True, timeout=240)
                                        except Exception as ex:  # noqa: BLE001
                                            st.error(f"Model training failed: {ex}")
                                        else:
                                            if rr.returncode == 0:
                                                st.success("Model trained and saved.")
                                                try:
                                                    _m_path = Path(metrics_json_txt)
                                                    if _m_path.is_file():
                                                        st.session_state["ai_last_metrics"] = json.loads(
                                                            _m_path.read_text(encoding="utf-8", errors="replace")
                                                        )
                                                except Exception:
                                                    pass
                                            else:
                                                st.error("Model training failed.")
                                            if rr.stdout.strip():
                                                st.code(rr.stdout.strip())
                                            if rr.stderr.strip():
                                                st.code(rr.stderr.strip())
                                if ai_build_feature_row_from_window is None or ai_load_model_bundle is None or ai_predict_signal is None:
                                    st.warning("AI infer module missing. Ensure `ai_engine/infer_xgb.py` exists.")
                                else:
                                    feat_row = ai_build_feature_row_from_window(win, prs)
                                    st.caption(f"Feature keys: {len(feat_row)}")
                                    _bundle_meta = ai_load_model_bundle(Path(model_path_txt))
                                    if _bundle_meta is not None:
                                        st.caption(
                                            f"Model loaded: {len(_bundle_meta.get('feature_columns', []))} features."
                                        )
                                    else:
                                        st.caption("Model not loaded yet (path missing/invalid).")
                                    _m = st.session_state.get("ai_last_metrics")
                                    if not isinstance(_m, dict):
                                        try:
                                            _mp = Path(metrics_json_txt)
                                            if _mp.is_file():
                                                _m = json.loads(_mp.read_text(encoding="utf-8", errors="replace"))
                                                st.session_state["ai_last_metrics"] = _m
                                        except Exception:
                                            _m = None
                                    if isinstance(_m, dict):
                                        mm1, mm2, mm3 = st.columns(3)
                                        with mm1:
                                            st.metric("Model accuracy", f"{float(_m.get('accuracy', 0.0)):.3f}")
                                        with mm2:
                                            st.metric("Train rows", f"{int(_m.get('rows_train', 0)):,}")
                                        with mm3:
                                            st.metric("Test rows", f"{int(_m.get('rows_test', 0)):,}")
                                    if st.button("Run AI inference", key="ai_run_infer_btn"):
                                        bundle = _bundle_meta if _bundle_meta is not None else ai_load_model_bundle(Path(model_path_txt))
                                        if bundle is None:
                                            st.warning("Model file not found/invalid. Train model first.")
                                        else:
                                            pred = ai_predict_signal(bundle, feat_row)
                                            st.session_state["ai_last_pred"] = pred
                                            st.json(pred)
                                    _pred = st.session_state.get("ai_last_pred")
                                    if isinstance(_pred, dict) and _pred:
                                        a1, a2, a3, a4 = st.columns(4)
                                        with a1:
                                            st.metric("AI signal", str(_pred.get("signal", "HOLD")))
                                        with a2:
                                            st.metric("P(BUY)", f"{float(_pred.get('prob_buy', 0.0)):.3f}")
                                        with a3:
                                            st.metric("P(SELL)", f"{float(_pred.get('prob_sell', 0.0)):.3f}")
                                        with a4:
                                            st.metric("Confidence", f"{float(_pred.get('confidence', 0.0)):.3f}")
                                        heur_sig = "HOLD"
                                        _hb = str(prs.get("bias", ""))
                                        if "BULLISH" in _hb:
                                            heur_sig = "BUY"
                                        elif "BEARISH" in _hb:
                                            heur_sig = "SELL"
                                        ai_sig = str(_pred.get("signal", "HOLD")).upper()
                                        conf = float(_pred.get("confidence", 0.0))
                                        if ai_sig == heur_sig and conf >= 0.45:
                                            fused = ai_sig
                                            fused_reason = "AI agrees with chain pressure."
                                        elif conf >= 0.72:
                                            fused = ai_sig
                                            fused_reason = "AI high confidence override."
                                        else:
                                            fused = heur_sig
                                            fused_reason = "Heuristic fallback (AI confidence low/mixed)."
                                        st.caption(
                                            f"Heuristic={heur_sig} | AI={ai_sig} ({conf:.3f}) | Fused={fused} — {fused_reason}"
                                        )
                                        if st.button("Save AI signal to paper journal", key="ai_save_pred_btn"):
                                            append_paper_journal(
                                                {
                                                    "event": "ai_xgb_signal",
                                                    "scan_source": "fo_ai_panel",
                                                    "yahoo_symbol": str(und),
                                                    "expiry": str(expiry),
                                                    "chain_pressure_bias": str(prs.get("bias")),
                                                    "ai_signal": str(_pred.get("signal")),
                                                    "prob_buy": float(_pred.get("prob_buy", 0.0)),
                                                    "prob_sell": float(_pred.get("prob_sell", 0.0)),
                                                    "prob_hold": float(_pred.get("prob_hold", 0.0)),
                                                    "confidence": float(_pred.get("confidence", 0.0)),
                                                    "heuristic_signal": heur_sig,
                                                    "fused_signal": fused,
                                                    "fused_reason": fused_reason,
                                                }
                                            )
                                            st.success(f"Saved AI signal to `{PAPER_JOURNAL_FILE.name}`.")

                            show_win_cols = [
                                c
                                for c in (
                                    "strike",
                                    "moneyness_label",
                                    "is_ATM",
                                    "CE_lastPrice",
                                    "PE_lastPrice",
                                    "CE_volume",
                                    "PE_volume",
                                    "CE_openInterest",
                                    "PE_openInterest",
                                    "CE_dhan_delta",
                                    "PE_dhan_delta",
                                    "CE_dhan_gamma",
                                    "PE_dhan_gamma",
                                    "CE_dhan_theta",
                                    "PE_dhan_theta",
                                    "CE_dhan_vega",
                                    "PE_dhan_vega",
                                )
                                if c in win.columns
                            ]
                            st.dataframe(win[show_win_cols], width="stretch", height=320, hide_index=True)

                            st.markdown("**Paper trade (1 lot) — simple settings**")
                            x1, x2, x3, x4 = st.columns(4)
                            with x1:
                                sl_pct = float(st.number_input("SL %", min_value=0.0, max_value=90.0, value=25.0, step=1.0, key="idx_plan_sl"))
                            with x2:
                                tp_pct = float(st.number_input("Profit %", min_value=1.0, max_value=400.0, value=40.0, step=1.0, key="idx_plan_tp"))
                            with x3:
                                tr_start = float(st.number_input("Trail start %", min_value=1.0, max_value=300.0, value=20.0, step=1.0, key="idx_plan_trs"))
                            with x4:
                                tr_give = float(st.number_input("Trail giveback %", min_value=1.0, max_value=95.0, value=30.0, step=1.0, key="idx_plan_trg"))
                            lock_after = float(
                                st.number_input(
                                    "Lock profit after gain % (>= this gain, do not allow loss)",
                                    min_value=0.0,
                                    max_value=300.0,
                                    value=15.0,
                                    step=1.0,
                                    key="idx_plan_lock",
                                )
                            )

                            atm_row = win.loc[win["is_ATM"] == True].head(1)  # noqa: E712
                            if atm_row.empty:
                                atm_row = win.iloc[[len(win) // 2]]
                            atm_row = atm_row.iloc[0]
                            bias = str(prs["bias"])
                            if bias == "BULLISH_CALL_PRESSURE":
                                leg = "CE"
                                side = "BUY"
                                entry = float(pd.to_numeric(atm_row.get("CE_lastPrice"), errors="coerce") or 0.0)
                                sid_pick = str(atm_row.get("CE_contractSymbol") or "")
                            elif bias == "BEARISH_PUT_PRESSURE":
                                leg = "PE"
                                side = "BUY"
                                entry = float(pd.to_numeric(atm_row.get("PE_lastPrice"), errors="coerce") or 0.0)
                                sid_pick = str(atm_row.get("PE_contractSymbol") or "")
                            else:
                                leg = "NONE"
                                side = "HOLD"
                                entry = 0.0
                                sid_pick = ""

                            lot_used = int(lot_sz) if lot_sz is not None and int(lot_sz) > 0 else 1
                            if entry > 0:
                                sl_price = round(entry * (1.0 - sl_pct / 100.0), 2)
                                tp_price = round(entry * (1.0 + tp_pct / 100.0), 2)
                                trail_arm_price = round(entry * (1.0 + tr_start / 100.0), 2)
                                lock_floor_price = round(entry * (1.0 + lock_after / 100.0), 2) if lock_after > 0 else None
                            else:
                                sl_price = tp_price = trail_arm_price = None
                                lock_floor_price = None

                            plan = {
                                "paper_mode": True,
                                "bias": bias,
                                "action": f"{side}_{leg}" if leg != "NONE" else "HOLD",
                                "selected_strike": float(atm_row.get("strike")),
                                "selected_contract_security_id": sid_pick or None,
                                "entry_premium_est": entry if entry > 0 else None,
                                "lot_size": lot_used,
                                "sl_pct": sl_pct,
                                "sl_price": sl_price,
                                "profit_pct": tp_pct,
                                "profit_target_price": tp_price,
                                "trail_start_pct": tr_start,
                                "trail_arm_price": trail_arm_price,
                                "trail_giveback_pct": tr_give,
                                "lock_profit_after_gain_pct": lock_after,
                                "lock_profit_floor_price": lock_floor_price,
                            }
                            if plan["action"] == "HOLD":
                                st.info("Current 10/11-strike window is mixed. Paper plan = HOLD.")
                            else:
                                st.success(f"Paper plan: **{plan['action']}** @ strike **{plan['selected_strike']}** (1 lot preset).")
                            st.json(plan)

                            st.markdown("**Profit matrix (auto + manual)**")
                            if plan["action"] != "HOLD" and engine_build_profit_matrix is not None and plan.get("entry_premium_est"):
                                _pm_auto = engine_build_profit_matrix(
                                    entry_premium=float(plan["entry_premium_est"]),
                                    lot_size=int(plan["lot_size"]),
                                    sl_pct=float(plan["sl_pct"]),
                                    tp_pct=float(plan["profit_pct"]),
                                    trail_start_pct=float(plan["trail_start_pct"]),
                                    trail_giveback_pct=float(plan["trail_giveback_pct"]),
                                    lock_profit_after_gain_pct=float(plan["lock_profit_after_gain_pct"]),
                                )
                                st.caption("Auto matrix from generated signal plan")
                                st.dataframe(_pm_auto, width="stretch", hide_index=True, height=240)

                                st.caption("Manual override matrix")
                                pm1, pm2, pm3, pm4 = st.columns(4)
                                with pm1:
                                    _m_entry = float(
                                        st.number_input(
                                            "Manual entry premium",
                                            min_value=0.01,
                                            value=float(plan["entry_premium_est"]),
                                            step=0.05,
                                            key="idx_pm_manual_entry",
                                        )
                                    )
                                with pm2:
                                    _m_lot = int(
                                        st.number_input(
                                            "Manual lot size",
                                            min_value=1,
                                            value=int(plan["lot_size"]),
                                            step=1,
                                            key="idx_pm_manual_lot",
                                        )
                                    )
                                with pm3:
                                    _m_sl = float(st.number_input("Manual SL %", min_value=0.0, value=float(plan["sl_pct"]), step=1.0, key="idx_pm_manual_sl"))
                                with pm4:
                                    _m_tp = float(st.number_input("Manual TP %", min_value=1.0, value=float(plan["profit_pct"]), step=1.0, key="idx_pm_manual_tp"))
                                _m_trs = float(
                                    st.number_input(
                                        "Manual trail start %",
                                        min_value=1.0,
                                        value=float(plan["trail_start_pct"]),
                                        step=1.0,
                                        key="idx_pm_manual_trs",
                                    )
                                )
                                _m_trg = float(
                                    st.number_input(
                                        "Manual trail giveback %",
                                        min_value=1.0,
                                        value=float(plan["trail_giveback_pct"]),
                                        step=1.0,
                                        key="idx_pm_manual_trg",
                                    )
                                )
                                _m_lock = float(
                                    st.number_input(
                                        "Manual lock after gain %",
                                        min_value=0.0,
                                        value=float(plan["lock_profit_after_gain_pct"]),
                                        step=1.0,
                                        key="idx_pm_manual_lock",
                                    )
                                )
                                _pm_manual = engine_build_profit_matrix(
                                    entry_premium=_m_entry,
                                    lot_size=_m_lot,
                                    sl_pct=_m_sl,
                                    tp_pct=_m_tp,
                                    trail_start_pct=_m_trs,
                                    trail_giveback_pct=_m_trg,
                                    lock_profit_after_gain_pct=_m_lock,
                                )
                                st.dataframe(_pm_manual, width="stretch", hide_index=True, height=240)
                            elif plan["action"] != "HOLD":
                                st.caption("`index_strategy_engine.py` not loaded, so profit matrix module is unavailable.")

                            with st.expander("Separate strategy engine module (5m breakout + pivot + 2 strikes)", expanded=False):
                                if engine_eval_breakout_5m is None or BreakoutConfig is None or engine_pick_two_strikes is None:
                                    st.info("`index_strategy_engine.py` not loaded.")
                                else:
                                    y_map = {
                                        "NIFTY": "^NSEI",
                                        "BANKNIFTY": "^NSEBANK",
                                        "FINNIFTY": "^NSEFIN",
                                        "MIDCPNIFTY": "^NSEMDCP",
                                        "SENSEX": "^BSESN",
                                        "BANKEX": "^BSEBANK",
                                    }
                                    _preset = str(st.session_state.get("dhan_index_preset", "NIFTY"))
                                    _y5 = y_map.get(_preset, "^NSEI")
                                    _tp_pts = float(st.number_input("5m TP points", min_value=1.0, value=50.0, step=1.0, key="idx_engine_tp_points"))
                                    _sl_pts = float(st.number_input("5m SL points", min_value=1.0, value=30.0, step=1.0, key="idx_engine_sl_points"))
                                    _s1 = st.text_input("Session 1 trade", value="09:15-10:30", key="idx_engine_s1")
                                    _sq1 = st.text_input("Session 1 squareoff", value="10:30-10:31", key="idx_engine_sq1")
                                    _s2 = st.text_input("Session 2 trade", value="13:15-14:30", key="idx_engine_s2")
                                    _sq2 = st.text_input("Session 2 squareoff", value="14:30-14:31", key="idx_engine_sq2")
                                    _pivot_on = st.checkbox("Require pivot confirmation", value=False, key="idx_engine_pivot_on")
                                    if st.button("Run strategy engine now (5m)", key="idx_engine_run"):
                                        d5 = fetch_yahoo_intraday(_y5, "5m", "5d")
                                        cfg = BreakoutConfig(
                                            tp_points=_tp_pts,
                                            sl_points=_sl_pts,
                                            session1=_s1,
                                            squareoff1=_sq1,
                                            session2=_s2,
                                            squareoff2=_sq2,
                                            require_pivot_confirmation=bool(_pivot_on),
                                        )
                                        sig = engine_eval_breakout_5m(d5, cfg)
                                        picks = engine_pick_two_strikes(win, str(prs.get("bias", "")))
                                        eng_payload = {
                                            "index_symbol_5m": _y5,
                                            "breakout_signal": sig,
                                            "selected_strikes": picks,
                                            "chain_bias": prs.get("bias"),
                                            "selected_contract_security_id": plan.get("selected_contract_security_id"),
                                            "selected_strike": plan.get("selected_strike"),
                                            "entry_premium_est": plan.get("entry_premium_est"),
                                            "lot_size": plan.get("lot_size"),
                                            "sl_pct": plan.get("sl_pct"),
                                            "profit_pct": plan.get("profit_pct"),
                                            "trail_start_pct": plan.get("trail_start_pct"),
                                            "trail_giveback_pct": plan.get("trail_giveback_pct"),
                                            "lock_profit_after_gain_pct": plan.get("lock_profit_after_gain_pct"),
                                        }
                                        st.session_state["idx_engine_last"] = eng_payload
                                        st.json(eng_payload)

                                    _eng = st.session_state.get("idx_engine_last")
                                    if isinstance(_eng, dict) and _eng:
                                        st.markdown("**Ready-to-trade card (engine)**")
                                        _sig = _eng.get("breakout_signal") if isinstance(_eng.get("breakout_signal"), dict) else {}
                                        _action = str(_sig.get("signal", "HOLD"))
                                        _reason = str(_sig.get("reason", ""))
                                        _prim = _eng.get("selected_strikes", {}).get("primary") if isinstance(_eng.get("selected_strikes"), dict) else None
                                        _sec = _eng.get("selected_strikes", {}).get("secondary") if isinstance(_eng.get("selected_strikes"), dict) else None
                                        c1, c2, c3 = st.columns(3)
                                        with c1:
                                            st.metric("Engine signal", _action)
                                        with c2:
                                            st.metric("Primary strike", f"{_prim}" if _prim is not None else "—")
                                        with c3:
                                            st.metric("Secondary strike", f"{_sec}" if _sec is not None else "—")
                                        st.caption(_reason)
                                        _card = pd.DataFrame(
                                            [
                                                {
                                                    "index_symbol_5m": _eng.get("index_symbol_5m"),
                                                    "chain_bias": _eng.get("chain_bias"),
                                                    "signal": _action,
                                                    "selected_chain_strike": _eng.get("selected_strike"),
                                                    "selected_contract_security_id": _eng.get("selected_contract_security_id"),
                                                    "entry_premium_est": _eng.get("entry_premium_est"),
                                                    "lot_size": _eng.get("lot_size"),
                                                    "sl_pct": _eng.get("sl_pct"),
                                                    "profit_pct": _eng.get("profit_pct"),
                                                    "trail_start_pct": _eng.get("trail_start_pct"),
                                                    "trail_giveback_pct": _eng.get("trail_giveback_pct"),
                                                    "lock_profit_after_gain_pct": _eng.get("lock_profit_after_gain_pct"),
                                                }
                                            ]
                                        )
                                        st.dataframe(_card, width="stretch", hide_index=True)
                                        if st.button("Start paper lifecycle from this engine card", key="idx_engine_start_lifecycle_btn"):
                                            _entry_val = float(_eng.get("entry_premium_est") or 0.0)
                                            _lot_val = int(_eng.get("lot_size") or 1)
                                            if _entry_val <= 0:
                                                st.warning("Engine card has no valid entry premium yet.")
                                            else:
                                                st.session_state["paper_auto_pos"] = {
                                                    "status": "OPEN",
                                                    "entry": _entry_val,
                                                    "lot_size": _lot_val,
                                                    "sl_pct": float(_eng.get("sl_pct") or 25.0),
                                                    "tp_pct": float(_eng.get("profit_pct") or 40.0),
                                                    "trail_start_pct": float(_eng.get("trail_start_pct") or 20.0),
                                                    "trail_giveback_pct": float(_eng.get("trail_giveback_pct") or 30.0),
                                                    "lock_after_gain_pct": float(_eng.get("lock_profit_after_gain_pct") or 15.0),
                                                    "peak_price": _entry_val,
                                                    "trail_armed": False,
                                                    "lock_floor_price": None,
                                                    "contract_segment": "NSE_FNO",
                                                    "contract_security_id": str(_eng.get("selected_contract_security_id") or ""),
                                                }
                                                append_paper_journal(
                                                    {
                                                        "event": "paper_lifecycle_start",
                                                        "scan_source": "fo_index_engine",
                                                        **st.session_state["paper_auto_pos"],
                                                    }
                                                )
                                                st.success("Paper lifecycle started from engine card. Open Paper tab automation section.")
                                        if st.button("Save engine card to paper journal", key="idx_engine_save_btn"):
                                            append_paper_journal(
                                                {
                                                    "event": "index_strategy_engine_card",
                                                    "scan_source": "fo_index_engine",
                                                    "index_symbol_5m": _eng.get("index_symbol_5m"),
                                                    "chain_bias": _eng.get("chain_bias"),
                                                    "breakout_signal": _action,
                                                    "breakout_reason": _reason,
                                                    "primary_strike": _prim,
                                                    "secondary_strike": _sec,
                                                    "selected_chain_strike": _eng.get("selected_strike"),
                                                    "selected_contract_security_id": _eng.get("selected_contract_security_id"),
                                                    "entry_premium_est": _eng.get("entry_premium_est"),
                                                    "lot_size": _eng.get("lot_size"),
                                                    "sl_pct": _eng.get("sl_pct"),
                                                    "profit_pct": _eng.get("profit_pct"),
                                                    "trail_start_pct": _eng.get("trail_start_pct"),
                                                    "trail_giveback_pct": _eng.get("trail_giveback_pct"),
                                                    "lock_profit_after_gain_pct": _eng.get("lock_profit_after_gain_pct"),
                                                }
                                            )
                                            st.success(f"Saved engine card to `{PAPER_JOURNAL_FILE.name}`.")
                            if st.button("Save this analyzer plan to paper journal", key="idx_plan_save_btn"):
                                journal_plan = {
                                    "event": "index_chain_analyzer_plan",
                                    "scan_source": "fo_index_analyzer",
                                    "yahoo_symbol": str(und),
                                    "expiry": str(expiry),
                                    "use_dhan_chain": bool(use_dhan),
                                    "underlying_security_id": int(d_sid) if use_dhan else None,
                                    "chain_pressure_bias": plan.get("bias"),
                                    "action": plan.get("action"),
                                    "selected_strike": plan.get("selected_strike"),
                                    "selected_contract_security_id": plan.get("selected_contract_security_id"),
                                    "entry_premium_est": plan.get("entry_premium_est"),
                                    "lot_size": plan.get("lot_size"),
                                    "sl_pct": plan.get("sl_pct"),
                                    "sl_price": plan.get("sl_price"),
                                    "profit_pct": plan.get("profit_pct"),
                                    "profit_target_price": plan.get("profit_target_price"),
                                    "trail_start_pct": plan.get("trail_start_pct"),
                                    "trail_arm_price": plan.get("trail_arm_price"),
                                    "trail_giveback_pct": plan.get("trail_giveback_pct"),
                                    "lock_profit_after_gain_pct": plan.get("lock_profit_after_gain_pct"),
                                    "lock_profit_floor_price": plan.get("lock_profit_floor_price"),
                                    "call_pressure_score": float(prs.get("call_score", 0.0)),
                                    "put_pressure_score": float(prs.get("put_score", 0.0)),
                                    "pressure_diff": float(prs.get("diff", 0.0)),
                                    "pressure_reason": str(prs.get("reason", "")),
                                }
                                append_paper_journal(journal_plan)
                                st.success(f"Saved analyzer plan to `{PAPER_JOURNAL_FILE.name}`.")

                    with st.expander(ui_t("trail_opt_exp"), expanded=False):
                        if trail_evaluate_signal is None:
                            st.info(ui_t("trail_opt_miss"))
                        else:
                            ctx = str(trail_ctx_sym).upper().strip() or ("^NSEI" if use_dhan else str(und).upper())
                            try:
                                tr = trail_evaluate_option_chain_loaded(
                                    calls,
                                    puts,
                                    ctx,
                                    float(spot_for) if spot_for is not None else None,
                                )
                            except Exception as ex:  # noqa: BLE001
                                tr = None
                                st.warning(f"{ui_t('trail_opt_err')}: {ex}")
                            if tr is None:
                                st.caption(ui_t("trail_opt_ctx"))
                            else:
                                st.json(tr)

                    slo = None if strike_low <= 0 else strike_low
                    shi = None if strike_high <= 0 else strike_high
                    moneyness = None if m_pct == 0 else float(m_pct)
                    screened = screen_options(
                        calls,
                        puts,
                        int(min_vol),
                        int(min_oi),
                        slo,
                        shi,
                        spot_for,
                        moneyness,
                    )
                    if en_unusual:
                        screened = annotate_unusual(
                            screened,
                            baseline["median_vol"],
                            baseline["p90_vol"],
                            float(vol_oi_min),
                            float(vol_med_mult),
                            bool(use_p90),
                        )
                    else:
                        screened = screened.copy()
                        vol = pd.to_numeric(screened.get("volume"), errors="coerce").fillna(0)
                        oi = pd.to_numeric(screened.get("openInterest"), errors="coerce").fillna(0)
                        screened["vol_oi_ratio"] = (vol / oi.clip(lower=1)).astype(float)
                        screened["unusual"] = False

                    if do_bs:
                        screened = add_bs_columns(
                            screened,
                            spot_for,
                            expiry,
                            float(r_pct) / 100.0,
                            float(q_pct) / 100.0,
                        )
                    screened = attach_row_playbook_hints(screened, full_chain, spot_for)
                    screened = attach_auto_columns(screened, auto)
                    screened = screened.copy()
                    screened["nse_lot"] = int(lot_sz) if lot_sz is not None else pd.NA

                    st.write(f"UTC time: `{datetime.now(timezone.utc).isoformat(timespec='seconds')}`")
                    st.write(f"Rows after filter: **{len(screened)}**")

                    cols_show = [
                        c
                        for c in (
                            "NSE_side",
                            "AUTO_CE",
                            "AUTO_PE",
                            "unusual",
                            "type",
                            "strike",
                            "lastPrice",
                            "bid",
                            "ask",
                            "volume",
                            "openInterest",
                            "vol_oi_ratio",
                            "impliedVolatility",
                            "dhan_delta",
                            "dhan_gamma",
                            "dhan_theta",
                            "dhan_vega",
                            "bs_delta",
                            "bs_gamma",
                            "bs_vega",
                            "bs_theta",
                            "playbook_hint",
                            "contractSymbol",
                            "nse_lot",
                        )
                        if c in screened.columns
                    ]
                    st.dataframe(screened[cols_show], width="stretch", height=460, hide_index=True)
                    out_name = f"{dhan_label}_{expiry}_nse_fo.csv" if use_dhan and dhan_label else f"{und}_{expiry}_nse_fo.csv"
                    st.download_button(
                        "Download CSV",
                        screened.to_csv(index=False).encode("utf-8"),
                        file_name=out_name,
                        mime="text/csv",
                    )

    with tab_vv:
        render_india_vix_vwap_multi_engine()

    with tab_unified:
        render_unified_screener_tab()

    with tab_workflow:
        render_workflow_risk_tab()

    with tab_paper:
        render_paper_trading_core_tab()

    with tab_ai_platform:
        render_my_ai_platform_tab()

    with tab_idx_auto:
        render_index_futures_auto_manual_tab()

    with tab_uct:
        render_universal_chart_trade_tab()

    st.divider()
    st.markdown(f"Run: `RUN_MY_QUANT_SOFTWARE.cmd` (or `python run_my_quant_software.py`) for {app_name}")


if __name__ == "__main__":
    main()
