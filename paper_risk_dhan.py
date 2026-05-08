"""
Poll **DhanHQ** `ticker_data` LTP for one option (or any) **security_id** to build a short
premium series for `paper_risk_logic.simulate_premium_series` — **paper only**, no orders.

Requires: `pip install dhanhq`, valid **client id** + **access token**, correct **segment**
(e.g. **NSE_FNO** for many index/stock options per Dhan docs).

Rate limit: at least **~3.1 s** between Dhan calls (same spirit as `app.DHAN_CHAIN_MIN_GAP`).
"""

from __future__ import annotations

import time
from typing import Any

_DHAN_GAP = 3.15
_last_mono = 0.0


def _throttle() -> None:
    global _last_mono
    now = time.monotonic()
    elapsed = now - _last_mono
    if elapsed < _DHAN_GAP:
        time.sleep(_DHAN_GAP - elapsed)
    _last_mono = time.monotonic()


def _extract_ltp(data: Any) -> float | None:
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
            got = _extract_ltp(v)
            if got is not None:
                return got
    if isinstance(data, list):
        for item in data:
            got = _extract_ltp(item)
            if got is not None:
                return got
    return None


def fetch_ltp_once(client_id: str, access_token: str, segment: str, security_id: int) -> tuple[float | None, str | None]:
    """One LTP read. Returns (ltp, error_message)."""
    try:
        from dhanhq import dhanhq as DhanHqClient
    except ImportError:
        return None, "dhanhq package not installed"
    _throttle()
    cli = DhanHqClient(str(client_id).strip(), str(access_token).strip())
    resp = cli.ticker_data({str(segment).strip(): [int(security_id)]})
    if str(resp.get("status", "")).lower() != "success":
        return None, str(resp.get("remarks") or resp.get("data") or "ticker_data not success")
    ltp = _extract_ltp(resp.get("data"))
    if ltp is None:
        return None, "Could not parse LTP from ticker_data response"
    return float(ltp), None


def poll_option_ltp_series(
    client_id: str,
    access_token: str,
    segment: str,
    security_id: int,
    *,
    n_samples: int,
    extra_gap_s: float = 0.0,
) -> tuple[list[float], str | None]:
    """
    Blocking poll: `n_samples` LTP points spaced by at least `_DHAN_GAP` + `extra_gap_s`.

    Returns (prices_oldest_to_newest, error_or_none). On first failure, stops and returns
    partial list + error (caller may still use partial list).
    """
    if n_samples < 1:
        return [], "n_samples must be >= 1"
    out: list[float] = []
    err: str | None = None
    gap = max(0.0, float(extra_gap_s))
    for _ in range(int(n_samples)):
        ltp, e = fetch_ltp_once(client_id, access_token, segment, int(security_id))
        if e is not None or ltp is None:
            err = e or "empty LTP"
            break
        out.append(float(ltp))
        if len(out) < int(n_samples) and gap > 0:
            time.sleep(gap)
    if not out:
        return [], err or "no samples"
    return out, err


if __name__ == "__main__":
    print("paper_risk_dhan: import-only self-check (no live keys).")
    assert _extract_ltp({"LTP": 12.5}) == 12.5
    assert _extract_ltp({"ltp": 0}) is None
