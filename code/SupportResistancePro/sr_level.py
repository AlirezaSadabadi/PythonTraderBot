#!/usr/bin/env python
"""Reusable XAUUSD support/resistance level publisher for MetaTrader 5.

Version: 1.0.0

Runs independently from SP2L and atomically publishes confirmed M5/M15 swing
levels to sr_levels.json. Only closed candles are used; a pivot is published
only after its right-side confirmation candles have closed.
"""
__author__ = "Alireza Sadabadi"
__copyright__ = "Copyright (c) 2026 Alireza Sadabadi. All rights reserved."
__credits__ = ["Alireza Sadabadi"]
__license__ = "Apache"
__version__ = "1.0"
__maintainer__ = "Alireza Sadabadi"
__email__ = "alirezasadabady@gmail.com"
__status__ = "Test"
__doc__ = "you can see the tutorials in https://youtube.com/@alirezasadabadi?si=d8o7LK_Ai1Hf68is"


import json
import os
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path
import numpy as np
import pandas as pd
import MetaTrader5 as mt5
from Meta import *

# ----------------------------- SETTINGS -----------------------------
SYMBOL = "XAUUSD"
OUTPUT_FILE = str(Path(__file__).with_name("sr_levels.json"))
UPDATE_INTERVAL_SECONDS = 30

TIMEFRAMES = {
    "M5": {"mt5": mt5.TIMEFRAME_M5, "history": 1500, "before": 3, "after": 2},
    "M15": {"mt5": mt5.TIMEFRAME_M15, "history": 1000, "before": 3, "after": 2},
}

ATR_PERIOD = 14
CLUSTER_ATR_MULTIPLIER = 0.25
ZONE_ATR_MULTIPLIER = 0.25
MIN_STRENGTH_TO_PUBLISH = 35
MAX_LEVELS_PER_TYPE = 30
MAX_LEVEL_AGE_DAYS = {"M5": 5, "M15": 10}
BROKEN_BUFFER_ATR = 0.50
REACTION_LOOKAHEAD_BARS = 12


def _atr(df, period=ATR_PERIOD):
    high = df["high"].astype(float)
    low = df["low"].astype(float)
    close = df["close"].astype(float)
    prev_close = close.shift(1)
    tr = pd.concat(
        [(high - low), (high - prev_close).abs(), (low - prev_close).abs()],
        axis=1,
    ).max(axis=1)
    value = tr.rolling(period, min_periods=period).mean().iloc[-1]
    if pd.isna(value) or not np.isfinite(value):
        value = float((high - low).tail(period).mean())
    return max(float(value), 0.01)


def _is_pivot(df, idx, before, after, kind):
    start = idx - before
    end = idx + after + 1
    window = df.iloc[start:end]
    if len(window) != before + after + 1:
        return False
    values = window["low" if kind == "SUPPORT" else "high"].astype(float).to_numpy()
    center = float(values[before])
    # Require a unique extreme to avoid producing multiple adjacent pivots
    # from a flat/equal-high or equal-low plateau.
    if kind == "SUPPORT":
        return center == values.min() and np.count_nonzero(values == center) == 1
    return center == values.max() and np.count_nonzero(values == center) == 1


def _analyse_timeframe(tf_name, cfg):
    raw = Meta.GetRates(SYMBOL, cfg["history"], timeFrame=cfg["mt5"])
    if raw is None or raw.empty:
        raise RuntimeError(f"No rates returned for {tf_name}")
    df = raw.copy()
    df.columns = [str(c).lower() for c in df.columns]
    required = {"open", "high", "low", "close"}
    if not required.issubset(df.columns):
        raise RuntimeError(f"Missing OHLC columns for {tf_name}: {list(df.columns)}")
    # MT5's last row can be the currently-forming candle. Exclude it so that
    # no level is based on a candle that can still change.
    if len(df) > 1:
        df = df.iloc[:-1].copy()
    df = df.dropna(subset=["high", "low", "close"])
    if len(df) < cfg["before"] + cfg["after"] + ATR_PERIOD + 5:
        raise RuntimeError(f"Insufficient closed-candle history for {tf_name}")

    atr = _atr(df)
    tolerance = atr * CLUSTER_ATR_MULTIPLIER
    zone_width = atr * ZONE_ATR_MULTIPLIER
    now = pd.Timestamp(df.index[-1])
    candidates = []

    for kind in ("SUPPORT", "RESISTANCE"):
        col = "low" if kind == "SUPPORT" else "high"
        for idx in range(cfg["before"], len(df) - cfg["after"]):
            if not _is_pivot(df, idx, cfg["before"], cfg["after"], kind):
                continue
            price = float(df[col].iloc[idx])
            pivot_time = pd.Timestamp(df.index[idx])
            age_days = max(0.0, (now - pivot_time).total_seconds() / 86400.0)
            if age_days > MAX_LEVEL_AGE_DAYS[tf_name]:
                continue

            # Count distinct later retests, not consecutive candles sitting
            # inside the same zone. A retest cluster is one event until price
            # leaves the zone by at least 1.5 tolerances.
            touches = 1
            outside_since_last = True
            reaction_scores = []
            broken = False
            later = df.iloc[idx + 1 :]
            for j, (_, candle) in enumerate(later.iterrows()):
                lo, hi, close = float(candle["low"]), float(candle["high"]), float(candle["close"])
                touched = lo <= price + tolerance and hi >= price - tolerance
                if not touched and abs(close - price) > tolerance * 1.5:
                    outside_since_last = True
                if touched and outside_since_last:
                    touches += 1
                    outside_since_last = False
                if kind == "SUPPORT" and close < price - atr * BROKEN_BUFFER_ATR:
                    broken = True
                elif kind == "RESISTANCE" and close > price + atr * BROKEN_BUFFER_ATR:
                    broken = True

                # Reaction excursion in the next N bars after a distinct touch.
                if touched:
                    future = later.iloc[j + 1 : j + 1 + REACTION_LOOKAHEAD_BARS]
                    if not future.empty:
                        excursion = (
                            (float(future["high"].max()) - price)
                            if kind == "SUPPORT"
                            else (price - float(future["low"].min()))
                        )
                        reaction_scores.append(max(0.0, excursion) / atr)

            if broken:
                continue

            # Bounded score: touches, reaction size, recency. These weights
            # are initial research defaults and should be calibrated by logs.
            touch_score = min(35.0, max(0, touches - 1) * 12.0)
            reaction = float(np.median(reaction_scores)) if reaction_scores else 0.0
            reaction_score = min(30.0, reaction * 8.0)
            freshness_score = max(0.0, 25.0 * (1.0 - age_days / MAX_LEVEL_AGE_DAYS[tf_name]))
            base_score = min(90.0, 10.0 + touch_score + reaction_score + freshness_score)

            candidates.append({
                "type": kind,
                "price": price,
                "timeframe": tf_name,
                "strength": round(base_score, 1),
                "touches": int(touches),
                "formed_at": pivot_time.isoformat(),
                "last_seen_at": now.isoformat(),
                "age_days": round(age_days, 2),
                "atr": round(atr, 5),
                "zone_width": round(zone_width, 5),
                "active": True,
            })

    return candidates, atr


def _cluster_levels(levels):
    """Merge nearby same-type pivots; preserve TF confirmation and score."""
    result = []
    for kind in ("SUPPORT", "RESISTANCE"):
        pool = sorted([x for x in levels if x["type"] == kind], key=lambda x: x["price"])
        clusters = []
        for item in pool:
            placed = False
            for cluster in clusters:
                center = float(np.average([x["price"] for x in cluster], weights=[max(1, x["strength"]) for x in cluster]))
                tolerance = max(float(item["zone_width"]), max(float(x["zone_width"]) for x in cluster))
                if abs(float(item["price"]) - center) <= tolerance:
                    cluster.append(item)
                    placed = True
                    break
            if not placed:
                clusters.append([item])

        for cluster in clusters:
            weights = [max(1.0, float(x["strength"])) for x in cluster]
            price = float(np.average([x["price"] for x in cluster], weights=weights))
            tfs = sorted(set(x["timeframe"] for x in cluster))
            # Keep the strongest pivot per TF for the touch count to avoid
            # inflating touches merely because several pivots clustered.
            best_by_tf = {}
            for x in cluster:
                if x["timeframe"] not in best_by_tf or x["strength"] > best_by_tf[x["timeframe"]]["strength"]:
                    best_by_tf[x["timeframe"]] = x
            best = max(cluster, key=lambda x: x["strength"])
            strength = min(100.0, max(x["strength"] for x in cluster) + (12.0 if len(tfs) > 1 else 0.0) + min(8.0, (len(cluster)-1)*2.0))
            result.append({
                "type": kind,
                "price": round(price, 2),
                "timeframe": "+".join(tfs),
                "timeframes": tfs,
                "strength": round(strength, 1),
                "touches": int(sum(x["touches"] for x in best_by_tf.values())),
                "formed_at": min(x["formed_at"] for x in cluster),
                "last_seen_at": max(x["last_seen_at"] for x in cluster),
                "age_days": round(min(x["age_days"] for x in cluster), 2),
                "atr": round(max(x["atr"] for x in cluster), 5),
                "zone_width": round(max(x["zone_width"] for x in cluster), 5),
                "active": True,
            })

    result = [x for x in result if x["strength"] >= MIN_STRENGTH_TO_PUBLISH]
    result.sort(key=lambda x: x["strength"], reverse=True)
    selected = []
    for kind in ("SUPPORT", "RESISTANCE"):
        selected.extend([x for x in result if x["type"] == kind][:MAX_LEVELS_PER_TYPE])
    return sorted(selected, key=lambda x: x["price"])


def _atomic_write(payload):
    target = Path(OUTPUT_FILE)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_suffix(target.suffix + ".tmp")
    with open(temp, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temp, target)


def update_levels():
    all_levels = []
    atrs = {}
    for tf_name, cfg in TIMEFRAMES.items():
        found, atr = _analyse_timeframe(tf_name, cfg)
        all_levels.extend(found)
        atrs[tf_name] = round(atr, 5)
    levels = _cluster_levels(all_levels)
    now = datetime.now(timezone.utc)
    payload = {
        "schema_version": 1,
        "module": "sr_level",
        "module_version": __version__,
        "symbol": SYMBOL,
        "status": "OK",
        "updated_at": now.isoformat(),
        "updated_unix": now.timestamp(),
        "settings": {
            "timeframes": {k: {"history": v["history"], "before": v["before"], "after": v["after"]} for k, v in TIMEFRAMES.items()},
            "cluster_atr_multiplier": CLUSTER_ATR_MULTIPLIER,
            "zone_atr_multiplier": ZONE_ATR_MULTIPLIER,
        },
        "atr_by_timeframe": atrs,
        "levels": levels,
    }
    _atomic_write(payload)
    print(f"SR LEVEL UPDATED | {SYMBOL} | levels:{len(levels)} | M5 ATR:{atrs.get('M5')} | M15 ATR:{atrs.get('M15')}")
    for level in levels:
        print(f"  {level['type']:<11} {level['price']:.2f} | {level['timeframe']:<7} | strength:{level['strength']:>5} | touches:{level['touches']}")


def main():
    if not mt5.initialize():
        raise RuntimeError(f"MT5 initialize failed: {mt5.last_error()}")
    if not mt5.symbol_select(SYMBOL, True):
        raise RuntimeError(f"Could not select {SYMBOL}: {mt5.last_error()}")
    print(f"sr_level v{__version__} started | {SYMBOL} | output:{OUTPUT_FILE}")
    try:
        while True:
            try:
                update_levels()
            except Exception as exc:
                print(f"SR MONITOR ERROR | {exc}")
                traceback.print_exc()
            time.sleep(UPDATE_INTERVAL_SECONDS)
    except KeyboardInterrupt:
        print("sr_level stopped by user")
    finally:
        mt5.shutdown()


if __name__ == "__main__":
    main()
