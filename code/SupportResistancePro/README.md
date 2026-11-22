SP2L Support & Resistance integration
=====================================

Files
-----
1) sr_level_v1.py
   Independent MT5 monitor. Reads closed M5/M15 candles and publishes
   confirmed support/resistance zones to sr_levels.json every 30 seconds.

2) SP2L_Advanced_Bot_Optimized.py
   SP2L base with optional SR file reader and entry checks added.
   Existing strategy, news filter, pending-order execution and other logic
   are retained; the version is incremented to 8.3.20 for this integration.

Installation
------------
- Put both .py files in the same folder as Meta.py (and the other existing
  SP2L dependencies such as MetaTrader5, pandas, numpy, colorama).
- Run sr_level_v1.py first and leave it running. It creates/updates
  sr_levels.json in its own folder.
- Run SP2L_Advanced_Bot_Optimized.py.
- Both scripts must connect to the intended MT5 terminal/account and use the
  same symbol name. Change SYMBOL in both files if the broker uses a suffix.

Initial safe rollout
--------------------
In SP2L settings:
    USE_SR_FILTER = True
    SR_FILTER_LOG_ONLY = True

This logs would-be blocked entries but does not prevent trades. Review logs
and compare the hypothetical blocks with subsequent price movement before
setting SR_FILTER_LOG_ONLY = False.

Main settings
-------------
USE_SR_FILTER                 Enable/disable SR integration.
SR_FILTER_LOG_ONLY            True = observe only; False = actually block.
SR_FILTER_MODE                DIRECTIONAL (recommended) or BOTH_SIDES.
SR_MIN_STRENGTH               Minimum level strength, initially 60.
SR_M5_ENABLED / SR_M15_ENABLED Select timeframes used by SP2L.
SR_ZONE_ATR_MULTIPLIER        Reserved in the SP2L evaluator configuration;
                              zone_width itself is calculated by monitor.
SR_MIN_REWARD_SPACE_R         Required clear space before opposing level,
                              expressed in initial risk multiples.
SR_MAX_DATA_AGE_SECONDS       Stale-file fail-open threshold.
SR_BLOCK_PENDING_ORDERS       Check new/updated pending limit entries.
SR_BLOCK_MARKET_ORDERS        Check market entries.

Monitor defaults
----------------
M5: 1500 closed candles, before=3, after=2.
M15: 1000 closed candles, before=3, after=2.
ATR(14), clustering/zone width = 0.25 ATR.
Monitor refresh interval = 30 seconds.

Important notes
---------------
- Only fully closed candles are used; a swing is published after the two
  right-side confirmation candles have closed.
- If the SR file is missing, malformed, stale, or for another symbol, SP2L
  fails open and continues its normal trading logic.
- This is an initial research implementation, not a claim of optimized
  thresholds. Run in LOG_ONLY mode first and validate on historical/live
  observations before enabling hard blocking.
- Python syntax compilation passed for both files. Runtime MT5 integration
  must still be verified on the user's broker/terminal because Meta.py and
  terminal connectivity are environment-specific.
