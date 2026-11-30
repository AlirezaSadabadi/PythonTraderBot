#!/usr/bin/env python
__author__ = "Alireza Sadabadi"
__copyright__ = "Copyright (c) 2026 Alireza Sadabadi. All rights reserved."
__credits__ = ["Alireza Sadabadi"]
__license__ = "Apache"
__version__ = "13.0"
__maintainer__ = "Alireza Sadabadi"
__email__ = "alirezasadabady@gmail.com"
__status__ = "Test - v13.0 Khakestar-SL-SesiionAsia"
__doc__ = "you can see the tutorials in https://youtube.com/@alirezasadabadi?si=d8o7LK_Ai1Hf68is"

import MetaTrader5 as mt5
from datetime import datetime, timezone, time as datetime_time, timedelta
import time as time_module
from zoneinfo import ZoneInfo
from Meta import *
from colorama import init as colorama_init
from colorama import Fore
from colorama import Style
import socket
import sys
import pandas as pd
import numpy as np
import json
import os
import math
from pathlib import Path

colorama_init()

# ============================================================
# MT5 INITIALIZE
# ============================================================

if not mt5.initialize():
    print("initialize() failed, error code =", mt5.last_error())
    mt5.shutdown()
    quit()


# ============================================================
# EVENT LOG DEDUPLICATION
# ============================================================
# Polling-loop conditions are logged once until they clear or change.
_logged_state_messages = set()
_LOGGED_STATE_MESSAGES_MAX = 5000


def _log_state_once(key, message):
    """Print a repeated polling-state message only once per unchanged state."""
    if key in _logged_state_messages:
        return False
    if len(_logged_state_messages) >= _LOGGED_STATE_MESSAGES_MAX:
        _logged_state_messages.clear()
    print(message)
    _logged_state_messages.add(key)
    return True


def _clear_state_log(key):
    _logged_state_messages.discard(key)


# ============================================================
# INTERNET CHECK
# ============================================================

_internet_was_unavailable = False


def internet(host="8.8.8.8", port=53, timeout=3):
    """Connectivity probe with a compact, transition-only console indicator."""
    global _internet_was_unavailable
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout)
            sock.connect((host, port))
        if _internet_was_unavailable:
            # Close the indicator line without adding another status message.
            print()
            _internet_was_unavailable = False
        return True
    except socket.error:
        if not _internet_was_unavailable:
            print("@", end="", flush=True)
            _internet_was_unavailable = True
        return False


# ============================================================
# SETTINGS
# ============================================================

SYMBOL = "XAUUSD.ec"
TIMEFRAME = mt5.TIMEFRAME_M1
NUMBER_OF_DATA = 2000

SPIKE_CANDLE_SIZE = 1.5

# Entry timing relative to the FVG/spike pattern.
# True  -> the first entry must occur on the current candle (-1), using
#          a pullback to the candle immediately after the spike (-2).
# False -> preserve the previous behavior: an immediate pullback is accepted,
#          but if it does not happen, the pending setup may wait for later candles
#          while the other entry conditions remain valid.
ENTRY_IMMEDIATELY_AFTER_FVG = True

# Limit-order execution. When True, Entry 1 is never opened as a market
# order. The pending BUY_LIMIT/SELL_LIMIT is managed by Meta.py.
LIMIT_ORDER = True

# Price source for Entry 1 limit orders:
#   "PULLBACK_LOW" -> BUY: low / SELL: high of the candle after the spike (-2),
#                     then update to each following candle while the setup remains valid.
LIMIT_ORDER_PRICE_SOURCE = "PULLBACK_LOW"

# Require the candle before the spike, the spike, and the candle after it
# to all have the same direction/color. False disables this requirement.
USE_CANDLE_COLOR_FILTER = True

PGAP_POINTS = 100
MAX_SL_DISTANCE_POINTS = 2000

# Use market-structure pivots for Stop Loss:
# BUY -> search backward for the first LowerLow before the spike.
# SELL -> search backward for the first HigherHigh before the spike.
# If False, use the original candle immediately before the spike.
USE_LOWERLOW_HIGHERHIGH_SL = False

# Alternative Khakestar stop-loss method. False preserves the existing SL logic.
# Based on Sami_Talebi idea
khakestar_sl = True

TP_R = 1.0

# ------------------------------------------------------------
# Position sizing
# ------------------------------------------------------------
# True  -> preserve the original fixed LOT behavior.
# False -> calculate lots so the initial SL represents a chosen percentage
#          of current account equity (not simply a percentage of notional).
USE_FIXED_LOT = False
RISK_PERCENT_PER_TRADE = 0.5

# Optional anti-martingale progression: after each consecutive TP exit,
# increase risk by this many percentage points. Any SL exit resets the
# consecutive-TP count naturally because it is read from MT5 deal history.
INCREASE_RISK_AFTER_TP = True
RISK_PERCENT_STEP_AFTER_TP = 0.5
MAX_RISK_PERCENT = 3.0

# ------------------------------------------------------------
# Second entry
# ------------------------------------------------------------

USE_SECOND_ENTRY = False

SECOND_ENTRY_VOLUME_MULTIPLIER = 2.0

# ------------------------------------------------------------
# EMA filter
# ------------------------------------------------------------

USE_EMA_FILTER = True

EMA_PERIOD = 60

# ------------------------------------------------------------
# Trend structure filter
# ------------------------------------------------------------

USE_TREND_FILTER = True

MAX_OPPOSITE_MOVES = 1

# ------------------------------------------------------------
# Range / ADX filter
# ------------------------------------------------------------

USE_RANGE_FILTER = False

ADX_PERIOD = 14
MIN_ADX = 20.0

# ADX Rising filter
# Requires the latest closed candle ADX to be higher than the
# previous closed candle ADX.
USE_ADX_RISING_FILTER = False

# ------------------------------------------------------------
# UTC session filter
# ------------------------------------------------------------

USE_SESSION_FILTER = True

# Session hours are interpreted directly in UTC.
# Default below preserves the New York 01:00-05:00 summer session (EDT):
#     New York 01:00-05:00 EDT = 05:00-09:00 UTC.
# Alternative summer session:
#     New York 07:00-12:00 EDT = 11:00-16:00 UTC.
# In New York winter time (EST, UTC-5), add one hour to these UTC ranges:
#     01:00-05:00 EST = 06:00-10:00 UTC.
#     07:00-12:00 EST = 12:00-17:00 UTC.
# The session filter itself always uses UTC and does not change with DST.
# Asia session (0:00-06:00) based on Parham(Germany) idea, by Monte Carlo analysis.
SESSION_START_HOUR = 0
SESSION_END_HOUR = 6
SESSION_TIMEZONE = "UTC"

# ------------------------------------------------------------
# WEEKDAY-SPECIFIC NO-TRADE TIME FILTER (UTC REFERENCE)
# ------------------------------------------------------------
# Each weekday has its own (start, end) block in NO_TRADE_TIMEZONE.
# Windows selected from the 2026-08-26 .. 2026-10-26 trade report.
# Report timestamps were treated as Alpari server time (Europe/Helsinki),
# converted to UTC with DST, then grouped by UTC weekday and entry hour.
# Monday-Thursday: block 09:00-12:00 UTC (19 trades, net -31.22).
# Friday: block 12:00-21:00 UTC (23 trades, net -25.45).
# Saturday/Sunday: no window configured; no reliable sample supported a block.
# Use None for a weekday with no blocked window. Overnight windows are also
# supported, e.g. ("22:00", "02:00"). Equal start/end means full-day block.
USE_NO_TRADE_TIME_FILTER = False
WEEKDAY_NO_TRADE_TIME = {
    "Monday":    ("09:00", "12:00"),
    "Tuesday":   ("09:00", "12:00"),
    "Wednesday": ("09:00", "12:00"),
    "Thursday":  ("09:00", "12:00"),
    "Friday":    ("12:00", "21:00"),
    "Saturday":  None,
    "Sunday":    None,
}
NO_TRADE_TIMEZONE = "UTC"
ALPARI_SERVER_TIMEZONE = "Europe/Helsinki"

# ------------------------------------------------------------
# WEEKDAY FILTER
# ------------------------------------------------------------
# True  = trading is allowed on that weekday.
# False = no new SP2L trades are allowed on that weekday.
USE_WEEKDAY_FILTER = False
TRADING_DAYS = {
    "Monday": True,
    "Tuesday": True,
    "Wednesday": True,
    "Thursday": True,
    "Friday": True,
    "Saturday": True,
    "Sunday": True,
}

# ------------------------------------------------------------
# TRADE DIRECTION FILTER
# ------------------------------------------------------------
# "BOTH" = BUY and SELL are allowed
# "BUY"  = BUY only
# "SELL" = SELL only
TRADE_DIRECTION = "BOTH"

# ------------------------------------------------------------
# TRADE DURATION MANAGEMENT
# ------------------------------------------------------------
# When enabled, an open Entry-1 position is managed by elapsed candle count.
# TP percentages mean the profit DISTANCE REMAINING from the ORIGINAL TP:
#   Stage 1: leave 40% of original TP distance (move TP 60% toward entry).
#   Stage 2: leave 25% of original TP distance (calculated from original TP,
#            not compounded from the Stage-1 TP).
# SL percentages mean how much of the ORIGINAL SL-to-entry distance to cover:
#   Stage 1: move SL 50% of the way toward entry.
#   Stage 2: move SL 100% of the way toward entry by default (break-even).
# Stage 3: after the final threshold, the position is closed.
# Thresholds use complete chart-candle intervals from the first confirmed
# active-position observation. The feature is disabled by default.
# Based on Aref Sayadi Idea
USE_TRADE_DURATION_MANAGEMENT = True
DURATION_STAGE1_CANDLES = 10
DURATION_STAGE1_TP_REMAINING_PCT = 50.0
DURATION_STAGE1_SL_TO_ENTRY_PCT = 0.0
DURATION_STAGE2_CANDLES = 20
DURATION_STAGE2_TP_REMAINING_PCT = 20.0
DURATION_STAGE2_SL_TO_ENTRY_PCT = 0.0
DURATION_STAGE3_CANDLES = 30

# ------------------------------------------------------------
# Trading
# ------------------------------------------------------------

MAGIC = 8
SECOND_ENTRY_MAGIC = 9
LOT = 0.01

LOOP_SECONDS = 0.5

# Number of candles fetched during the 0.5-second lightweight polling.
# The full NUMBER_OF_DATA history is fetched only when a new candle appears.
LIGHTWEIGHT_CANDLES = 2

# ------------------------------------------------------------
# NEWS FILTER
# ------------------------------------------------------------
# The news monitor runs independently and writes a tiny local JSON file.
# SP2L never waits for the internet/API; it only reads this local file.
USE_NEWS_FILTER = True

NEWS_STATUS_FILE = str(
    Path(__file__).with_name("news_status.json")
)

# ------------------------------------------------------------
# SUPPORT / RESISTANCE FILTER (shared module: sr_level_v1.py)
# ------------------------------------------------------------
# Enabled in LOG-ONLY mode initially: observe blocked candidates without
# changing live execution. Set SR_FILTER_LOG_ONLY=False after validation.
USE_SR_FILTER = False
SR_FILTER_LOG_ONLY = True
SR_STATUS_FILE = str(Path(__file__).with_name("sr_levels.json"))
SR_FILTER_MODE = "DIRECTIONAL"  # DIRECTIONAL or BOTH_SIDES
SR_MIN_STRENGTH = 60
SR_M5_ENABLED = True
SR_M15_ENABLED = True
SR_ZONE_ATR_MULTIPLIER = 0.25
SR_MIN_REWARD_SPACE_R = 1.0
SR_MAX_DATA_AGE_SECONDS = 300
SR_BLOCK_PENDING_ORDERS = True
SR_BLOCK_MARKET_ORDERS = True
SR_UNAVAILABLE_LOG_INTERVAL_SECONDS = 1800
# Check and report SR feed health independently of trade-signal generation.
SR_STATUS_LOG_INTERVAL_SECONDS = 60

# ------------------------------------------------------------
# MARKET STATUS FILTER (market_status.py -> market_status.json)
# ------------------------------------------------------------
# Reads the permission decision produced by Market Status v1.6.
# LOG-ONLY is the safe initial mode: report BUY/SELL permissions but do not
# change SP2L execution. Set MARKET_STATUS_FILTER_LOG_ONLY=False to block
# entries whose direction is not allowed by market_status.json.
USE_MARKET_STATUS_FILTER = False
MARKET_STATUS_FILTER_LOG_ONLY = True
MARKET_STATUS_FILE = str(Path(__file__).with_name("market_status.json"))
MARKET_STATUS_MAX_AGE_SECONDS = 120
MARKET_STATUS_STATUS_LOG_INTERVAL_SECONDS = 15

# If True, close positions belonging to both SP2L magics (MAGIC and
# SECOND_ENTRY_MAGIC) when a high-impact news block becomes active.
CLOSE_ON_HIGH_IMPACT_NEWS = True

# False -> close only SP2L positions.
# True  -> close ALL open positions on SYMBOL when news becomes active.
CLOSE_ALL_POSITIONS_ON_NEWS = False

# Always prevent a new SP2L entry while the news block is active.
BLOCK_NEW_ENTRIES_ON_NEWS = True

# The main loop runs every 0.5 second, but the local status file is inspected
# only once per minute. mtime_ns is checked first; JSON is parsed only on change.
# The main trading loop still runs every 0.5 second, but the local news JSON
# is checked only once per minute. The mtime_ns check happens first; JSON is
# parsed only when the file has actually changed.
NEWS_CHECK_EVERY_LOOP = True
NEWS_FILE_CHECK_INTERVAL_SECONDS = 60
NEWS_STATUS_MAX_AGE_SECONDS = 4200
# A refresh normally happens every 60 minutes. Allow a short grace period
# so SP2L does not report a false outage while news_monitor is refreshing.
NEWS_STATUS_REFRESH_GRACE_SECONDS = 5 * 60
NEWS_UNAVAILABLE_LOG_INTERVAL_SECONDS = 30 * 60

# Treat the two SP2L magics as this strategy's own positions.
NEWS_CLOSE_MAGICS = [MAGIC, SECOND_ENTRY_MAGIC]

# ============================================================
# SYMBOL INFORMATION
# ============================================================

symbol_info = mt5.symbol_info(SYMBOL)

if symbol_info is None:
    mt5.shutdown()
    raise RuntimeError(
        f"Could not get symbol information for {SYMBOL}"
    )

BROKER_POINT = float(symbol_info.point)
DIGITS = int(symbol_info.digits)

if BROKER_POINT <= 0:
    mt5.shutdown()
    raise RuntimeError("Invalid broker point.")

P_GAP_PRICE = PGAP_POINTS * BROKER_POINT

MAX_SL_DISTANCE_PRICE = (
    MAX_SL_DISTANCE_POINTS * BROKER_POINT
)


def _parse_hhmm(value):
    """Return (hour, minute) for a HH:MM setting, or raise ValueError."""
    text = str(value).strip()
    parts = text.split(":")
    if len(parts) != 2:
        raise ValueError(f"Invalid time '{value}'. Expected HH:MM.")
    hour = int(parts[0])
    minute = int(parts[1])
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"Invalid time '{value}'. Expected HH:MM.")
    return hour, minute


# ============================================================
# CONFIGURATION VALIDATION
# ============================================================

# Fail early on invalid user settings instead of silently changing the
# strategy behavior.
_WEEKDAY_NAMES = (
    "Monday", "Tuesday", "Wednesday", "Thursday",
    "Friday", "Saturday", "Sunday",
)
if not isinstance(WEEKDAY_NO_TRADE_TIME, dict):
    raise ValueError("WEEKDAY_NO_TRADE_TIME must be a dictionary.")
_unknown_no_trade_days = set(WEEKDAY_NO_TRADE_TIME) - set(_WEEKDAY_NAMES)
if _unknown_no_trade_days:
    raise ValueError(
        "Invalid weekday key(s) in WEEKDAY_NO_TRADE_TIME: "
        + ", ".join(sorted(_unknown_no_trade_days))
    )
for _day, _window in WEEKDAY_NO_TRADE_TIME.items():
    if _window is None:
        continue
    if not isinstance(_window, (tuple, list)) or len(_window) != 2:
        raise ValueError(
            f"WEEKDAY_NO_TRADE_TIME[{_day!r}] must be None or a (start, end) pair."
        )
    _parse_hhmm(_window[0])
    _parse_hhmm(_window[1])
# Validate timezone names at startup so a typo cannot silently disable filtering.
ZoneInfo(NO_TRADE_TIMEZONE)
ZoneInfo(ALPARI_SERVER_TIMEZONE)
if str(TRADE_DIRECTION).upper().strip() not in ("BOTH", "BUY", "SELL"):
    raise ValueError("TRADE_DIRECTION must be 'BOTH', 'BUY', or 'SELL'.")
if DURATION_STAGE1_CANDLES <= 0 or DURATION_STAGE2_CANDLES <= DURATION_STAGE1_CANDLES or DURATION_STAGE3_CANDLES <= DURATION_STAGE2_CANDLES:
    raise ValueError("Duration thresholds must be positive and strictly increasing.")
for _name, _pct in (("DURATION_STAGE1_TP_REMAINING_PCT", DURATION_STAGE1_TP_REMAINING_PCT), ("DURATION_STAGE1_SL_TO_ENTRY_PCT", DURATION_STAGE1_SL_TO_ENTRY_PCT), ("DURATION_STAGE2_TP_REMAINING_PCT", DURATION_STAGE2_TP_REMAINING_PCT), ("DURATION_STAGE2_SL_TO_ENTRY_PCT", DURATION_STAGE2_SL_TO_ENTRY_PCT)):
    if not (0.0 <= float(_pct) <= 100.0):
        raise ValueError(f"{_name} must be between 0 and 100.")
if DURATION_STAGE2_TP_REMAINING_PCT > DURATION_STAGE1_TP_REMAINING_PCT:
    raise ValueError("Stage 2 TP remaining percentage should not exceed Stage 1 TP remaining percentage.")

# ============================================================
# PRINT SETTINGS
# ============================================================

print("-" * 75)
print("OPTIMIZED SP2L TRADER VER13.0-Khakestar-SL-SessionAsia")
print("-" * 75)
print("Symbol              :", SYMBOL)
print("Point               :", BROKER_POINT)
print("Digits              :", DIGITS)
print("Spike multiplier    :", SPIKE_CANDLE_SIZE)
print("Immediate FVG entry  :", ENTRY_IMMEDIATELY_AFTER_FVG)
print("Limit order         :", LIMIT_ORDER)
print("Limit price source  :", LIMIT_ORDER_PRICE_SOURCE)
print("Candle color filter :", USE_CANDLE_COLOR_FILTER)
print("Gap points          :", PGAP_POINTS)
print("Max SL points       :", MAX_SL_DISTANCE_POINTS)
print("LowerLow/HH SL      :", USE_LOWERLOW_HIGHERHIGH_SL)
print("Khakestar SL        :", khakestar_sl)
print("TP                  :", f"{TP_R}R")
print("Fixed lot mode      :", USE_FIXED_LOT)
print("Base risk percent   :", f"{RISK_PERCENT_PER_TRADE}% of equity at initial SL")
print("Increase after TP   :", INCREASE_RISK_AFTER_TP)
print("Risk step after TP  :", f"+{RISK_PERCENT_STEP_AFTER_TP} percentage point(s)")
print("Maximum risk percent:", f"{MAX_RISK_PERCENT}%")
print("Second entry        :", USE_SECOND_ENTRY)
print("Second entry volume :", SECOND_ENTRY_VOLUME_MULTIPLIER)
print("EMA filter          :", USE_EMA_FILTER)
print("EMA period          :", EMA_PERIOD)
print("EMA entry rule      :", "BUY pullback/limit > EMA | SELL pullback/limit < EMA")
print("Trend filter        :", USE_TREND_FILTER)
print("Max opposite moves  :", MAX_OPPOSITE_MOVES)
print("Range filter        :", USE_RANGE_FILTER)
print("ADX period          :", ADX_PERIOD)
print("Minimum ADX         :", MIN_ADX)
print("ADX rising filter   :", USE_ADX_RISING_FILTER)
print("Session filter      :", USE_SESSION_FILTER)
print("Session timezone    : UTC")
print(
    "Session             :",
    f"{SESSION_START_HOUR:02d}:00 - {SESSION_END_HOUR:02d}:00"
)
print("No-trade time filter:", USE_NO_TRADE_TIME_FILTER)
print("No-trade weekday map:", WEEKDAY_NO_TRADE_TIME)
print("No-trade timezone   :", NO_TRADE_TIMEZONE)
print("Broker server TZ    :", ALPARI_SERVER_TIMEZONE)
print("Weekday filter      :", USE_WEEKDAY_FILTER)
print("Trading days        :", TRADING_DAYS)
print("Trade direction     :", TRADE_DIRECTION)
print("Duration management :", USE_TRADE_DURATION_MANAGEMENT)
print("Duration stage 1    :", DURATION_STAGE1_CANDLES, "candles | TP remaining:", DURATION_STAGE1_TP_REMAINING_PCT, "% of initial target | SL toward entry:", DURATION_STAGE1_SL_TO_ENTRY_PCT, "%")
print("Duration stage 2    :", DURATION_STAGE2_CANDLES, "candles | TP remaining:", DURATION_STAGE2_TP_REMAINING_PCT, "% of initial target | SL toward entry:", DURATION_STAGE2_SL_TO_ENTRY_PCT, "%")
print("Duration stage 3    :", DURATION_STAGE3_CANDLES, "candles | CLOSE POSITION")
print("Magic               :", MAGIC)
print("Second entry magic  :", SECOND_ENTRY_MAGIC)
print("Lot                 :", LOT)
print("News filter         :", USE_NEWS_FILTER)
print("News status file    :", NEWS_STATUS_FILE)
print("Close on news       :", CLOSE_ON_HIGH_IMPACT_NEWS)
print("Close all on news   :", CLOSE_ALL_POSITIONS_ON_NEWS)
print("Block new entries   :", BLOCK_NEW_ENTRIES_ON_NEWS)
print("Market Status filter:", USE_MARKET_STATUS_FILTER)
print("Market Status mode  :", "LOG ONLY" if MARKET_STATUS_FILTER_LOG_ONLY else "BLOCKING")
print("Market Status file  :", MARKET_STATUS_FILE)
print("Market Status max age:", MARKET_STATUS_MAX_AGE_SECONDS, "seconds")
print("-" * 75)


# ============================================================
# EMA
# ============================================================

def calculate_ema(data):
    return (
        data["close"]
        .ewm(
            span=EMA_PERIOD,
            adjust=False
        )
        .mean()
    )


# ============================================================
# ADX
# ============================================================

def calculate_adx(data, period):

    high = data["high"]
    low = data["low"]
    close = data["close"]

    up_move = high.diff()
    down_move = -low.diff()

    plus_dm = pd.Series(
        np.where(
            (up_move > down_move) & (up_move > 0),
            up_move,
            0.0
        ),
        index=data.index
    )

    minus_dm = pd.Series(
        np.where(
            (down_move > up_move) & (down_move > 0),
            down_move,
            0.0
        ),
        index=data.index
    )

    previous_close = close.shift(1)

    tr = pd.concat(
        [
            high - low,
            (high - previous_close).abs(),
            (low - previous_close).abs()
        ],
        axis=1
    ).max(axis=1)

    atr = tr.ewm(
        alpha=1 / period,
        adjust=False
    ).mean()

    plus_di = (
        100
        *
        plus_dm.ewm(
            alpha=1 / period,
            adjust=False
        ).mean()
        /
        atr
    )

    minus_di = (
        100
        *
        minus_dm.ewm(
            alpha=1 / period,
            adjust=False
        ).mean()
        /
        atr
    )

    denominator = plus_di + minus_di

    dx = (
        100
        *
        (plus_di - minus_di).abs()
        /
        denominator.replace(0, np.nan)
    )

    adx = dx.ewm(
        alpha=1 / period,
        adjust=False
    ).mean()

    return adx


# ============================================================
# UTC SESSION
# ============================================================

def is_in_utc_session(timestamp):

    if pd.isna(timestamp):
        return False

    ts = pd.Timestamp(timestamp)

    # MT5 candle timestamps are naive chart/server time (UTC+3).
    # Convert them to UTC before applying the UTC session window.
    if ts.tzinfo is None:
        ts = ts.tz_localize("Etc/GMT-3")
    else:
        ts = ts.tz_convert("UTC")

    utc_time = ts.tz_convert("UTC").time()

    start_time = datetime_time(
        SESSION_START_HOUR,
        0
    )

    end_time = datetime_time(
        SESSION_END_HOUR,
        0
    )

    return (
        start_time
        <=
        utc_time
        <
        end_time
    )


# ============================================================
# GET MARKET DATA
# ============================================================

def get_data(symbol):

    try:

        data = Meta.GetRates(
            symbol,
            NUMBER_OF_DATA,
            timeFrame=TIMEFRAME
        ).copy()

        if data.empty:
            _log_state_once(("market_data_error", symbol), "No data received")
            return None
        _clear_state_log(("market_data_error", symbol))

        data.columns = [
            str(c).lower()
            for c in data.columns
        ]

        required = [
            "open",
            "high",
            "low",
            "close"
        ]

        for col in required:

            if col not in data.columns:

                _log_state_once(
                    ("market_data_error", symbol),
                    f"Missing required column: {col}"
                )
                return None

        for col in required:

            data[col] = pd.to_numeric(
                data[col],
                errors="coerce"
            )

        data.dropna(
            subset=required,
            inplace=True
        )

        if not isinstance(
            data.index,
            pd.DatetimeIndex
        ):

            possible_time_columns = [
                "time",
                "datetime",
                "date",
                "local time"
            ]

            found_time = None

            for c in possible_time_columns:

                if c in data.columns:
                    found_time = c
                    break

            if found_time is not None:

                data[found_time] = pd.to_datetime(
                    data[found_time]
                )

                data.set_index(
                    found_time,
                    inplace=True
                )

        data.sort_index(
            inplace=True
        )

        data["EMA"] = calculate_ema(data)

        if USE_RANGE_FILTER or USE_ADX_RISING_FILTER:

            data["ADX"] = calculate_adx(
                data,
                ADX_PERIOD
            )

        else:

            data["ADX"] = np.nan

        return data

    except BaseException as e:

        _log_state_once(
            ("market_data_error", symbol),
            "An exception has occurred in "
            f"OptimizedSP2LTrader.GetRates: {str(e)}"
        )
        return None


# ============================================================
# LIGHTWEIGHT LIVE DATA UPDATE
#
# The heavy NUMBER_OF_DATA download + indicator calculation is done
# only once per new M1 candle. During the forming candle we fetch only
# the latest 1-2 candles and update the cached dataframe in-place.
# This keeps the entry logic intrabar while avoiding a full 10,000-
# candle pandas rebuild every 0.5 second.
# ============================================================

def update_lightweight_data(symbol, data):

    try:

        latest = Meta.GetRates(
            symbol,
            LIGHTWEIGHT_CANDLES,
            timeFrame=TIMEFRAME
        ).copy()

        if latest.empty:
            return data, None

        latest.columns = [
            str(c).lower()
            for c in latest.columns
        ]

        required = [
            "open",
            "high",
            "low",
            "close"
        ]

        for col in required:
            if col not in latest.columns:
                return data, None

        for col in required:
            latest[col] = pd.to_numeric(
                latest[col],
                errors="coerce"
            )

        latest.dropna(
            subset=required,
            inplace=True
        )

        if not isinstance(
            latest.index,
            pd.DatetimeIndex
        ):
            possible_time_columns = [
                "time",
                "datetime",
                "date",
                "local time"
            ]

            found_time = None

            for c in possible_time_columns:
                if c in latest.columns:
                    found_time = c
                    break

            if found_time is not None:
                latest[found_time] = pd.to_datetime(
                    latest[found_time]
                )
                latest.set_index(
                    found_time,
                    inplace=True
                )

        latest.sort_index(inplace=True)

        if latest.empty:
            return data, None

        current_candle_time = latest.index[-1]

        # Update/append only the candles returned by the lightweight
        # request. Existing historical candles remain untouched.
        for idx, row in latest.iterrows():

            if idx in data.index:
                for col in required:
                    data.at[idx, col] = float(row[col])
            else:
                new_row = pd.DataFrame(
                    {
                        "open": [float(row["open"])],
                        "high": [float(row["high"])],
                        "low": [float(row["low"])],
                        "close": [float(row["close"])],
                        "EMA": [np.nan],
                        "ADX": [np.nan]
                    },
                    index=[idx]
                )
                if data.empty:
                    data = new_row
                else:
                    data = pd.concat(
                        [data, new_row],
                        axis=0
                    )

        data.sort_index(inplace=True)

        if len(data) > NUMBER_OF_DATA:
            data = data.iloc[-NUMBER_OF_DATA:].copy()

        # Keep EMA mathematically consistent with the existing EWM
        # while allowing the forming candle's close to change intrabar.
        if len(data) >= 2:

            current_idx = data.index[-1]
            previous_idx = data.index[-2]
            alpha = 2.0 / (EMA_PERIOD + 1.0)

            previous_ema = float(
                data.at[previous_idx, "EMA"]
            )

            if np.isfinite(previous_ema):
                data.at[current_idx, "EMA"] = (
                    alpha * float(data.at[current_idx, "close"])
                    +
                    (1.0 - alpha) * previous_ema
                )

        # ADX is calculated during the full refresh on a new candle.
        # It is intentionally NOT recalculated on every 0.5-second
        # poll because the ADX Rising filter uses closed candles,
        # whose ADX values do not change while the current candle forms.

        _clear_state_log(("lightweight_data_error", symbol))
        return data, current_candle_time

    except BaseException as e:
        _log_state_once(
            ("lightweight_data_error", symbol),
            "An exception has occurred in "
            f"OptimizedSP2LTrader.lightweight_update: {str(e)}"
        )
        return data, None


# ============================================================
# TIME / DAY / DIRECTION FILTERS
# ============================================================

def _minutes_of_day(timestamp):
    return int(timestamp.hour) * 60 + int(timestamp.minute)


def _no_trade_reference_timestamp(timestamp):
    """Convert an MT5 broker-server timestamp to the configured reference TZ."""
    ts = pd.Timestamp(timestamp)
    if pd.isna(ts):
        return None

    # MT5 rate timestamps are normally naive and represent Alpari server time.
    if ts.tzinfo is None:
        ts = ts.tz_localize(ZoneInfo(ALPARI_SERVER_TIMEZONE))
    return ts.tz_convert(ZoneInfo(NO_TRADE_TIMEZONE))


def _window_contains_minute(now_minute, start_minute, end_minute):
    """Check a same-day or overnight half-open time interval."""
    if start_minute == end_minute:
        return True
    if start_minute < end_minute:
        return start_minute <= now_minute < end_minute
    return now_minute >= start_minute or now_minute < end_minute


def _get_no_trade_window_match(timestamp):
    """Return (weekday, window) for the matching blocked interval, else None."""
    if not USE_NO_TRADE_TIME_FILTER or timestamp is None:
        return None

    reference_ts = _no_trade_reference_timestamp(timestamp)
    if reference_ts is None:
        return None

    day_name = reference_ts.day_name()
    now_minute = int(reference_ts.hour) * 60 + int(reference_ts.minute)

    current_window = WEEKDAY_NO_TRADE_TIME.get(day_name)
    if current_window is not None:
        start_h, start_m = _parse_hhmm(current_window[0])
        end_h, end_m = _parse_hhmm(current_window[1])
        start_minute = start_h * 60 + start_m
        end_minute = end_h * 60 + end_m
        if _window_contains_minute(now_minute, start_minute, end_minute):
            return day_name, current_window

    # Carry an overnight window into the following weekday after midnight.
    previous_day = (reference_ts - pd.Timedelta(days=1)).day_name()
    previous_window = WEEKDAY_NO_TRADE_TIME.get(previous_day)
    if previous_window is not None:
        prev_start_h, prev_start_m = _parse_hhmm(previous_window[0])
        prev_end_h, prev_end_m = _parse_hhmm(previous_window[1])
        prev_start = prev_start_h * 60 + prev_start_m
        prev_end = prev_end_h * 60 + prev_end_m
        if prev_start > prev_end and now_minute < prev_end:
            return previous_day, previous_window

    return None


def is_no_trade_time(timestamp):
    """Check the weekday-specific no-trade window in NO_TRADE_TIMEZONE."""
    try:
        return _get_no_trade_window_match(timestamp) is not None
    except Exception as exc:
        # Never silently interpret a broker timestamp in the wrong timezone.
        _log_state_once(
            ("no_trade_time_conversion_error", str(exc)),
            "NO-TRADE TIME CONVERSION ERROR | "
            f"timestamp={timestamp} | "
            f"broker_tz={ALPARI_SERVER_TIMEZONE} | "
            f"reference_tz={NO_TRADE_TIMEZONE} | {exc}"
        )
        return False


def _weekday_reference_time(timestamp):
    """
    Use the latest MT5 candle timestamp while the feed is current.

    When the market is closed, MT5 can keep returning the last candle from
    Friday throughout the weekend. In that case, use the computer's current
    calendar date for weekday testing so Sunday is not misidentified as Friday.
    """
    if timestamp is None:
        return None

    try:
        candle_time = timestamp.to_pydatetime() if hasattr(timestamp, "to_pydatetime") else timestamp
        now = datetime.now(candle_time.tzinfo) if getattr(candle_time, "tzinfo", None) else datetime.now()
        age_seconds = (now - candle_time).total_seconds()

        # A candle older than 24 hours is stale for weekday identification.
        if age_seconds > 24 * 60 * 60:
            return now

        return candle_time
    except Exception:
        # Preserve safe behavior if an unexpected timestamp type is supplied.
        return timestamp


def is_weekday_blocked(timestamp):
    """Check the weekday allow-list using current chart time, or system date if MT5 data is stale."""
    if not USE_WEEKDAY_FILTER or timestamp is None:
        return False

    weekday_time = _weekday_reference_time(timestamp)
    day_name = weekday_time.strftime("%A")
    return not bool(TRADING_DAYS.get(day_name, True))


def get_entry_block_reason(timestamp):
    """Return a short reason when new entries are blocked, otherwise None."""
    try:
        matched_window = _get_no_trade_window_match(timestamp)
        if matched_window is not None:
            day_name, window = matched_window
            return (
                f"NO-TRADE TIME {day_name} {window[0]}-"
                f"{window[1]} {NO_TRADE_TIMEZONE}"
            )
    except Exception as exc:
        _log_state_once(
            ("no_trade_time_conversion_error", str(exc)),
            "NO-TRADE TIME CONVERSION ERROR | "
            f"timestamp={timestamp} | "
            f"broker_tz={ALPARI_SERVER_TIMEZONE} | "
            f"reference_tz={NO_TRADE_TIMEZONE} | {exc}"
        )

    if is_weekday_blocked(timestamp):
        weekday_time = _weekday_reference_time(timestamp)
        return f"WEEKDAY BLOCKED ({weekday_time.strftime('%A')})"

    return None


def direction_allows(direction):
    """Return True when the configured BUY/SELL direction is allowed."""
    mode = str(TRADE_DIRECTION).upper().strip()
    if mode == "BOTH":
        return True
    if mode == "BUY":
        return direction == "BUY"
    if mode == "SELL":
        return direction == "SELL"
    # Fail closed for an invalid configuration.
    return False


# ============================================================
# ENTRY FILTERS
# ============================================================

def entry_filters_are_valid(
    data,
    entry_pos,
    direction,
    check_ema=True
):

    entry_idx = data.index[entry_pos]

    # --------------------------------------------------------
    # EMA FILTER
    # --------------------------------------------------------

    if USE_EMA_FILTER and check_ema:

        entry_close = float(
            data.iloc[entry_pos]["close"]
        )

        entry_ema = float(
            data.iloc[entry_pos]["EMA"]
        )

        if not np.isfinite(entry_ema):
            return False

        if direction == "BUY":

            if entry_close <= entry_ema:
                return False

        else:

            if entry_close >= entry_ema:
                return False

    # --------------------------------------------------------
    # RANGE / ADX FILTER
    # --------------------------------------------------------

    if USE_RANGE_FILTER:

        entry_adx = float(
            data.iloc[entry_pos]["ADX"]
        )

        if not np.isfinite(entry_adx):
            return False

        if entry_adx < MIN_ADX:
            return False

    # --------------------------------------------------------
    # ADX RISING FILTER
    # --------------------------------------------------------

    if USE_ADX_RISING_FILTER:

        # The trigger candle is still forming. To match the realistic
        # backtest logic, compare the two latest CLOSED candles.
        if entry_pos < 2:
            return False

        current_closed_adx = float(
            data.iloc[entry_pos - 1]["ADX"]
        )

        previous_closed_adx = float(
            data.iloc[entry_pos - 2]["ADX"]
        )

        if not np.isfinite(current_closed_adx):
            return False

        if not np.isfinite(previous_closed_adx):
            return False

        if current_closed_adx <= previous_closed_adx:
            return False

    # --------------------------------------------------------
    # UTC SESSION FILTER
    # --------------------------------------------------------

    if USE_SESSION_FILTER:

        if not is_in_utc_session(
            entry_idx
        ):
            return False

    return True


# ============================================================
# TREND FILTER
# ============================================================

def buy_trend_is_valid(
    data,
    start_pos,
    entry_pos
):

    if not USE_TREND_FILTER:
        return True

    consecutive_opposite = 0

    for pos in range(
        start_pos + 1,
        entry_pos + 1
    ):

        current_high = float(
            data.iloc[pos]["high"]
        )

        previous_high = float(
            data.iloc[pos - 1]["high"]
        )

        if current_high > previous_high:

            consecutive_opposite = 0

        else:

            consecutive_opposite += 1

            if (
                consecutive_opposite
                >
                MAX_OPPOSITE_MOVES
            ):

                return False

    return True


def sell_trend_is_valid(
    data,
    start_pos,
    entry_pos
):

    if not USE_TREND_FILTER:
        return True

    consecutive_opposite = 0

    for pos in range(
        start_pos + 1,
        entry_pos + 1
    ):

        current_low = float(
            data.iloc[pos]["low"]
        )

        previous_low = float(
            data.iloc[pos - 1]["low"]
        )

        if current_low < previous_low:

            consecutive_opposite = 0

        else:

            consecutive_opposite += 1

            if (
                consecutive_opposite
                >
                MAX_OPPOSITE_MOVES
            ):

                return False

    return True


# ============================================================
# SETUP DETECTION
#
# Live-trader indexing follows the same index shift used when
# converting "Simple Backtest" into "Simple Trader":
#
#   -1 = latest candle
#   -2 = candle after spike
#   -3 = spike candle
#   -4 = candle before spike
#
# The current candle (-1) is NOT part of the FVG pattern itself.
# It is reserved for the entry-timing rule controlled by
# ENTRY_IMMEDIATELY_AFTER_FVG.
# ============================================================

def detect_buy_setup(data):

    if len(data) < 5:
        return False

    buy1 = (
        data["close"].iloc[-2]
        >
        data["close"].iloc[-3]
    )

    buy2 = (
        data["open"].iloc[-2]
        >
        data["open"].iloc[-3]
    )

    buy3 = (
        data["close"].iloc[-3]
        >
        data["close"].iloc[-4]
    )

    buy4 = (
        data["open"].iloc[-3]
        >
        data["open"].iloc[-4]
    )

    # Optional candle-color filter. The three candles involved in the
    # pattern are: candle before spike (-4), spike (-3), candle after spike (-2).
    # When disabled, no candle-direction requirement is imposed.
    candle_color_ok = (
        (
            (data["close"].iloc[-4] > data["open"].iloc[-4])
            & (data["close"].iloc[-3] > data["open"].iloc[-3])
            & (data["close"].iloc[-2] > data["open"].iloc[-2])
        )
        if USE_CANDLE_COLOR_FILTER
        else True
    )

    p_gap_buy = (
        data["low"].iloc[-2]
        >
        data["high"].iloc[-4]
        +
        P_GAP_PRICE
    )

    spike_buy = (

        (
            data["close"].iloc[-3]
            -
            data["open"].iloc[-3]
        )
        >
        SPIKE_CANDLE_SIZE
        *
        (
            data["close"].iloc[-2]
            -
            data["open"].iloc[-2]
        )

    ) & (

        (
            data["close"].iloc[-3]
            -
            data["open"].iloc[-3]
        )
        >
        SPIKE_CANDLE_SIZE
        *
        (
            data["close"].iloc[-4]
            -
            data["open"].iloc[-4]
        )

    )

    # BUY spike structure: the spike candle must form a local LOW.
    # Low(before) < Low(spike) < Low(after)
    spike_low_structure_ok = (
        data["low"].iloc[-3] > data["low"].iloc[-4]
    ) & (
        data["low"].iloc[-2] > data["low"].iloc[-3]
    )

    return (
        buy1
        & buy2
        & buy3
        & buy4
        & candle_color_ok
        & p_gap_buy
        & spike_buy
        & spike_low_structure_ok
    )


def detect_sell_setup(data):

    if len(data) < 5:
        return False

    sell1 = (
        data["close"].iloc[-2]
        <
        data["close"].iloc[-3]
    )

    sell2 = (
        data["open"].iloc[-2]
        <
        data["open"].iloc[-3]
    )

    sell3 = (
        data["close"].iloc[-3]
        <
        data["close"].iloc[-4]
    )

    sell4 = (
        data["open"].iloc[-3]
        <
        data["open"].iloc[-4]
    )

    # Optional candle-color filter for SELL: all three pattern candles
    # must be bearish when the option is enabled.
    candle_color_ok = (
        (
            (data["close"].iloc[-4] < data["open"].iloc[-4])
            & (data["close"].iloc[-3] < data["open"].iloc[-3])
            & (data["close"].iloc[-2] < data["open"].iloc[-2])
        )
        if USE_CANDLE_COLOR_FILTER
        else True
    )

    p_gap_sell = (
        data["high"].iloc[-2]
        <
        data["low"].iloc[-4]
        -
        P_GAP_PRICE
    )

    spike_sell = (

        (
            data["open"].iloc[-3]
            -
            data["close"].iloc[-3]
        )
        >
        SPIKE_CANDLE_SIZE
        *
        (
            data["open"].iloc[-2]
            -
            data["close"].iloc[-2]
        )

    ) & (

        (
            data["open"].iloc[-3]
            -
            data["close"].iloc[-3]
        )
        >
        SPIKE_CANDLE_SIZE
        *
        (
            data["open"].iloc[-4]
            -
            data["close"].iloc[-4]
        )

    )

    # SELL spike structure: the spike candle must form a local HIGH.
    # High(before) > High(spike) > High(after)
    spike_high_structure_ok = (
        data["high"].iloc[-3] < data["high"].iloc[-4]
    ) & (
        data["high"].iloc[-2] < data["high"].iloc[-3]
    )

    return (
        sell1
        & sell2
        & sell3
        & sell4
        & candle_color_ok
        & p_gap_sell
        & spike_sell
        & spike_high_structure_ok
    )


# ============================================================
# PENDING SETUP
# ============================================================

def find_buy_sl_lower_low(data):
    """Find the nearest LowerLow at or before the candle before the spike.

    A LowerLow has a low strictly below the lows of the immediately
    older and immediately newer candles. Candle color is irrelevant.
    """
    # The spike is data.iloc[-3], so the candle immediately before it is -4.
    # Scan from that candle backward into older history.
    for pos in range(len(data) - 4, 0, -1):
        pivot_low = float(data["low"].iloc[pos])
        older_low = float(data["low"].iloc[pos - 1])
        newer_low = float(data["low"].iloc[pos + 1])

        if pivot_low < older_low and pivot_low < newer_low:
            return pivot_low

    return None


def find_sell_sl_higher_high(data):
    """Find the nearest HigherHigh at or before the candle before the spike.

    A HigherHigh has a high strictly above the highs of the immediately
    older and immediately newer candles. Candle color is irrelevant.
    """
    # The spike is data.iloc[-3], so the candle immediately before it is -4.
    # Scan from that candle backward into older history.
    for pos in range(len(data) - 4, 0, -1):
        pivot_high = float(data["high"].iloc[pos])
        older_high = float(data["high"].iloc[pos - 1])
        newer_high = float(data["high"].iloc[pos + 1])

        if pivot_high > older_high and pivot_high > newer_high:
            return pivot_high

    return None


def find_buy_khakestar_sl(data):
    """Use the nearest older candle BODY intersecting the LowerLow level."""
    pivot_pos = None
    for pos in range(len(data) - 4, 0, -1):
        pivot_low = float(data["low"].iloc[pos])
        if (
            pivot_low < float(data["low"].iloc[pos - 1])
            and pivot_low < float(data["low"].iloc[pos + 1])
        ):
            pivot_pos = pos
            break

    if pivot_pos is None:
        return None

    level = float(data["low"].iloc[pivot_pos])
    # Search from the LowerLow candle backward; ignore wicks/shadows.
    for pos in range(pivot_pos - 1, -1, -1):
        body_low = min(float(data["open"].iloc[pos]), float(data["close"].iloc[pos]))
        body_high = max(float(data["open"].iloc[pos]), float(data["close"].iloc[pos]))
        if body_low <= level <= body_high:
            return float(data["low"].iloc[pos])

    return None


def find_sell_khakestar_sl(data):
    """Use the nearest older candle BODY intersecting the HigherHigh level."""
    pivot_pos = None
    for pos in range(len(data) - 4, 0, -1):
        pivot_high = float(data["high"].iloc[pos])
        if (
            pivot_high > float(data["high"].iloc[pos - 1])
            and pivot_high > float(data["high"].iloc[pos + 1])
        ):
            pivot_pos = pos
            break

    if pivot_pos is None:
        return None

    level = float(data["high"].iloc[pivot_pos])
    # Search from the HigherHigh candle backward; ignore wicks/shadows.
    for pos in range(pivot_pos - 1, -1, -1):
        body_low = min(float(data["open"].iloc[pos]), float(data["close"].iloc[pos]))
        body_high = max(float(data["open"].iloc[pos]), float(data["close"].iloc[pos]))
        if body_low <= level <= body_high:
            return float(data["high"].iloc[pos])

    return None


# Suppress repeated Khakestar SL skip messages for the same setup candle.
# A new candle/setup is still logged normally.
_last_khakestar_skip_log = {
    "BUY": None,
    "SELL": None,
}


def _log_khakestar_skip_once(direction, setup_time, message):
    key = str(setup_time)
    if _last_khakestar_skip_log.get(direction) == key:
        return

    print(message)
    _last_khakestar_skip_log[direction] = key


def create_pending_buy(data):

    # The live setup corresponds to the backtest setup row.
    setup_time = data.index[-1]

    if khakestar_sl:
        sl = find_buy_khakestar_sl(data)
        if sl is None:
            _log_khakestar_skip_once(
                "BUY",
                setup_time,
                "BUY setup skipped: khakestar_sl=True but no older candle "
                "body intersects the LowerLow level."
            )
            return None
    elif USE_LOWERLOW_HIGHERHIGH_SL:
        sl = find_buy_sl_lower_low(data)

        if sl is None:
            _log_state_once(
                ("setup_skipped_lowerlow", "BUY", str(setup_time)),
                "BUY setup skipped: no LowerLow found before the spike."
            )
            return None
    else:
        # Original behavior: low of the candle immediately before the spike.
        sl = float(data["low"].iloc[-4])

    spike_body = abs(
        float(data["close"].iloc[-3])
        -
        float(data["open"].iloc[-3])
    )

    return {
        "direction": "BUY",
        "setup_time": setup_time,
        "setup_pos_time": setup_time,
        "sl": float(sl),
        "spike_body": spike_body,
        "second_entry_active": False,
        "limit_order_placed": False,
        "limit_order_ticket": None,
        "limit_price": None
    }


def create_pending_sell(data):

    setup_time = data.index[-1]

    if khakestar_sl:
        sl = find_sell_khakestar_sl(data)
        if sl is None:
            _log_khakestar_skip_once(
                "SELL",
                setup_time,
                "SELL setup skipped: khakestar_sl=True but no older candle "
                "body intersects the HigherHigh level."
            )
            return None
    elif USE_LOWERLOW_HIGHERHIGH_SL:
        sl = find_sell_sl_higher_high(data)

        if sl is None:
            _log_state_once(
                ("setup_skipped_higherhigh", "SELL", str(setup_time)),
                "SELL setup skipped: no HigherHigh found before the spike."
            )
            return None
    else:
        # Original behavior: high of the candle immediately before the spike.
        sl = float(data["high"].iloc[-4])

    spike_body = abs(
        float(data["open"].iloc[-3])
        -
        float(data["close"].iloc[-3])
    )

    return {
        "direction": "SELL",
        "setup_time": setup_time,
        "setup_pos_time": setup_time,
        "sl": float(sl),
        "spike_body": spike_body,
        "second_entry_active": False,
        "limit_order_placed": False,
        "limit_order_ticket": None,
        "limit_price": None
    }


# ============================================================
# LIMIT ORDER HELPERS
# ============================================================

def _limit_price_for_buy(data):
   
    if LIMIT_ORDER_PRICE_SOURCE == "PULLBACK_LOW":
        return float(data["low"].iloc[-2])
    raise ValueError(
        f"Unsupported LIMIT_ORDER_PRICE_SOURCE: {LIMIT_ORDER_PRICE_SOURCE}"
    )


def _limit_price_for_sell(data):
   
    if LIMIT_ORDER_PRICE_SOURCE == "PULLBACK_LOW":
        return float(data["high"].iloc[-2])
    raise ValueError(
        f"Unsupported LIMIT_ORDER_PRICE_SOURCE: {LIMIT_ORDER_PRICE_SOURCE}"
    )


def _limit_order_price_is_valid(symbol, direction, price):
    tick = mt5.symbol_info_tick(symbol)
    if tick is None:
        return False

    if direction == "BUY":
        return float(price) < float(tick.ask)

    return float(price) > float(tick.bid)



def _ema_value_at(data, pos):
    """Return the EMA value belonging to a specific candle."""
    try:
        value = float(data.iloc[pos]["EMA"])
    except (IndexError, KeyError, TypeError, ValueError):
        return None
    return value if np.isfinite(value) else None


def _price_is_on_correct_ema_side(price, ema, direction):
    """BUY must be strictly above EMA; SELL must be strictly below EMA."""
    if ema is None or not np.isfinite(float(ema)):
        return False
    if direction == "BUY":
        return float(price) > float(ema)
    return float(price) < float(ema)


def _limit_reference_ema(data):
    """Use the EMA from the same completed candle that supplies the limit price."""
    
    if LIMIT_ORDER_PRICE_SOURCE == "PULLBACK_LOW":
        return _ema_value_at(data, -2)
    return None


def _limit_order_state_is_valid(data, pending, direction, entry):
    """Validate a live limit setup without requiring a pullback."""
    sl = float(pending["sl"])

    risk = (entry - sl) if direction == "BUY" else (sl - entry)

    if risk <= 0:
        return None

    if risk > MAX_SL_DISTANCE_PRICE:
        return "INVALID"

    # EMA filter for Limit Order: the limit price itself must be on the
    # correct side of EMA60. The EMA comes from the same completed candle
    # that supplied the configured limit price, so it is stable intrabar.
    if USE_EMA_FILTER:
        limit_ema = _limit_reference_ema(data)
        if not _price_is_on_correct_ema_side(entry, limit_ema, direction):
            return "INVALID"

    try:
        start_pos = data.index.get_loc(pending["setup_pos_time"])
    except KeyError:
        return None

    entry_pos = len(data) - 1

    # A limit order may wait without a pullback, but the trend/filter
    # conditions remain live. In particular, the trend filter can invalidate
    # an outstanding order after MAX_OPPOSITE_MOVES is exceeded.
    if direction == "BUY":
        if not buy_trend_is_valid(data, start_pos, entry_pos):
            return "INVALID"
    else:
        if not sell_trend_is_valid(data, start_pos, entry_pos):
            return "INVALID"

    if not entry_filters_are_valid(data, entry_pos, direction, check_ema=False):
        return "INVALID"

    return {
        "direction": direction,
        "entry": float(entry),
        "sl": sl,
        "risk": risk,
        "setup_time": pending["setup_time"],
        "entry_time": data.index[-1],
        "spike_body": pending["spike_body"]
    }


# ============================================================
# FIND FIRST VALID BUY ENTRY
#
# This is the live equivalent of the Optimized backtest's
# find_first_buy_entry(). It does NOT enter immediately when
# a setup is detected.
# ============================================================

def check_pending_buy(
    symbol,
    data,
    pending
):

    if len(data) < 2:
        return None

    sl = pending["sl"]
    current_candle_time = data.index[-1]

    if LIMIT_ORDER:
        # ENTRY_IMMEDIATELY_AFTER_FVG=True means exactly one limit order may
        # be placed on the candle after the spike. If that candle passes,
        # the pattern expires; no later repricing is allowed.
        if (
            ENTRY_IMMEDIATELY_AFTER_FVG
            and current_candle_time != pending["setup_time"]
        ):
            return "EXPIRED"

        if pending.get("limit_order_placed", False):
            state = Meta.run(
                symbol, False, False, lot, magic=MAGIC,
                pending_action="state"
            )
            if state is None or not state.get("query_ok", False):
                # Never invalidate a live setup because MT5 temporarily failed
                # to answer. Reconcile it on the next polling cycle.
                return None

            order = state.get("order")
            position = state.get("position")
            if order is None:
                # The order may have filled and moved from orders_get() to
                # positions_get(). Invalidate only when both are genuinely absent.
                return None if position is not None else "INVALID"

        try:
            entry = _limit_price_for_buy(data)
        except ValueError as exc:
            print(exc)
            return "INVALID"

        result = _limit_order_state_is_valid(
            data, pending, "BUY", entry
        )

        if result in (None, "INVALID"):
            return result

        # A quote-side mismatch is temporary, not a strategy invalidation.
        # Keep the setup alive and retry on the next poll while it is eligible.
        if not pending.get("limit_order_placed", False) and not _limit_order_price_is_valid(symbol, "BUY", entry):
            _log_state_once(
                ("limit_price_wait", str(pending.get("setup_time")), "BUY"),
                f"{Fore.YELLOW}LIMIT ORDER WAITING | BUY | price:{round(entry, DIGITS)} "
                f"is temporarily on the wrong side of market; setup retained for retry.{Style.RESET_ALL}"
            )
            return None

        result["limit_order"] = True
        result["limit_price"] = entry
        # For PULLBACK_LOW, the reference level is the completed candle
        # immediately before the current candle. Repricing is therefore a
        # once-per-reference-candle operation, not a 0.5-second operation.
        if LIMIT_ORDER_PRICE_SOURCE == "PULLBACK_LOW":
            result["limit_reference_time"] = data.index[-2]
        else:
            result["limit_reference_time"] = pending["setup_time"]
        previous_reference = pending.get("limit_reference_time")
        result["limit_price_changed"] = (
            LIMIT_ORDER_PRICE_SOURCE == "PULLBACK_LOW"
            and previous_reference is not None
            and previous_reference != result["limit_reference_time"]
            and pending.get("limit_price") is not None
            and abs(float(pending["limit_price"]) - entry) > 10 ** (-DIGITS)
        )
        return result

    # Original market-entry logic remains unchanged when LIMIT_ORDER=False.
    if (
        ENTRY_IMMEDIATELY_AFTER_FVG
        and current_candle_time != pending["setup_time"]
    ):
        return "EXPIRED"

    current_low = float(data["low"].iloc[-1])
    current_high = float(data["high"].iloc[-1])
    previous_low = float(data["low"].iloc[-2])

    if ENTRY_IMMEDIATELY_AFTER_FVG:
        reference_level = previous_low
        if not (current_low <= reference_level <= current_high):
            return None
        entry = reference_level
    else:
        if current_low >= previous_low:
            return None
        entry = current_low

    risk = entry - sl
    if risk <= 0:
        return None
    if risk > MAX_SL_DISTANCE_PRICE:
        return "INVALID"

    # EMA filter for Market BUY: the actual pullback/entry price must be
    # strictly above the EMA of the candle used for that pullback.
    if USE_EMA_FILTER:
        ema_pos = -2 if ENTRY_IMMEDIATELY_AFTER_FVG else -1
        pullback_ema = _ema_value_at(data, ema_pos)
        if not _price_is_on_correct_ema_side(entry, pullback_ema, "BUY"):
            return None

    try:
        start_pos = data.index.get_loc(pending["setup_pos_time"])
    except KeyError:
        return None

    entry_pos = len(data) - 1
    if not buy_trend_is_valid(data, start_pos, entry_pos):
        return None
    if not entry_filters_are_valid(data, entry_pos, "BUY"):
        return None

    return {
        "direction": "BUY",
        "entry": entry,
        "sl": sl,
        "risk": risk,
        "setup_time": pending["setup_time"],
        "entry_time": data.index[-1],
        "spike_body": pending["spike_body"]
    }


# ============================================================
# FIND FIRST VALID SELL ENTRY
# ============================================================

def check_pending_sell(
    symbol,
    data,
    pending
):

    if len(data) < 2:
        return None

    sl = pending["sl"]
    current_candle_time = data.index[-1]

    if LIMIT_ORDER:
        if (
            ENTRY_IMMEDIATELY_AFTER_FVG
            and current_candle_time != pending["setup_time"]
        ):
            return "EXPIRED"

        if pending.get("limit_order_placed", False):
            state = Meta.run(
                symbol, False, False, lot, magic=MAGIC,
                pending_action="state"
            )
            if state is None or not state.get("query_ok", False):
                # Never invalidate a live setup because MT5 temporarily failed
                # to answer. Reconcile it on the next polling cycle.
                return None

            order = state.get("order")
            position = state.get("position")
            if order is None:
                # The order may have filled and moved from orders_get() to
                # positions_get(). Invalidate only when both are genuinely absent.
                return None if position is not None else "INVALID"

        try:
            entry = _limit_price_for_sell(data)
        except ValueError as exc:
            print(exc)
            return "INVALID"

        result = _limit_order_state_is_valid(
            data, pending, "SELL", entry
        )

        if result in (None, "INVALID"):
            return result

        # A quote-side mismatch is temporary, not a strategy invalidation.
        # Keep the setup alive and retry on the next poll while it is eligible.
        if not pending.get("limit_order_placed", False) and not _limit_order_price_is_valid(symbol, "SELL", entry):
            _log_state_once(
                ("limit_price_wait", str(pending.get("setup_time")), "SELL"),
                f"{Fore.YELLOW}LIMIT ORDER WAITING | SELL | price:{round(entry, DIGITS)} "
                f"is temporarily on the wrong side of market; setup retained for retry.{Style.RESET_ALL}"
            )
            return None

        result["limit_order"] = True
        result["limit_price"] = entry
        # For PULLBACK_LOW, the reference level is the completed candle
        # immediately before the current candle. Repricing is therefore a
        # once-per-reference-candle operation, not a 0.5-second operation.
        if LIMIT_ORDER_PRICE_SOURCE == "PULLBACK_LOW":
            result["limit_reference_time"] = data.index[-2]
        else:
            result["limit_reference_time"] = pending["setup_time"]
        previous_reference = pending.get("limit_reference_time")
        result["limit_price_changed"] = (
            LIMIT_ORDER_PRICE_SOURCE == "PULLBACK_LOW"
            and previous_reference is not None
            and previous_reference != result["limit_reference_time"]
            and pending.get("limit_price") is not None
            and abs(float(pending["limit_price"]) - entry) > 10 ** (-DIGITS)
        )
        return result

    if (
        ENTRY_IMMEDIATELY_AFTER_FVG
        and current_candle_time != pending["setup_time"]
    ):
        return "EXPIRED"

    current_high = float(data["high"].iloc[-1])
    current_low = float(data["low"].iloc[-1])
    previous_high = float(data["high"].iloc[-2])

    if ENTRY_IMMEDIATELY_AFTER_FVG:
        reference_level = previous_high
        if not (current_low <= reference_level <= current_high):
            return None
        entry = reference_level
    else:
        if current_high <= previous_high:
            return None
        entry = current_high

    risk = sl - entry
    if risk <= 0:
        return None
    if risk > MAX_SL_DISTANCE_PRICE:
        return "INVALID"

    # EMA filter for Market SELL: the actual pullback/entry price must be
    # strictly below the EMA of the candle used for that pullback.
    if USE_EMA_FILTER:
        ema_pos = -2 if ENTRY_IMMEDIATELY_AFTER_FVG else -1
        pullback_ema = _ema_value_at(data, ema_pos)
        if not _price_is_on_correct_ema_side(entry, pullback_ema, "SELL"):
            return None

    try:
        start_pos = data.index.get_loc(pending["setup_pos_time"])
    except KeyError:
        return None

    entry_pos = len(data) - 1
    if not sell_trend_is_valid(data, start_pos, entry_pos):
        return None
    if not entry_filters_are_valid(data, entry_pos, "SELL"):
        return None

    return {
        "direction": "SELL",
        "entry": entry,
        "sl": sl,
        "risk": risk,
        "setup_time": pending["setup_time"],
        "entry_time": data.index[-1],
        "spike_body": pending["spike_body"]
    }


# ============================================================
# SECOND ENTRY
# ============================================================

def get_second_entry(
    direction,
    entry,
    risk
):

    if direction == "BUY":

        return entry - risk / 2

    return entry + risk / 2


# ============================================================
# TRADE STATE
# ============================================================

def get_trade_state(symbol, magic=MAGIC):
    """Read live MT5 position state without confusing query failure with no position."""
    try:
        positions = mt5.positions_get(symbol=symbol)
    except BaseException as exc:
        _log_state_once(
            ("trade_state_error", symbol),
            f"{Fore.YELLOW}TRADE STATE | positions_get exception for {symbol}: "
            f"{exc} -> cycle skipped{Style.RESET_ALL}"
        )
        return None, None

    if positions is None:
        _log_state_once(
            ("trade_state_error", symbol),
            f"{Fore.YELLOW}TRADE STATE | positions_get failed for {symbol}: "
            f"{mt5.last_error()} -> cycle skipped{Style.RESET_ALL}"
        )
        return None, None

    _clear_state_log(("trade_state_error", symbol))
    matching = [
        pos for pos in positions
        if int(getattr(pos, "magic", -1)) == int(magic)
    ]

    if not matching:
        return False, None

    columns = [
        "ticket", "position", "symbol", "volume", "magic",
        "profit", "price", "tp", "sl", "trade_size", "time_open"
    ]
    rows = []
    for pos in matching:
        info = mt5.symbol_info(pos.symbol)
        contract_size = (
            float(info.trade_contract_size)
            if info is not None
            else 0.0
        )
        rows.append([
            pos.ticket, pos.type, pos.symbol, pos.volume, pos.magic,
            pos.profit, pos.price_open, pos.tp, pos.sl, contract_size, int(getattr(pos, "time", 0))
        ])

    row = pd.DataFrame(rows, columns=columns)
    denominator = row["price"] * row["trade_size"] * row["volume"]
    row["profit %"] = np.where(denominator != 0, row["profit"] / denominator, 0.0)
    return True, row.reset_index(drop=True)



def _duration_tp_from_initial(entry, initial_tp, remaining_pct):
    """Return a TP leaving remaining_pct of the ORIGINAL TP-to-entry distance."""
    return entry + ((initial_tp - entry) * (float(remaining_pct) / 100.0))


def _duration_sl_toward_entry(entry, initial_sl, to_entry_pct):
    """Move SL by to_entry_pct of the ORIGINAL SL-to-entry distance."""
    return entry + ((initial_sl - entry) * (1.0 - (float(to_entry_pct) / 100.0)))


def manage_trade_duration(symbol, position_row, lot, magic=MAGIC, current_candle_time=None):
    """
    Manage an already-open Entry-1 position according to elapsed candle count.

    TP stages are always calculated from the initial TP captured for this ticket,
    so Stage 2 leaves 25% of the original target distance instead of compounding
    another reduction from the Stage-1 TP. SL stages are likewise measured from
    the initial SL captured for this ticket.

    Returns:
        "OPEN"   -> position remains open
        "CLOSED" -> stage 3 close was requested/executed
        None     -> management could not safely complete this cycle
    """
    if not USE_TRADE_DURATION_MANAGEMENT or position_row is None or position_row.empty:
        return "OPEN"

    row = position_row.iloc[0]
    ticket = int(row["ticket"])
    direction_buy = int(row["position"]) == int(mt5.POSITION_TYPE_BUY)
    entry = float(row["price"])
    current_tp = float(row["tp"] or 0.0)
    current_sl = float(row["sl"] or 0.0)
    opened_epoch = int(row.get("time_open", 0) or 0)

    if opened_epoch <= 0:
        _log_state_once(("duration_open_time_missing", ticket), f"{Fore.YELLOW}DURATION MANAGEMENT | ticket {ticket}: open time unavailable; skipping cycle.{Style.RESET_ALL}")
        return None

    _timeframe_seconds = {
        mt5.TIMEFRAME_M1: 60, mt5.TIMEFRAME_M2: 120, mt5.TIMEFRAME_M3: 180,
        mt5.TIMEFRAME_M4: 240, mt5.TIMEFRAME_M5: 300, mt5.TIMEFRAME_M6: 360,
        mt5.TIMEFRAME_M10: 600, mt5.TIMEFRAME_M12: 720, mt5.TIMEFRAME_M15: 900,
        mt5.TIMEFRAME_M20: 1200, mt5.TIMEFRAME_M30: 1800, mt5.TIMEFRAME_H1: 3600,
        mt5.TIMEFRAME_H2: 7200, mt5.TIMEFRAME_H3: 10800, mt5.TIMEFRAME_H4: 14400,
        mt5.TIMEFRAME_H6: 21600, mt5.TIMEFRAME_H8: 28800, mt5.TIMEFRAME_H12: 43200,
        mt5.TIMEFRAME_D1: 86400, mt5.TIMEFRAME_W1: 604800, mt5.TIMEFRAME_MN1: 2592000,
    }
    timeframe_seconds = _timeframe_seconds.get(TIMEFRAME)
    if timeframe_seconds is None:
        _log_state_once(("duration_timeframe_unsupported", ticket), f"{Fore.YELLOW}DURATION MANAGEMENT | unsupported TIMEFRAME {TIMEFRAME}; skipping cycle.{Style.RESET_ALL}")
        return None

    # IMPORTANT: count chart candles from the first candle observed while this
    # ticket is confirmed as an active position. This deliberately prevents a
    # stale timestamp, timezone mismatch, or delayed fill-state transition from
    # triggering Stage 1 immediately after entry.
    #
    # MT5 rate timestamps are returned as naive UTC timestamps by Meta.GetRates.
    # Convert them consistently to Unix epoch; do not fall back to wall-clock
    # elapsed time when the candle timestamp is unavailable.
    if current_candle_time is None:
        _log_state_once(
            ("duration_candle_time_missing", ticket),
            f"{Fore.YELLOW}DURATION MANAGEMENT | ticket {ticket}: current candle time unavailable; "
            f"skipping safely.{Style.RESET_ALL}"
        )
        return None

    try:
        candle_ts = pd.Timestamp(current_candle_time)
        if candle_ts.tzinfo is None:
            candle_ts = candle_ts.tz_localize("UTC")
        else:
            candle_ts = candle_ts.tz_convert("UTC")
        current_candle_epoch = float(candle_ts.timestamp())
    except (TypeError, ValueError, OverflowError) as exc:
        _log_state_once(
            ("duration_candle_time_invalid", ticket),
            f"{Fore.YELLOW}DURATION MANAGEMENT | ticket {ticket}: invalid candle timestamp "
            f"{current_candle_time!r} ({exc}); skipping safely.{Style.RESET_ALL}"
        )
        return None

    # On the first observation, save original TP/SL and establish a candle
    # baseline, then EXIT this cycle without modifying the position. Stage 1
    # can only run after at least DURATION_STAGE1_CANDLES complete candle
    # intervals have elapsed from this baseline.
    if ticket not in duration_tracking_start_candles:
        if current_tp <= 0 or current_sl <= 0:
            _log_state_once(
                ("duration_initial_prices_missing", ticket),
                f"{Fore.YELLOW}DURATION MANAGEMENT | cannot capture original TP/SL "
                f"for ticket {ticket}; skipping safely.{Style.RESET_ALL}"
            )
            return None

        duration_tracking_start_candles[ticket] = current_candle_epoch
        duration_initial_prices[ticket] = {"tp": current_tp, "sl": current_sl}
        print(
            f"{Fore.CYAN}DURATION MANAGEMENT | TRACKING STARTED | "
            f"{('BUY' if direction_buy else 'SELL')} ticket:{ticket} | "
            f"baseline candle:{candle_ts.strftime('%Y-%m-%d %H:%M:%S')} UTC | "
            f"Stage 1 earliest after {DURATION_STAGE1_CANDLES} complete candles. "
            f"No SL/TP change on this cycle.{Style.RESET_ALL}"
        )
        return "OPEN"

    baseline_epoch = float(duration_tracking_start_candles[ticket])
    elapsed_candles = max(
        0.0,
        (current_candle_epoch - baseline_epoch) / float(timeframe_seconds)
    )
    completed_candles = int(elapsed_candles)

    # Do not act unless the current candle has advanced by the configured
    # number of full candle intervals from the tracking baseline.
    if completed_candles < int(DURATION_STAGE1_CANDLES):
        return "OPEN"

    # Original levels were captured when the candle baseline was initialized.
    # Subsequent stages always use these stored values, never compounded levels.
    if ticket not in duration_initial_prices:
        _log_state_once(
            ("duration_initial_prices_missing", ticket),
            f"{Fore.YELLOW}DURATION MANAGEMENT | ticket {ticket}: original TP/SL state missing; "
            f"skipping safely.{Style.RESET_ALL}"
        )
        return None

    initial_tp = float(duration_initial_prices[ticket]["tp"])
    initial_sl = float(duration_initial_prices[ticket]["sl"])

    # Stage 3 has priority; close through Meta.run and let the usual state
    # reconciliation confirm the position is actually gone.
    if completed_candles >= int(DURATION_STAGE3_CANDLES):
        result = Meta.run(
            symbol, False, False, lot, magic=magic,
            position_action="close", position_ticket=ticket,
        )
        if result is not None and getattr(result, "retcode", None) in (
            mt5.TRADE_RETCODE_DONE, mt5.TRADE_RETCODE_DONE_PARTIAL, mt5.TRADE_RETCODE_PLACED,
        ):
            print(
                f"{Fore.YELLOW}DURATION MANAGEMENT | STAGE 3 | "
                f"{('BUY' if direction_buy else 'SELL')} ticket:{ticket} | "
                f"completed:{completed_candles} candles | elapsed:{elapsed_candles:.2f} | POSITION CLOSE REQUEST ACCEPTED{Style.RESET_ALL}"
            )
            return "CLOSED"
        _log_state_once(
            ("duration_stage3_failed", ticket),
            f"{Fore.YELLOW}DURATION MANAGEMENT | STAGE 3 CLOSE FAILED | "
            f"ticket:{ticket} | completed:{completed_candles} | elapsed:{elapsed_candles:.2f} candles | "
            f"result:{getattr(result, 'comment', 'None')}{Style.RESET_ALL}"
        )
        return None

    if current_tp <= 0 or current_sl <= 0:
        _log_state_once(("duration_current_prices_invalid", ticket), f"{Fore.YELLOW}DURATION MANAGEMENT | invalid current TP/SL for ticket {ticket}; skipping cycle.{Style.RESET_ALL}")
        return None

    # Stage 2: set target from ORIGINAL TP and SL from ORIGINAL SL. If Stage 1
    # was not observed in this process (e.g. a delayed first poll), apply it first.
    if completed_candles >= int(DURATION_STAGE2_CANDLES) and ticket not in duration_stage2_tickets:
        if ticket not in duration_stage1_tickets:
            stage1_tp = _duration_tp_from_initial(entry, initial_tp, DURATION_STAGE1_TP_REMAINING_PCT)
            stage1_sl = _duration_sl_toward_entry(entry, initial_sl, DURATION_STAGE1_SL_TO_ENTRY_PCT)
            stage1_result = Meta.run(
                symbol, False, False, lot, magic=magic,
                position_action="modify", position_ticket=ticket,
                position_sl=stage1_sl, position_tp=stage1_tp,
            )
            if stage1_result is not None and getattr(stage1_result, "retcode", None) in (
                mt5.TRADE_RETCODE_DONE, mt5.TRADE_RETCODE_PLACED,
            ):
                duration_stage1_tickets.add(ticket)
                print(
                    f"{Fore.CYAN}DURATION MANAGEMENT | STAGE 1 | "
                    f"{('BUY' if direction_buy else 'SELL')} ticket:{ticket} | "
                    f"completed:{completed_candles} | elapsed:{elapsed_candles:.2f} candles | "
                    f"TP:{round(current_tp, DIGITS)} -> {round(stage1_tp, DIGITS)} "
                    f"(remaining {DURATION_STAGE1_TP_REMAINING_PCT:.1f}% of initial) | "
                    f"SL:{round(current_sl, DIGITS)} -> {round(stage1_sl, DIGITS)}{Style.RESET_ALL}"
                )
            else:
                _log_state_once(("duration_stage1_failed", ticket), f"{Fore.YELLOW}DURATION MANAGEMENT | STAGE 1 MODIFY FAILED | ticket:{ticket} | result:{getattr(stage1_result, 'comment', 'None')}{Style.RESET_ALL}")
            return "OPEN"

        new_tp = _duration_tp_from_initial(entry, initial_tp, DURATION_STAGE2_TP_REMAINING_PCT)
        new_sl = _duration_sl_toward_entry(entry, initial_sl, DURATION_STAGE2_SL_TO_ENTRY_PCT)
        result = Meta.run(
            symbol, False, False, lot, magic=magic,
            position_action="modify", position_ticket=ticket,
            position_sl=new_sl, position_tp=new_tp,
        )
        if result is not None and getattr(result, "retcode", None) in (
            mt5.TRADE_RETCODE_DONE, mt5.TRADE_RETCODE_PLACED,
        ):
            duration_stage2_tickets.add(ticket)
            print(
                f"{Fore.CYAN}DURATION MANAGEMENT | STAGE 2 | "
                f"{('BUY' if direction_buy else 'SELL')} ticket:{ticket} | "
                f"elapsed:{elapsed_candles:.2f} candles | "
                f"TP:{round(current_tp, DIGITS)} -> {round(new_tp, DIGITS)} "
                f"(remaining {DURATION_STAGE2_TP_REMAINING_PCT:.1f}% of initial) | "
                f"SL:{round(current_sl, DIGITS)} -> {round(new_sl, DIGITS)}{Style.RESET_ALL}"
            )
            return "OPEN"
        _log_state_once(("duration_stage2_failed", ticket), f"{Fore.YELLOW}DURATION MANAGEMENT | STAGE 2 MODIFY FAILED | ticket:{ticket} | result:{getattr(result, 'comment', 'None')}{Style.RESET_ALL}")
        return None

    # Stage 1: only once per ticket, even though the main loop polls every 0.5s.
    if completed_candles >= int(DURATION_STAGE1_CANDLES) and ticket not in duration_stage1_tickets:
        new_tp = _duration_tp_from_initial(entry, initial_tp, DURATION_STAGE1_TP_REMAINING_PCT)
        new_sl = _duration_sl_toward_entry(entry, initial_sl, DURATION_STAGE1_SL_TO_ENTRY_PCT)
        result = Meta.run(
            symbol, False, False, lot, magic=magic,
            position_action="modify", position_ticket=ticket,
            position_sl=new_sl, position_tp=new_tp,
        )
        if result is not None and getattr(result, "retcode", None) in (
            mt5.TRADE_RETCODE_DONE, mt5.TRADE_RETCODE_PLACED,
        ):
            duration_stage1_tickets.add(ticket)
            print(
                f"{Fore.CYAN}DURATION MANAGEMENT | STAGE 1 | "
                f"{('BUY' if direction_buy else 'SELL')} ticket:{ticket} | "
                f"elapsed:{elapsed_candles:.2f} candles | "
                f"TP:{round(current_tp, DIGITS)} -> {round(new_tp, DIGITS)} "
                f"(remaining {DURATION_STAGE1_TP_REMAINING_PCT:.1f}% of initial) | "
                f"SL:{round(current_sl, DIGITS)} -> {round(new_sl, DIGITS)}{Style.RESET_ALL}"
            )
        else:
            _log_state_once(("duration_stage1_failed", ticket), f"{Fore.YELLOW}DURATION MANAGEMENT | STAGE 1 MODIFY FAILED | ticket:{ticket} | result:{getattr(result, 'comment', 'None')}{Style.RESET_ALL}")

    return "OPEN"


def get_second_trade_state(symbol):
    # The second entry has its own magic and its own state.
    # A pending order is tracked separately from an active position.
    position_exists, position_row = get_trade_state(
        symbol,
        SECOND_ENTRY_MAGIC
    )

    pending_exists = False
    pending_row = None

    try:
        orders = mt5.orders_get(symbol=symbol)

        if orders is None:
            _log_state_once(
                ("second_trade_state_error", symbol),
                f"get_second_trade_state: orders_get failed for {symbol}: {mt5.last_error()}"
            )
        else:
            _clear_state_log(("second_trade_state_error", symbol))
            second_orders = [
                order
                for order in orders
                if int(order.magic) == SECOND_ENTRY_MAGIC
            ]

            if len(second_orders) > 0:
                pending_exists = True
                pending_row = second_orders[0]

    except BaseException as e:
        _log_state_once(
            ("second_trade_state_error", symbol),
            "An exception has occurred in "
            f"get_second_trade_state: {str(e)}"
        )

    return (
        position_exists,
        position_row,
        pending_exists,
        pending_row
    )


def cancel_second_pending_order(symbol, pending_row):
    if pending_row is None:
        return

    try:
        request = {
            "action": mt5.TRADE_ACTION_REMOVE,
            "order": int(pending_row.ticket),
            "symbol": symbol
        }

        result = mt5.order_send(request)

        if result is not None:
            print(
                "Second entry pending order removed:",
                result.comment
            )

    except BaseException as e:
        print(
            "An exception has occurred in "
            f"cancel_second_pending_order: {str(e)}"
        )


# ============================================================
# RISK-BASED LOT SIZING
# ============================================================

def get_consecutive_tp_streak(symbol, magic=MAGIC):
    """Return the latest consecutive profitable TP-closed SP2L positions.

    MT5 brokers may assign a different magic number to an exit deal than to
    its opening deal. Therefore, identify SP2L positions by *any* deal in the
    position having MAGIC / SECOND_ENTRY_MAGIC, then collect every deal for
    that position_id (including exit deals whose magic is 0 or different).

    The complete position P/L includes profit, commission, swap and fee from
    all its deals. A net loss always resets the streak, even if the broker's
    DEAL_REASON is not reported as DEAL_REASON_SL. Only a net-profitable
    position whose final exit reason is TP increments the streak. Other
    profitable exits break the consecutive-TP sequence without counting as
    a TP.
    """
    try:
        now_utc = datetime.now(timezone.utc)
        deals = mt5.history_deals_get(
            datetime(2000, 1, 1, tzinfo=timezone.utc),
            now_utc + timedelta(seconds=1)
        )
    except BaseException as exc:
        print(
            f"RISK SIZING | deal history unavailable ({exc}); "
            "using base risk percentage."
        )
        return 0

    if deals is None:
        print(
            f"RISK SIZING | deal history query failed {mt5.last_error()}; "
            "using base risk percentage."
        )
        return 0

    target_magics = {int(MAGIC), int(SECOND_ENTRY_MAGIC), int(magic)}
    exit_entries = {
        getattr(mt5, "DEAL_ENTRY_OUT", 1),
        getattr(mt5, "DEAL_ENTRY_OUT_BY", 3),
        getattr(mt5, "DEAL_ENTRY_INOUT", 2),
    }

    # Group the entire account history by MT5 position identifier first.
    # Do not filter individual exit deals by magic: some brokers put magic=0
    # on the closing deal even though the opening deal belongs to SP2L.
    position_deals = {}
    for deal in deals:
        if str(getattr(deal, "symbol", "")) != str(symbol):
            continue
        position_id = int(getattr(deal, "position_id", 0) or 0)
        if position_id <= 0:
            continue
        position_deals.setdefault(position_id, []).append(deal)

    completed_positions = []
    for position_id, group in position_deals.items():
        # The opening deal (or another deal in the position) must identify
        # this position as belonging to SP2L / its optional second entry.
        if not any(int(getattr(d, "magic", -1)) in target_magics for d in group):
            continue

        exits = [
            d for d in group
            if int(getattr(d, "entry", -1)) in exit_entries
        ]
        if not exits:
            continue

        exits.sort(
            key=lambda d: (
                int(getattr(d, "time_msc", 0) or 0),
                int(getattr(d, "time", 0) or 0),
                int(getattr(d, "ticket", 0) or 0),
            )
        )
        last_exit = exits[-1]

        # Sum the complete position result, including entry-side costs.
        net_result = 0.0
        for d in group:
            for field in ("profit", "commission", "swap", "fee"):
                try:
                    net_result += float(getattr(d, field, 0.0) or 0.0)
                except (TypeError, ValueError):
                    pass

        completed_positions.append({
            "position_id": position_id,
            "time_msc": int(getattr(last_exit, "time_msc", 0) or 0),
            "time": int(getattr(last_exit, "time", 0) or 0),
            "ticket": int(getattr(last_exit, "ticket", 0) or 0),
            "net_result": net_result,
            "reason": int(getattr(last_exit, "reason", -1)),
        })

    completed_positions.sort(
        key=lambda item: (item["time_msc"], item["time"], item["ticket"])
    )

    tp_reason = int(getattr(mt5, "DEAL_REASON_TP", 5))
    streak = 0
    for item in reversed(completed_positions):
        net_result = item["net_result"]
        reason = item["reason"]

        if net_result < -1e-8:
            # Net loss is authoritative: reset even if broker reason metadata
            # is missing, inconsistent, or reports a non-SL close reason.
            print(
                f"RISK STREAK | RESET | position:{item['position_id']} "
                f"net:{net_result:.2f} | exit_reason:{reason}"
            )
            break

        if net_result > 1e-8 and reason == tp_reason:
            streak += 1
            continue

        # Manual close, duration close, break-even, or any non-TP outcome
        # breaks consecutiveness; it must not be counted as a TP.
        print(
            f"RISK STREAK | BREAK | position:{item['position_id']} "
            f"net:{net_result:.2f} | exit_reason:{reason}"
        )
        break

    return streak


def get_effective_risk_percent(symbol, magic=MAGIC):
    """Base equity-risk percentage plus optional consecutive-TP increments, capped."""
    base_pct = float(RISK_PERCENT_PER_TRADE)
    if not math.isfinite(base_pct) or base_pct <= 0:
        raise ValueError("RISK_PERCENT_PER_TRADE must be a positive number")
    if not INCREASE_RISK_AFTER_TP:
        return min(base_pct, float(MAX_RISK_PERCENT)), 0

    streak = get_consecutive_tp_streak(symbol, magic)
    step = max(0.0, float(RISK_PERCENT_STEP_AFTER_TP))
    max_pct = float(MAX_RISK_PERCENT)
    if not math.isfinite(max_pct) or max_pct <= 0:
        raise ValueError("MAX_RISK_PERCENT must be a positive number")
    effective_pct = min(base_pct + streak * step, max_pct)
    return effective_pct, streak


def calculate_risk_based_lot(symbol, direction, entry_price, stop_loss, base_lot, magic=MAGIC):
    """Calculate lot from equity risk budget and MT5's account-currency P/L estimate.

    Returns (lot, risk_percent, tp_streak, risk_cash). If the risk-sized lot is
    below broker minimum, the configured base lot is used as a fixed fallback;
    lot=None means no valid fallback lot fits broker/margin constraints.
    """
    try:
        entry_price = float(entry_price)
        stop_loss = float(stop_loss)
        if not math.isfinite(entry_price) or not math.isfinite(stop_loss) or entry_price <= 0 or stop_loss <= 0:
            raise ValueError("entry/SL is not a positive finite price")
        if direction == "BUY" and stop_loss >= entry_price:
            raise ValueError("BUY stop loss must be below entry")
        if direction == "SELL" and stop_loss <= entry_price:
            raise ValueError("SELL stop loss must be above entry")

        account = mt5.account_info()
        info = mt5.symbol_info(symbol)
        if account is None or info is None:
            raise RuntimeError("MT5 account or symbol information unavailable")
        equity = float(account.equity)
        free_margin = float(account.margin_free)
        if not math.isfinite(equity) or equity <= 0:
            raise ValueError("account equity is not positive")

        risk_pct, streak = get_effective_risk_percent(symbol, magic)
        risk_cash = equity * risk_pct / 100.0
        order_type = mt5.ORDER_TYPE_BUY if direction == "BUY" else mt5.ORDER_TYPE_SELL
        loss_per_lot_result = mt5.order_calc_profit(order_type, symbol, 1.0, entry_price, stop_loss)
        if loss_per_lot_result is None:
            raise RuntimeError(f"order_calc_profit failed: {mt5.last_error()}")
        loss_per_lot = abs(float(loss_per_lot_result))
        if not math.isfinite(loss_per_lot) or loss_per_lot <= 0:
            raise ValueError("calculated SL loss for 1.0 lot is zero or invalid")

        raw_lot = risk_cash / loss_per_lot
        step = float(getattr(info, "volume_step", 0.0) or 0.0)
        min_lot = float(getattr(info, "volume_min", 0.0) or 0.0)
        max_lot = float(getattr(info, "volume_max", 0.0) or 0.0)
        if step <= 0 or min_lot <= 0 or max_lot <= 0:
            raise ValueError("broker volume_min/volume_max/volume_step is invalid")

        precision_text = f"{step:.8f}".rstrip("0").rstrip(".")
        precision = len(precision_text.split(".")[1]) if "." in precision_text else 0
        lot = round(math.floor(raw_lot / step + 1e-12) * step, precision)
        lot = min(lot, max_lot)
        minimum_lot_fallback = False
        if lot < min_lot:
            # A risk-sized volume below the broker minimum must not silently
            # disable trading. Fall back to the configured fixed base lot
            # (normally LOT=0.01), raised only when the broker itself requires
            # a larger minimum/step. Margin is still checked below.
            requested_fallback = max(float(base_lot), min_lot)
            fallback_steps = math.ceil(requested_fallback / step - 1e-12)
            fallback_lot = round(fallback_steps * step, precision)
            if fallback_lot < min_lot:
                fallback_lot = round(math.ceil(min_lot / step - 1e-12) * step, precision)
            if fallback_lot > max_lot:
                print(
                    f"RISK SIZING | SKIP {direction} | fixed fallback lot {fallback_lot} "
                    f"exceeds broker maximum {max_lot}."
                )
                return None, risk_pct, streak, risk_cash
            lot = fallback_lot
            minimum_lot_fallback = True

        # Check free margin and reduce by broker volume step if needed.
        if free_margin <= 0:
            print("RISK SIZING | SKIP | no free margin available.")
            return None, risk_pct, streak, risk_cash
        while lot >= min_lot:
            margin_required = mt5.order_calc_margin(order_type, symbol, lot, entry_price)
            if margin_required is None:
                raise RuntimeError(f"order_calc_margin failed: {mt5.last_error()}")
            if float(margin_required) <= free_margin:
                break
            lot = round(lot - step, precision)
        if lot < min_lot:
            print("RISK SIZING | SKIP | no valid lot fits both risk budget and free margin.")
            return None, risk_pct, streak, risk_cash

        estimated_loss = abs(float(mt5.order_calc_profit(order_type, symbol, lot, entry_price, stop_loss)))
        if minimum_lot_fallback:
            print(
                f"RISK SIZING | MINIMUM-LOT FALLBACK | {direction} | "
                f"equity:{equity:.2f} | calculated lot:{raw_lot:.5f} is below "
                f"broker minimum:{min_lot} | using fixed fallback lot:{lot} "
                f"(configured base lot:{base_lot})."
            )
        print(
            f"RISK SIZING | {direction} | equity:{equity:.2f} | risk:{risk_pct:.2f}% "
            f"({risk_cash:.2f}) | consecutive TP:{streak} | entry:{entry_price:.{DIGITS}f} "
            f"SL:{stop_loss:.{DIGITS}f} | lot:{lot} | estimated SL loss:{estimated_loss:.2f}"
        )
        return lot, risk_pct, streak, risk_cash

    except BaseException as exc:
        print(f"RISK SIZING | ERROR -> trade skipped safely: {exc}")
        return None, None, None, None


# ============================================================
# Optimized SP2L STRATEGY
#
# Returns:
#
#   preBuy
#   preSell
#   status
#   sl
#   tp
#   pending_setup
#   trade_setup
#
# pending_setup is deliberately kept separate from status.
# A pending setup is NOT an open position.
# ============================================================

def Strategy(
    symbol,
    preBuy,
    preSell,
    status,
    pending_setup,
    data=None,
    last_setup_time=None,
    last_setup_time_ref=None
):

    # The main loop must receive consumed setup timestamps even when a setup
    # becomes INVALID/EXPIRED inside Strategy. A normal parameter assignment is
    # local to this function and was previously lost between 0.5-second polls.
    if last_setup_time_ref is None:
        last_setup_time_ref = [last_setup_time]

    sl = 0
    tp = 0
    trade_setup = None

    # A setup belongs to the candle on which it is detected. Once that
    # setup has produced a trade, the same candle must never be allowed
    # to create/consume the same pattern again. This is especially
    # important when TP/SL is hit intrabar and the position is already
    # closed before the next 0.5-second polling cycle.
    current_candle_time = data.index[-1] if data is not None and not data.empty else None

    # Full market-data processing is performed by the main loop only
    # when a new candle appears. Between candles, the main loop passes
    # the cached data after updating only the latest candle.
    if data is None:
        data = get_data(symbol)

    if data is None:
        return (
            preBuy,
            preSell,
            status,
            sl,
            tp,
            pending_setup,
            trade_setup
        )

    # ========================================================
    # If a position is already open, do not search for another
    # setup.
    # ========================================================

    if status:

        return (
            preBuy,
            preSell,
            status,
            sl,
            tp,
            pending_setup,
            trade_setup
        )

    # ========================================================
    # PENDING SETUP
    #
    # This is the key difference from Simple Trader.
    # The setup waits for the first valid entry.
    # ========================================================

    if pending_setup is not None:

        direction = pending_setup["direction"]

        if direction == "BUY":

            result = check_pending_buy(
                symbol,
                data,
                pending_setup
            )

        else:

            result = check_pending_sell(
                symbol,
                data,
                pending_setup
            )

        if result == "INVALID":

            # Consume the setup regardless of whether a pending order was ever placed.
            # last_setup_time is the strategy's single-use/re-entry guard, not merely
            # a log de-duplication flag.
            invalid_setup_time = pending_setup.get("setup_time")
            if invalid_setup_time is not None:
                last_setup_time = invalid_setup_time
                last_setup_time_ref[0] = invalid_setup_time

            if LIMIT_ORDER and pending_setup.get("limit_order_placed", False):
                ticket = pending_setup.get("limit_order_ticket")
                if ticket is not None:
                    Meta.run(symbol, False, False, lot, magic=MAGIC, pending_action="cancel", pending_ticket=ticket)
                print(
                    f"{Fore.YELLOW}LIMIT ORDER CANCELLED -> setup invalidated"
                    f"{Style.RESET_ALL}"
                )

            pending_setup = None

        elif result == "EXPIRED":

            # The setup is single-use even if the order's final broker state
            # takes another poll to settle.
            last_setup_time = pending_setup["setup_time"]
            last_setup_time_ref[0] = last_setup_time

            if LIMIT_ORDER and pending_setup.get("limit_order_placed", False):
                ticket = pending_setup.get("limit_order_ticket")

                # A pending limit can fill while MT5 is processing a cancel
                # request. Never clear the local setup merely because cancel
                # was attempted: first reconcile the authoritative MT5 state.
                if ticket is not None:
                    cancel_result = Meta.run(
                        symbol, False, False, lot, magic=MAGIC,
                        pending_action="cancel", pending_ticket=ticket
                    )

                state = Meta.run(
                    symbol, False, False, lot, magic=MAGIC,
                    pending_action="state"
                )

                if state is None or not state.get("query_ok", False):
                    _log_state_once(
                        ("limit_expiry_unconfirmed", ticket),
                        f"{Fore.YELLOW}LIMIT ORDER EXPIRY UNCONFIRMED | ticket:{ticket} | MT5 state unavailable; keeping local setup to avoid losing a possible fill.{Style.RESET_ALL}"
                    )
                    # Keep pending_setup. The next polling cycle will reconcile
                    # again; no replacement order can be submitted meanwhile.

                elif state.get("position") is not None:
                    _clear_state_log(("limit_expiry_unconfirmed", ticket))
                    _clear_state_log(("limit_expiry_cancel_unconfirmed", ticket))
                    _log_state_once(
                        ("limit_filled_during_expiry", ticket),
                        f"{Fore.GREEN}LIMIT ORDER FILLED DURING EXPIRY/CANCEL | ticket:{ticket} | preserving setup for position-state reconciliation.{Style.RESET_ALL}"
                    )
                    # Keep pending_setup so the main loop's existing
                    # position_exists and not status handler can promote this
                    # fill to an active SP2L position.

                elif state.get("order") is not None:
                    _clear_state_log(("limit_expiry_unconfirmed", ticket))
                    _log_state_once(
                        ("limit_expiry_cancel_unconfirmed", ticket),
                        f"{Fore.YELLOW}LIMIT ORDER CANCEL NOT CONFIRMED | ticket:{ticket} | order still exists; will retry.{Style.RESET_ALL}"
                    )
                    # Cancel may have returned Invalid request because the
                    # order changed state or the request did not settle.
                    # Do not falsely report it as cancelled.

                else:
                    _clear_state_log(("limit_expiry_unconfirmed", ticket))
                    _clear_state_log(("limit_expiry_cancel_unconfirmed", ticket))
                    _log_state_once(
                        ("limit_expired_confirmed", ticket),
                        f"{Fore.YELLOW}LIMIT ORDER EXPIRED -> MT5 confirms no pending order and no open position.{Style.RESET_ALL}"
                    )
                    pending_setup = None

            else:
                pending_setup = None

        elif result is not None:

            entry = result["entry"]
            sl = result["sl"]
            risk = result["risk"]

            if LIMIT_ORDER:
                new_limit_price = float(result["limit_price"])

                if pending_setup.get("limit_order_placed", False):
                    # The order is already sitting in MT5. Do not place it
                    # again. Only update its price when the configured source
                    # is PULLBACK_LOW and the reference candle has advanced.
                    if result.get("limit_price_changed", False):
                        # A BUY_LIMIT must remain below Ask and a SELL_LIMIT
                        # above Bid. If the newly calculated candle level is
                        # already on the market/inside the spread, that is a
                        # broker-price condition, not an SP2L invalidation.
                        # Keep the existing valid pending order alive and wait
                        # for the next reference candle.
                        if not _limit_order_price_is_valid(symbol, direction, new_limit_price):
                            pending_setup["limit_reference_time"] = result.get("limit_reference_time")
                            print(
                                f"{Fore.YELLOW}LIMIT ORDER NOT REPRICED | "
                                f"{direction} | new price:{round(new_limit_price, DIGITS)} "
                                f"is already on the market side; existing order retained."
                                f"{Style.RESET_ALL}"
                            )
                        else:
                            replacement_lot = lot
                            if not USE_FIXED_LOT:
                                replacement_lot, _risk_pct, _tp_streak, _risk_cash = calculate_risk_based_lot(
                                    symbol, direction, new_limit_price, sl, lot, magic=MAGIC
                                )
                                if replacement_lot is None:
                                    # Do not cancel a valid server-side order if
                                    # the replacement cannot be sized safely.
                                    # Mark this reference candle as processed and
                                    # retry only when the next candle advances.
                                    pending_setup["limit_reference_time"] = result.get("limit_reference_time")
                                    print(
                                        f"{Fore.YELLOW}LIMIT ORDER REPRICE SKIPPED | {direction} | "
                                        f"dynamic lot could not satisfy broker/margin constraints; "
                                        f"existing pending order retained.{Style.RESET_ALL}"
                                    )
                                    return (
                                        preBuy,
                                        preSell,
                                        status,
                                        sl,
                                        tp,
                                        pending_setup,
                                        None
                                    )

                            # Replace the pending order once per completed reference candle.
                            # This avoids TRADE_ACTION_MODIFY, which some MT5 servers may
                            # reject for price/freeze/stops-level reasons. We cancel the
                            # exact old ticket, verify the broker state, then place a new
                            # order only if no order/position remains for this magic.
                            old_ticket = pending_setup.get("limit_order_ticket")
                            cancel_result = None
                            if old_ticket is not None:
                                cancel_result = Meta.run(
                                    symbol, False, False, lot, magic=MAGIC,
                                    pending_action="cancel", pending_ticket=old_ticket
                                )

                            cancel_retcode = getattr(cancel_result, "retcode", None) if cancel_result is not None else None
                            cancel_ok = cancel_retcode == mt5.TRADE_RETCODE_DONE

                            # Never place a replacement until MT5 confirms the old order
                            # is gone and no position was opened during the cancel race.
                            state = Meta.run(
                                symbol, False, False, lot, magic=MAGIC,
                                pending_action="state"
                            )

                            if state is None or not state.get("query_ok", False):
                                _log_state_once(
                                    ("limit_replace_state_unknown", old_ticket, result.get("limit_reference_time")),
                                    f"{Fore.YELLOW}LIMIT ORDER REPLACE UNKNOWN -> state preserved; no duplicate order sent{Style.RESET_ALL}"
                                )
                            elif state.get("position") is not None:
                                _clear_state_log(("limit_replace_state_unknown", old_ticket, result.get("limit_reference_time")))
                                last_setup_time = pending_setup["setup_time"]
                                last_setup_time_ref[0] = last_setup_time
                                pending_setup = None
                                print(
                                    f"{Fore.GREEN}LIMIT ORDER FILLED DURING REPLACE -> "
                                    f"replacement skipped"
                                    f"{Style.RESET_ALL}"
                                )
                            elif state.get("order") is not None:
                                _clear_state_log(("limit_replace_state_unknown", old_ticket, result.get("limit_reference_time")))
                                # Cancellation was rejected or has not settled yet.
                                # Keep the existing ticket; retry on a later candle.
                                pending_setup["limit_order_ticket"] = int(state["order"].ticket)
                                pending_setup["limit_order_placed"] = True
                                pending_setup["limit_reference_time"] = result.get("limit_reference_time")
                                print(
                                    f"{Fore.YELLOW}LIMIT ORDER REPLACE DEFERRED | "
                                    f"old order still active; no duplicate sent"
                                    f"{Style.RESET_ALL}"
                                )
                            elif not cancel_ok:
                                _clear_state_log(("limit_replace_state_unknown", old_ticket, result.get("limit_reference_time")))
                                # The order is absent now, but cancellation response was
                                # not confirmed. Safe to place only after the state query
                                # has established both order and position are absent.
                                print(
                                    f"{Fore.YELLOW}LIMIT ORDER CANCEL RESPONSE UNCLEAR | "
                                    f"broker state is empty; replacement may proceed"
                                    f"{Style.RESET_ALL}"
                                )
                                pending_setup["limit_order_placed"] = False
                            else:
                                _clear_state_log(("limit_replace_state_unknown", old_ticket, result.get("limit_reference_time")))
                                pending_setup["limit_order_placed"] = False

                            if pending_setup is not None and not pending_setup.get("limit_order_placed", False):
                                replacement_tp = (
                                    new_limit_price + TP_R * risk
                                    if direction == "BUY"
                                    else new_limit_price - TP_R * risk
                                )
                                replacement_result = Meta.run(
                                    symbol,
                                    direction == "BUY",
                                    direction == "SELL",
                                    replacement_lot,
                                    replacement_tp,
                                    sl,
                                    MAGIC,
                                    stopLossPure=True,
                                    pending_action="place",
                                    pending_price=new_limit_price,
                                    pending_sl=sl,
                                    pending_tp=replacement_tp,
                                    pending_comment="SP2L Limit Entry",
                                )
                                replacement_retcode = getattr(replacement_result, "retcode", None) if replacement_result is not None else None
                                replacement_is_order = (
                                    replacement_result is not None
                                    and hasattr(replacement_result, "ticket")
                                    and int(getattr(replacement_result, "magic", -1)) == int(MAGIC)
                                )
                                if replacement_result is not None and (
                                    replacement_retcode in (mt5.TRADE_RETCODE_DONE, mt5.TRADE_RETCODE_PLACED)
                                    or replacement_is_order
                                ):
                                    new_ticket = (
                                        int(replacement_result.order)
                                        if hasattr(replacement_result, "order")
                                        else int(replacement_result.ticket)
                                    )
                                    pending_setup["limit_order_placed"] = True
                                    pending_setup["limit_order_ticket"] = new_ticket
                                    pending_setup["limit_price"] = new_limit_price
                                    pending_setup["limit_reference_time"] = result.get("limit_reference_time")
                                    print(
                                        f"{Fore.CYAN}LIMIT ORDER REPLACED | {direction} | "
                                        f"old ticket:{old_ticket} | new price:{round(new_limit_price, DIGITS)} | "
                                        f"new ticket:{new_ticket} | SL:{round(sl, DIGITS)} | "
                                        f"TP:{round(replacement_tp, DIGITS)}"
                                        f"{Style.RESET_ALL}"
                                    )
                                else:
                                    # No active order exists. Leave the setup eligible
                                    # for a controlled retry through the normal place path.
                                    pending_setup["limit_order_placed"] = False
                                    pending_setup["limit_order_ticket"] = None
                                    pending_setup["limit_price"] = new_limit_price
                                    pending_setup["limit_reference_time"] = result.get("limit_reference_time")
                                    print(
                                        f"{Fore.RED}LIMIT ORDER REPLACEMENT FAILED | "
                                        f"old order is gone; next loop may retry placement"
                                        f"{Style.RESET_ALL}"
                                    )

                    # No market trade is created while a limit order remains pending.
                    return (
                        preBuy,
                        preSell,
                        status,
                        sl,
                        tp,
                        pending_setup,
                        None
                    )

                # First pass: prepare the initial limit order. The main loop
                # submits it through Meta.run, the central Meta execution path.
                pending_setup["limit_price"] = new_limit_price
                limit_tp = (
                    new_limit_price + TP_R * risk
                    if direction == "BUY"
                    else new_limit_price - TP_R * risk
                )
                return (
                    preBuy,
                    preSell,
                    status,
                    sl,
                    limit_tp,
                    pending_setup,
                    {
                        "direction": direction,
                        "entry": new_limit_price,
                        "limit_price": new_limit_price,
                        "sl": sl,
                        "tp": limit_tp,
                        "risk": risk,
                        "setup_time": result["setup_time"],
                        "entry_time": result["entry_time"],
                        "spike_body": result["spike_body"],
                        "limit_order": True,
                        "limit_price_changed": False,
                        "second_entry": get_second_entry(direction, new_limit_price, risk)
                    }
                )

            if risk <= 0:
                pending_setup = None

            else:

                if direction == "BUY":

                    tp = (
                        entry
                        +
                        TP_R * risk
                    )

                else:

                    tp = (
                        entry
                        -
                        TP_R * risk
                    )

                second_entry = get_second_entry(
                    direction,
                    entry,
                    risk
                )

                trade_setup = {
                    "direction": direction,
                    "entry": entry,
                    "sl": sl,
                    "tp": tp,
                    "risk": risk,
                    "second_entry": second_entry,
                    "setup_time": result["setup_time"],
                    "entry_time": result["entry_time"],
                    "spike_body": result["spike_body"]
                }

                if direction == "BUY":
                    preBuy = True
                    preSell = False
                else:
                    preBuy = False
                    preSell = True

                status = True

                pending_setup = None

                return (
                    preBuy,
                    preSell,
                    status,
                    sl,
                    tp,
                    pending_setup,
                    trade_setup
                )

    # ========================================================
    # IMPORTANT: keep an existing pending setup alive.
    #
    # Strategy is called every 0.5 second because the current candle is
    # updated intrabar. Once a setup has been created, however, we must
    # NOT run detect_buy_setup()/detect_sell_setup() again while that
    # same pending setup is still alive. Otherwise the exact same pattern
    # is recreated and "pending setup detected" is printed every loop.
    #
    # If the setup was invalidated/expired above, pending_setup is None
    # and the normal new-setup detection below is allowed to run.
    # ========================================================
    if pending_setup is not None:
        return (
            preBuy,
            preSell,
            status,
            sl,
            tp,
            pending_setup,
            trade_setup
        )

    # ========================================================
    # LOOK FOR A NEW SETUP
    #
    # A setup is only created here.
    # It is NOT an entry.
    #
    # IMPORTANT:
    # Do not reuse a setup that has already generated a trade on
    # this same candle. Without this guard, a trade that opens and
    # closes intrabar (for example by TP) can leave status=False,
    # after which the exact same still-forming pattern is detected
    # again on the next 0.5-second loop.
    # ========================================================

    effective_last_setup_time = last_setup_time_ref[0]
    if (
        effective_last_setup_time is not None
        and current_candle_time is not None
        and current_candle_time == effective_last_setup_time
    ):
        return (
            preBuy,
            preSell,
            status,
            sl,
            tp,
            pending_setup,
            trade_setup
        )

    buy = detect_buy_setup(data)
    sell = detect_sell_setup(data)

    # Direction filter is applied after the existing SP2L setup detectors,
    # so no BUY/SELL detection logic itself is altered.
    if TRADE_DIRECTION == "BUY":
        sell = False
    elif TRADE_DIRECTION == "SELL":
        buy = False

    if buy and not sell:

        pending_setup = create_pending_buy(
            data
        )

        if pending_setup is not None:
            print(
                f"\n{Fore.CYAN}"
                f"BUY pending setup detected"
                f"{Style.RESET_ALL}"
            )

    elif sell and not buy:

        pending_setup = create_pending_sell(
            data
        )

        if pending_setup is not None:
            print(
                f"\n{Fore.CYAN}"
                f"SELL pending setup detected"
                f"{Style.RESET_ALL}"
            )

    return (
        preBuy,
        preSell,
        status,
        sl,
        tp,
        pending_setup,
        trade_setup
    )


# ============================================================
# SUPPORT / RESISTANCE FILTER
# ============================================================
_sr_last_unavailable_log = 0.0
_sr_unavailable_signature = None
_sr_last_file_mtime_ns = None
_sr_cached_payload = None


def read_sr_levels(status_file=None, log_unavailable=True):
    """Read the shared SR JSON safely; never block the trading loop."""
    global _sr_last_unavailable_log, _sr_unavailable_signature, _sr_last_file_mtime_ns, _sr_cached_payload
    status_file = status_file or SR_STATUS_FILE
    try:
        stat = os.stat(status_file)
        if _sr_last_file_mtime_ns == stat.st_mtime_ns and _sr_cached_payload is not None:
            payload = _sr_cached_payload
        else:
            with open(status_file, "r", encoding="utf-8") as handle:
                payload = json.load(handle)
            _sr_last_file_mtime_ns = stat.st_mtime_ns
            _sr_cached_payload = payload
        age = max(0.0, time_module.time() - float(payload.get("updated_unix", stat.st_mtime)))
        if payload.get("status") != "OK":
            raise ValueError("monitor_status_not_OK")
        if age > SR_MAX_DATA_AGE_SECONDS:
            raise ValueError(f"stale_data:{int(age)}s")
        if payload.get("symbol") != SYMBOL:
            raise ValueError(f"symbol_mismatch:{payload.get('symbol')}")
        _sr_unavailable_signature = None
        return payload, None
    except Exception as exc:
        now = time_module.time()
        error_text = str(exc)
        error_category = error_text.split(":", 1)[0] if error_text.startswith("stale_data:") else error_text
        signature = ("UNAVAILABLE", error_category)
        if log_unavailable and signature != _sr_unavailable_signature:
            print(f"{Fore.YELLOW}SR FILTER DATA UNAVAILABLE | {exc} | fail-open; entries remain eligible.{Style.RESET_ALL}")
            _sr_last_unavailable_log = now
            _sr_unavailable_signature = signature
        return None, error_text


def evaluate_sr_entry(direction, entry, sl, tp):
    """Return the nearest opposing level that leaves insufficient TP space."""
    payload, error = read_sr_levels()
    if payload is None:
        return None

    risk = abs(float(entry) - float(sl))
    target_distance = abs(float(tp) - float(entry))
    if risk <= 0 or target_distance <= 0:
        return None

    enabled_tfs = set()
    if SR_M5_ENABLED:
        enabled_tfs.add("M5")
    if SR_M15_ENABLED:
        enabled_tfs.add("M15")

    candidates = []
    for level in payload.get("levels", []):
        if not level.get("active", True):
            continue
        level_tfs = set(level.get("timeframes") or str(level.get("timeframe", "")).split("+"))
        if not (level_tfs & enabled_tfs):
            continue
        strength = float(level.get("strength", 0))
        if strength < SR_MIN_STRENGTH:
            continue
        level_type = str(level.get("type", "")).upper()
        price = float(level.get("price"))
        is_opposing = (
            (direction == "BUY" and level_type == "RESISTANCE" and price > entry)
            or (direction == "SELL" and level_type == "SUPPORT" and price < entry)
        )
        if SR_FILTER_MODE == "BOTH_SIDES":
            is_opposing = (
                (direction == "BUY" and level_type in ("SUPPORT", "RESISTANCE") and abs(price-entry) <= float(level.get("zone_width", 0)))
                or (direction == "SELL" and level_type in ("SUPPORT", "RESISTANCE") and abs(price-entry) <= float(level.get("zone_width", 0)))
            )
        if not is_opposing:
            continue

        distance = abs(price - float(entry))
        zone_width = max(0.0, float(level.get("zone_width", 0)), float(level.get("atr", 0)) * SR_ZONE_ATR_MULTIPLIER)
        # For directional mode, a level between entry and TP is an obstacle.
        # The zone width gives a small tolerance for price touching/approaching it.
        if SR_FILTER_MODE == "BOTH_SIDES":
            blocking = distance <= max(zone_width, risk * SR_MIN_REWARD_SPACE_R)
            available_space = distance
        else:
            blocking = distance <= target_distance and (distance - zone_width) < (risk * SR_MIN_REWARD_SPACE_R)
            available_space = max(0.0, distance - zone_width)
        if blocking:
            item = dict(level)
            item.update({"distance": distance, "available_space": available_space, "required_space": risk * SR_MIN_REWARD_SPACE_R})
            candidates.append(item)

    if not candidates:
        return None
    return min(candidates, key=lambda item: item["distance"])


# SR feed health is monitored independently from entry signals. This ensures
# missing/stale JSON is visible even when the strategy produces no setup.
_sr_status_last_check = 0.0
_sr_status_last_signature = None

def monitor_sr_status(force=False):
    """Report SR feed state at startup and whenever its state changes."""
    global _sr_status_last_check, _sr_status_last_signature

    if not USE_SR_FILTER:
        return

    now = time_module.time()
    if (
        not force
        and _sr_status_last_check
        and now - _sr_status_last_check < SR_STATUS_LOG_INTERVAL_SECONDS
    ):
        return
    _sr_status_last_check = now

    payload, error = read_sr_levels(log_unavailable=False)
    if payload is None:
        # Log only when the feed enters a new unavailable state. In particular,
        # stale_data ages change on every poll and must not create repeated logs.
        error_text = str(error)
        error_category = error_text.split(":", 1)[0] if error_text.startswith("stale_data:") else error_text
        signature = ("UNAVAILABLE", error_category)
        if force or signature != _sr_status_last_signature:
            print(
                f"{Fore.YELLOW}SR MONITOR STATUS | UNAVAILABLE | {error} | "
                f"file={SR_STATUS_FILE} | fail-open; entries remain eligible."
                f"{Style.RESET_ALL}"
            )
        _sr_status_last_signature = signature
        return

    enabled_tfs = set()
    if SR_M5_ENABLED:
        enabled_tfs.add("M5")
    if SR_M15_ENABLED:
        enabled_tfs.add("M15")

    raw_levels = payload.get("levels", []) or []
    if not isinstance(raw_levels, list):
        raw_levels = []
    eligible = []
    for level in raw_levels:
        try:
            if not level.get("active", True):
                continue
            level_tfs = set(
                level.get("timeframes")
                or str(level.get("timeframe", "")).split("+")
            )
            if not (level_tfs & enabled_tfs):
                continue
            if float(level.get("strength", 0)) < SR_MIN_STRENGTH:
                continue
            level_type = str(level.get("type", "")).upper()
            if level_type not in ("SUPPORT", "RESISTANCE"):
                continue
            float(level.get("price"))
            eligible.append(level)
        except (TypeError, ValueError, AttributeError):
            continue

    m5_count = sum(
        1 for level in eligible
        if "M5" in set(level.get("timeframes") or str(level.get("timeframe", "")).split("+"))
    )
    m15_count = sum(
        1 for level in eligible
        if "M15" in set(level.get("timeframes") or str(level.get("timeframe", "")).split("+"))
    )
    updated_at = payload.get("updated_at") or "unknown"
    # A healthy feed may refresh its timestamp every minute. That is not a
    # status change: announce OK once, and again only after leaving/re-entering
    # the healthy state (e.g. OK -> UNAVAILABLE -> OK).
    signature = ("OK",)

    if force or signature != _sr_status_last_signature:
        if eligible:
            print(
                f"{Fore.GREEN}SR MONITOR STATUS | OK | "
                f"eligible_levels={len(eligible)} (M5={m5_count}, M15={m15_count}) | "
                f"raw_levels={len(raw_levels)} | min_strength={SR_MIN_STRENGTH} | "
                f"updated_at={updated_at}{Style.RESET_ALL}"
            )
        else:
            print(
                f"{Fore.YELLOW}NO SUPPORT/RESISTANCE LEVELS FOUND | "
                f"raw_levels={len(raw_levels)} | active/timeframe/strength-qualified=0 | "
                f"enabled_timeframes={','.join(sorted(enabled_tfs)) or 'NONE'} | "
                f"min_strength={SR_MIN_STRENGTH} | updated_at={updated_at} | "
                f"fail-open; entries remain eligible.{Style.RESET_ALL}"
            )
    _sr_status_last_signature = signature


_sr_decision_logged_signatures = set()
_SR_DECISION_LOG_CACHE_MAX = 2000


def log_sr_decision(direction, entry, sl, tp, level, log_only=True, setup_time=None, entry_time=None):
    def _rounded(value):
        try:
            return round(float(value), DIGITS)
        except (TypeError, ValueError):
            return str(value)

    signature = (
        str(setup_time),
        str(entry_time),
        str(direction),
        str(level.get("type", "")).upper(),
        _rounded(level.get("price")),
        str(level.get("timeframe", "")),
        bool(log_only),
    )
    if signature in _sr_decision_logged_signatures:
        return False
    if len(_sr_decision_logged_signatures) >= _SR_DECISION_LOG_CACHE_MAX:
        _sr_decision_logged_signatures.clear()
    _sr_decision_logged_signatures.add(signature)

    print()
    print(f"{Fore.YELLOW if log_only else Fore.RED}SR FILTER {'LOG ONLY' if log_only else 'BLOCKED'} | {direction}{Style.RESET_ALL}")
    print(f"Signal candle   : {entry_time if entry_time is not None else 'UNKNOWN'} (chart/server time)")
    print(f"Entry           : {round(float(entry), DIGITS)}")
    print(f"SL / TP         : {round(float(sl), DIGITS)} / {round(float(tp), DIGITS)}")
    print(f"Blocking level  : {level.get('type')} @ {round(float(level.get('price')), DIGITS)}")
    print(f"Timeframe       : {level.get('timeframe')} | Strength: {level.get('strength')}/100 | Touches: {level.get('touches')}")
    print(f"Distance        : {round(float(level.get('distance')), DIGITS)}")
    print(f"Available space : {round(float(level.get('available_space')), DIGITS)}")
    print(f"Required space  : {round(float(level.get('required_space')), DIGITS)}")
    print("Action          : WOULD BLOCK (log-only)" if log_only else "Action          : ENTRY BLOCKED")
    return True


# ============================================================
# MARKET STATUS FILTER
# ============================================================
_market_status_last_file_mtime_ns = None
_market_status_cached_payload = None
_market_status_last_unavailable_signature = None
_market_status_last_check = 0.0
_market_status_last_signature = None
_market_status_decision_logged_signatures = set()
_MARKET_STATUS_DECISION_LOG_CACHE_MAX = 2000
_market_status_chart_time = None


def _market_status_log_time(chart_time=None):
    """Return the latest MT5 chart candle time, never the PC local time."""
    value = chart_time if chart_time is not None else _market_status_chart_time
    if value is None:
        return "CHART TIME UNAVAILABLE"
    try:
        if hasattr(value, "to_pydatetime"):
            value = value.to_pydatetime()
        if isinstance(value, datetime):
            return value.strftime("%Y-%m-%d %H:%M:%S")
        return pd.Timestamp(value).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return str(value)


def read_market_status(status_file=None, log_unavailable=True):
    """Read and validate market_status.json. Missing/stale data fails open."""
    global _market_status_last_file_mtime_ns
    global _market_status_cached_payload, _market_status_last_unavailable_signature

    status_file = status_file or MARKET_STATUS_FILE
    try:
        stat = os.stat(status_file)
        if (
            _market_status_last_file_mtime_ns == stat.st_mtime_ns
            and _market_status_cached_payload is not None
        ):
            payload = _market_status_cached_payload
        else:
            with open(status_file, "r", encoding="utf-8") as handle:
                payload = json.load(handle)
            if not isinstance(payload, dict):
                raise ValueError("invalid_json_root")
            _market_status_last_file_mtime_ns = stat.st_mtime_ns
            _market_status_cached_payload = payload

        if payload.get("module") != "market_status":
            raise ValueError(f"module_mismatch:{payload.get('module')}")
        if payload.get("symbol") != SYMBOL:
            raise ValueError(f"symbol_mismatch:{payload.get('symbol')}")

        updated_at = payload.get("updated_at")
        if not updated_at:
            raise ValueError("missing_updated_at")
        updated_dt = datetime.fromisoformat(str(updated_at).replace("Z", "+00:00"))
        if updated_dt.tzinfo is None:
            updated_dt = updated_dt.replace(tzinfo=timezone.utc)
        age = max(0.0, (datetime.now(timezone.utc) - updated_dt.astimezone(timezone.utc)).total_seconds())
        if age > MARKET_STATUS_MAX_AGE_SECONDS:
            raise ValueError(f"stale_data:{int(age)}s")

        if not isinstance(payload.get("allow_buy"), bool):
            raise ValueError("missing_or_invalid_allow_buy")
        if not isinstance(payload.get("allow_sell"), bool):
            raise ValueError("missing_or_invalid_allow_sell")

        _market_status_last_unavailable_signature = None
        return payload, None

    except Exception as exc:
        error_text = str(exc)
        error_category = (
            error_text.split(":", 1)[0]
            if error_text.startswith("stale_data:")
            else error_text
        )
        signature = ("UNAVAILABLE", error_category)
        if log_unavailable and signature != _market_status_last_unavailable_signature:
            print(
                f"{Fore.YELLOW}[{_market_status_log_time()}] MARKET STATUS DATA UNAVAILABLE | {error_text} | "
                f"fail-open; entries remain eligible.{Style.RESET_ALL}"
            )
            _market_status_last_unavailable_signature = signature
        return None, error_text


def monitor_market_status(force=False):
    """Log Market Status feed health and permissions only on state changes."""
    global _market_status_last_check, _market_status_last_signature

    if not USE_MARKET_STATUS_FILTER:
        return

    now = time_module.time()
    if (
        not force
        and _market_status_last_check
        and now - _market_status_last_check < MARKET_STATUS_STATUS_LOG_INTERVAL_SECONDS
    ):
        return
    _market_status_last_check = now

    payload, error = read_market_status(log_unavailable=False)
    if payload is None:
        error_text = str(error)
        error_category = (
            error_text.split(":", 1)[0]
            if error_text.startswith("stale_data:")
            else error_text
        )
        signature = ("UNAVAILABLE", error_category)
        if force or signature != _market_status_last_signature:
            print(
                f"{Fore.YELLOW}[{_market_status_log_time()}] MARKET STATUS | UNAVAILABLE | {error} | "
                f"file={MARKET_STATUS_FILE} | fail-open; entries remain eligible."
                f"{Style.RESET_ALL}"
            )
        _market_status_last_signature = signature
        return

    signature = (
        "OK",
        str(payload.get("market_state", "UNKNOWN")),
        str(payload.get("trend_strength", "UNKNOWN")),
        bool(payload["allow_buy"]),
        bool(payload["allow_sell"]),
        str(payload.get("reason", "")),
    )
    if force or signature != _market_status_last_signature:
        mode = "LOG ONLY" if MARKET_STATUS_FILTER_LOG_ONLY else "BLOCKING"
        print(
            f"{Fore.GREEN}[{_market_status_log_time()}] MARKET STATUS | OK | "
            f"state={payload.get('market_state', 'UNKNOWN')} | "
            f"strength={payload.get('trend_strength', 'UNKNOWN')} | "
            f"BUY={'ALLOW' if payload['allow_buy'] else 'BLOCK'} | "
            f"SELL={'ALLOW' if payload['allow_sell'] else 'BLOCK'} | "
            f"score={payload.get('permission_score', 'N/A')} | "
            f"mode={mode} | updated_at={payload.get('updated_at', 'unknown')}"
            f"{Style.RESET_ALL}"
        )
    _market_status_last_signature = signature


def log_market_status_decision(direction, payload, log_only=True, setup_time=None, entry_time=None):
    """Log the Market Status decision once for each distinct SP2L setup."""
    allowed_key = "allow_buy" if direction == "BUY" else "allow_sell"
    allowed = bool(payload.get(allowed_key, False))
    signature = (
        str(setup_time), str(entry_time), str(direction), allowed,
        str(payload.get("market_state", "UNKNOWN")),
        str(payload.get("reason", "")), bool(log_only)
    )
    if signature in _market_status_decision_logged_signatures:
        return allowed, False
    if len(_market_status_decision_logged_signatures) >= _MARKET_STATUS_DECISION_LOG_CACHE_MAX:
        _market_status_decision_logged_signatures.clear()
    _market_status_decision_logged_signatures.add(signature)

    blocked = not allowed
    heading = (
        "WOULD BLOCK (LOG ONLY)" if blocked and log_only
        else "ENTRY BLOCKED" if blocked
        else "ENTRY ALLOWED"
    )
    color = Fore.YELLOW if blocked and log_only else Fore.RED if blocked else Fore.GREEN
    print()
    print(f"{color}[{_market_status_log_time()}] MARKET STATUS FILTER | {heading} | {direction}{Style.RESET_ALL}")
    print(f"Setup time      : {setup_time if setup_time is not None else 'UNKNOWN'}")
    print(f"Signal time     : {entry_time if entry_time is not None else 'UNKNOWN'}")
    print(f"Market state    : {payload.get('market_state', 'UNKNOWN')} / {payload.get('trend_strength', 'UNKNOWN')}")
    print(f"BUY / SELL      : {payload.get('allow_buy')} / {payload.get('allow_sell')}")
    print(f"Permission score: {payload.get('permission_score', 'N/A')}")
    print(f"Reason          : {payload.get('reason', 'N/A')}")
    print(f"Action          : {'WOULD BLOCK (log-only)' if blocked and log_only else 'ENTRY BLOCKED' if blocked else 'ENTRY ALLOWED'}")
    return allowed, True


# ============================================================
# NEWS FILTER
# ============================================================

def read_news_status(status_file, previous_state=None):
    """Read news_status.json with short retries for transient Windows file races.

    The last valid cached state is retained on failure, but marked unavailable;
    callers must not treat a stale cached False as permission to enter a trade.
    """
    if previous_state is None:
        previous_state = {
            "high_impact": False, "event_id": None, "event": "",
            "currency": "", "event_time_broker": "", "block_start": "",
            "block_end": "", "updated_at": "", "source": "", "error": ""
        }

    retry_delays = (0.05, 0.10)  # 3 total attempts; no meaningful loop delay
    last_error = "unknown_read_error"

    for attempt in range(len(retry_delays) + 1):
        try:
            stat_before = os.stat(status_file)
            mtime_ns = stat_before.st_mtime_ns
            age_seconds = max(0.0, time_module.time() - stat_before.st_mtime)

            if previous_state.get("_mtime_ns") == mtime_ns:
                effective_max_age = (
                    NEWS_STATUS_MAX_AGE_SECONDS
                    + NEWS_STATUS_REFRESH_GRACE_SECONDS
                )
                if age_seconds <= effective_max_age:
                    state = dict(previous_state)
                    state["_available"] = True
                    state["_age_seconds"] = int(age_seconds)
                    state["error"] = ""
                    return state, False, True
                state = dict(previous_state)
                state["error"] = f"stale_{int(age_seconds)}s"
                state["_available"] = False
                state["_age_seconds"] = int(age_seconds)
                return state, False, False

            # Read and then verify that the file was not atomically replaced
            # between stat() and open()/json.load(). If it was, retry the read.
            with open(status_file, "r", encoding="utf-8") as f:
                loaded_state = json.load(f)

            if not isinstance(loaded_state, dict):
                raise ValueError("news status JSON is not an object")
            if "high_impact" not in loaded_state:
                raise ValueError("missing required field: high_impact")
            if not isinstance(loaded_state.get("high_impact"), bool):
                raise ValueError("high_impact must be boolean")
            if not str(loaded_state.get("updated_at") or "").strip():
                raise ValueError("updated_at is missing or empty")

            stat_after = os.stat(status_file)
            if stat_after.st_mtime_ns != mtime_ns:
                raise OSError("news status file changed during read; retrying")

            age_seconds = max(0.0, time_module.time() - stat_after.st_mtime)
            merged = dict(previous_state)
            merged.update(loaded_state)
            merged["_mtime_ns"] = stat_after.st_mtime_ns
            merged["_age_seconds"] = int(age_seconds)

            if age_seconds > NEWS_STATUS_MAX_AGE_SECONDS:
                merged["error"] = f"stale_{int(age_seconds)}s"
                merged["_available"] = False
                return merged, True, False

            merged["error"] = ""
            merged["_available"] = True
            return merged, True, True

        except Exception as exc:
            last_error = f"invalid_status:{type(exc).__name__}: {exc}"
            if attempt < len(retry_delays):
                time_module.sleep(retry_delays[attempt])

    # Keep the last valid data for diagnostics/state continuity, but explicitly
    # mark it unavailable so the news filter's existing fail-safe path applies.
    state = dict(previous_state)
    state["error"] = last_error
    state["_available"] = False
    return state, False, False


def _news_close_position(position):
    """Close one MT5 position at the current executable market price."""
    symbol = position.symbol
    tick = mt5.symbol_info_tick(symbol)

    if tick is None:
        print(
            f"NEWS FILTER: no tick available while closing position {position.ticket}."
        )
        return False

    if int(position.type) == int(mt5.POSITION_TYPE_BUY):
        close_type = mt5.ORDER_TYPE_SELL
        close_price = float(tick.bid)
    else:
        close_type = mt5.ORDER_TYPE_BUY
        close_price = float(tick.ask)

    request = {
        "action": mt5.TRADE_ACTION_DEAL,
        "symbol": symbol,
        "volume": float(position.volume),
        "type": close_type,
        "position": int(position.ticket),
        "price": close_price,
        "deviation": 20,
        "comment": "SP2L NEWS FILTER CLOSE"
    }

    result = mt5.order_send(request)

    if result is None:
        print(
            f"NEWS FILTER: close failed for position {position.ticket}: "
            f"order_send returned None; error={mt5.last_error()}"
        )
        return False

    if result.retcode != mt5.TRADE_RETCODE_DONE:
        print(
            f"NEWS FILTER: close failed for position {position.ticket}: "
            f"retcode={result.retcode}, comment={result.comment}"
        )
        return False

    print(
        f"NEWS FILTER: position closed -> ticket={position.ticket}, "
        f"magic={position.magic}, volume={position.volume}, "
        f"price={close_price}"
    )
    return True


def _news_cancel_pending_order(order):
    """Cancel one pending MT5 order when news protection becomes active."""
    try:
        request = {
            "action": mt5.TRADE_ACTION_REMOVE,
            "order": int(order.ticket),
            "symbol": order.symbol
        }
        result = mt5.order_send(request)

        if result is None:
            print(
                f"NEWS FILTER: pending order cancel failed -> "
                f"ticket={order.ticket}; error={mt5.last_error()}"
            )
            return False

        if result.retcode != mt5.TRADE_RETCODE_DONE:
            print(
                f"NEWS FILTER: pending order cancel failed -> "
                f"ticket={order.ticket}; retcode={result.retcode}; "
                f"comment={result.comment}"
            )
            return False

        print(
            f"NEWS FILTER: pending order cancelled -> "
            f"ticket={order.ticket}, magic={order.magic}"
        )
        return True

    except BaseException as e:
        print(
            f"NEWS FILTER: exception cancelling pending order "
            f"{getattr(order, 'ticket', '?')}: {str(e)}"
        )
        return False


def _news_log_time():
    """Return local SP2L log time with second precision."""
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def handle_news_activation(symbol, news_state):
    """Close/cancel SP2L exposure when a new high-impact block activates."""
    if not USE_NEWS_FILTER:
        return

    event = news_state.get("event") or "High-impact news"
    currency = news_state.get("currency") or ""
    event_time = news_state.get("event_time_broker") or ""
    block_start = news_state.get("block_start") or ""
    block_end = news_state.get("block_end") or ""

    now_text = _news_log_time()

    print()
    print(
        f"{Fore.RED}NEWS FILTER | {now_text} | HIGH IMPACT DETECTED"
        f"{Style.RESET_ALL}"
    )
    # The local news JSON may contain only high_impact=True (for example
    # during a manual test) without an active event payload. Do not print
    # empty/missing event fields as if they were available.
    if event:
        print("Event       :", event)
    if currency:
        print("Currency    :", currency)
    if event_time:
        print("News time   :", event_time)
    if block_start or block_end:
        print("Block       :", f"{block_start} -> {block_end}")
    print("Symbol      :", symbol)

    if BLOCK_NEW_ENTRIES_ON_NEWS:
        print(
            f"{Fore.RED}NEWS FILTER | {now_text} | "
            f"NEW ENTRIES BLOCKED{Style.RESET_ALL}"
        )

    if CLOSE_ON_HIGH_IMPACT_NEWS:
        try:
            positions = mt5.positions_get(symbol=symbol)
        except BaseException as e:
            positions = None
            print(
                f"{Fore.RED}NEWS FILTER | {_news_log_time()} | "
                f"positions_get failed: {str(e)}{Style.RESET_ALL}"
            )

        if positions:
            matching_count = 0
            closed_count = 0
            for position in positions:
                own_position = (
                    int(position.magic) in
                    [int(x) for x in NEWS_CLOSE_MAGICS]
                )
                if CLOSE_ALL_POSITIONS_ON_NEWS or own_position:
                    matching_count += 1
                    if _news_close_position(position):
                        closed_count += 1

            print(
                f"{Fore.RED}NEWS FILTER | {_news_log_time()} | "
                f"positions close result: {closed_count}/{matching_count}"
                f"{Style.RESET_ALL}"
            )
        else:
            print(
                f"{Fore.RED}NEWS FILTER | {_news_log_time()} | "
                f"no matching open positions to close.{Style.RESET_ALL}"
            )
    else:
        print(
            f"{Fore.YELLOW}NEWS FILTER | {_news_log_time()} | "
            f"position closing disabled by setting.{Style.RESET_ALL}"
        )

    # Also remove pending orders belonging to SP2L. This prevents a pending
    # second-entry order from becoming a position during the news window.
    try:
        orders = mt5.orders_get(symbol=symbol)
    except BaseException as e:
        orders = None
        print(
            f"{Fore.RED}NEWS FILTER | {_news_log_time()} | "
            f"orders_get failed: {str(e)}{Style.RESET_ALL}"
        )

    if orders:
        matching_orders = 0
        cancelled_orders = 0
        for order in orders:
            own_order = (
                int(order.magic) in
                [int(x) for x in NEWS_CLOSE_MAGICS]
            )
            if CLOSE_ALL_POSITIONS_ON_NEWS or own_order:
                matching_orders += 1
                if _news_cancel_pending_order(order):
                    cancelled_orders += 1

        if matching_orders:
            print(
                f"{Fore.RED}NEWS FILTER | {_news_log_time()} | "
                f"pending orders cancelled: {cancelled_orders}/{matching_orders}"
                f"{Style.RESET_ALL}"
            )

def log_spike_blocked_by_news(data, news_state, last_logged_key):
    """Log a detected spike without creating a trade while news is active."""
    if data is None or len(data) < 5:
        return last_logged_key

    buy = bool(detect_buy_setup(data))
    sell = bool(detect_sell_setup(data))
    candle_key = str(data.index[-1])

    if buy and not sell:
        key = (candle_key, "BUY", news_state.get("event_id"))
        if key != last_logged_key:
            print()
            print(
                f"{Fore.YELLOW}NEWS FILTER | {_news_log_time()} | "
                f"BUY SPIKE DETECTED -> ENTRY BLOCKED BY HIGH-IMPACT NEWS"
                f"{Style.RESET_ALL}"
            )
            event_text = news_state.get("event") or "High-impact news"
            currency_text = news_state.get("currency") or ""
            event_time_text = news_state.get("event_time_broker") or ""
            print("News event :", event_text)
            if currency_text:
                print("Currency   :", currency_text)
            if event_time_text:
                print("News time  :", event_time_text)
            print("Candle     :", candle_key)
            last_logged_key = key

    elif sell and not buy:
        key = (candle_key, "SELL", news_state.get("event_id"))
        if key != last_logged_key:
            print()
            print(
                f"{Fore.YELLOW}NEWS FILTER | {_news_log_time()} | "
                f"SELL SPIKE DETECTED -> ENTRY BLOCKED BY HIGH-IMPACT NEWS"
                f"{Style.RESET_ALL}"
            )
            print("News event :", news_state.get("event", "High-impact news"))
            print("Currency   :", news_state.get("currency", ""))
            print("News time  :", news_state.get("event_time_broker", ""))
            print("Candle     :", candle_key)
            last_logged_key = key

    return last_logged_key


# ============================================================
# ACCOUNT INFORMATION
# ============================================================

accountInfo = mt5.account_info()

print("-" * 75)

if accountInfo is not None:

    print(
        f"Login: {accountInfo.login}"
        f"\tserver: {accountInfo.server}"
        f"\tleverage: {accountInfo.leverage}"
    )

    print(
        f"Balance: {accountInfo.balance}"
        f"\tEquity: {accountInfo.equity}"
        f"\tProfit: {accountInfo.profit}"
    )

print(
    "Run time:",
    datetime.now(
        timezone.utc
    ).strftime(
        "%Y-%m-%d %H:%M:%S"
    )
)

print("-" * 75)


# ============================================================
# SYMBOLS
# ============================================================

symbols_list = {
    SYMBOL: [SYMBOL, LOT],
}


# ============================================================
# INITIAL STATE
# ============================================================

buy = False
sell = False
status = False

pending_setup = None
second_setup = None
second_status = False
second_order_placed = False
# For second entry, price must first pull back through the level
# and then reclaim it before the trade is opened.
second_pullback_touched = False

# Candle timestamp of the last setup that actually produced Entry 1.
# A setup is single-use: it cannot be reused while that candle is still forming,
# even if the resulting position is opened and closed intrabar by TP/SL.
last_setup_time = None

# Tickets that have successfully received each duration-management stage.
# Explicit ticket sets prevent repeated modifications during 0.5-second polling.
duration_stage1_tickets = set()
duration_stage2_tickets = set()
# Original TP/SL levels captured once per open position, used as the reference
# for non-compounding duration-management adjustments.
duration_initial_prices = {}
# First candle observed while this position is active. Duration stages cannot run before this baseline.
duration_tracking_start_candles = {}

# Used to prevent processing the same live candle repeatedly.
last_processed_candle = None

# ============================================================
# MAIN LOOP
#
# Architecture:
#   1) Poll every 0.5 second.
#   2) If the M1 candle changed -> perform the full data refresh.
#   3) If the same candle is still forming -> only refresh the latest
#      1-2 candles and run the lightweight pending/setup checks.
#
# IMPORTANT:
# Setup detection still runs every 0.5 second on the cached data because
# the strategy intentionally uses the CURRENT FORMING CANDLE. This is
# lightweight; the expensive 10,000-candle indicator rebuild happens
# only on a new candle.
# ============================================================

market_data_cache = {}

# News state is intentionally local and cheap to read. The monitor performs
# all network activity; SP2L only consumes its atomic JSON result.
news_state = {
    "high_impact": False,
    "event_id": None,
    "event": "",
    "currency": "",
    "event_time_broker": "",
    "block_start": "",
    "block_end": "",
    "updated_at": "",
    "source": "",
    "error": ""
}
last_news_event_id = None
last_news_active = False
last_news_spike_log_key = None
last_news_status_available = None
last_news_unavailable_log_time = None
# Local news JSON is inspected at most once per minute.
last_news_file_check_time = 0.0

# Entry-filter status is logged once when a block period begins.
# The reason is reset as soon as entries become allowed again.
last_entry_filter_log_reason = None

# Initial SR and Market Status feed checks happen once at startup, before
# waiting for a trade setup and independently of the internet check.
monitor_sr_status(force=True)
monitor_market_status(force=True)

while True:

    loop_start_time = time_module.perf_counter()

    # Periodically detect JSON creation, deletion, updates, and stale data even
    # when no BUY/SELL setup is generated.
    monitor_sr_status()
    monitor_market_status()

    if internet() is True:

        for asset in symbols_list.keys():

            symbol = symbols_list[asset][0]
            lot = symbols_list[asset][1]

            # =================================================
            # NEWS STATUS
            # =================================================
            news_changed = False
            now_wall_time = time_module.time()
            if (
                USE_NEWS_FILTER
                and NEWS_CHECK_EVERY_LOOP
                and (
                    last_news_file_check_time == 0.0
                    or now_wall_time - last_news_file_check_time >= NEWS_FILE_CHECK_INTERVAL_SECONDS
                )
            ):
                news_state, news_changed, _news_available = read_news_status(
                    NEWS_STATUS_FILE,
                    news_state
                )
                last_news_file_check_time = now_wall_time

            news_available = (
                USE_NEWS_FILTER
                and bool(news_state.get("_available", False))
            )

            if USE_NEWS_FILTER:
                now_log = time_module.time()
                if not news_available:
                    reason = str(news_state.get("error", "unavailable"))
                    should_log = last_news_status_available is not False
                    if should_log:
                        print(
                            f"{Fore.RED}NEWS FILTER | "
                            f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | "
                            f"status unavailable ({reason}) -> trading continues."
                            f"{Style.RESET_ALL}"
                        )
                        last_news_unavailable_log_time = now_log
                elif last_news_status_available is not True:
                    print(
                        f"{Fore.GREEN}NEWS FILTER | "
                        f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | "
                        f"news feed connected; receiving news status."
                        f"{Style.RESET_ALL}"
                    )
                last_news_status_available = news_available

            news_high_impact = (
                news_available
                and bool(news_state.get("high_impact", False))
            )

            news_active = (
                news_high_impact
                and BLOCK_NEW_ENTRIES_ON_NEWS
            )

            if news_high_impact and (not last_news_active or news_changed):
                # Some news feeds omit event_id. Use a stable fallback key so
                # the activation handler still runs once for that event.
                current_event_id = news_state.get("event_id")
                if current_event_id in (None, ""):
                    current_event_id = (
                        news_state.get("event"),
                        news_state.get("currency"),
                        news_state.get("event_time_broker"),
                        news_state.get("block_start"),
                        news_state.get("block_end"),
                    )

                if current_event_id != last_news_event_id:
                    handle_news_activation(symbol, news_state)
                    last_news_event_id = current_event_id

                # A setup that existed before the news must not survive the
                # news window. It will have to be detected again afterwards.
                # IMPORTANT: do not reset `status` here. It represents the
                # live position state; resetting it before MT5 confirms the
                # position is closed suppresses close detection and can leave
                # an open position looking "abnormal" to the strategy.
                pending_setup = None
                second_setup = None
                second_pullback_touched = False
                second_order_placed = False
                buy = False
                sell = False

            if (
                news_available
                and not news_active
                and last_news_active
            ):
                print()
                print(
                    f"{Fore.GREEN}NEWS FILTER | {_news_log_time()} | "
                    f"HIGH-IMPACT WINDOW ENDED -> NEW ENTRIES ENABLED"
                    f"{Style.RESET_ALL}"
                )
                print("Event :", news_state.get("event", ""))
                print("Until :", news_state.get("block_end", ""))

            last_news_active = news_active

            selected = mt5.symbol_select(
                symbol
            )

            if not selected:

                _log_state_once(
                    ("symbol_select_failed", symbol),
                    f"\nERROR - Failed to select '{symbol}' in MetaTrader 5 "
                    f"with error : {mt5.last_error()}"
                )
                continue

            _clear_state_log(("symbol_select_failed", symbol))

            # =================================================
            # CHECK EXISTING POSITION
            # =================================================

            position_exists, row = get_trade_state(
                symbol
            )

            # A failed MT5 position query is UNKNOWN, not a closed position.
            # Skip this cycle so no close message, duplicate entry, or abnormal
            # position handling can be triggered by a transient API failure.
            if position_exists is None:
                elapsed = time_module.perf_counter() - loop_start_time
                remaining = LOOP_SECONDS - elapsed
                if remaining > 0:
                    time_module.sleep(remaining)
                continue

            # -------------------------------------------------
            # Trade duration management
            # -------------------------------------------------
            # This runs on the live Entry-1 position before the normal close/fill
            # state handling. It never opens a trade and never changes setup
            # lifecycle state. The actual SL/TP/close requests are routed through
            # Meta.run so the central execution path remains the single order gateway.
            if position_exists and status and USE_TRADE_DURATION_MANAGEMENT:
                duration_result = manage_trade_duration(
                    symbol, row, lot, magic=MAGIC,
                    current_candle_time=current_candle_time
                )
                if duration_result == "CLOSED":
                    # Do not immediately manufacture a closed state. The next
                    # poll will confirm MT5 no longer has the position and the
                    # existing Strategy Position closed handler will run normally.
                    pass
                elif duration_result is None:
                    # A failed management request is retried on the next poll.
                    pass

            # -------------------------------------------------
            # Stop loss / position closed
            # -------------------------------------------------

            if not position_exists and status:

                # Clear per-ticket duration state only after MT5 confirms the
                # position is gone, so a later trade starts with a fresh baseline.
                duration_stage1_tickets.clear()
                duration_stage2_tickets.clear()
                duration_initial_prices.clear()
                duration_tracking_start_candles.clear()

                status = False
                buy = False
                sell = False
                pending_setup = None

                if USE_SECOND_ENTRY:
                    (
                        _second_position_exists,
                        _second_row,
                        _second_pending_exists,
                        _second_pending_row
                    ) = get_second_trade_state(symbol)

                    if (
                        _second_pending_exists
                        and
                        not _second_position_exists
                    ):
                        cancel_second_pending_order(
                            symbol,
                            _second_pending_row
                        )

                    if not _second_position_exists:
                        second_setup = None
                        second_status = False
                        second_order_placed = False
                        second_pullback_touched = False

                print(
                    f"Strategy "
                    f"{Fore.YELLOW}"
                    f"Position closed / SL or TP hit!"
                    f"{Style.RESET_ALL}"
                )

            # -------------------------------------------------
            # Abnormal open position
            # -------------------------------------------------

            elif position_exists and not status:

                # A limit order is allowed to remain pending. Once MT5 fills
                # it, the pending order disappears and a real position exists.
                # Promote that fill to the normal SP2L position state instead
                # of treating it as an abnormal/manual position.
                if (
                    LIMIT_ORDER
                    and pending_setup is not None
                    and pending_setup.get("limit_order_placed", False)
                ):
                    # The pending order has filled. Reconcile its TP using the
                    # actual MT5 fill price before constructing second-entry data.
                    Meta.run(
                        symbol, False, False, lot, magic=MAGIC,
                        pending_action="get"
                    )
                    # Refresh the row because UpdateTPAfterFill may have changed TP.
                    _filled_exists, _filled_row = get_trade_state(symbol)
                    if _filled_exists is None:
                        # Do not guess while MT5 is temporarily unable to
                        # provide the newly-filled position snapshot.
                        elapsed = time_module.perf_counter() - loop_start_time
                        remaining = LOOP_SECONDS - elapsed
                        if remaining > 0:
                            time_module.sleep(remaining)
                        continue

                    if not _filled_exists or _filled_row is None:
                        # The pending order may have filled and closed extremely
                        # quickly. Do not manufacture an active position.
                        pending_setup = None
                        continue

                    row = _filled_row

                    status = True
                    buy = int(row.iloc[0]["position"]) == 0
                    sell = int(row.iloc[0]["position"]) == 1
                    pending_setup = None

                    if USE_SECOND_ENTRY:
                        filled_price = float(row.iloc[0]["price"])
                        filled_sl = float(row.iloc[0]["sl"])
                        filled_tp = float(row.iloc[0]["tp"])
                        filled_risk = (
                            filled_price - filled_sl
                            if buy
                            else filled_sl - filled_price
                        )

                        if filled_risk > 0:
                            second_setup = {
                                "direction": "BUY" if buy else "SELL",
                                "entry": get_second_entry(
                                    "BUY" if buy else "SELL",
                                    filled_price,
                                    filled_risk
                                ),
                                "sl": filled_sl,
                                "tp": filled_tp,
                                "setup_time": last_setup_time,
                                "entry_time": data.index[-1]
                            }
                            second_pullback_touched = False
                            second_order_placed = False

                    print(
                        f"{Fore.GREEN if buy else Fore.RED}"
                        f"LIMIT ORDER FILLED -> {"BUY" if buy else "SELL"} POSITION ACTIVE"
                        f"{Style.RESET_ALL}"
                    )
                else:
                    print(
                        "Abnormally position: "
                        "you have an open position "
                        "with OPTIMIZED SP2L TRADER VER13.0 "
                        "but the status key is False!!"
                    )

            # =================================================
            # 0.5-SECOND LIGHTWEIGHT MARKET UPDATE
            #
            # This single small request also tells us whether the M1
            # candle changed. We avoid a second GetRates(0.5) request.
            # =================================================

            if symbol in market_data_cache:
                probe_data, current_candle_time = update_lightweight_data(
                    symbol,
                    market_data_cache[symbol]
                )
            else:
                probe_data, current_candle_time = update_lightweight_data(
                    symbol,
                    pd.DataFrame(
                        columns=["open", "high", "low", "close", "EMA", "ADX"]
                    )
                )

            if current_candle_time is None:
                continue

            # Use the timestamp from the MT5 chart data for Market Status logs.
            _market_status_chart_time = current_candle_time

            # =================================================
            # FULL PROCESSING ONLY ON CANDLE CHANGE
            # =================================================

            new_candle = (
                symbol not in market_data_cache
                or last_processed_candle != current_candle_time
            )

            if new_candle:

                full_data = get_data(symbol)

                if full_data is None or full_data.empty:
                    continue

                market_data_cache[symbol] = full_data
                last_processed_candle = current_candle_time

                # print(
                #     f"\nNEW CANDLE -> FULL PROCESSING: "
                #     f"{current_candle_time}"
                # )

            else:

                # probe_data already contains the latest intrabar OHLC
                # values and the lightweight EMA update.
                market_data_cache[symbol] = probe_data

            data = market_data_cache[symbol]

            # =================================================
            # TIME / DAY ENTRY BLOCK
            # =================================================
            # Use the raw candle timestamp from MT5. The user explicitly
            # wants broker/chart time, so no timezone conversion is applied.
            entry_block_reason = get_entry_block_reason(current_candle_time)

            # =================================================
            # NEWS BLOCK
            # =================================================
            # Keep spike detection visible in the log, but do not allow the
            # strategy state machine to create/execute an entry while a
            # high-impact news block is active.
            if news_active:
                last_news_spike_log_key = log_spike_blocked_by_news(
                    data,
                    news_state,
                    last_news_spike_log_key
                )

                # No stale setup may survive the news window. Preserve
                # `status` until get_trade_state() confirms that MT5 no longer
                # has the position. This allows the normal SL/TP close handler
                # to run even if the position closes during the news window.
                pending_setup = None
                trade_setup = None
                second_setup = None
                second_pullback_touched = False
                second_order_placed = False
                buy = False
                sell = False

                elapsed = time_module.perf_counter() - loop_start_time
                remaining = LOOP_SECONDS - elapsed
                if remaining > 0:
                    time_module.sleep(remaining)
                continue

            # A cancelled/expired Entry-1 limit order must also remove any
            # local second-entry state that may have been created for it.
            if LIMIT_ORDER and pending_setup is None and not status:
                second_setup = None
                second_pullback_touched = False
                second_order_placed = False

            # =================================================
            # TIME / DAY BLOCK -> NO NEW ENTRIES
            # =================================================
            # Existing positions are never force-closed by this filter.
            # An Entry-1 LIMIT order, however, is a live future entry, so it
            # must be cancelled when the no-trade window/day becomes active.
            # The originating setup is consumed via last_setup_time so it
            # cannot reappear repeatedly during the blocked period.
            if entry_block_reason is not None:
                if pending_setup is not None:
                    if (
                        LIMIT_ORDER
                        and pending_setup.get("limit_order_placed", False)
                    ):
                        ticket = pending_setup.get("limit_order_ticket")
                        if ticket is not None:
                            Meta.run(
                                symbol, False, False, lot, magic=MAGIC,
                                pending_action="cancel", pending_ticket=ticket
                            )
                            print(
                                f"{Fore.YELLOW}LIMIT ORDER CANCELLED -> "
                                f"entry filter active ({entry_block_reason})"
                                f"{Style.RESET_ALL}"
                            )

                    setup_time = pending_setup.get("setup_time")
                    if setup_time is not None:
                        last_setup_time = setup_time
                    pending_setup = None

                # A setup that would otherwise be detected on this candle
                # is consumed for this candle only. When the next candle
                # arrives, normal detection resumes if the filter allows it.
                if current_candle_time is not None and not status:
                    last_setup_time = current_candle_time

                # The second entry is a new trade, so it is also blocked.
                # Do not alter an already-open second position.
                second_setup = None
                second_pullback_touched = False

                if last_entry_filter_log_reason != entry_block_reason:
                    print(
                        f"{Fore.YELLOW}ENTRY FILTER ACTIVE | "
                        f"{entry_block_reason} -> new entries blocked"
                        f"{Style.RESET_ALL}"
                    )
                    last_entry_filter_log_reason = entry_block_reason

                elapsed = time_module.perf_counter() - loop_start_time
                remaining = LOOP_SECONDS - elapsed
                if remaining > 0:
                    time_module.sleep(remaining)
                continue

            # The blocked period has ended. Reset the one-time log guard so
            # the next blocked period can produce a fresh status message.
            last_entry_filter_log_reason = None

            # =================================================
            # STRATEGY
            #
            # Strategy receives cached data. Therefore it no longer
            # downloads/rebuilds NUMBER_OF_DATA every 0.5 second.
            # Pending entry and current-candle setup detection remain
            # active every 0.5 second.
            # =================================================

            last_setup_time_ref = [last_setup_time]
            (
                buy,
                sell,
                status,
                sl,
                tp,
                pending_setup,
                trade_setup
            ) = Strategy(
                symbol,
                buy,
                sell,
                status,
                pending_setup,
                data=data,
                last_setup_time=last_setup_time,
                last_setup_time_ref=last_setup_time_ref
            )
            last_setup_time = last_setup_time_ref[0]

            # =================================================
            # EXECUTE ENTRY 1
            # =================================================

            if trade_setup is not None:

                direction = trade_setup["direction"]

                entry = trade_setup["entry"]
                sl = trade_setup["sl"]
                tp = trade_setup["tp"]

                # Check Market Status for every proposed entry and every LIMIT
                # repricing. LOG-ONLY reports the decision without changing
                # execution; blocking mode is explicitly opt-in.
                if USE_MARKET_STATUS_FILTER:
                    market_payload, market_error = read_market_status()
                    if market_payload is not None:
                        market_allowed, _market_logged = log_market_status_decision(
                            direction,
                            market_payload,
                            log_only=MARKET_STATUS_FILTER_LOG_ONLY,
                            setup_time=trade_setup.get("setup_time"),
                            entry_time=trade_setup.get("entry_time")
                        )
                        if not market_allowed and not MARKET_STATUS_FILTER_LOG_ONLY:
                            # If a previously placed LIMIT order is being
                            # repriced, cancel it and verify server state first.
                            if trade_setup.get("limit_order_update", False) and pending_setup is not None:
                                ticket = pending_setup.get("limit_order_ticket")
                                if ticket is not None:
                                    Meta.run(
                                        symbol, False, False, lot, magic=MAGIC,
                                        pending_action="cancel", pending_ticket=ticket
                                    )
                                state = Meta.run(
                                    symbol, False, False, lot,
                                    magic=MAGIC, pending_action="state"
                                )
                                if (
                                    state is not None
                                    and state.get("query_ok", False)
                                    and state.get("order") is None
                                    and state.get("position") is None
                                ):
                                    _clear_state_log((
                                        "market_status_cancel_unconfirmed",
                                        str(trade_setup.get("setup_time")), ticket
                                    ))
                                    pending_setup = None
                                    last_setup_time = trade_setup.get("setup_time", last_setup_time)
                                    last_setup_time_ref[0] = last_setup_time
                                    trade_setup = None
                                else:
                                    _log_state_once(
                                        (
                                            "market_status_cancel_unconfirmed",
                                            str(trade_setup.get("setup_time")), ticket
                                        ),
                                        f"{Fore.YELLOW}[{_market_status_log_time()}] MARKET STATUS FILTER: pending order cancellation not confirmed; retaining setup for reconciliation. ticket={ticket}{Style.RESET_ALL}"
                                    )
                                    trade_setup = None
                            else:
                                setup_time_to_consume = trade_setup.get("setup_time")
                                if setup_time_to_consume is not None:
                                    last_setup_time = setup_time_to_consume
                                    last_setup_time_ref[0] = setup_time_to_consume
                                pending_setup = None
                                trade_setup = None

                            if trade_setup is None:
                                elapsed = time_module.perf_counter() - loop_start_time
                                remaining = LOOP_SECONDS - elapsed
                                if remaining > 0:
                                    time_module.sleep(remaining)
                                continue

                # Check SR on every proposed entry and every LIMIT repricing.
                # Log-only is the safe initial rollout; live blocking is opt-in.
                sr_should_check = (
                    USE_SR_FILTER
                    and (
                        (trade_setup.get("limit_order", False) or trade_setup.get("limit_order_update", False))
                        and SR_BLOCK_PENDING_ORDERS
                        or (not trade_setup.get("limit_order", False) and not trade_setup.get("limit_order_update", False))
                        and SR_BLOCK_MARKET_ORDERS
                    )
                )
                if sr_should_check:
                    sr_level = evaluate_sr_entry(direction, entry, sl, tp)
                    if sr_level is not None:
                        log_sr_decision(
                            direction, entry, sl, tp, sr_level,
                            log_only=SR_FILTER_LOG_ONLY,
                            setup_time=trade_setup.get("setup_time"),
                            entry_time=trade_setup.get("entry_time")
                        )
                        if not SR_FILTER_LOG_ONLY:
                            # If this was an existing pending order being repriced,
                            # cancel and reconcile it before discarding local state.
                            if trade_setup.get("limit_order_update", False) and pending_setup is not None:
                                ticket = pending_setup.get("limit_order_ticket")
                                if ticket is not None:
                                    Meta.run(symbol, False, False, lot, magic=MAGIC, pending_action="cancel", pending_ticket=ticket)
                                state = Meta.run(symbol, False, False, lot, magic=MAGIC, pending_action="state")
                                if state is not None and state.get("query_ok", False) and state.get("order") is None and state.get("position") is None:
                                    _clear_state_log(("sr_cancel_unconfirmed", str(trade_setup.get("setup_time")), ticket))
                                    pending_setup = None
                                    last_setup_time = trade_setup.get("setup_time", last_setup_time)
                                    last_setup_time_ref[0] = last_setup_time
                                    trade_setup = None
                                else:
                                    _log_state_once(
                                        ("sr_cancel_unconfirmed", str(trade_setup.get("setup_time")), ticket),
                                        f"{Fore.YELLOW}SR FILTER: pending order cancellation not confirmed; retaining setup for reconciliation. ticket={ticket}{Style.RESET_ALL}"
                                    )
                                    trade_setup = None
                            else:
                                setup_time_to_consume = trade_setup.get("setup_time")
                                if setup_time_to_consume is not None:
                                    last_setup_time = setup_time_to_consume
                                    last_setup_time_ref[0] = setup_time_to_consume
                                # A blocked setup is terminal: do not leave its
                                # local pending state available for another order attempt.
                                pending_setup = None
                                trade_setup = None
                            if trade_setup is None:
                                elapsed = time_module.perf_counter() - loop_start_time
                                remaining = LOOP_SECONDS - elapsed
                                if remaining > 0:
                                    time_module.sleep(remaining)
                                continue

                print()
                print("-" * 75)
                print(
                    f"{Fore.GREEN if direction == 'BUY' else Fore.RED}"
                    f"VALID {direction} ENTRY"
                    f"{Style.RESET_ALL}"
                )

                print(
                    "Setup time :",
                    trade_setup["setup_time"]
                )

                print(
                    "Entry time :",
                    trade_setup["entry_time"]
                )

                print(
                    "Entry      :",
                    round(entry, DIGITS)
                )

                print(
                    "SL         :",
                    round(sl, DIGITS)
                )

                print(
                    "TP         :",
                    round(tp, DIGITS)
                )

                print(
                    "Risk       :",
                    round(
                        trade_setup["risk"],
                        DIGITS
                    )
                )

                print(
                    "Second     :",
                    round(
                        trade_setup["second_entry"],
                        DIGITS
                    )
                )

                print("-" * 75)

                trade_lot = lot
                if not USE_FIXED_LOT and not trade_setup.get("limit_order_update", False):
                    sizing_entry = float(trade_setup.get("limit_price", entry)) if trade_setup.get("limit_order", False) else float(entry)
                    trade_lot, _risk_pct, _tp_streak, _risk_cash = calculate_risk_based_lot(
                        symbol, direction, sizing_entry, sl, lot, magic=MAGIC
                    )
                    if trade_lot is None:
                        # The configured risk budget cannot be respected with
                        # this broker's minimum lot/margin; consume this setup
                        # rather than retrying and repeatedly logging it.
                        setup_time_to_consume = trade_setup.get("setup_time")
                        if setup_time_to_consume is not None:
                            last_setup_time = setup_time_to_consume
                        pending_setup = None
                        trade_setup = None
                        continue

                if trade_setup.get("limit_order_update", False):
                    # The pending order already exists. Strategy has modified
                    # its price; keep the local second-entry calculations in
                    # sync with the new risk/TP, but do not place another order.
                    if USE_SECOND_ENTRY:
                        second_setup = None
                    trade_setup = None

                elif trade_setup.get("limit_order", False):
                    # Pending orders use the exact requested limit price. TP
                    # is derived from that price and the fixed SL, so it does
                    # not depend on a later market quote.
                    limit_price = float(trade_setup["limit_price"])
                    # Pending orders carry a safe initial TP; when filled, Meta.run
                    # reconciles TP against the actual MT5 position fill price.
                    Meta.SetExecutionBasedTP(
                        enabled=True, tp_r=TP_R, signal_entry=limit_price
                    )

                    limit_wait_key = (
                        "limit_price_wait",
                        str(trade_setup.get("setup_time")),
                        str(direction)
                    )
                    if not _limit_order_price_is_valid(symbol, direction, limit_price):
                        _log_state_once(
                            limit_wait_key,
                            f"{Fore.YELLOW}LIMIT ORDER WAITING | {direction} | "
                            f"price:{round(limit_price, DIGITS)} is temporarily on the wrong side of market; "
                            f"setup retained for retry.{Style.RESET_ALL}"
                        )
                        # The quote may have crossed between Strategy's pre-check
                        # and this final execution check. Keep the setup alive so
                        # the next poll can retry; do not consume the setup here.
                        trade_setup = None
                        continue

                    # The quote is valid at the actual submission check; allow
                    # this same setup to report a future independent wait event.
                    _clear_state_log(limit_wait_key)
                    result = Meta.run(
                        symbol,
                        direction == "BUY",
                        direction == "SELL",
                        trade_lot,
                        tp,
                        sl,
                        MAGIC,
                        stopLossPure=True,
                        pending_action="place",
                        pending_price=limit_price,
                        pending_sl=sl,
                        pending_tp=tp,
                        pending_comment="SP2L Limit Entry",
                    )

                    result_retcode = getattr(result, "retcode", None) if result is not None else None
                    result_is_existing_order = (
                        result is not None
                        and hasattr(result, "ticket")
                        and int(getattr(result, "magic", -1)) == int(MAGIC)
                    )
                    if result is not None and (
                        result_retcode in (mt5.TRADE_RETCODE_DONE, mt5.TRADE_RETCODE_PLACED)
                        or result_is_existing_order
                    ):
                        pending_setup["limit_order_placed"] = True
                        pending_setup["limit_order_ticket"] = int(result.order) if hasattr(result, "order") else (int(result.ticket) if hasattr(result, "ticket") else None)
                        pending_setup["limit_price"] = limit_price
                        if LIMIT_ORDER_PRICE_SOURCE == "PULLBACK_LOW":
                            pending_setup["limit_reference_time"] = data.index[-2]
                        else:
                            pending_setup["limit_reference_time"] = pending_setup["setup_time"]
                        print(
                            f"{Fore.CYAN}LIMIT ORDER PLACED | "
                            f"{direction} | price:{round(limit_price, DIGITS)} | "
                            f"SL:{round(sl, DIGITS)} | TP:{round(tp, DIGITS)} | "
                            f"ticket:{pending_setup["limit_order_ticket"]}"
                            f"{Style.RESET_ALL}"
                        )
                    else:
                        # Do not consume a valid setup merely because Meta.run
                        # returned None / an unaccepted result. Keep it alive;
                        # Meta.run rechecks positions/orders before every retry,
                        # preventing duplicate placement if the first request's
                        # outcome was ambiguous.
                        pending_setup["limit_order_placed"] = False
                        pending_setup["limit_order_ticket"] = None
                        pending_setup["limit_price"] = limit_price
                        print(
                            f"{Fore.YELLOW}LIMIT ORDER NOT CONFIRMED | setup retained for retry | "
                            f"Meta result={result!r}"
                            f"{Style.RESET_ALL}"
                        )

                    # Consume the pattern only after a confirmed pending order
                    # (or an already-existing matching order) was found.
                    if pending_setup is not None and pending_setup.get("limit_order_placed", False):
                        last_setup_time = trade_setup["setup_time"]

                else:
                    # TP is calculated by Meta at the actual executable
                    # Ask/Bid using the fixed SL and TP_R.
                    Meta.SetExecutionBasedTP(
                        enabled=True,
                        tp_r=TP_R,
                        signal_entry=entry
                    )

                    Meta.run(
                        symbol,
                        buy,
                        sell,
                        trade_lot,
                        tp,
                        sl,
                        MAGIC,
                        stopLossPure=True
                    )

                    # Mark the originating setup candle as consumed immediately.
                    last_setup_time = trade_setup["setup_time"]

                # =================================================
                # SECOND ENTRY SETUP
                # =================================================

                if USE_SECOND_ENTRY and not trade_setup.get("limit_order", False):

                    second_setup = {
                        "direction": direction,
                        "entry": trade_setup["second_entry"],
                        "sl": sl,
                        # The second trade must use exactly the same TP
                        # level as the first trade. It is an absolute price,
                        # not a new TP_R calculation from the second entry.
                        # however, it'll update in meta by first entry new tp
                        "tp": tp,
                        "setup_time": trade_setup["setup_time"],
                        "entry_time": trade_setup["entry_time"],
                        "first_entry_lot": trade_lot
                    }

                    # A new second-entry setup starts with no pullback
                    # having occurred yet.
                    second_pullback_touched = False

                    print(
                        f"{Fore.MAGENTA}"
                        f"Second entry is ENABLED."
                        f"{Style.RESET_ALL}"
                    )

                    print(
                        "Second entry price:",
                        round(
                            second_setup["entry"],
                            DIGITS
                        )
                    )

                    print(
                        "Second entry volume:",
                        trade_lot * SECOND_ENTRY_VOLUME_MULTIPLIER
                    )

                trade_setup = None

            # =================================================
            # MANAGE SECOND ENTRY ORDER / POSITION
            #
            # second_status is independent from the first-entry
            # status. The second trade uses SECOND_ENTRY_MAGIC=9.
            # =================================================

            if USE_SECOND_ENTRY:

                (
                    second_position_exists,
                    second_row,
                    second_pending_exists,
                    second_pending_row
                ) = get_second_trade_state(symbol)

                # ---------------------------------------------
                # Pending order -> active position
                # ---------------------------------------------
                if second_position_exists and not second_status:

                    second_status = True

                    print(
                        f"{Fore.MAGENTA}"
                        f"Second entry position is ACTIVE "
                        f"(magic:{SECOND_ENTRY_MAGIC})"
                        f"{Style.RESET_ALL}"
                    )

                # ---------------------------------------------
                # Active second position -> closed
                # ---------------------------------------------
                elif (
                    not second_position_exists
                    and second_status
                ):

                    second_status = False
                    second_setup = None
                    second_order_placed = False
                    second_pullback_touched = False

                    print(
                        f"Second entry "
                        f"{Fore.YELLOW}"
                        f"position closed / "
                        f"SL or TP hit "
                        f"(magic:{SECOND_ENTRY_MAGIC})"
                        f"{Style.RESET_ALL}"
                    )

                # Keep the local flag synchronized with MT5.
                second_order_placed = (
                    second_position_exists
                    or
                    second_pending_exists
                )

                # ---------------------------------------------
                # SECOND ENTRY = PULLBACK + RECLAIM
                #
                # The second trade must NOT open merely because price
                # reaches/crosses second_entry. First price must move
                # through the second-entry level in the pullback
                # direction, and only after that may a reclaim of the
                # level trigger the market order.
                #
                # BUY  -> Ask must first go <= level, then reclaim > level.
                # SELL -> Bid must first go >= level, then reclaim < level.
                #
                # The TP is exactly the first trade TP.
                # ---------------------------------------------
                if (
                    second_setup is not None
                    and
                    not second_order_placed
                    and
                    not second_status
                ):

                    second_direction = second_setup["direction"]
                    second_entry = float(second_setup["entry"])
                    second_sl = float(second_setup["sl"])
                    second_tp = float(second_setup["tp"])
                    if USE_FIXED_LOT:
                        second_base_lot = lot
                    else:
                        second_base_lot, _second_risk_pct, _second_tp_streak, _second_risk_cash = calculate_risk_based_lot(
                            symbol, second_direction, second_entry, second_sl, lot, magic=SECOND_ENTRY_MAGIC
                        )
                    second_volume = (
                        None if second_base_lot is None
                        else second_base_lot * SECOND_ENTRY_VOLUME_MULTIPLIER
                    )
                    if second_volume is None:
                        print("SECOND ENTRY SKIPPED | dynamic risk budget cannot fit broker lot/margin constraints.")
                        second_order_placed = True
                        second_setup = None
                        continue

                    tick = mt5.symbol_info_tick(symbol)

                    if tick is not None:

                        if second_direction == "BUY":
                            trigger_price = float(tick.ask)
                            second_buy = True
                            second_sell = False

                            # Step 1: price must actually pull back to
                            # or below the second-entry level.
                            if trigger_price <= second_entry:
                                second_pullback_touched = True

                            # Step 2: after the pullback has happened,
                            # open only when price reclaims the level.
                            second_triggered = (
                                second_pullback_touched
                                and
                                trigger_price > second_entry
                            )
                        else:
                            trigger_price = float(tick.bid)
                            second_buy = False
                            second_sell = True

                            # Step 1: price must actually pull back to
                            # or above the second-entry level.
                            if trigger_price >= second_entry:
                                second_pullback_touched = True

                            # Step 2: after the pullback has happened,
                            # open only when price reclaims the level.
                            second_triggered = (
                                second_pullback_touched
                                and
                                trigger_price < second_entry
                            )

                        if second_triggered:

                            print()
                            print("-" * 75)
                            print(
                                f"{Fore.MAGENTA}"
                                f"SECOND ENTRY TRIGGERED"
                                f"{Style.RESET_ALL}"
                            )
                            print(
                                "Second entry signal :",
                                round(second_entry, DIGITS)
                            )
                            print(
                                "Trigger Ask/Bid     :",
                                round(trigger_price, DIGITS)
                            )
                            print(
                                "Second entry SL     :",
                                round(second_sl, DIGITS)
                            )
                            print(
                                "First trade TP      :",
                                round(second_tp, DIGITS)
                            )
                            print(
                                "Second entry volume :",
                                second_volume
                            )
                            print(
                                "Magic               :",
                                SECOND_ENTRY_MAGIC
                            )


                            # The second trade must NOT recalculate TP from
                            # its actual fill. Meta receives the first
                            # trade's absolute TP and keeps it unchanged.
                            Meta.SetExecutionBasedTP(
                                enabled=False
                            )
                            
                            Meta.run(
                                symbol,
                                second_buy,
                                second_sell,
                                second_volume,
                                second_tp,
                                second_sl,
                                SECOND_ENTRY_MAGIC,
                                stopLossPure=True
                            )

                            # Re-check MT5 immediately so the local flag
                            # is synchronized without waiting for another
                            # strategy cycle.
                            second_position_exists_after, _ = get_trade_state(
                                symbol,
                                SECOND_ENTRY_MAGIC
                            )

                            if second_position_exists_after:
                                second_status = True
                                second_order_placed = True
                                second_setup = None
                                second_pullback_touched = False
                                
                            else:
                                print(
                                    f"{Fore.RED}"
                                    f"SECOND ENTRY NOT CONFIRMED "
                                    f"(magic:{SECOND_ENTRY_MAGIC})"
                                    f"{Style.RESET_ALL}"
                                )

        # -------------------------------------------------------------
    # 0.5-second polling with compensated sleep.
    # The expensive full processing is still guarded by the
    # candle-change check above, so reducing the polling interval
    # does not cause a full historical rebuild every 0.5 seconds.
    # -------------------------------------------------------------
    elapsed = time_module.perf_counter() - loop_start_time
    remaining = LOOP_SECONDS - elapsed

    if remaining > 0:
        time_module.sleep(remaining)
