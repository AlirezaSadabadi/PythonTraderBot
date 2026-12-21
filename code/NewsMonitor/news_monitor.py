#!/usr/bin/env python3
# trading bot High-Impact News Monitor
# Providers: FinanceCalendar -> XOOMAR -> USOfficial -> PersianFX
# No scraping. All providers are JSON/ICS/API based.
__author__ = "Alireza Sadabadi"
__copyright__ = "Copyright (c) 2026 Alireza Sadabadi. All rights reserved."
__credits__ = ["Alireza Sadabadi"]
__license__ = "Apache"
__version__ = "1.5.7-BLS-NEW-YORK-TIMEZONE-FIX"
__maintainer__ = "Alireza Sadabadi"
__email__ = "alirezasadabady@gmail.com"
__status__ = "Test - v1.5.7 UTC internal calculations and broker-chart display logs - US Holidays"
__doc__ = "you can see the tutorials in https://youtube.com/@alirezasadabadi?si=d8o7LK_Ai1Hf68is"

import json
import os
import time
import tempfile
from datetime import datetime, timedelta, timezone, date
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo
import requests
from colorama import Fore, Style, init as colorama_init

colorama_init(autoreset=True)

# ============================================================
# SETTINGS
# ============================================================
BROKER_TIMEZONE = "Europe/Helsinki"
# Alpari broker/chart display timezone. ZoneInfo handles EET/EEST DST changes.
BROKER_TZ = ZoneInfo(BROKER_TIMEZONE)
# Retained only as an optional reference in diagnostics; never used for calculations.
MOSCOW_TZ = timezone(timedelta(hours=3), name="MSK")
# PersianFX returns naive event date/time in Iran local time (IRST, UTC+3:30).
# Iran has no seasonal DST changes since 2022; use this fixed offset for calendar times.
PERSIANFX_TZ = timezone(timedelta(hours=3, minutes=30), name="IRST")
# BLS ICS floating/local release times are published in U.S. Eastern time.
# ZoneInfo applies EST/EDT automatically according to each event date.
BLS_TZ = ZoneInfo("America/New_York")
STATUS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "news_status.json")
HISTORY_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "news_monitor_history.jsonl")

# Event protection window
NEWS_BLOCK_BEFORE_MINUTES = 30
NEWS_BLOCK_AFTER_MINUTES = 45
NEWS_LATE_GRACE_MINUTES = 15

# File freshness for trading bot. This is intentionally separate from event windows.
STATUS_MAX_AGE_SECONDS = 3600

# Polling policy
NORMAL_REFRESH_SECONDS = 60 * 60
NEAR_EVENT_REFRESH_SECONDS = 15 * 60
VERY_NEAR_EVENT_REFRESH_SECONDS = 5 * 60
IMMINENT_REFRESH_SECONDS = 60
NEAR_EVENT_MINUTES = 60
VERY_NEAR_EVENT_MINUTES = 30
IMMINENT_MINUTES = 10
ACTIVE_EVENT_REFRESH_SECONDS = 60

# Recalculate and rewrite the local news status between provider polls.
# This performs NO network requests; it uses the last valid calendar in memory.
LOCAL_HEARTBEAT_SECONDS = 15

# Network
REQUEST_TIMEOUT_SECONDS = 7.0
USER_AGENT = "NewsMonitor/1.5.7-CLEAN-LOGS"

# Do not hammer a provider after repeated failures.
PROVIDER_COOLDOWN_SECONDS = 60

FINANCECALENDAR_URL = "https://www.financecalendar.com/wp-json/fc/v1/calendar"
XOOMAR_URL = "https://xoomar.com/api/markets/calendar"
BLS_ICS_URL = "https://www.bls.gov/schedule/news_release/bls.ics"
BEA_ICS_URL = "https://www.bea.gov/news/schedule/icalendar"
FED_FOMC_URL = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
PERSIANFX_URL = "https://api.persianfx.com/api.php"

# Configure the currencies relevant to the instrument being monitored.
# Examples: XAUUSD -> {"USD", "XAU"}; EURGBP -> {"EUR", "GBP"};
# US30/SP500 -> {"USD"}.
RELEVANT_CURRENCIES = {"USD", "XAU"}
US_COUNTRY_WORDS = {
    "united states", "u.s.", "us", "usa", "american", "usd"
}
US_SOURCE_WORDS = {
    "bls", "bea", "census", "federal reserve", "fed", "department of labor",
    "treasury", "us treasury"
}

# Keywords used only to infer that an event with missing currency/country data
# is probably a US macro release. This is separate from the user-configurable
# event allowlist below and should not be edited to control trade blocking.
US_CURRENCY_INFERENCE_KEYWORDS = {
    "cpi", "consumer price index", "ppi", "producer price index",
    "nonfarm payrolls", "employment situation", "payrolls", "jobless claims",
    "initial jobless claims", "pce", "personal income", "personal outlays",
    "gdp", "retail sales", "durable goods", "industrial production", "jolts",
    "fomc", "fed rate", "federal funds", "interest rate decision",
    "ism manufacturing", "ism services", "housing starts", "building permits",
    "new home sales", "consumer confidence", "trade balance", "beige book"
}

# USER CONFIGURATION: only high-impact US/USD events whose names match at least
# one keyword below are allowed to activate the news block / close positions.
# Remove keywords to ignore those releases; add keywords to include more releases.
# This list does NOT filter high-impact events for other explicitly relevant
# currencies (for example EUR in an EURGBP configuration).
# If True, every high-impact relevant event is accepted; US_EVENT_KEYWORDS is ignored for USD events.
# If False, USD events must match US_EVENT_KEYWORDS.
ALL_NEWS = False

US_EVENT_KEYWORDS = {
    # Inflation
    "cpi", "consumer price index", "ppi", "producer price index",
    "pce", "personal consumption expenditures", "personal income and outlays",

    # Employment / labor
    "nonfarm payroll", "non-farm payroll", "employment situation",
    "jobless claims", "initial jobless claims", "unemployment rate",

    # Growth / activity
    "gdp", "gross domestic product", "retail sales", "durable goods",
    "industrial production", "ism manufacturing", "ism services",

    # Monetary policy
    "fomc", "federal funds rate", "fed rate", "interest rate decision",
    "federal reserve rate",

    # Other major US releases
    "jolts", "consumer confidence", "housing starts", "building permits",
    "new home sales", "beige book",
}



# ============================================================
# US MARKET HOLIDAY CALENDAR (separate from news_status.json)
# ============================================================

HOLIDAY_TIMEZONE = "UTC"
HOLIDAY_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "us_market_holidays.json")
HOLIDAY_CALENDAR_VERSION = 2
EARLY_CLOSE_CUTOFF_UTC = "16:00"
_last_holiday_check_month = None


def _month_start(value):
    return value.replace(day=1)


def _add_months(value, months):
    month_index = value.year * 12 + (value.month - 1) + months
    year, month_zero = divmod(month_index, 12)
    return datetime(year, month_zero + 1, 1).date()


def _nth_weekday(year, month, weekday, n):
    first = datetime(year, month, 1).date()
    return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))


def _last_weekday(year, month, weekday):
    next_month = _add_months(datetime(year, month, 1).date(), 1)
    last = next_month - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def _observed_nyse_date(day):
    # NYSE observes Saturday holidays on Friday and Sunday holidays on Monday.
    if day.weekday() == 5:
        return day - timedelta(days=1)
    if day.weekday() == 6:
        return day + timedelta(days=1)
    return day


def _easter_sunday(year):
    """Gregorian Easter date (Meeus/Jones/Butcher algorithm)."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return datetime(year, month, day).date()


def _federal_holidays(year):
    """Actual Federal Reserve holiday dates (not NYSE observed dates)."""
    return {
        date(year, 1, 1): "New Year's Day",
        _nth_weekday(year, 1, 0, 3): "Martin Luther King Jr. Day",
        _nth_weekday(year, 2, 0, 3): "Washington's Birthday (Presidents Day)",
        _last_weekday(year, 5, 0): "Memorial Day",
        date(year, 6, 19): "Juneteenth National Independence Day",
        date(year, 7, 4): "Independence Day",
        _nth_weekday(year, 9, 0, 1): "Labor Day",
        _nth_weekday(year, 10, 0, 2): "Columbus Day",
        date(year, 11, 11): "Veterans Day",
        _nth_weekday(year, 11, 3, 4): "Thanksgiving Day",
        date(year, 12, 25): "Christmas Day",
    }


def _utc_today(now_utc=None):
    """Return the current UTC date; all calendar timestamps use UTC."""
    now_utc = (now_utc or utc_now()).astimezone(timezone.utc)
    return now_utc.date()


def _build_holiday_calendar(now=None):
    """Build only the current and following calendar months; no network calls."""
    utc_today = _utc_today(now.astimezone(timezone.utc)) if now else _utc_today()
    coverage_start = _month_start(utc_today)
    coverage_end = _add_months(coverage_start, 2) - timedelta(days=1)

    entries = {}

    def add(day, category, name, action, source, **extra):
        if not (coverage_start <= day <= coverage_end):
            return
        row = entries.setdefault(day.isoformat(), {
            "date": day.isoformat(),
            "weekday": day.strftime("%A"),
            "name": name,
            "action": action,
            "categories": [],
            "sources": [],
        })
        if category not in row["categories"]:
            row["categories"].append(category)
        if source not in row["sources"]:
            row["sources"].append(source)
        # Priority: full-day block > early close > monitor-only.
        action_priority = {"MONITOR_ONLY": 1, "EARLY_CLOSE": 2, "BLOCK_FULL_DAY": 3}
        if action_priority.get(action, 0) > action_priority.get(row.get("action"), 0):
            row["action"] = action
        if name and name not in row["name"].split(" / "):
            row["name"] = f"{row['name']} / {name}"
        row.update(extra)

    for year in range(coverage_start.year, coverage_end.year + 1):
        for holiday, name in _federal_holidays(year).items():
            # Federal Reserve Banks remain open on the preceding Friday when
            # a holiday falls on Saturday; Sunday holidays are observed Monday.
            fed_closure = holiday + timedelta(days=1) if holiday.weekday() == 6 else holiday
            add(fed_closure, "FEDERAL_RESERVE", name, "BLOCK_FULL_DAY", "Federal Reserve")

            # NYSE remains open on Columbus Day and Veterans Day even though
            # Federal Reserve banks are closed on those dates.
            if name not in {"Columbus Day", "Veterans Day"}:
                nyse_closure = _observed_nyse_date(holiday)
                add(nyse_closure, "NYSE_CLOSED", name, "BLOCK_FULL_DAY", "NYSE")

        good_friday = _easter_sunday(year) - timedelta(days=2)
        add(good_friday, "NYSE_CLOSED", "Good Friday", "BLOCK_FULL_DAY", "NYSE")

        # Third-Friday standard monthly equity/options expiration.
        for month in range(1, 13):
            opex = _nth_weekday(year, month, 4, 3)
            # If the standard date is a full NYSE holiday, move to the prior
            # business day. (This is a fallback rule; standard dates are usually Fridays.)
            while opex.weekday() >= 5 or opex in {
                _observed_nyse_date(d) for d in _federal_holidays(year)
            } or opex == good_friday:
                opex -= timedelta(days=1)
            add(opex, "OPTIONS_EXPIRATION", "Monthly Options Expiration (OPEX)",
                "BLOCK_FULL_DAY", "Third-Friday rule")

        # Early-close sessions remain tradable until the fixed UTC cutoff.
        # This deliberately avoids New York DST conversions in the trading logic.
        independence_observed = _observed_nyse_date(date(year, 7, 4))
        independence_early_close = independence_observed - timedelta(days=1)
        while independence_early_close.weekday() >= 5:
            independence_early_close -= timedelta(days=1)

        early_closes = [
            (_last_weekday(year, 5, 0) - timedelta(days=3), "Memorial Day eve"),
            (independence_early_close, "Independence Day eve"),
            (_nth_weekday(year, 11, 3, 4) + timedelta(days=1), "Black Friday (Day after Thanksgiving)"),
            (date(year, 12, 24), "Christmas Eve"),
            (date(year, 12, 31), "New Year's Eve"),
        ]
        for day, name in early_closes:
            # Full NYSE closures are retained as BLOCK_FULL_DAY.
            if day.weekday() < 5:
                add(day, "SIFMA_EARLY_CLOSE", name, "EARLY_CLOSE", "SIFMA",
                    cutoff_time_utc=EARLY_CLOSE_CUTOFF_UTC)

        # UK Boxing Day substitute is informational only for this US calendar.
        boxing_day = date(year, 12, 26)
        if boxing_day.weekday() == 5:
            boxing_observed = boxing_day + timedelta(days=2)
        elif boxing_day.weekday() == 6:
            boxing_observed = boxing_day + timedelta(days=2)
        else:
            boxing_observed = boxing_day
        add(boxing_observed, "UK_BANK_HOLIDAY", "Boxing Day (UK substitute)",
            "MONITOR_ONLY", "UK bank holiday calendar")

    dates = sorted(entries.values(), key=lambda item: item["date"])
    return {
        "calendar_version": HOLIDAY_CALENDAR_VERSION,
        "generated_at_utc": utc_now().isoformat(),
        "timezone": HOLIDAY_TIMEZONE,
        "coverage_start": coverage_start.isoformat(),
        "coverage_end": coverage_end.isoformat(),
        "policy": {
            "block_full_day": "Federal Reserve holidays, NYSE full closures, and monthly OPEX",
            "early_close": f"SIFMA early-close dates, tradable until {EARLY_CLOSE_CUTOFF_UTC} UTC",
            "monitor_only": "UK bank holidays and informational dates without a trading restriction",
            "open_positions": "Not handled by this calendar; only new entries/pending orders are intended to be filtered by SP2L",
        },
        "dates": dates,
    }


def _holiday_file_has_coverage(current_month):
    try:
        with open(HOLIDAY_FILE, "r", encoding="utf-8") as f:
            existing = json.load(f)
        expected_start = current_month.isoformat()
        expected_end = (_add_months(current_month, 2) - timedelta(days=1)).isoformat()
        return (
            isinstance(existing, dict)
            and existing.get("calendar_version") == HOLIDAY_CALENDAR_VERSION
            and existing.get("timezone") == HOLIDAY_TIMEZONE
            and existing.get("coverage_start") == expected_start
            and existing.get("coverage_end") == expected_end
            and isinstance(existing.get("dates"), list)
        )
    except (OSError, ValueError, TypeError):
        return False


def _atomic_write_holiday_calendar(calendar_data):
    target_dir = os.path.dirname(HOLIDAY_FILE) or "."
    os.makedirs(target_dir, exist_ok=True)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=target_dir,
            prefix=".us_market_holidays_", suffix=".tmp", delete=False
        ) as f:
            tmp = f.name
            json.dump(calendar_data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())

        replace_delays = (0.05, 0.10, 0.20, 0.40, 0.80, 1.00)
        for attempt, delay in enumerate((*replace_delays, None), start=1):
            try:
                os.replace(tmp, HOLIDAY_FILE)
                tmp = None
                break
            except PermissionError:
                if delay is None:
                    raise
                time.sleep(delay)
            except OSError as exc:
                if getattr(exc, "winerror", None) not in (5, 32, 33) or delay is None:
                    raise
                time.sleep(delay)
    finally:
        if tmp and os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def ensure_holiday_calendar():
    """Check once at startup/month change; silently keep a valid covered file."""
    current_month = _month_start(_utc_today())
    if _holiday_file_has_coverage(current_month):
        return "current"

    existed = os.path.exists(HOLIDAY_FILE)
    try:
        calendar_data = _build_holiday_calendar()
        if not isinstance(calendar_data.get("dates"), list):
            raise ValueError("invalid calendar dates")
        _atomic_write_holiday_calendar(calendar_data)
        start = calendar_data["coverage_start"]
        end = calendar_data["coverage_end"]
        action = "UPDATED" if existed else "CREATED"
        log(f"HOLIDAY CALENDAR {action} | {start} to {end} | {len(calendar_data['dates'])} date(s)",
            Fore.GREEN)
        return action.lower()
    except Exception as exc:
        log(f"HOLIDAY CALENDAR FAILED | {type(exc).__name__}: {str(exc)[:140]}",
            Fore.YELLOW)
        return "failed"


# ============================================================
# LOGGING
# ============================================================

def now_local_str():
    # Console timestamps are shown in the broker/chart timezone; stored data stays UTC.
    return utc_now().astimezone(BROKER_TZ).strftime("%Y-%m-%d %H:%M:%S")


def log(message, color=None):
    """Compact, readable console logger. Full diagnostics remain in JSON/history."""
    text = f"[{now_local_str()}] {message}"
    if color:
        print(color + text + Style.RESET_ALL, flush=True)
    else:
        print(text, flush=True)


def short_provider_error(exc):
    """Keep console errors short while the full exception is retained in status/history."""
    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None)
    if status:
        labels = {401: "Unauthorized - API key missing/invalid", 403: "Forbidden - access denied", 429: "Rate limit exceeded"}
        return f"HTTP {status} ({labels.get(status, 'request failed')})"
    message = str(exc).split(" for url:")[0]
    return f"{type(exc).__name__}: {message[:180]}"


# ============================================================
# HELPERS
# ============================================================

def utc_now():
    return datetime.now(timezone.utc)


def parse_dt(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        text = str(value).strip()
        if not text:
            return None
        try:
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except Exception:
            dt = None
        if dt is None:
            for fmt in (
                "%Y-%m-%d %H:%M:%S",
                "%Y-%m-%d %H:%M",
                "%Y/%m/%d %H:%M:%S",
                "%Y/%m/%d %H:%M",
            ):
                try:
                    dt = datetime.strptime(text, fmt)
                    break
                except Exception:
                    pass
        if dt is None:
            try:
                dt = parsedate_to_datetime(text)
            except Exception:
                return None
    if dt.tzinfo is None:
        # Calendar APIs used here are normalized to UTC when timezone is absent.
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def normalize_impact(value):
    if value is None:
        return ""
    s = str(value).strip().lower()
    if s in {"high", "red", "3", "3.0", "high impact"}:
        return "high"
    if s in {"medium", "mid", "orange", "2", "2.0", "medium impact"}:
        return "medium"
    if s in {"low", "yellow", "1", "1.0", "low impact"}:
        return "low"
    return s


def text_blob(*values):
    return " ".join(str(v or "") for v in values).strip().lower()


def infer_event_currency(event):
    """Infer a missing currency from explicit country/event wording, conservatively."""
    currency = str(event.get("currency") or event.get("currencyCode") or "").strip().upper()
    if currency:
        return currency
    name = text_blob(event.get("name"), event.get("title"), event.get("eventName"), event.get("event_name"))
    country = text_blob(event.get("country"), event.get("countryName"), event.get("region"))
    source = text_blob(event.get("source"), event.get("source_name"), event.get("sourceName"))
    combined = f"{country} {name} {source}"
    # Explicit non-US country names must be handled before generic CPI/GDP terms.
    if any(x in combined for x in ("united kingdom", " uk ", "britain", "british", " gbp", "uk cpi", "uk inflation")):
        return "GBP"
    if any(x in combined for x in ("australia", "australian", " aud", "australia cpi")):
        return "AUD"
    if any(x in combined for x in ("canada", "canadian", " cad")):
        return "CAD"
    if any(x in combined for x in ("eurozone", "euro area", " euro", " eur")):
        return "EUR"
    if any(x in combined for x in ("japan", "japanese", " jpy")):
        return "JPY"
    if any(x in combined for x in ("new zealand", " nzd")):
        return "NZD"
    if any(x in combined for x in ("switzerland", "swiss", " chf")):
        return "CHF"
    # Named US releases are strongly identifiable even if a provider omits currency.
    us_names = (
        "fomc", "federal reserve", "fed rate", "us gdp", "u.s. gdp", "us cpi", "u.s. cpi",
        "us pce", "personal income and outlays", "initial jobless claims", "jobless claims",
        "nonfarm payroll", "non-farm payroll", "payrolls", "ism manufacturing", "ism services",
        "us retail sales", "us durable goods", "us jolts", "beige book", "federal funds rate",
    )
    if (
        any(x in name for x in us_names)
        or any(x in name for x in US_CURRENCY_INFERENCE_KEYWORDS)
        or any(x in source for x in US_SOURCE_WORDS)
        or any(x in country for x in US_COUNTRY_WORDS)
    ):
        return "USD"
    return ""


def is_event_relevant(event):
    currency = infer_event_currency(event)
    if currency in RELEVANT_CURRENCIES:
        return True
    if currency:
        return False

    country = text_blob(event.get("country"), event.get("countryName"), event.get("region"))
    source = text_blob(event.get("source"), event.get("source_name"), event.get("sourceName"))
    name = text_blob(event.get("name"), event.get("title"), event.get("eventName"), event.get("event_name"))

    # Explicit non-US countries in titles must not be mistaken for US macro releases.
    non_us_markers = (
        "uk ", "uk cpi", "united kingdom", "britain", "british", "australia", "australian",
        "canada", "canadian", "eurozone", "euro area", "japan", "japanese", "new zealand",
        "switzerland", "swiss", "china", "chinese"
    )
    if any(x in country for x in non_us_markers) or any(x in name for x in non_us_markers):
        return False

    # Country/source/name heuristics below are specifically for US macro events.
    if "USD" not in RELEVANT_CURRENCIES:
        return False
    if any(x in country for x in US_COUNTRY_WORDS):
        return True
    if any(x in source for x in US_SOURCE_WORDS):
        return True
    # Avoid treating an unqualified generic CPI/GDP as US when provider omitted country.
    specific_us_keywords = US_CURRENCY_INFERENCE_KEYWORDS - {"cpi", "consumer price index", "ppi", "producer price index", "gdp"}
    return any(k in name for k in specific_us_keywords)

def is_us_event_enabled(event):
    """Return whether a relevant USD event is allowed by the user allowlist.

    ALL_NEWS=True accepts every high-impact relevant event. Otherwise only the
    explicitly configured US_EVENT_KEYWORDS are accepted. Matching is performed
    against the normalized event name and known aliases, so NFP remains covered
    even when providers use different names such as Employment Situation.
    """
    currency = str(event.get("currency") or event.get("currencyCode") or "").strip().upper()
    if not currency:
        currency = infer_event_currency(event)

    # The configurable US allowlist applies only to USD events. Other explicitly
    # relevant currencies are governed by high-impact + relevance filtering.
    if currency != "USD":
        return True
    if ALL_NEWS:
        return True

    name = text_blob(
        event.get("name"), event.get("title"),
        event.get("eventName"), event.get("event_name")
    )

    # Canonical aliases. The user can enable/disable these families by keeping
    # or removing the corresponding keyword from US_EVENT_KEYWORDS.
    aliases = {
        "nonfarm payroll": ("nonfarm payroll", "non-farm payroll", "nonfarm payrolls",
                             "non-farm payrolls", "employment situation", "payroll employment"),
        "jobless claims": ("jobless claims", "initial jobless claims", "initial claims"),
        "cpi": ("cpi", "consumer price index"),
        "ppi": ("ppi", "producer price index"),
        "pce": ("pce", "personal consumption expenditures", "personal income and outlays"),
        "gdp": ("gdp", "gross domestic product"),
        "fomc": ("fomc", "federal funds rate", "fed rate", "interest rate decision",
                 "federal reserve rate"),
    }

    configured = {str(k).strip().lower() for k in US_EVENT_KEYWORDS if str(k).strip()}
    for keyword in configured:
        if keyword in name:
            return True
        for family, family_aliases in aliases.items():
            if keyword == family or keyword in family_aliases:
                if any(alias in name for alias in family_aliases):
                    return True

    return False


def make_event(event_time, name, impact="high", source="", currency="", raw=None):
    dt = parse_dt(event_time)
    if dt is None:
        raise ValueError("invalid event time")
    event = {
        "time_utc": dt.isoformat(),
        "name": str(name).strip(),
        "impact": normalize_impact(impact),
        "source": source,
        "currency": str(currency or "").upper(),
        "raw": raw if isinstance(raw, dict) else {},
    }
    # Preserve provider currency; only infer when it is missing.
    if not event["currency"]:
        event["currency"] = infer_event_currency({**event, **(event["raw"] if isinstance(event["raw"], dict) else {})})
    return event


# Provider precedence when multiple sources describe the same event.
# Official agency schedules are preferred over aggregators; FinanceCalendar is
# preferred over XOOMAR/PersianFX when no official schedule is available.
PROVIDER_PRIORITY = {
    "USOfficial": 1,
    "FinanceCalendar": 2,
    "XOOMAR": 3,
    "PersianFX": 4,
}

def _event_name_key(name):
    """Return a conservative canonical identity for known economic releases.

    This intentionally canonicalizes known synonyms, not every event at the same
    timestamp. GDP, PCE and Jobless Claims remain separate identities.
    """
    import re
    s = str(name or '').lower().replace('&', ' and ')
    s = re.sub(r'\s+', ' ', s).strip()

    # Canonical event families shared by the provider calendars.
    # Match explicit aliases before generic token cleanup so provider wording,
    # country prefixes, release stages and quarter labels do not prevent a match.
    if re.search(r'\bfomc\b|\bfederal reserve\b.*\brate decision\b|\bfed(?:eral)? funds rate\b', s):
        return 'fomc rate decision'
    if (re.search(r'\bgdp\b', s) or 'gross domestic product' in s) and not any(
        marker in s for marker in ('gdp price', 'gdp deflator', 'gdp per capita')
    ):
        return 'us gdp release'
    if ('personal income and outlays' in s or 'pce inflation' in s or
            'pce price index' in s or 'personal consumption expenditures' in s or
            re.search(r'\bpce\b', s)):
        return 'pce release'
    if 'initial jobless claims' in s or 'initial claims' in s:
        return 'initial jobless claims'
    if 'continuing jobless claims' in s or 'continuing claims' in s:
        return 'continuing jobless claims'
    if 'consumer price index' in s or re.search(r'\bcpi\b', s):
        return 'cpi release'
    if 'producer price index' in s or re.search(r'\bppi\b', s):
        return 'ppi release'

    # Generic normalization for all other events; do not merge unrelated releases
    # merely because they share a minute.
    aliases = (
        (r'\badvance estimate\b', ''),
        (r'\bpreliminary estimate\b', ''),
        (r'\bfinal estimate\b', ''),
        (r'\b3rd quarter\b', ''),
        (r'\bthird quarter\b', ''),
        (r'\bq[1-4]\b', ''),
        (r'\bfederal reserve\b', 'fed'),
    )
    for pattern, replacement in aliases:
        s = re.sub(pattern, replacement, s)
    s = re.sub(r'\b(?:us|u s|united states)\b', '', s)
    s = re.sub(r'\b20\d{2}\b', '', s)
    s = re.sub(r'[^a-z0-9]+', ' ', s).strip()
    return s

def _event_time_key(event):
    dt = parse_dt(event.get('time_utc'))
    if dt is None:
        return None
    return dt.replace(second=0, microsecond=0)

def _events_match(a, b):
    ta, tb = _event_time_key(a), _event_time_key(b)
    if ta is None or tb is None or ta != tb:
        return False
    na, nb = _event_name_key(a.get('name')), _event_name_key(b.get('name'))
    if not na or not nb or na != nb:
        return False
    ca = str(a.get('currency') or '').strip().upper()
    cb = str(b.get('currency') or '').strip().upper()
    return not ca or not cb or ca == cb

def _merge_event_metadata(match,event,provider):
    raw=match.setdefault('raw',{}); meta=raw.setdefault('_merge',{})
    sources=list(meta.get('sources') or [])
    if provider not in sources: sources.append(provider)
    times=dict(meta.get('provider_times') or {}); times[provider]=event.get('time_utc')
    names=list(meta.get('names') or []); name=str(event.get('name') or '').strip()
    if name and name not in names: names.append(name)
    records=list(meta.get('provider_records') or [])
    rec={'provider':provider,'name':name,'time_utc':event.get('time_utc'),'currency':event.get('currency'),'impact':event.get('impact'),'time_diagnostic':(event.get('raw') or {}).get('_time_diagnostic')}
    if rec not in records: records.append(rec)
    meta.update({'sources':sources,'provider_times':times,'names':names,'provider_records':records})
    return meta

def merge_events(provider_events):
    """Merge only matching event identities at the same UTC minute; retain names/providers."""
    merged=[]
    for provider,events in provider_events:
        for original in events:
            e=dict(original); match=next((x for x in merged if _events_match(x,e)),None)
            if match is None:
                name=str(e.get('name') or '').strip()
                e['raw']=dict(e.get('raw') or {})
                e['raw']['_merge']={'sources':[provider],'selected_source':provider,'provider_times':{provider:e.get('time_utc')},'names':[name],'provider_records':[{'provider':provider,'name':name,'time_utc':e.get('time_utc'),'currency':e.get('currency'),'impact':e.get('impact'),'time_diagnostic':(e.get('raw') or {}).get('_time_diagnostic')}]}; merged.append(e); continue
            meta=_merge_event_metadata(match,e,provider); current=match.get('source') or ''
            if PROVIDER_PRIORITY.get(provider,99)<PROVIDER_PRIORITY.get(current,99):
                old=match.get('time_utc'); match.update({'time_utc':e.get('time_utc'),'name':e.get('name') or match.get('name'),'impact':e.get('impact') or match.get('impact'),'source':provider,'currency':e.get('currency') or match.get('currency')}); meta['selected_source']=provider; meta['replaced_time']=old
            match.setdefault('raw',{})['_merge']=meta
    return sorted(merged,key=lambda x:x['time_utc'])

def dedupe_events(events):
    """Collapse matching event names at the same UTC minute, not all events at that minute."""
    out=[]
    for e in events:
        match=next((x for x in out if _events_match(x,e)),None)
        if match is None:
            item=dict(e)
            item['raw']=dict(item.get('raw') or {})
            item['raw'].setdefault('_merge',{'sources':[item.get('source','')],'selected_source':item.get('source',''),'provider_times':{item.get('source',''):item.get('time_utc')},'names':[str(item.get('name') or '').strip()]})
            out.append(item)
        else:
            provider=e.get('source') or ''
            meta=_merge_event_metadata(match,e,provider)
            current=match.get('source') or ''
            if not match.get('currency') and e.get('currency'):
                match['currency']=e.get('currency')
            if PROVIDER_PRIORITY.get(provider,99)<PROVIDER_PRIORITY.get(current,99):
                old=match.get('time_utc')
                match.update({'time_utc':e.get('time_utc'),'name':e.get('name') or match.get('name'),'impact':e.get('impact') or match.get('impact'),'source':provider,'currency':e.get('currency') or match.get('currency')})
                meta['selected_source']=provider
                meta['replaced_time']=old
            match.setdefault('raw',{})['_merge']=meta
    return sorted(out,key=lambda x:x['time_utc'])

def validate_event_list(events, provider):
    if not isinstance(events, list):
        raise ValueError(f"{provider}: events is not a list")
    valid = []
    for e in events:
        if not isinstance(e, dict):
            continue
        try:
            dt = parse_dt(e.get("time_utc"))
            name = str(e.get("name") or "").strip()
            if dt is None or not name:
                continue
            if normalize_impact(e.get("impact")) != "high":
                continue
            if not is_us_event_enabled(e):
                continue
            valid.append(e)
        except Exception:
            continue
    return dedupe_events(valid)


# ============================================================
# PROVIDER 1: FINANCECALENDAR
# ============================================================

def fetch_financecalendar(start_date, end_date):
    params = {"from": start_date, "to": end_date, "impact": "high", "limit": 500}

    # FinanceCalendar now requires an API key for all programmatic requests.
    # Keep the secret outside the source file; configure FC_API_KEY in the
    # environment of the machine/process running this monitor.
    api_key = os.environ.get("FC_API_KEY", "").strip()
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if not api_key:
        # Do not treat an unauthenticated/empty response as a successful feed.
        # A provider is listed in "Feed ready" only when it was actually usable.
        raise RuntimeError(
            "FinanceCalendar API key is missing. Set FC_API_KEY in the monitor process environment."
        )
    headers["X-API-Key"] = api_key

    r = requests.get(FINANCECALENDAR_URL, params=params,
                     headers=headers,
                     timeout=REQUEST_TIMEOUT_SECONDS)
    if r.status_code == 401:
        raise RuntimeError(
            "FinanceCalendar HTTP 401 Unauthorized: API key is missing, invalid, or revoked. "
            "Set FC_API_KEY in the monitor process environment."
        )
    if r.status_code == 403:
        raise RuntimeError(
            "FinanceCalendar HTTP 403 Forbidden: API key may not have active access/plan permission."
        )
    r.raise_for_status()
    data = r.json()
    if not isinstance(data, dict):
        raise ValueError("FinanceCalendar response is not an object")

    raw = data.get("data")
    if raw is None:
        raw = data.get("events")
    if not isinstance(raw, list):
        raise ValueError("FinanceCalendar response has no valid data/events array")

    # A 200 + empty array is structurally valid only if the response envelope is valid.
    # We still accept zero relevant US events; we do NOT treat that as provider failure.
    events = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        name = item.get("eventName") or item.get("name") or item.get("title")
        dt = item.get("scheduledAt") or item.get("time_utc") or item.get("time") or item.get("date")
        impact = item.get("importance") or item.get("impact")
        currency = item.get("currency") or item.get("currencyCode")
        if not name or not dt:
            continue
        candidate = {
            "eventName": name,
            "scheduledAt": dt,
            "importance": impact,
            "currency": currency,
            "country": item.get("country") or item.get("countryName"),
            "source": item.get("source") or item.get("sourceName"),
            "title": item.get("title"),
        }
        if normalize_impact(impact) != "high":
            continue
        if not is_event_relevant(candidate):
            continue
        try:
            events.append(make_event(dt, name, impact, "FinanceCalendar", currency, item))
        except Exception:
            continue

    # Strong schema validation: if records exist but none can be interpreted, fail over.
    if raw and not events:
        # If every record is clearly non-US high-impact, zero is legitimate.
        interpretable = 0
        for item in raw:
            if isinstance(item, dict) and (item.get("eventName") or item.get("name") or item.get("title")):
                interpretable += 1
        if interpretable == 0:
            raise ValueError("FinanceCalendar returned records but none had usable event fields")

    events = validate_event_list(events, "FinanceCalendar")
    return events


# ============================================================
# PROVIDER 2: XOOMAR
# ============================================================

def fetch_xoomar(start_date, end_date):
    params = {"from": start_date, "to": end_date, "importance": "high"}
    r = requests.get(XOOMAR_URL, params=params,
                     headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
                     timeout=REQUEST_TIMEOUT_SECONDS)
    r.raise_for_status()
    data = r.json()
    if not isinstance(data, dict):
        raise ValueError("XOOMAR response is not an object")
    raw = data.get("data")
    if not isinstance(raw, list):
        raise ValueError("XOOMAR response missing data array")

    events = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        name = item.get("eventName")
        dt = item.get("scheduledAt")
        impact = item.get("importance")
        currency = item.get("currency") or ("USD" if str(item.get("source", "")).lower() in {"bls", "bea", "census", "fed", "dol", "treasury"} else "")
        if normalize_impact(impact) != "high" or not name or not dt:
            continue
        candidate = {"eventName": name, "scheduledAt": dt, "importance": impact, "currency": currency,
                     "country": "United States", "source": item.get("source")}
        if not is_event_relevant(candidate):
            continue
        try:
            events.append(make_event(dt, name, impact, "XOOMAR", currency, item))
        except Exception:
            continue

    # XOOMAR is a US macro calendar. Therefore, when the endpoint returns
    # records but our parser cannot validate ANY high-impact relevant event,
    # do not silently convert that response into an empty calendar. This is
    # the exact failure mode seen in the old monitor (raw_records=5,
    # validated=0). Treat it as provider failure and continue to the next source.
    if raw and not any(isinstance(x, dict) and x.get("eventName") and x.get("scheduledAt") for x in raw):
        raise ValueError("XOOMAR returned records without documented eventName/scheduledAt fields")

    # Keep the pre-allowlist count so a valid feed is not treated as broken
    # merely because the user's US_EVENT_KEYWORDS intentionally excludes every event.
    relevant_candidates_before_keyword_filter = len(events)
    events = validate_event_list(events, "XOOMAR")
    if raw and relevant_candidates_before_keyword_filter == 0:
        raise ValueError("XOOMAR returned records but zero relevant high-impact events could be validated")
    return events


# ============================================================
# PROVIDER 3: US OFFICIAL (BLS + BEA + FED)
# ============================================================

def _parse_bls_ics_dtstart(property_line):
    """Parse an ICS DTSTART while respecting UTC and TZID parameters.

    BLS floating DTSTART values are Eastern Time (America/New_York), not UTC.
    An explicit TZID always takes precedence; a trailing Z means UTC.
    """
    prop, separator, value = str(property_line).partition(":")
    if not separator:
        raise ValueError("BLS DTSTART is missing ':' separator")

    params = {}
    for item in prop.split(";")[1:]:
        if "=" in item:
            key, val = item.split("=", 1)
            params[key.strip().upper()] = val.strip().strip('"')

    value = value.strip()
    if value.endswith("Z"):
        parsed = None
        for fmt in ("%Y%m%dT%H%M%SZ", "%Y%m%dT%H%MZ"):
            try:
                parsed = datetime.strptime(value, fmt).replace(tzinfo=timezone.utc)
                break
            except ValueError:
                continue
        if parsed is None:
            raise ValueError(f"Unsupported UTC BLS DTSTART: {value}")
        return parsed

    tzid = params.get("TZID")
    event_tz = ZoneInfo(tzid) if tzid else BLS_TZ
    if "T" in value:
        parsed = None
        for fmt in ("%Y%m%dT%H%M%S", "%Y%m%dT%H%M"):
            try:
                parsed = datetime.strptime(value, fmt)
                break
            except ValueError:
                continue
        if parsed is None:
            raise ValueError(f"Unsupported local BLS DTSTART: {value}")
    else:
        parsed = datetime.strptime(value, "%Y%m%d")

    return parsed.replace(tzinfo=event_tz)


def fetch_usofficial():
    # BLS is currently the strongest machine-readable official source in this group.
    # The implementation deliberately treats 403 as a provider failure so the next
    # provider can run.
    events = []
    errors = []

    try:
        r = requests.get(BLS_ICS_URL, headers={"User-Agent": USER_AGENT}, timeout=REQUEST_TIMEOUT_SECONDS)
        r.raise_for_status()
        text = r.text
        if "BEGIN:VCALENDAR" not in text:
            raise ValueError("BLS response is not valid ICS")
        # Lightweight ICS parser: enough for DTSTART/DTEND/SUMMARY; no scraping.
        current = {}
        for line in text.splitlines() + ["END:VEVENT"]:
            line = line.strip()
            if line == "BEGIN:VEVENT":
                current = {}
            elif line.startswith("DTSTART"):
                # Keep the complete property so TZID=... is not discarded.
                current["dtstart_line"] = line
            elif line.startswith("SUMMARY"):
                current["name"] = line.split(":", 1)[-1].strip()
            elif line == "END:VEVENT":
                if current.get("dtstart_line") and current.get("name"):
                    try:
                        dt = _parse_bls_ics_dtstart(current["dtstart_line"])
                        current["_time_diagnostic"] = {
                            "raw_dtstart": current["dtstart_line"],
                            "assumed_timezone": "UTC (explicit Z)" if dt.tzinfo == timezone.utc else str(dt.tzinfo),
                            "normalized_time_utc": dt.astimezone(timezone.utc).isoformat(),
                        }
                        events.append(make_event(dt, current["name"], "high", "USOfficial-BLS", "USD", current))
                    except Exception as exc:
                        log(f"BLS event time parse failed -> DTSTART={current.get('dtstart_line')!r}, error={type(exc).__name__}: {exc}", Fore.YELLOW)
                current = {}
    except Exception as e:
        errors.append(f"BLS: {type(e).__name__}: {e}")

    # We intentionally keep BEA/Fed lightweight and non-scraping. If BLS fails,
    # the provider is considered failed unless at least one official feed yields
    # a valid event.
    if not events:
        raise RuntimeError("; ".join(errors) if errors else "USOfficial returned no valid events")
    return validate_event_list(events, "USOfficial")


# ============================================================
# PROVIDER 4: PERSIANFX (Iran-friendly fallback candidate)
# ============================================================

def fetch_persianfx():
    r = requests.get(PERSIANFX_URL,
                     headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
                     timeout=REQUEST_TIMEOUT_SECONDS)
    r.raise_for_status()
    data = r.json()
    if not isinstance(data, dict) or data.get("status") != "success":
        raise ValueError("PersianFX invalid response/status")
    raw = data.get("events")
    if not isinstance(raw, list):
        raise ValueError("PersianFX response missing events array")

    events = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        if normalize_impact(item.get("impact")) != "high":
            continue
        currency = str(item.get("currency") or "").upper()
        if currency not in RELEVANT_CURRENCIES:
            continue
        name = item.get("event_name") or item.get("event_name_fa")
        date_s = item.get("date")
        time_s = item.get("time")
        if not name or not date_s or not time_s:
            continue
        # PersianFX date/time is Iran local wall-clock time, NOT UTC.
        # Preserve an explicit timezone if the provider ever supplies one;
        # otherwise interpret the naive value as IRST (UTC+03:30), then normalize to UTC.
        try:
            dt = datetime.fromisoformat(f"{date_s}T{time_s}".replace("Z", "+00:00"))
            had_explicit_timezone = dt.tzinfo is not None
            if not had_explicit_timezone:
                dt = dt.replace(tzinfo=PERSIANFX_TZ)
            dt = dt.astimezone(timezone.utc)
            item_diagnostic = dict(item)
            item_diagnostic["_time_diagnostic"] = {
                "raw_date": str(date_s),
                "raw_time": str(time_s),
                "assumed_timezone": "provider_explicit_timezone" if had_explicit_timezone else "Asia/Tehran fixed UTC+03:30",
                "normalized_time_utc": dt.isoformat(),
            }
            events.append(make_event(dt, name, "high", "PersianFX", currency, item_diagnostic))
        except Exception as exc:
            log(f"PERSIANFX event time parse failed -> date={date_s!r}, time={time_s!r}, error={type(exc).__name__}: {exc}", Fore.YELLOW)
            continue

    if raw and not any(isinstance(x, dict) and x.get("event_name") and x.get("currency") for x in raw):
        raise ValueError("PersianFX returned malformed event records")

    events = validate_event_list(events, "PersianFX")
    return events


# ============================================================
# CALENDAR / STATUS
# ============================================================

def _event_diagnostics(events, now):
    rows = []
    for event in events:
        dt = parse_dt(event.get("time_utc"))
        if dt is None:
            continue
        start = dt - timedelta(minutes=NEWS_BLOCK_BEFORE_MINUTES)
        end = dt + timedelta(minutes=NEWS_BLOCK_AFTER_MINUTES + NEWS_LATE_GRACE_MINUTES)
        raw = event.get("raw") or {}
        merge = raw.get("_merge") or {}
        time_diag = raw.get("_time_diagnostic") or {}
        rows.append({
            "name": event.get("name"),
            "currency": event.get("currency"),
            "selected_source": merge.get("selected_source", event.get("source")),
            "sources": merge.get("sources", [event.get("source")]),
            "provider_times_utc": merge.get("provider_times", {event.get("source"): event.get("time_utc")}),
            "provider_records": merge.get("provider_records", []),
            "persianfx_time_diagnostic": time_diag or None,
            "event_time_utc": dt.isoformat(),
            "event_time_broker": dt.astimezone(BROKER_TZ).isoformat(),
            "event_time_moscow": dt.astimezone(MOSCOW_TZ).isoformat(),
            "block_start_utc": start.isoformat(),
            "block_end_utc": end.isoformat(),
            "active_now": start <= now <= end,
        })
    return rows


def write_status(events, provider, provider_chain, provider_errors=None, record_history=True, log_clock=True):
    now = utc_now()
    events = dedupe_events(events)
    active = False
    active_events = []

    for e in events:
        dt = parse_dt(e["time_utc"])
        if dt is None:
            continue
        start = dt - timedelta(minutes=NEWS_BLOCK_BEFORE_MINUTES)
        end = dt + timedelta(minutes=NEWS_BLOCK_AFTER_MINUTES + NEWS_LATE_GRACE_MINUTES)
        if start <= now <= end:
            active = True
            active_events.append(e)

    diagnostic_events = _event_diagnostics(events, now)
    host_local = datetime.now().astimezone()
    # Expose the currently active event and its protection interval in broker
    # chart time for SP2L's human-readable logs. UTC fields remain authoritative
    # for all calculations and machine-to-machine comparisons.
    active_event_display = None
    if active_events:
        active_event_display = min(
            active_events,
            key=lambda item: abs((parse_dt(item.get("time_utc")) - now).total_seconds())
        )
    active_event_dt = parse_dt(active_event_display.get("time_utc")) if active_event_display else None
    active_block_start = (active_event_dt - timedelta(minutes=NEWS_BLOCK_BEFORE_MINUTES)) if active_event_dt else None
    active_block_end = (active_event_dt + timedelta(minutes=NEWS_BLOCK_AFTER_MINUTES + NEWS_LATE_GRACE_MINUTES)) if active_event_dt else None
    status = {
        "relevant_currencies": sorted(RELEVANT_CURRENCIES),
        "high_impact": active,
        "checked_at": now.isoformat(),
        "checked_at_utc": now.isoformat(),
        "checked_at_broker": now.astimezone(BROKER_TZ).isoformat(),
        "checked_at_moscow": now.astimezone(MOSCOW_TZ).isoformat(),
        "updated_at": now.isoformat(),
        "provider": provider,
        "provider_chain": provider_chain,
        "events": events,
        "active_events": active_events,
        "event": (active_event_display.get("name") if active_event_display else ""),
        "currency": (active_event_display.get("currency") if active_event_display else ""),
        "event_time_utc": (active_event_dt.isoformat() if active_event_dt else ""),
        "event_time_broker": (active_event_dt.astimezone(BROKER_TZ).isoformat() if active_event_dt else ""),
        "block_start_utc": (active_block_start.isoformat() if active_block_start else ""),
        "block_end_utc": (active_block_end.isoformat() if active_block_end else ""),
        "block_start_broker": (active_block_start.astimezone(BROKER_TZ).isoformat() if active_block_start else ""),
        "block_end_broker": (active_block_end.astimezone(BROKER_TZ).isoformat() if active_block_end else ""),
        "block_before_minutes": NEWS_BLOCK_BEFORE_MINUTES,
        "block_after_minutes": NEWS_BLOCK_AFTER_MINUTES,
        "late_grace_minutes": NEWS_LATE_GRACE_MINUTES,
        "provider_errors": provider_errors or [],
        "diagnostic_clock": {
            "utc": now.isoformat(),
            "host_local": host_local.isoformat(),
            "host_utc_offset": str(host_local.utcoffset()),
            "broker_timezone": BROKER_TIMEZONE,
            "broker": now.astimezone(BROKER_TZ).isoformat(),
            "moscow": now.astimezone(MOSCOW_TZ).isoformat(),
            "persianfx_timezone_assumption": "Asia/Tehran fixed UTC+03:30 for timezone-naive values",
            "history_file": HISTORY_FILE,
        },
        "diagnostic_events": diagnostic_events,
    }

    # Each write gets its own temporary file. This avoids collisions if another
    # writer is accidentally started, while keeping the final replacement atomic.
    status_dir = os.path.dirname(STATUS_FILE) or "."
    os.makedirs(status_dir, exist_ok=True)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=status_dir,
            prefix=".news_status_", suffix=".tmp", delete=False
        ) as f:
            tmp = f.name
            json.dump(status, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())

        # On Windows, a reader can briefly hold the destination file while
        # os.replace is attempted. Retry transient sharing/access errors.
        replace_delays = (0.05, 0.10, 0.20, 0.40, 0.80, 1.00)
        for attempt, delay in enumerate((*replace_delays, None), start=1):
            try:
                os.replace(tmp, STATUS_FILE)
                tmp = None
                break
            except PermissionError:
                if delay is None:
                    raise
                time.sleep(delay)
            except OSError as exc:
                # Windows sharing violation / access denied. Other OS errors
                # are not assumed transient and are raised immediately.
                winerror = getattr(exc, "winerror", None)
                if winerror not in (5, 32, 33) or delay is None:
                    raise
                time.sleep(delay)
    finally:
        if tmp and os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass

    if record_history:
        # Keep provider-cycle diagnostics only; heartbeat writes must not flood history.
        history_record = {
            "recorded_at_utc": now.isoformat(),
            "provider": provider,
            "provider_chain": provider_chain,
            "high_impact": active,
            "diagnostic_clock": status["diagnostic_clock"],
            "diagnostic_events": diagnostic_events,
            "provider_errors": provider_errors or [],
        }
        try:
            with open(HISTORY_FILE, "a", encoding="utf-8") as history:
                history.write(json.dumps(history_record, ensure_ascii=False) + "\n")
        except Exception as exc:
            log(f"DIAGNOSTIC HISTORY WRITE FAILED -> {type(exc).__name__}: {exc}", Fore.YELLOW)

    if log_clock:
        log(
            f"CLOCK CHECK | BROKER/CHART {now.astimezone(BROKER_TZ).strftime('%Y-%m-%d %H:%M:%S %Z')} "
            f"| events {len(events)} | currently blocked {len(active_events)}",
            Fore.CYAN,
        )
    return status


def event_window_state(events):
    """Return the closest protection-window state for adaptive polling.

    The monitor polls faster not only before an event, but also while an event
    is inside its active protection window. This prevents a long normal sleep
    from delaying discovery of a late-arriving provider update.
    """
    now = utc_now()
    nearest_start = None
    active = False

    for e in events:
        dt = parse_dt(e.get("time_utc"))
        if dt is None:
            continue

        start = dt - timedelta(minutes=NEWS_BLOCK_BEFORE_MINUTES)
        end = dt + timedelta(minutes=NEWS_BLOCK_AFTER_MINUTES + NEWS_LATE_GRACE_MINUTES)

        if start <= now <= end:
            active = True
            continue

        if start > now:
            seconds = (start - now).total_seconds()
            if nearest_start is None or seconds < nearest_start:
                nearest_start = seconds

    return active, nearest_start


def select_refresh_interval(events):
    active, seconds_to_start = event_window_state(events)

    # While a news-protection window is active, check every minute. This is
    # especially important when a free provider publishes an event late.
    if active:
        return ACTIVE_EVENT_REFRESH_SECONDS

    if seconds_to_start is None:
        return NORMAL_REFRESH_SECONDS

    if seconds_to_start <= IMMINENT_MINUTES * 60:
        return IMMINENT_REFRESH_SECONDS
    if seconds_to_start <= VERY_NEAR_EVENT_MINUTES * 60:
        return VERY_NEAR_EVENT_REFRESH_SECONDS
    if seconds_to_start <= NEAR_EVENT_MINUTES * 60:
        return NEAR_EVENT_REFRESH_SECONDS
    return NORMAL_REFRESH_SECONDS


# ============================================================
# MAIN
# ============================================================

def main():
    log("=" * 58, Fore.CYAN)
    log(f"NEWS MONITOR v{__version__}", Fore.CYAN)
    log("=" * 58, Fore.CYAN)
    log("Providers : FinanceCalendar > XOOMAR > USOfficial > PersianFX")
    log(f"Timezone  : Broker / MT5 chart ({BROKER_TIMEZONE})")
    log(f"Currencies: {', '.join(sorted(RELEVANT_CURRENCIES))} | US allowlist: {'ON' if not ALL_NEWS else 'OFF'}")
    log(f"Protection: {NEWS_BLOCK_BEFORE_MINUTES}m before / {NEWS_BLOCK_AFTER_MINUTES}m after + {NEWS_LATE_GRACE_MINUTES}m grace")
    log(f"Refresh   : 60m normal, faster near/inside news window")
    log(f"Status    : {STATUS_FILE}")
    log(f"Diagnostics saved to: {HISTORY_FILE}")
    log("-" * 58, Fore.CYAN)

    last_events = []
    last_provider = "none"
    last_success_time = None
    last_provider_chain = []
    last_provider_errors = []
    last_active_state = None
    last_heartbeat_write_error = None
    holiday_check_month = None

    log(f"Local status heartbeat: every {LOCAL_HEARTBEAT_SECONDS}s (no provider/network calls)", Fore.CYAN)

    while True:
        now = utc_now()
        start_date = (now - timedelta(days=2)).date().isoformat()
        end_date = (now + timedelta(days=7)).date().isoformat()
        provider_errors = []
        provider_chain = []
        success = False

        providers = [
            ("FinanceCalendar", lambda: fetch_financecalendar(start_date, end_date)),
            ("XOOMAR", lambda: fetch_xoomar(start_date, end_date)),
            ("USOfficial", fetch_usofficial),
            ("PersianFX", fetch_persianfx),
        ]

        successful_provider_events = []
        for name, fn in providers:
            provider_chain.append(name)
            try:
                events = validate_event_list(fn(), name)
                successful_provider_events.append((name, events))
                log(f"{name:<14} OK  | {len(events)} relevant high-impact event(s)", Fore.GREEN)
            except Exception as e:
                msg = f"{name} failed: {type(e).__name__}: {e}"
                provider_errors.append(msg)
                log(f"{name:<14} FAIL | {short_provider_error(e)}", Fore.YELLOW)

        if successful_provider_events:
            events = merge_events(successful_provider_events)
            last_events = events
            # The status provider now describes the complete merged chain.
            last_provider = "+".join(name for name, _ in successful_provider_events)
            last_success_time = utc_now()
            last_provider_chain = list(provider_chain)
            last_provider_errors = list(provider_errors)
            try:
                status_obj = write_status(events, last_provider, last_provider_chain, last_provider_errors)
                last_active_state = status_obj["high_impact"]
                last_heartbeat_write_error = None
                log(f"NEWS CALENDAR UPDATED | {len(events)} unique event(s) from {len(successful_provider_events)} provider(s)", Fore.GREEN)
            except Exception as e:
                last_heartbeat_write_error = f"{type(e).__name__}: {e}"
                log(f"STATUS WRITE FAILED -> {last_heartbeat_write_error}; will retry on local heartbeat", Fore.RED)
            if events:
                log("DATE         TIME   CCY  EVENT", Fore.CYAN)
                log("-" * 58, Fore.CYAN)
                for e in events:
                    dt = parse_dt(e["time_utc"])
                    if not dt:
                        continue
                    broker_dt = dt.astimezone(BROKER_TZ)
                    merge_meta = (e.get("raw") or {}).get("_merge") or {}
                    sources = ",".join(merge_meta.get("sources") or [e.get("source", "")])
                    log(f"{broker_dt.strftime('%Y-%m-%d')}  {broker_dt.strftime('%H:%M')}  {e.get('currency','-'):<4} {e['name']}  [{sources}]")
                log("-" * 58, Fore.CYAN)
            else:
                log("No relevant high-impact events found in the current calendar.", Fore.GREEN)
            log(f"Feed ready | providers: {last_provider}", Fore.GREEN)
            success = True

        if not success:
            # Keep the last VALID calendar instead of replacing it with an empty calendar.
            log("ALL PROVIDERS FAILED -> retaining last VALID calendar", Fore.RED)
            if provider_errors:
                log("Reason: " + "; ".join(provider_errors), Fore.RED)
            # Keep the last valid calendar and the diagnostics from this provider attempt.
            last_provider_chain = list(provider_chain)
            last_provider_errors = list(provider_errors)
            try:
                status_obj = write_status(
                    last_events if last_events else [],
                    last_provider if last_events else "none",
                    last_provider_chain,
                    last_provider_errors,
                )
                last_active_state = status_obj["high_impact"]
                last_heartbeat_write_error = None
            except Exception as e:
                last_heartbeat_write_error = f"{type(e).__name__}: {e}"
                log(f"STATUS WRITE FAILED -> {last_heartbeat_write_error}; will retry on local heartbeat", Fore.RED)

        # Holiday calendar is independent from news_status.json.
        # Check once at startup and once when the UTC calendar month changes.
        current_holiday_month = _month_start(_utc_today())
        if holiday_check_month != current_holiday_month:
            ensure_holiday_calendar()
            holiday_check_month = current_holiday_month

        # Wait for the next provider poll, but independently recalculate and write
        # the current protection-window state every 15 seconds using cached events.
        interval = select_refresh_interval(last_events)
        elapsed_wait = 0.0
        while elapsed_wait < interval:
            sleep_step = min(LOCAL_HEARTBEAT_SECONDS, interval - elapsed_wait)
            time.sleep(sleep_step)
            elapsed_wait += sleep_step

            try:
                status_obj = write_status(
                    last_events if last_events else [],
                    last_provider if last_events else "none",
                    last_provider_chain,
                    last_provider_errors,
                    record_history=False,
                    log_clock=False,
                )
                current_active = status_obj["high_impact"]
                if last_heartbeat_write_error is not None:
                    log("STATUS WRITE RECOVERED | JSON file updated successfully", Fore.GREEN)
                    last_heartbeat_write_error = None
                if current_active != last_active_state:
                    if current_active:
                        active_names = ", ".join(e.get("name", "Unknown event") for e in status_obj.get("active_events", []))
                        log(f"HIGH-IMPACT WINDOW ACTIVE | {active_names or 'News event'} | JSON updated", Fore.RED)
                    else:
                        log("HIGH-IMPACT WINDOW ENDED | Trading re-enabled | JSON updated", Fore.GREEN)
                    last_active_state = current_active
            except Exception as e:
                error_text = f"{type(e).__name__}: {e}"
                if error_text != last_heartbeat_write_error:
                    log(f"STATUS WRITE FAILED -> {error_text}; retrying in {LOCAL_HEARTBEAT_SECONDS}s", Fore.RED)
                last_heartbeat_write_error = error_text

            # Re-evaluate the interval as time advances; no API calls are made here.
            interval = select_refresh_interval(last_events)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log("Stopped by user")
