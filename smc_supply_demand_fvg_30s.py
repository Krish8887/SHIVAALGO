from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Tuple

import numpy as np
import pandas as pd


@dataclass
class SMCInputs:
    # Signal setup
    signalexpiry: int = 3
    alternatesignal: bool = True
    # Confirmation
    respectrf: bool = False
    rftype: str = "Default"  # "Default" | "DW"
    # RF(1)
    per: int = 100
    mult: float = 3.0
    # RF(2)
    f_type: str = "Type 1"  # "Type 1" | "Type 2"
    mov_src: str = "Close"  # "Wicks" | "Close"
    rng_qty: float = 2.618
    rng_scale: str = "Average Change"
    rng_per: int = 14
    smooth_range: bool = True
    smooth_per: int = 27
    av_vals: bool = False
    av_samples: int = 2
    # POI/Swing
    swing_length: int = 10
    history_of_demand_to_keep: int = 20
    box_width: float = 2.5
    # Switchboard
    switch_poi: bool = True
    switch_fvg: bool = False
    switch_vectorzone: bool = False
    vector_lib: str = "builtin"  # "builtin" | "tradersreality_compat" | "none"
    # FVG
    num_days: int = 7
    # Final execution rule override
    use_touch_signals: bool = True


def _ema_series(x: pd.Series, length: int) -> pd.Series:
    return x.ewm(span=max(1, length), adjust=False).mean()


def _rma_series(x: pd.Series, length: int) -> pd.Series:
    alpha = 1.0 / max(1, length)
    return x.ewm(alpha=alpha, adjust=False).mean()


def _wma_series(x: pd.Series, length: int) -> pd.Series:
    n = max(1, length)
    w = np.arange(1, n + 1, dtype=float)

    def _w(v: np.ndarray) -> float:
        return float(np.dot(v, w) / w.sum())

    return x.rolling(n).apply(_w, raw=True)


def _hma_series(x: pd.Series, length: int) -> pd.Series:
    n = max(2, length)
    wma_half = _wma_series(x, n // 2)
    wma_full = _wma_series(x, n)
    raw = 2.0 * wma_half - wma_full
    return _wma_series(raw, int(np.sqrt(n)))


def _vwma_series(price: pd.Series, volume: pd.Series, length: int) -> pd.Series:
    n = max(1, length)
    pv = (price * volume).rolling(n).sum()
    vv = volume.rolling(n).sum().replace(0.0, np.nan)
    return pv / vv


def ma_function(source: pd.Series, volume: pd.Series, length: int, ma_type: str) -> pd.Series:
    if ma_type == "RMA":
        return _rma_series(source, length)
    if ma_type == "SMA":
        return source.rolling(max(1, length)).mean()
    if ma_type == "EMA":
        return _ema_series(source, length)
    if ma_type == "WMA":
        return _wma_series(source, length)
    if ma_type == "HMA":
        return _hma_series(source, length if length >= 2 else 2)
    return _vwma_series(source, volume, length)


def _cond_ema(x: np.ndarray, cond: np.ndarray, n: int) -> np.ndarray:
    out = np.full(len(x), np.nan)
    alpha = 2.0 / (max(1, n) + 1.0)
    ema_val = np.nan
    for i in range(len(x)):
        if cond[i]:
            v = x[i]
            if np.isnan(ema_val):
                ema_val = v
            ema_val = (v - ema_val) * alpha + ema_val
        out[i] = ema_val
    return out


def _cond_sma(x: np.ndarray, cond: np.ndarray, n: int) -> np.ndarray:
    out = np.full(len(x), np.nan)
    vals: List[float] = []
    n = max(1, n)
    for i in range(len(x)):
        if cond[i]:
            vals.append(float(x[i]))
            if len(vals) > n:
                vals.pop(0)
        out[i] = float(np.mean(vals)) if vals else np.nan
    return out


def _true_range(high: np.ndarray, low: np.ndarray, close: np.ndarray) -> np.ndarray:
    tr = np.full(len(close), np.nan)
    for i in range(len(close)):
        if i == 0 or np.isnan(close[i - 1]):
            tr[i] = high[i] - low[i]
        else:
            tr[i] = max(
                high[i] - low[i],
                abs(high[i] - close[i - 1]),
                abs(low[i] - close[i - 1]),
            )
    return tr


def _stdev(x: np.ndarray, n: int) -> np.ndarray:
    s1 = _cond_sma(np.power(x, 2.0), np.ones(len(x), dtype=bool), n)
    s2 = _cond_sma(x, np.ones(len(x), dtype=bool), n)
    return np.sqrt(np.maximum(0.0, s1 - np.power(s2, 2.0)))


def _rng_size(mid: np.ndarray, close: np.ndarray, high: np.ndarray, low: np.ndarray, qty: float, scale: str, n: int) -> np.ndarray:
    tr = _true_range(high, low, close)
    atr = _cond_ema(tr, np.ones(len(mid), dtype=bool), n)
    ac = _cond_ema(np.abs(mid - np.roll(mid, 1)), np.ones(len(mid), dtype=bool), n)
    ac[0] = np.nan
    sd = _stdev(mid, n)
    if scale == "ATR":
        return qty * atr
    if scale == "Average Change":
        return qty * ac
    if scale == "Standard Deviation":
        return qty * sd
    if scale == "% of Price":
        return close * qty / 100.0
    if scale == "Pips":
        return np.full(len(mid), qty * 0.0001)
    if scale == "Ticks":
        return np.full(len(mid), qty * 0.01)
    if scale == "Points":
        return np.full(len(mid), qty)
    return np.full(len(mid), qty)


def _rng_filt(
    h: np.ndarray,
    l: np.ndarray,
    rng_: np.ndarray,
    n: int,
    f_type: str,
    smooth: bool,
    sn: int,
    av_rf: bool,
    av_n: int,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    rng_smooth = _cond_ema(rng_, np.ones(len(rng_), dtype=bool), sn)
    r = rng_smooth if smooth else rng_
    rfilt = np.full(len(h), np.nan)
    hi_band1 = np.full(len(h), np.nan)
    lo_band1 = np.full(len(h), np.nan)
    seed = (h[0] + l[0]) / 2.0
    prev = seed
    for i in range(len(h)):
        cur = prev
        if f_type == "Type 1":
            if h[i] - r[i] > prev:
                cur = h[i] - r[i]
            if l[i] + r[i] < prev:
                cur = l[i] + r[i]
        else:  # Type 2
            if h[i] >= prev + r[i]:
                cur = prev + np.floor(abs(h[i] - prev) / r[i]) * r[i]
            if l[i] <= prev - r[i]:
                cur = prev - np.floor(abs(l[i] - prev) / r[i]) * r[i]
        rfilt[i] = cur
        hi_band1[i] = cur + r[i]
        lo_band1[i] = cur - r[i]
        prev = cur
    chg = np.concatenate([[False], rfilt[1:] != rfilt[:-1]])
    rfilt2 = _cond_ema(rfilt, chg, av_n)
    hi_band2 = _cond_ema(hi_band1, chg, av_n)
    lo_band2 = _cond_ema(lo_band1, chg, av_n)
    if av_rf:
        return hi_band2, lo_band2, rfilt2
    return hi_band1, lo_band1, rfilt


def _smoothrng(src: pd.Series, t: int, m: float) -> pd.Series:
    wper = t * 2 - 1
    avrng = _ema_series((src - src.shift(1)).abs(), t)
    return _ema_series(avrng, wper) * m


def _rngfilt(src: pd.Series, r: pd.Series) -> pd.Series:
    out = np.full(len(src), np.nan)
    for i in range(len(src)):
        x = float(src.iloc[i])
        rr = float(r.iloc[i]) if not np.isnan(r.iloc[i]) else 0.0
        prev = out[i - 1] if i > 0 and not np.isnan(out[i - 1]) else x
        if x > prev:
            out[i] = prev if x - rr < prev else x - rr
        else:
            out[i] = prev if x + rr > prev else x + rr
    return pd.Series(out, index=src.index)


def _pivot_high(high: pd.Series, l: int, r: int) -> pd.Series:
    out = pd.Series(np.nan, index=high.index)
    for i in range(l, len(high) - r):
        w = high.iloc[i - l : i + r + 1]
        if high.iloc[i] == w.max():
            out.iloc[i] = high.iloc[i]
    return out


def _pivot_low(low: pd.Series, l: int, r: int) -> pd.Series:
    out = pd.Series(np.nan, index=low.index)
    for i in range(l, len(low) - r):
        w = low.iloc[i - l : i + r + 1]
        if low.iloc[i] == w.min():
            out.iloc[i] = low.iloc[i]
    return out


def _build_active_supply_demand_lines(
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
    swing_length: int,
    box_width: float,
) -> Tuple[pd.Series, pd.Series]:
    """
    Build per-bar active lines:
    - supply_line: current active supply lower boundary
    - demand_line: current active demand upper boundary
    """
    swing_high = _pivot_high(high, swing_length, swing_length)
    swing_low = _pivot_low(low, swing_length, swing_length)

    atr = pd.concat(
        [
            (high - low),
            (high - close.shift(1)).abs(),
            (low - close.shift(1)).abs(),
        ],
        axis=1,
    ).max(axis=1).ewm(alpha=1 / 50, adjust=False).mean()
    atr_buffer = atr * (box_width / 10.0)

    supply_line = pd.Series(np.nan, index=high.index, dtype=float)
    demand_line = pd.Series(np.nan, index=high.index, dtype=float)

    active_supply = np.nan
    active_demand = np.nan
    for i in range(len(high)):
        if not np.isnan(swing_high.iloc[i]):
            top = float(swing_high.iloc[i])
            bot = float(top - atr_buffer.iloc[i]) if not np.isnan(atr_buffer.iloc[i]) else top
            active_supply = bot  # lower boundary of supply zone
        if not np.isnan(swing_low.iloc[i]):
            bot = float(swing_low.iloc[i])
            top = float(bot + atr_buffer.iloc[i]) if not np.isnan(atr_buffer.iloc[i]) else bot
            active_demand = top  # upper boundary of demand zone

        supply_line.iloc[i] = active_supply
        demand_line.iloc[i] = active_demand

    return supply_line, demand_line


def _calc_pvsra_builtin(
    volume: pd.Series,
    high: pd.Series,
    low: pd.Series,
    open_: pd.Series,
    close: pd.Series,
) -> Tuple[pd.Series, pd.Series]:
    """
    Built-in replacement for TradersReality PVSRA color/flag classification.
    Returns:
    - color_name: red|green|violet|blue|regular_up|regular_down
    - flag:       1|2|3|4|0  (compatible-style simple encoding)
    """
    avg_volume_10 = volume.shift(1).rolling(10).mean()
    spread = (high - low).abs()
    volume_spread = spread * volume
    highest_vs_10 = volume_spread.shift(1).rolling(10).max()
    bull = close >= open_

    climax = (volume >= 2.0 * avg_volume_10) | (volume_spread >= highest_vs_10)
    elevated = volume >= 1.5 * avg_volume_10

    flag = pd.Series(0, index=volume.index, dtype=int)
    color_name = pd.Series("regular_down", index=volume.index, dtype=object)
    color_name = color_name.where(~bull, "regular_up")

    red = climax & (~bull)
    green = climax & bull
    violet = (~climax) & elevated & (~bull)
    blue = (~climax) & elevated & bull

    flag = flag.where(~red, 1)
    flag = flag.where(~green, 2)
    flag = flag.where(~violet, 3)
    flag = flag.where(~blue, 4)

    color_name = color_name.where(~red, "red")
    color_name = color_name.where(~green, "green")
    color_name = color_name.where(~violet, "violet")
    color_name = color_name.where(~blue, "blue")
    return color_name, flag


def _calc_pvsra_tradersreality_compat(
    volume: pd.Series,
    high: pd.Series,
    low: pd.Series,
    open_: pd.Series,
    close: pd.Series,
) -> Tuple[pd.Series, pd.Series, pd.Series, pd.Series, pd.Series]:
    """
    Closer compatibility backend to the TradersReality Pine library behavior.
    Returns:
    - color_name
    - flag
    - average_volume
    - volume_spread
    - highest_volume_spread
    """
    average_volume = volume.shift(1).rolling(10).mean()
    spread = (high - low).abs()
    volume_spread = spread * volume
    highest_volume_spread = volume_spread.shift(1).rolling(10).max()
    bull = close >= open_

    # Compatibility-style thresholding from common PVSRA implementations:
    # - red/green if volume >= 200% avg10 OR spread*volume is highest of previous 10
    # - violet/blue if volume >= 150% avg10
    climax = (volume >= 2.0 * average_volume) | (volume_spread >= highest_volume_spread)
    elevated = volume >= 1.5 * average_volume

    color_name = pd.Series("regular_down", index=volume.index, dtype=object)
    color_name = color_name.where(~bull, "regular_up")

    red = climax & (~bull)
    green = climax & bull
    violet = (~climax) & elevated & (~bull)
    blue = (~climax) & elevated & bull

    color_name = color_name.where(~red, "red")
    color_name = color_name.where(~green, "green")
    color_name = color_name.where(~violet, "violet")
    color_name = color_name.where(~blue, "blue")

    # 0 none, 1 red, 2 green, 3 violet, 4 blue
    flag = pd.Series(0, index=volume.index, dtype=int)
    flag = flag.where(~red, 1)
    flag = flag.where(~green, 2)
    flag = flag.where(~violet, 3)
    flag = flag.where(~blue, 4)

    return color_name, flag, average_volume, volume_spread, highest_volume_spread


def run_smc_supply_demand_fvg_30s(df_30s: pd.DataFrame, p: Optional[SMCInputs] = None) -> pd.DataFrame:
    """
    Direct Pine-to-Python translation of:
    "supply demand with fvg" (main signal logic + RF + POI/FVG state fields).

    Expected columns in df_30s: open, high, low, close, volume
    Timeframe must be 30-second bars before calling this function.
    """
    p = p or SMCInputs()
    df = df_30s.copy()
    for col in ["open", "high", "low", "close", "volume"]:
        if col not in df.columns:
            raise ValueError(f"Missing required column: {col}")

    src = df["close"]
    high = df["high"]
    low = df["low"]
    close = df["close"]
    open_ = df["open"]
    volume = df["volume"]

    # =========================
    # Range Filter (Default)
    # =========================
    smrng = _smoothrng(src, p.per, p.mult)
    filt = _rngfilt(src, smrng)

    upward = np.zeros(len(df), dtype=float)
    downward = np.zeros(len(df), dtype=float)
    for i in range(1, len(df)):
        if filt.iloc[i] > filt.iloc[i - 1]:
            upward[i] = upward[i - 1] + 1.0
            downward[i] = 0.0
        elif filt.iloc[i] < filt.iloc[i - 1]:
            downward[i] = downward[i - 1] + 1.0
            upward[i] = 0.0
        else:
            upward[i] = upward[i - 1]
            downward[i] = downward[i - 1]

    # =========================
    # Range Filter (DW)
    # =========================
    h_val = high if p.mov_src == "Wicks" else close
    l_val = low if p.mov_src == "Wicks" else close
    mid = ((h_val + l_val) / 2.0).to_numpy(dtype=float)
    rng_sz = _rng_size(mid, close.to_numpy(float), high.to_numpy(float), low.to_numpy(float), p.rng_qty, p.rng_scale, p.rng_per)
    h_band, l_band, filt2 = _rng_filt(
        h_val.to_numpy(float),
        l_val.to_numpy(float),
        rng_sz,
        p.rng_per,
        p.f_type,
        p.smooth_range,
        p.smooth_per,
        p.av_vals,
        p.av_samples,
    )
    fdir2 = np.zeros(len(df), dtype=float)
    for i in range(1, len(df)):
        if filt2[i] > filt2[i - 1]:
            fdir2[i] = 1.0
        elif filt2[i] < filt2[i - 1]:
            fdir2[i] = -1.0
        else:
            fdir2[i] = fdir2[i - 1]
    rfupward = (fdir2 == 1.0).astype(int)
    rfdownward = (fdir2 == -1.0).astype(int)

    # Switchboard RF
    uprf_default = ((src > filt) & (src > src.shift(1)) & (upward > 0)) | ((src > filt) & (src < src.shift(1)) & (upward > 0))
    downrf_default = ((src < filt) & (src < src.shift(1)) & (downward > 0)) | ((src < filt) & (src > src.shift(1)) & (downward > 0))
    uprf = uprf_default if p.rftype == "Default" else pd.Series(rfupward.astype(bool), index=df.index)
    downrf = downrf_default if p.rftype == "Default" else pd.Series(rfdownward.astype(bool), index=df.index)

    # Leading conditions
    leadinglongcond = uprf.copy()
    leadingshortcond = downrf.copy()

    # Confirmation logic
    justcontinue = True
    longCond = leadinglongcond & (uprf if p.respectrf else justcontinue)
    shortCond = leadingshortcond & (downrf if p.respectrf else justcontinue)

    confirm_long = pd.Series(True, index=df.index)
    confirm_short = pd.Series(True, index=df.index)
    if p.respectrf:
        confirm_long &= uprf
        confirm_short &= downrf

    # =========================
    # Signal expiry + alternation
    # =========================
    long_lead_idx = np.full(len(df), -1, dtype=int)
    short_lead_idx = np.full(len(df), -1, dtype=int)
    long_active = np.zeros(len(df), dtype=bool)
    short_active = np.zeros(len(df), dtype=bool)
    inside_long_expiry = np.zeros(len(df), dtype=bool)
    inside_short_expiry = np.zeros(len(df), dtype=bool)
    long_raw = np.zeros(len(df), dtype=bool)
    short_raw = np.zeros(len(df), dtype=bool)
    longCondition = np.zeros(len(df), dtype=bool)
    shortCondition = np.zeros(len(df), dtype=bool)

    CondIni = np.nan
    for i in range(len(df)):
        if i > 0:
            long_lead_idx[i] = long_lead_idx[i - 1]
            short_lead_idx[i] = short_lead_idx[i - 1]
            long_active[i] = long_active[i - 1]
            short_active[i] = short_active[i - 1]

        if bool(leadinglongcond.iloc[i]):
            long_lead_idx[i] = i
            long_active[i] = True
        if bool(leadingshortcond.iloc[i]):
            short_lead_idx[i] = i
            short_active[i] = True

        inside_long_expiry[i] = long_active[i] and (i - long_lead_idx[i] <= p.signalexpiry)
        inside_short_expiry[i] = short_active[i] and (i - short_lead_idx[i] <= p.signalexpiry)

        long_raw[i] = inside_long_expiry[i] and bool(confirm_long.iloc[i])
        short_raw[i] = inside_short_expiry[i] and bool(confirm_short.iloc[i])

        prev_cond = CondIni
        if p.alternatesignal:
            longCondition[i] = long_raw[i] and (prev_cond == -1 or np.isnan(prev_cond))
            shortCondition[i] = short_raw[i] and (prev_cond == 1 or np.isnan(prev_cond))
        else:
            longCondition[i] = long_raw[i]
            shortCondition[i] = short_raw[i]

        if not inside_long_expiry[i]:
            long_active[i] = False
        if not inside_short_expiry[i]:
            short_active[i] = False

        if longCondition[i]:
            CondIni = 1
        elif shortCondition[i]:
            CondIni = -1

    # =========================
    # Supply/Demand swing markers (state outputs only)
    # =========================
    swing_high = _pivot_high(high, p.swing_length, p.swing_length)
    swing_low = _pivot_low(low, p.swing_length, p.swing_length)
    if not p.switch_poi:
        swing_high[:] = np.nan
        swing_low[:] = np.nan
        supply_line = pd.Series(np.nan, index=df.index, dtype=float)
        demand_line = pd.Series(np.nan, index=df.index, dtype=float)
    else:
        supply_line, demand_line = _build_active_supply_demand_lines(
            high=high,
            low=low,
            close=close,
            swing_length=p.swing_length,
            box_width=p.box_width,
        )

    # =========================
    # FVG markers (state outputs only)
    # =========================
    # Pine logic:
    # down FVG: low[3] > high[1]
    # up FVG:   high[3] < low[1]
    dn_fvg = pd.Series(False, index=df.index)
    up_fvg = pd.Series(False, index=df.index)
    dn_ce = pd.Series(np.nan, index=df.index)
    up_ce = pd.Series(np.nan, index=df.index)
    in_lookback = np.ones(len(df), dtype=bool)
    if isinstance(df.index, pd.DatetimeIndex) and len(df.index) > 0:
        cutoff = df.index[-1] - pd.Timedelta(days=p.num_days)
        in_lookback = np.asarray(df.index >= cutoff, dtype=bool)

    if p.switch_fvg:
        for i in range(3, len(df)):
            if not in_lookback[i]:
                continue
            if low.iloc[i - 3] > high.iloc[i - 1]:
                dn_fvg.iloc[i] = True
                dn_ce.iloc[i] = high.iloc[i - 1] + (low.iloc[i - 3] - high.iloc[i - 1]) / 2.0
            if high.iloc[i - 3] < low.iloc[i - 1]:
                up_fvg.iloc[i] = True
                up_ce.iloc[i] = low.iloc[i - 1] - (low.iloc[i - 1] - high.iloc[i - 3]) / 2.0

    # =========================
    # Vector zone / alternate library selection
    # =========================
    pvsra_average_volume = pd.Series(np.nan, index=df.index, dtype=float)
    pvsra_volume_spread = pd.Series(np.nan, index=df.index, dtype=float)
    pvsra_highest_volume_spread = pd.Series(np.nan, index=df.index, dtype=float)
    if p.switch_vectorzone:
        if p.vector_lib == "builtin":
            pvsra_color_name, pvsra_flag = _calc_pvsra_builtin(volume, high, low, open_, close)
        elif p.vector_lib == "tradersreality_compat":
            (
                pvsra_color_name,
                pvsra_flag,
                pvsra_average_volume,
                pvsra_volume_spread,
                pvsra_highest_volume_spread,
            ) = _calc_pvsra_tradersreality_compat(volume, high, low, open_, close)
        elif p.vector_lib == "none":
            pvsra_color_name = pd.Series("none", index=df.index, dtype=object)
            pvsra_flag = pd.Series(0, index=df.index, dtype=int)
        else:
            raise ValueError(
                f"Unsupported vector_lib: {p.vector_lib}. "
                "Use 'builtin', 'tradersreality_compat', or 'none'."
            )
    else:
        pvsra_color_name = pd.Series("disabled", index=df.index, dtype=object)
        pvsra_flag = pd.Series(0, index=df.index, dtype=int)

    # Output
    df["smrng"] = smrng
    df["filt"] = filt
    df["uprf"] = uprf.astype(bool)
    df["downrf"] = downrf.astype(bool)
    df["rfupward"] = rfupward
    df["rfdownward"] = rfdownward
    df["leadinglongcond"] = leadinglongcond.astype(bool)
    df["leadingshortcond"] = leadingshortcond.astype(bool)
    df["longCond"] = longCond.astype(bool)
    df["shortCond"] = shortCond.astype(bool)
    df["longCondition"] = longCondition
    df["shortCondition"] = shortCondition
    df["buy_signal_model"] = df["longCondition"] & (~df["longCondition"].shift(1).fillna(False))
    df["sell_signal_model"] = df["shortCondition"] & (~df["shortCondition"].shift(1).fillna(False))
    df["swing_high"] = swing_high
    df["swing_low"] = swing_low
    df["supply_line"] = supply_line
    df["demand_line"] = demand_line
    df["touch_demand"] = (
        p.switch_poi
        & (~df["demand_line"].isna())
        & (df["low"] <= df["demand_line"])
        & (df["high"] >= df["demand_line"])
    )
    df["touch_supply"] = (
        p.switch_poi
        & (~df["supply_line"].isna())
        & (df["low"] <= df["supply_line"])
        & (df["high"] >= df["supply_line"])
    )
    if p.use_touch_signals:
        df["buy_signal"] = df["touch_demand"] & (~df["touch_demand"].shift(1).fillna(False))
        df["sell_signal"] = df["touch_supply"] & (~df["touch_supply"].shift(1).fillna(False))
    else:
        df["buy_signal"] = df["buy_signal_model"]
        df["sell_signal"] = df["sell_signal_model"]
    df["dn_fvg"] = dn_fvg
    df["up_fvg"] = up_fvg
    df["dn_ce"] = dn_ce
    df["up_ce"] = up_ce
    df["switch_poi"] = p.switch_poi
    df["switch_fvg"] = p.switch_fvg
    df["switch_vectorzone"] = p.switch_vectorzone
    df["vector_lib"] = p.vector_lib
    df["pvsra_color_name"] = pvsra_color_name
    df["pvsra_flag"] = pvsra_flag
    df["pvsra_average_volume"] = pvsra_average_volume
    df["pvsra_volume_spread"] = pvsra_volume_spread
    df["pvsra_highest_volume_spread"] = pvsra_highest_volume_spread
    df["timeframe_required"] = "30s"

    return df


if __name__ == "__main__":
    # Example runner: replace with your own 30-second OHLCV data loading.
    # df = pd.read_csv("your_30s_data.csv", parse_dates=["time"]).set_index("time")
    # out = run_smc_supply_demand_fvg_30s(df)
    # print(out[["buy_signal", "sell_signal"]].tail(20))
    pass
