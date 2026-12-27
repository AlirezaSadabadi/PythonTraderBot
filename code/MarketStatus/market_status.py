#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from __future__ import annotations

__author__ = "Alireza Sadabadi"
__copyright__ = "Copyright (c) 2026 Alireza Sadabadi. All rights reserved."
__credits__ = ["Alireza Sadabadi"]
__license__ = "Apache"
__version__ = "1.6"
__maintainer__ = "Alireza Sadabadi"
__email__ = "alirezasadabady@gmail.com"
__status__ = "Test"
"""
Market Status Detector v1.6
---------------------------
A reusable MetaTrader 5 market-state service.

- Reads CLOSED candles only (no look-ahead).
- Uses M5 as the primary timeframe and M15 as confirmation by default.
- Reports M1 short-term direction and local consolidation separately.
- Calculates normalized EMA slopes, Wilder ADX/+DI/-DI, and Kaufman ER.
- Detects trend direction, range/transition, and trend-exhaustion warnings.
- Writes market_status.json atomically so other bots can read it safely.

Dependencies:
    pip install MetaTrader5 pandas numpy

Run:
    python market_status.py

Optional:
    python market_status.py --symbol XAUUSD --once
    python market_status.py --symbol XAUUSD --check-interval-seconds 15
    python market_status.py --csv-m5 XAUUSD_M5.csv --csv-m15 XAUUSD_M15.csv --once

CSV mode expects columns: time, open, high, low, close
Optional column: tick_volume or volume
Time should be parseable by pandas. CSV mode is useful for offline checks.
"""

import argparse
import json
import logging
import math
import os
import sys
import tempfile
import time as time_module
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Optional, Tuple

import numpy as np
import pandas as pd

try:
    import MetaTrader5 as mt5
except ImportError:
    mt5 = None


# =============================================================================
# CONFIGURATION
# =============================================================================

@dataclass
class Config:
    SYMBOL: str = "XAUUSD"
    OUTPUT_FILE: str = "market_status.json"

    PRIMARY_TIMEFRAME: str = "M5"
    CONFIRM_TIMEFRAME: str = "M15"
    SHORT_TERM_TIMEFRAME: str = "M1"

    # Independent M1 settings for short-term direction/consolidation detection.
    M1_EMA_FAST: int = 9
    M1_EMA_MEDIUM: int = 21
    M1_EMA_SLOW: int = 50
    M1_ATR_PERIOD: int = 14
    M1_ER_PERIOD: int = 14
    M1_SLOPE_LOOKBACK: int = 5
    M1_MIN_TREND_SLOPE: float = 0.020
    M1_MIN_STRONG_SLOPE: float = 0.060
    M1_MAX_RANGE_SLOPE: float = 0.012
    M1_LOCAL_RANGE_BARS: int = 15
    M1_LOCAL_RANGE_MAX_ATR: float = 3.0
    M1_LOCAL_NET_MOVE_MAX_ATR: float = 0.75
    M1_LOCAL_ER_MAX: float = 0.30

    BARS_TO_FETCH: int = 500
    EMA_FAST: int = 20
    EMA_MEDIUM: int = 50
    EMA_SLOW: int = 100
    ATR_PERIOD: int = 20
    ADX_PERIOD: int = 14
    ER_PERIOD: int = 20
    SLOPE_LOOKBACK: int = 7

    # Normalized slope = (EMA now - EMA N bars ago) / (N * ATR).
    # Angle is derived from this normalized slope.
    MIN_TREND_SLOPE: float = 0.015
    MIN_STRONG_SLOPE: float = 0.045
    MAX_RANGE_SLOPE: float = 0.008

    ADX_RANGE_MAX: float = 20.0
    ADX_TREND_MIN: float = 25.0
    ER_RANGE_MAX: float = 0.20
    ER_TREND_MIN: float = 0.30

    # Exhaustion: two or more of the three M5 signals => HIGH.
    EMA_EXTENSION_ATR: float = 2.0
    ADX_DECLINE_BARS: int = 3
    DI_CONVERGENCE_LOOKBACK: int = 3
    DI_GAP_SHRINK_RATIO: float = 0.65

    # Flexible permission scoring (v1.4). M15/M5 determine directional bias;
    # M1 affects entry quality only and can never create a direction by itself.
    M15_SCORE_WEIGHT: float = 40.0
    M5_SCORE_WEIGHT: float = 35.0
    M1_SCORE_WEIGHT: float = 25.0
    MIN_SCORE_FOR_TRADE: float = 55.0
    DIRECTION_SCORE_TIE_MARGIN: float = 5.0

    # Three-Push pattern filter (M1). Disabled by default; enable to block
    # BUY after a confirmed bullish three-push, and SELL after bearish three-push.
    USE_THREE_PUSH_FILTER: bool = True
    THREE_PUSH_LOOKBACK: int = 80
    THREE_PUSH_PIVOT_BARS: int = 2
    THREE_PUSH_MIN_LEG_ATR: float = 0.65
    THREE_PUSH_MIN_PULLBACK_RATIO: float = 0.15
    THREE_PUSH_MAX_PULLBACK_RATIO: float = 0.98

    # Exhaustion remains a separate safety condition. If enabled, HIGH
    # exhaustion blocks permissions; WARNING is informational only.
    BLOCK_HIGH_EXHAUSTION: bool = True

    CHECK_INTERVAL_SECONDS: float = 15.0
    MAX_DATA_AGE_MINUTES: int = 25
    LOG_LEVEL: str = "INFO"


CFG = Config()


# =============================================================================
# LOGGING / TIMEFRAME HELPERS
# =============================================================================

logging.basicConfig(
    level=getattr(logging, CFG.LOG_LEVEL.upper(), logging.INFO),
    format="%(asctime)s | %(levelname)s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger("market_status")


def timeframe_constant(name: str):
    if mt5 is None:
        raise RuntimeError("MetaTrader5 package is not installed. Install it with: pip install MetaTrader5")
    mapping = {
        "M1": mt5.TIMEFRAME_M1,
        "M5": mt5.TIMEFRAME_M5,
        "M15": mt5.TIMEFRAME_M15,
        "M30": mt5.TIMEFRAME_M30,
        "H1": mt5.TIMEFRAME_H1,
        "H4": mt5.TIMEFRAME_H4,
        "D1": mt5.TIMEFRAME_D1,
    }
    key = name.upper()
    if key not in mapping:
        raise ValueError(f"Unsupported timeframe: {name}")
    return mapping[key]


def timeframe_minutes(name: str) -> int:
    return {"M1": 1, "M5": 5, "M15": 15, "M30": 30, "H1": 60, "H4": 240, "D1": 1440}[name.upper()]


# =============================================================================
# INDICATORS (implemented locally; no pandas_ta dependency)
# =============================================================================

def _true_range(df: pd.DataFrame) -> pd.Series:
    prev_close = df["close"].shift(1)
    parts = pd.concat(
        [
            df["high"] - df["low"],
            (df["high"] - prev_close).abs(),
            (df["low"] - prev_close).abs(),
        ],
        axis=1,
    )
    return parts.max(axis=1)


def calculate_indicators(raw: pd.DataFrame, cfg: Config) -> pd.DataFrame:
    required = {"open", "high", "low", "close"}
    missing = required.difference(raw.columns)
    if missing:
        raise ValueError(f"Missing OHLC columns: {sorted(missing)}")

    df = raw.copy().sort_values("time").drop_duplicates("time").reset_index(drop=True)
    for col in ("open", "high", "low", "close"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.dropna(subset=["open", "high", "low", "close"]).reset_index(drop=True)

    tr = _true_range(df)
    # Wilder smoothing.
    alpha = 1.0 / cfg.ATR_PERIOD
    df["atr"] = tr.ewm(alpha=alpha, adjust=False, min_periods=cfg.ATR_PERIOD).mean()

    for period, name in (
        (cfg.EMA_FAST, "ema_fast"),
        (cfg.EMA_MEDIUM, "ema_medium"),
        (cfg.EMA_SLOW, "ema_slow"),
    ):
        df[name] = df["close"].ewm(span=period, adjust=False, min_periods=period).mean()

    up_move = df["high"].diff()
    down_move = -df["low"].diff()
    plus_dm = pd.Series(np.where((up_move > down_move) & (up_move > 0), up_move, 0.0), index=df.index)
    minus_dm = pd.Series(np.where((down_move > up_move) & (down_move > 0), down_move, 0.0), index=df.index)

    smooth_tr = tr.ewm(alpha=1.0 / cfg.ADX_PERIOD, adjust=False, min_periods=cfg.ADX_PERIOD).mean()
    smooth_plus = plus_dm.ewm(alpha=1.0 / cfg.ADX_PERIOD, adjust=False, min_periods=cfg.ADX_PERIOD).mean()
    smooth_minus = minus_dm.ewm(alpha=1.0 / cfg.ADX_PERIOD, adjust=False, min_periods=cfg.ADX_PERIOD).mean()

    df["plus_di"] = 100.0 * smooth_plus / smooth_tr.replace(0, np.nan)
    df["minus_di"] = 100.0 * smooth_minus / smooth_tr.replace(0, np.nan)
    dx = 100.0 * (df["plus_di"] - df["minus_di"]).abs() / (
        df["plus_di"] + df["minus_di"]
    ).replace(0, np.nan)
    df["adx"] = dx.ewm(alpha=1.0 / cfg.ADX_PERIOD, adjust=False, min_periods=cfg.ADX_PERIOD).mean()

    net_change = (df["close"] - df["close"].shift(cfg.ER_PERIOD)).abs()
    path_length = df["close"].diff().abs().rolling(cfg.ER_PERIOD).sum()
    df["er"] = net_change / path_length.replace(0, np.nan)

    # Slope is expressed in ATR units per candle, so symbols with different
    # price scales can use the same approximate thresholds.
    n = cfg.SLOPE_LOOKBACK
    df["slope_fast"] = (df["ema_fast"] - df["ema_fast"].shift(n)) / (
        n * df["atr"].replace(0, np.nan)
    )
    df["slope_medium"] = (df["ema_medium"] - df["ema_medium"].shift(n)) / (
        n * df["atr"].replace(0, np.nan)
    )
    df["slope_slow"] = (df["ema_slow"] - df["ema_slow"].shift(n)) / (
        n * df["atr"].replace(0, np.nan)
    )

    df["ema_extension_atr"] = (df["close"] - df["ema_fast"]) / df["atr"].replace(0, np.nan)
    df["di_gap"] = (df["plus_di"] - df["minus_di"]).abs()
    return df


# =============================================================================
# CLASSIFICATION
# =============================================================================

def _finite(value) -> bool:
    try:
        return value is not None and math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def _num(row: pd.Series, key: str, default=None):
    value = row.get(key, default)
    return float(value) if _finite(value) else default


def classify_timeframe(df: pd.DataFrame, cfg: Config) -> Dict:
    if len(df) < max(cfg.EMA_SLOW + cfg.SLOPE_LOOKBACK + 5, cfg.ER_PERIOD + 10):
        raise ValueError(f"Not enough candles: {len(df)}")

    row = df.iloc[-1]  # last row must be the latest CLOSED candle
    prev = df.iloc[-(cfg.ADX_DECLINE_BARS + 1):]

    close = _num(row, "close")
    atr = _num(row, "atr")
    adx = _num(row, "adx")
    plus_di = _num(row, "plus_di")
    minus_di = _num(row, "minus_di")
    er = _num(row, "er")
    s_fast = _num(row, "slope_fast")
    s_medium = _num(row, "slope_medium")
    s_slow = _num(row, "slope_slow")

    values = [close, atr, adx, plus_di, minus_di, er, s_fast, s_medium, s_slow]
    if not all(_finite(v) for v in values) or atr <= 0:
        raise ValueError("Indicator warm-up incomplete or invalid values")

    bullish_stack = bool(row["ema_fast"] > row["ema_medium"] > row["ema_slow"])
    bearish_stack = bool(row["ema_fast"] < row["ema_medium"] < row["ema_slow"])

    # Direction and strength are deliberately independent:
    # ADX/ER measure trend quality, not whether price is rising or falling.
    slope_bull = s_medium >= cfg.MIN_TREND_SLOPE and s_slow > 0
    slope_bear = s_medium <= -cfg.MIN_TREND_SLOPE and s_slow < 0
    di_bull = plus_di > minus_di
    di_bear = minus_di > plus_di

    bullish_votes = int(slope_bull) + int(bullish_stack) + int(di_bull)
    bearish_votes = int(slope_bear) + int(bearish_stack) + int(di_bear)

    # A direction needs at least two independent confirmations. This permits
    # a directional-but-weak market without treating every small EMA tilt as trend.
    if bullish_votes >= 2 and bullish_votes > bearish_votes:
        direction = "BULLISH"
        direction_votes = bullish_votes
    elif bearish_votes >= 2 and bearish_votes > bullish_votes:
        direction = "BEARISH"
        direction_votes = bearish_votes
    elif (
        adx < cfg.ADX_RANGE_MAX
        and er < cfg.ER_RANGE_MAX
        and abs(s_medium) <= cfg.MAX_RANGE_SLOPE
        and abs(s_slow) <= cfg.MAX_RANGE_SLOPE * 2
    ):
        direction = "RANGING"
        direction_votes = 0
    else:
        direction = "TRANSITION"
        direction_votes = max(bullish_votes, bearish_votes)

    # Trend strength is assessed only after direction has been classified.
    # A directional market that fails these thresholds is WEAK, not TRANSITION.
    if direction in ("BULLISH", "BEARISH"):
        if adx >= 30 and er >= 0.45 and abs(s_medium) >= cfg.MIN_STRONG_SLOPE:
            strength = "STRONG"
        elif adx >= cfg.ADX_TREND_MIN and er >= cfg.ER_TREND_MIN and abs(s_medium) >= cfg.MIN_TREND_SLOPE:
            strength = "MODERATE"
        else:
            strength = "WEAK"
    elif direction == "RANGING":
        strength = "WEAK"
    else:
        strength = "UNCONFIRMED"

    extension = _num(row, "ema_extension_atr", 0.0)
    ema_extension = (
        extension >= cfg.EMA_EXTENSION_ATR if direction == "BULLISH"
        else extension <= -cfg.EMA_EXTENSION_ATR if direction == "BEARISH"
        else abs(extension) >= cfg.EMA_EXTENSION_ATR
    )

    adx_values = prev["adx"].dropna().astype(float).tolist()
    adx_declining = (
        len(adx_values) == cfg.ADX_DECLINE_BARS + 1
        and all(adx_values[i] < adx_values[i - 1] for i in range(1, len(adx_values)))
    )

    di_values = df["di_gap"].dropna().tail(cfg.DI_CONVERGENCE_LOOKBACK + 1).astype(float).tolist()
    di_convergence = (
        len(di_values) == cfg.DI_CONVERGENCE_LOOKBACK + 1
        and di_values[-1] <= di_values[0] * cfg.DI_GAP_SHRINK_RATIO
        and all(di_values[i] <= di_values[i - 1] for i in range(1, len(di_values)))
    )

    if slope_bull:
        slope_direction = "BULLISH"
    elif slope_bear:
        slope_direction = "BEARISH"
    else:
        slope_direction = "NEUTRAL"

    if di_bull:
        di_direction = "BULLISH"
    elif di_bear:
        di_direction = "BEARISH"
    else:
        di_direction = "NEUTRAL"

    return {
        "direction": direction,
        "trend_strength": strength,
        "direction_votes": int(direction_votes),
        "direction_components": {
            "ema_slope": slope_direction,
            "ema_stack": "BULLISH" if bullish_stack else "BEARISH" if bearish_stack else "MIXED",
            "di": di_direction,
        },
        "close": round(close, 5),
        "atr": round(atr, 5),
        "adx": round(adx, 2),
        "plus_di": round(plus_di, 2),
        "minus_di": round(minus_di, 2),
        "efficiency_ratio": round(er, 3),
        "ema_slope_fast": round(s_fast, 5),
        "ema_slope_medium": round(s_medium, 5),
        "ema_slope_slow": round(s_slow, 5),
        "ema_angle_medium_degrees": round(math.degrees(math.atan(s_medium)), 2),
        "ema_extension_atr": round(extension, 3),
        "ema_extension": bool(ema_extension),
        "adx_declining": bool(adx_declining),
        "di_convergence": bool(di_convergence),
        "bar_time": _timestamp_string(row["time"]),
    }


def _timestamp_string(value) -> str:
    ts = pd.Timestamp(value)
    if ts.tzinfo is None:
        ts = ts.tz_localize("UTC")
    else:
        ts = ts.tz_convert("UTC")
    return ts.isoformat()


def classify_short_term_m1(m1_raw: pd.DataFrame, cfg: Config) -> Dict:
    """Classify the M1 short-term state independently from the M5/M15 trend.

    The higher-timeframe market_state remains based on M5+M15. M1 reports
    its own direction plus a local consolidation detector so a short pause
    after an impulse does not erase the higher-timeframe trend.
    """
    m1_cfg = replace(
        cfg,
        EMA_FAST=cfg.M1_EMA_FAST,
        EMA_MEDIUM=cfg.M1_EMA_MEDIUM,
        EMA_SLOW=cfg.M1_EMA_SLOW,
        ATR_PERIOD=cfg.M1_ATR_PERIOD,
        ER_PERIOD=cfg.M1_ER_PERIOD,
        SLOPE_LOOKBACK=cfg.M1_SLOPE_LOOKBACK,
        MIN_TREND_SLOPE=cfg.M1_MIN_TREND_SLOPE,
        MIN_STRONG_SLOPE=cfg.M1_MIN_STRONG_SLOPE,
        MAX_RANGE_SLOPE=cfg.M1_MAX_RANGE_SLOPE,
    )
    m1 = calculate_indicators(m1_raw, m1_cfg)
    base = classify_timeframe(m1, m1_cfg)

    n = min(cfg.M1_LOCAL_RANGE_BARS, len(m1))
    recent = m1.tail(n)
    local_high = float(recent["high"].max())
    local_low = float(recent["low"].min())
    local_width = local_high - local_low
    atr = float(m1.iloc[-1]["atr"])
    net_move = abs(float(recent.iloc[-1]["close"]) - float(recent.iloc[0]["close"]))
    local_er = float(m1.iloc[-1]["er"]) if _finite(m1.iloc[-1]["er"]) else 1.0
    width_atr = local_width / atr if atr > 0 else float("inf")
    net_move_atr = net_move / atr if atr > 0 else float("inf")

    local_consolidation = (
        n >= cfg.M1_LOCAL_RANGE_BARS
        and width_atr <= cfg.M1_LOCAL_RANGE_MAX_ATR
        and net_move_atr <= cfg.M1_LOCAL_NET_MOVE_MAX_ATR
        and local_er <= cfg.M1_LOCAL_ER_MAX
    )

    short_state = "RANGING" if local_consolidation else base["direction"]
    return {
        "timeframe": "M1",
        "short_term_state": short_state,
        "direction_bias": base["direction"],
        "trend_strength": base["trend_strength"],
        "direction_votes": base["direction_votes"],
        "direction_components": base["direction_components"],
        "local_consolidation": bool(local_consolidation),
        "local_range_bars": int(n),
        "local_range_high": round(local_high, 5),
        "local_range_low": round(local_low, 5),
        "local_range_width": round(local_width, 5),
        "local_range_width_atr": round(width_atr, 3),
        "local_net_move_atr": round(net_move_atr, 3),
        "efficiency_ratio": base["efficiency_ratio"],
        "adx": base["adx"],
        "atr": base["atr"],
        "close": base["close"],
        "ema_slope_medium": base["ema_slope_medium"],
        "bar_time": base["bar_time"],
        "classification_note": (
            "M1 local consolidation detected; higher-timeframe direction is reported separately."
            if local_consolidation else
            "No local consolidation detected; short-term state follows M1 directional classification."
        ),
    }

def detect_three_push_m1(m1_raw: pd.DataFrame, cfg: Config) -> Dict:
    """Find the newest confirmed three-push structure in the M1 lookback.

    The detector evaluates every consecutive six-pivot window rather than
    assuming the final six pivots form the pattern. Pivots are confirmed only
    after the configured number of right-side candles have closed.
    """
    empty = {
        "enabled": bool(cfg.USE_THREE_PUSH_FILTER), "detected": False,
        "direction": "NONE", "push_count": 0, "strength": 0.0,
        "exhaustion_warning": False, "pattern_confirmed": False,
        "pivot_count": 0, "bar_time": None,
    }
    if m1_raw is None or len(m1_raw) < max(20, cfg.THREE_PUSH_PIVOT_BARS * 2 + 8):
        return empty

    raw = (m1_raw.sort_values("time").drop_duplicates("time")
           .tail(max(20, int(cfg.THREE_PUSH_LOOKBACK))).reset_index(drop=True))
    n = len(raw)
    k = max(1, int(cfg.THREE_PUSH_PIVOT_BARS))
    highs = pd.to_numeric(raw["high"], errors="coerce").to_numpy(dtype=float)
    lows = pd.to_numeric(raw["low"], errors="coerce").to_numpy(dtype=float)
    pivots = []
    # Excluding the final k bars guarantees every pivot has k closed bars to its right.
    for i in range(k, n - k):
        window_h = highs[i-k:i+k+1]
        window_l = lows[i-k:i+k+1]
        is_high = highs[i] == np.max(window_h) and np.count_nonzero(window_h == highs[i]) == 1
        is_low = lows[i] == np.min(window_l) and np.count_nonzero(window_l == lows[i]) == 1
        if is_high:
            pivots.append((i, "H", float(highs[i])))
        if is_low:
            pivots.append((i, "L", float(lows[i])))
    pivots.sort(key=lambda x: x[0])

    # Make pivots alternate; for a same-type cluster retain its most extreme pivot.
    alternating = []
    for pivot in pivots:
        if not alternating or alternating[-1][1] != pivot[1]:
            alternating.append(pivot)
        elif ((pivot[1] == "H" and pivot[2] > alternating[-1][2]) or
              (pivot[1] == "L" and pivot[2] < alternating[-1][2])):
            alternating[-1] = pivot

    result = dict(empty)
    result["pivot_count"] = len(alternating)
    result["bar_time"] = _timestamp_string(raw.iloc[-1]["time"])
    if len(alternating) < 6:
        return result

    # ATR is calculated on M1's own volatility scale, using only this closed data.
    m1_cfg = replace(cfg, EMA_FAST=cfg.M1_EMA_FAST, EMA_MEDIUM=cfg.M1_EMA_MEDIUM,
                     EMA_SLOW=cfg.M1_EMA_SLOW, ATR_PERIOD=cfg.M1_ATR_PERIOD,
                     ER_PERIOD=cfg.M1_ER_PERIOD, SLOPE_LOOKBACK=cfg.M1_SLOPE_LOOKBACK)
    ind = calculate_indicators(raw, m1_cfg)
    atr = float(ind.iloc[-1]["atr"]) if _finite(ind.iloc[-1]["atr"]) else 0.0
    if atr <= 0:
        return result

    candidates = []
    diagnostic_candidate = None
    for offset in range(len(alternating) - 5):
        seq = alternating[offset:offset + 6]
        kinds = "".join(x[1] for x in seq)
        bullish_shape = kinds == "LHLHLH"
        bearish_shape = kinds == "HLHLHL"
        if not (bullish_shape or bearish_shape):
            continue

        a, b, c, d, e, f = seq
        if bullish_shape:
            legs = [b[2] - a[2], d[2] - c[2], f[2] - e[2]]
            pullbacks = [b[2] - c[2], d[2] - e[2]]
            ordered = (c[2] > a[2] and e[2] > c[2] and d[2] > b[2] and f[2] > d[2])
            direction = "BULLISH"
        else:
            legs = [a[2] - b[2], c[2] - d[2], e[2] - f[2]]
            pullbacks = [c[2] - b[2], e[2] - d[2]]
            ordered = (c[2] < a[2] and e[2] < c[2] and d[2] < b[2] and f[2] < d[2])
            direction = "BEARISH"

        ratios = [pullbacks[0] / legs[0] if legs[0] > 0 else float("inf"),
                  pullbacks[1] / legs[1] if legs[1] > 0 else float("inf")]
        leg_ok = all(x >= cfg.THREE_PUSH_MIN_LEG_ATR * atr for x in legs)
        # The higher-low/lower-high structure already constrains retracements;
        # use a broad cap to avoid rejecting normal, deep-but-valid corrections.
        pullback_max = float(cfg.THREE_PUSH_MAX_PULLBACK_RATIO)
        pullback_ok = all(cfg.THREE_PUSH_MIN_PULLBACK_RATIO <= x <= pullback_max for x in ratios)
        confirmed = bool(ordered and leg_ok and pullback_ok)
        exhaustion_warning = bool(confirmed and legs[2] < legs[1] * 0.90)
        strength = min(100.0, 35.0 + 15.0 * sum(1 for x in legs if x >= atr) +
                       (15.0 if exhaustion_warning else 0.0)) if confirmed else 0.0
        item = {
            "confirmed": confirmed, "direction": direction, "seq": seq,
            "legs": legs, "ratios": ratios, "strength": strength,
            "exhaustion_warning": exhaustion_warning,
            "ordered": bool(ordered), "leg_ok": bool(leg_ok),
            "pullback_ok": bool(pullback_ok),
        }
        diagnostic_candidate = item
        if confirmed:
            candidates.append(item)

    # Prefer the most recently completed valid pattern, not simply the last pivots.
    if candidates:
        chosen = max(candidates, key=lambda x: x["seq"][-1][0])
    elif diagnostic_candidate is not None:
        chosen = diagnostic_candidate
    else:
        return result

    seq = chosen["seq"]
    confirmed = chosen["confirmed"]
    result.update({
        "detected": bool(confirmed),
        "direction": chosen["direction"] if confirmed else "NONE",
        "push_count": 3 if confirmed else 0,
        "strength": round(chosen["strength"], 1),
        "exhaustion_warning": bool(chosen["exhaustion_warning"]),
        "pattern_confirmed": bool(confirmed),
        "legs_atr": [round(x / atr, 2) for x in chosen["legs"]],
        "pullback_ratios": [round(x, 2) for x in chosen["ratios"]],
        "pivot_times": [_timestamp_string(raw.iloc[x[0]]["time"]) for x in seq],
        "pattern_checks": {
            "progressive_structure": chosen["ordered"],
            "minimum_leg_size": chosen["leg_ok"],
            "pullback_depth": chosen["pullback_ok"],
        },
    })
    return result


def _m1_quality_points(m1_result: Optional[Dict], target_direction: str, weight: float) -> Tuple[float, str]:
    """Return M1 entry-quality points without allowing M1 to set market bias."""
    if not m1_result:
        return weight * 0.70, "M1_UNAVAILABLE_NEUTRAL"

    state = str(m1_result.get("short_term_state", "TRANSITION")).upper()
    bias = str(m1_result.get("direction_bias", "TRANSITION")).upper()
    if state == "RANGING" or bool(m1_result.get("local_consolidation", False)):
        return weight * 0.60, "M1_RANGING_REDUCED"
    if bias == target_direction:
        return weight, "M1_ALIGNED"
    if bias in ("BULLISH", "BEARISH") and bias != target_direction:
        return weight * 0.32, "M1_COUNTER_DIRECTION_REDUCED"
    return weight * 0.70, "M1_TRANSITION_NEUTRAL"


def _higher_timeframe_points(result: Dict, target: str, weight: float, timeframe: str) -> Tuple[float, str]:
    direction = str(result.get("direction", "TRANSITION")).upper()
    if direction == target:
        return weight, f"{timeframe}_ALIGNED"
    if direction in ("BULLISH", "BEARISH"):
        # Opposing higher-timeframe evidence is penalized, not an automatic veto.
        return weight * (0.0 if timeframe == "M15" else 0.15), f"{timeframe}_OPPOSITE_REDUCED"
    return weight * 0.50, f"{timeframe}_{direction}_PARTIAL"


def classify_market(m5: pd.DataFrame, m15: pd.DataFrame, cfg: Config, m1_raw: Optional[pd.DataFrame] = None) -> Dict:
    m5_result = classify_timeframe(m5, cfg)
    m15_result = classify_timeframe(m15, cfg)
    m1_result = classify_short_term_m1(m1_raw, cfg) if m1_raw is not None else None
    three_push = detect_three_push_m1(m1_raw, cfg) if m1_raw is not None else {"enabled": cfg.USE_THREE_PUSH_FILTER, "detected": False, "direction": "NONE", "push_count": 0, "strength": 0.0, "exhaustion_warning": False, "pattern_confirmed": False}

    d5 = str(m5_result["direction"]).upper()
    d15 = str(m15_result["direction"]).upper()

    # Only M5/M15 can introduce a directional candidate. M1 is deliberately
    # excluded here so a one-minute wiggle cannot reverse the higher-timeframe bias.
    candidates = {d for d in (d15, d5) if d in ("BULLISH", "BEARISH")}
    scores = {}
    score_details = {}
    for target in ("BULLISH", "BEARISH"):
        p15, r15 = _higher_timeframe_points(m15_result, target, cfg.M15_SCORE_WEIGHT, "M15")
        p5, r5 = _higher_timeframe_points(m5_result, target, cfg.M5_SCORE_WEIGHT, "M5")
        p1, r1 = _m1_quality_points(m1_result, target, cfg.M1_SCORE_WEIGHT)
        total = max(0.0, min(100.0, p15 + p5 + p1))
        scores[target] = round(total, 1)
        score_details[target] = {
            "M15": round(p15, 1),
            "M5": round(p5, 1),
            "M1_entry_quality": round(p1, 1),
            "reasons": [r15, r5, r1],
        }

    # Select the strongest higher-timeframe-supported side. M15 breaks close
    # ties because it is the slower/dominant timeframe, not because M1 votes.
    selected = None
    if candidates:
        ranked = sorted(candidates, key=lambda d: scores[d], reverse=True)
        if len(ranked) == 1:
            selected = ranked[0]
        else:
            buy_score, sell_score = scores["BULLISH"], scores["BEARISH"]
            if abs(buy_score - sell_score) < cfg.DIRECTION_SCORE_TIE_MARGIN:
                selected = d15 if d15 in candidates else None
            else:
                selected = ranked[0]

    best_score = scores[selected] if selected else 0.0
    exhaustion_flags = {
        "ema_extension": m5_result["ema_extension"],
        "adx_declining": m5_result["adx_declining"],
        "di_convergence": m5_result["di_convergence"],
    }
    exhaustion_count = sum(bool(v) for v in exhaustion_flags.values())
    if exhaustion_count >= 2 and selected is not None:
        exhaustion = "HIGH"
    elif exhaustion_count == 1 and selected is not None:
        exhaustion = "WARNING"
    else:
        exhaustion = "NONE"

    blocked_by_exhaustion = bool(cfg.BLOCK_HIGH_EXHAUSTION and exhaustion == "HIGH")
    score_pass = bool(selected is not None and best_score >= cfg.MIN_SCORE_FOR_TRADE)
    permission = score_pass and not blocked_by_exhaustion
    blocked_by_three_push_buy = bool(cfg.USE_THREE_PUSH_FILTER and three_push.get("pattern_confirmed") and three_push.get("direction") == "BULLISH")
    blocked_by_three_push_sell = bool(cfg.USE_THREE_PUSH_FILTER and three_push.get("pattern_confirmed") and three_push.get("direction") == "BEARISH")
    allow_buy = bool(permission and selected == "BULLISH" and not blocked_by_three_push_buy)
    allow_sell = bool(permission and selected == "BEARISH" and not blocked_by_three_push_sell)

    if allow_buy:
        state = "BULLISH"
        strength = m5_result["trend_strength"] if d5 == d15 == "BULLISH" else "WEAK"
    elif allow_sell:
        state = "BEARISH"
        strength = m5_result["trend_strength"] if d5 == d15 == "BEARISH" else "WEAK"
    elif d5 == "RANGING" and d15 == "RANGING":
        state = "RANGING"
        strength = "WEAK"
    else:
        state = "TRANSITION"
        strength = "UNCONFIRMED"

    if not candidates:
        reason = f"NO_HIGHER_TIMEFRAME_DIRECTION_M5_{d5}_M15_{d15}"
    elif blocked_by_exhaustion:
        reason = f"{selected}_SCORE_{best_score:.1f}_BLOCKED_HIGH_EXHAUSTION"
    elif (selected == "BULLISH" and blocked_by_three_push_buy) or (selected == "BEARISH" and blocked_by_three_push_sell):
        reason = f"{selected}_BLOCKED_M1_THREE_PUSH_{three_push.get('direction')}"
    elif not score_pass:
        reason = f"{selected}_SCORE_BELOW_MINIMUM_{best_score:.1f}_LT_{cfg.MIN_SCORE_FOR_TRADE:.1f}"
    else:
        reason = f"{selected}_ALLOWED_SCORE_{best_score:.1f}"
    if d5 != d15:
        reason += "_HTF_DISAGREEMENT"
    if m1_result and m1_result.get("short_term_state") == "RANGING":
        reason += "_M1_RANGING_REDUCED"
    if exhaustion != "NONE":
        reason += "_EXHAUSTION_" + exhaustion

    return {
        "market_state": state,
        "trend_strength": strength,
        "exhaustion": exhaustion,
        "exhaustion_details": exhaustion_flags,
        "three_push_filter": {"enabled": cfg.USE_THREE_PUSH_FILTER, "blocked_buy": blocked_by_three_push_buy, "blocked_sell": blocked_by_three_push_sell, "details": three_push},
        "allow_buy": allow_buy,
        "allow_sell": allow_sell,
        "directional_candidate": selected,
        "permission_score": round(best_score, 1),
        "permission_scores": {
            "BUY": scores["BULLISH"],
            "SELL": scores["BEARISH"],
            "minimum_required": cfg.MIN_SCORE_FOR_TRADE,
            "weights": {"M15": cfg.M15_SCORE_WEIGHT, "M5": cfg.M5_SCORE_WEIGHT, "M1_entry_quality": cfg.M1_SCORE_WEIGHT},
            "breakdown": {"BUY": score_details["BULLISH"], "SELL": score_details["BEARISH"]},
        },
        "permission_note": "M15/M5 establish direction; M1 adjusts entry-quality score. Optional M1 Three-Push filter blocks only the permission matching a confirmed Three-Push direction.",
        "reason": reason,
        "timeframes": {"M5": m5_result, "M15": m15_result},
        "short_term_m1": m1_result,
    }


# =============================================================================
# DATA SOURCES
# =============================================================================

def get_mt5_rates(symbol: str, timeframe: str, count: int) -> pd.DataFrame:
    if mt5 is None:
        raise RuntimeError("MetaTrader5 package unavailable.")
    rates = mt5.copy_rates_from_pos(symbol, timeframe_constant(timeframe), 0, count)
    if rates is None or len(rates) == 0:
        raise RuntimeError(f"No MT5 rates for {symbol} {timeframe}: {mt5.last_error()}")

    df = pd.DataFrame(rates)
    df["time"] = pd.to_datetime(df["time"], unit="s", utc=True)

    # MT5 position 0 is the currently forming candle. Exclude it explicitly.
    if len(df) < 3:
        raise RuntimeError(f"Not enough MT5 rates for {symbol} {timeframe}")
    df = df.iloc[:-1].copy().reset_index(drop=True)
    return df


def read_csv(path: str, timeframe: str) -> pd.DataFrame:
    df = pd.read_csv(path)
    time_col = "time" if "time" in df.columns else "datetime" if "datetime" in df.columns else None
    if time_col is None:
        raise ValueError(f"{path}: CSV must contain 'time' or 'datetime' column")
    df["time"] = pd.to_datetime(df[time_col], utc=True, errors="coerce")
    df = df.dropna(subset=["time"]).sort_values("time").reset_index(drop=True)

    # In CSV mode, assume the last candle may be incomplete and exclude it.
    # Use --csv-includes-closed-last if your file is known to contain closed bars only.
    return df


def validate_freshness(
    df: pd.DataFrame,
    timeframe: str,
    cfg: Config,
    reference_time: Optional[pd.Timestamp] = None,
):
    """Validate candle age against the MT5 quote clock when available.

    A Windows/VPS clock can drift from UTC or be configured in the broker's
    timezone. MT5 candle timestamps and the latest MT5 tick share the same
    timestamp basis, so the tick is a safer reference for live-feed freshness.
    """
    last_time = pd.Timestamp(df.iloc[-1]["time"])
    now = (
        pd.Timestamp(reference_time).tz_convert("UTC")
        if reference_time is not None
        else pd.Timestamp.now(tz="UTC")
    )
    age_minutes = (now - last_time).total_seconds() / 60.0
    allowed = max(cfg.MAX_DATA_AGE_MINUTES, timeframe_minutes(timeframe) * 2 + 2)
    if age_minutes < -(timeframe_minutes(timeframe) * 2):
        raise RuntimeError(
            f"Future {timeframe} candle timestamp: {last_time.isoformat()} is "
            f"{abs(age_minutes):.1f} min ahead of this computer's UTC clock. "
            "Check the computer clock and MT5 time conversion."
        )
    if age_minutes > allowed:
        raise RuntimeError(
            f"Stale {timeframe} data: last closed bar {last_time.isoformat()}, "
            f"age={age_minutes:.1f} min, allowed={allowed} min"
        )


# =============================================================================
# JSON OUTPUT
# =============================================================================

def atomic_write_json(path: str, payload: Dict):
    target = Path(path).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(prefix=target.name + ".", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=4, allow_nan=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp_path, target)
    except Exception:
        try:
            os.unlink(temp_path)
        except OSError:
            pass
        raise


def build_payload(symbol: str, result: Dict, cfg: Config, data_reference_time: Optional[pd.Timestamp] = None) -> Dict:
    now = datetime.now(timezone.utc).isoformat()
    return {
        "version": "1.6",
        "module": "market_status",
        "symbol": symbol,
        "updated_at": now,
        "data_reference_time": _timestamp_string(data_reference_time) if data_reference_time is not None else None,
        "primary_timeframe": cfg.PRIMARY_TIMEFRAME,
        "short_term_timeframe": cfg.SHORT_TERM_TIMEFRAME,
        "confirmation_timeframe": cfg.CONFIRM_TIMEFRAME,
        **result,
    }


# =============================================================================
# RUNNER
# =============================================================================

def run_once(args, cfg: Config):
    if args.csv_m5 and args.csv_m15:
        m5_raw = read_csv(args.csv_m5, "M5")
        m15_raw = read_csv(args.csv_m15, "M15")
        m1_raw = read_csv(args.csv_m1, "M1") if args.csv_m1 else None
        if not args.csv_includes_closed_last:
            m5_raw = m5_raw.iloc[:-1].copy()
            m15_raw = m15_raw.iloc[:-1].copy()
            if m1_raw is not None:
                m1_raw = m1_raw.iloc[:-1].copy()
    else:
        if mt5 is None:
            raise RuntimeError("MetaTrader5 is required unless both CSV files are supplied.")
        if not mt5.initialize():
            raise RuntimeError(f"MT5 initialize failed: {mt5.last_error()}")
        try:
            info = mt5.symbol_info(args.symbol)
            if info is None:
                raise RuntimeError(f"Symbol not found in MT5: {args.symbol}")
            if not info.visible and not mt5.symbol_select(args.symbol, True):
                raise RuntimeError(f"Could not select symbol {args.symbol}: {mt5.last_error()}")
            m5_raw = get_mt5_rates(args.symbol, cfg.PRIMARY_TIMEFRAME, cfg.BARS_TO_FETCH)
            m15_raw = get_mt5_rates(args.symbol, cfg.CONFIRM_TIMEFRAME, cfg.BARS_TO_FETCH)
            m1_raw = get_mt5_rates(args.symbol, cfg.SHORT_TERM_TIMEFRAME, cfg.BARS_TO_FETCH)

            # Use the latest quote timestamp as the live data clock. This avoids
            # false "future candle" errors when the computer clock/timezone is
            # not synchronized with UTC, while still detecting stale MT5 data.
            tick = mt5.symbol_info_tick(args.symbol)
            if tick is None or not getattr(tick, "time", 0):
                raise RuntimeError(
                    f"Could not obtain a valid MT5 tick timestamp for {args.symbol}: {mt5.last_error()}"
                )
            mt5_reference_time = pd.to_datetime(int(tick.time), unit="s", utc=True)
        finally:
            mt5.shutdown()

    if not (args.csv_m5 and args.csv_m15):
        pc_utc_now = pd.Timestamp.now(tz="UTC")
        clock_diff = (mt5_reference_time - pc_utc_now).total_seconds() / 60.0
        if abs(clock_diff) > 5:
            log.warning(
                "Computer UTC clock differs from MT5 quote clock by %.1f minutes; "
                "using MT5 quote time for candle freshness checks.",
                clock_diff,
            )
        validate_freshness(m5_raw, cfg.PRIMARY_TIMEFRAME, cfg, mt5_reference_time)
        validate_freshness(m15_raw, cfg.CONFIRM_TIMEFRAME, cfg, mt5_reference_time)
        validate_freshness(m1_raw, cfg.SHORT_TERM_TIMEFRAME, cfg, mt5_reference_time)

    m5 = calculate_indicators(m5_raw, cfg)
    m15 = calculate_indicators(m15_raw, cfg)
    result = classify_market(m5, m15, cfg, m1_raw)
    payload = build_payload(args.symbol, result, cfg, mt5_reference_time if not (args.csv_m5 and args.csv_m15) else None)

    output = args.output or cfg.OUTPUT_FILE
    atomic_write_json(output, payload)

    m1_state = payload.get("short_term_m1") or {}
    log.info(
        "%s | state=%s | strength=%s | M1=%s | exhaustion=%s | BUY=%s SELL=%s | %s",
        args.symbol,
        payload["market_state"],
        payload["trend_strength"],
        m1_state.get("short_term_state", "N/A"),
        payload["exhaustion"],
        payload["allow_buy"],
        payload["allow_sell"],
        payload["reason"],
    )
    log.info("JSON updated: %s", Path(output).resolve())


def parse_args():
    parser = argparse.ArgumentParser(description="Reusable MT5 market status detector")
    parser.add_argument("--symbol", default=CFG.SYMBOL)
    parser.add_argument("--output", default=None)
    parser.add_argument("--check-interval-seconds", type=float, default=CFG.CHECK_INTERVAL_SECONDS, help="Seconds between market-status checks (default: 15)")
    parser.add_argument("--once", action="store_true", help="Run once and exit")
    parser.add_argument("--csv-m5", default=None, help="Offline M5 CSV input")
    parser.add_argument("--csv-m15", default=None, help="Offline M15 CSV input")
    parser.add_argument("--csv-m1", default=None, help="Optional offline M1 CSV input for short-term state")
    parser.add_argument(
        "--csv-includes-closed-last",
        action="store_true",
        help="Do not drop the final CSV row; use only if all rows are closed candles",
    )
    return parser.parse_args()


def write_fail_closed(symbol: str, output: str, error: Exception, cfg: Config):
    """Never leave old BUY/SELL permissions active when fresh data is unavailable."""
    payload = {
        "version": "1.6",
        "module": "market_status",
        "symbol": symbol,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "data_reference_time": None,
        "primary_timeframe": cfg.PRIMARY_TIMEFRAME,
        "confirmation_timeframe": cfg.CONFIRM_TIMEFRAME,
        "short_term_timeframe": cfg.SHORT_TERM_TIMEFRAME,
        "market_state": "TRANSITION",
        "trend_strength": "UNCONFIRMED",
        "exhaustion": "UNKNOWN",
        "exhaustion_details": {},
        "three_push_filter": {"enabled": cfg.USE_THREE_PUSH_FILTER, "blocked_buy": False, "blocked_sell": False, "details": None},
        "allow_buy": False,
        "allow_sell": False,
        "directional_candidate": None,
        "permission_score": 0.0,
        "permission_scores": {
            "BUY": 0.0,
            "SELL": 0.0,
            "minimum_required": cfg.MIN_SCORE_FOR_TRADE,
            "weights": {"M15": cfg.M15_SCORE_WEIGHT, "M5": cfg.M5_SCORE_WEIGHT, "M1_entry_quality": cfg.M1_SCORE_WEIGHT},
            "breakdown": {},
        },
        "reason": "DATA_UNAVAILABLE_FAIL_CLOSED",
        "error": f"{type(error).__name__}: {error}",
        "timeframes": {},
        "short_term_m1": None,
    }
    atomic_write_json(output, payload)


def main():
    args = parse_args()
    if bool(args.csv_m5) != bool(args.csv_m15):
        raise SystemExit("Provide both --csv-m5 and --csv-m15, or neither.")
    if args.csv_m1 and not (args.csv_m5 and args.csv_m15):
        raise SystemExit("--csv-m1 can only be used together with --csv-m5 and --csv-m15.")
    if args.check_interval_seconds <= 0:
        raise SystemExit("--check-interval-seconds must be greater than zero.")

    last_signature = None
    while True:
        try:
            run_once(args, CFG)
            # Reduce repeated log noise; JSON is still refreshed each cycle.
            if args.once:
                break
        except KeyboardInterrupt:
            log.info("Stopped by user.")
            break
        except Exception as exc:
            signature = f"{type(exc).__name__}: {exc}"
            if signature != last_signature:
                log.exception("Market status update failed: %s", signature)
                last_signature = signature
            try:
                write_fail_closed(args.symbol, args.output or CFG.OUTPUT_FILE, exc, CFG)
            except Exception:
                log.exception("Could not write fail-closed JSON")
        if args.once:
            break
        time_module.sleep(args.check_interval_seconds)


if __name__ == "__main__":
    main()
