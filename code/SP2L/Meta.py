from datetime import datetime, timezone, timedelta
import MetaTrader5 as mt5
import pandas as pd
import numpy as np
from colorama import init as colorama_init
from colorama import Fore
from colorama import Style
import time
import os
from TelegramBot import TeleBot

__version__ = "8.3.38"
__status__ = "Pending-order execution timing diagnostics"


# MT5 timestamps on this broker are exposed using broker-chart wall time
# encoded as Unix seconds. Detect the current broker-vs-UTC offset from a fresh
# tick at startup; keep all strategy/dataframe timestamps in true UTC.
_BROKER_UTC_OFFSET_SECONDS = 0
_BROKER_UTC_OFFSET_DETECTED = False
_BROKER_UTC_OFFSET_LAST_CHECK = None


def _broker_offset_text(offset_seconds=None):
    offset_seconds = _BROKER_UTC_OFFSET_SECONDS if offset_seconds is None else int(offset_seconds)
    sign = "+" if offset_seconds >= 0 else "-"
    minutes = abs(offset_seconds) // 60
    return f"UTC{sign}{minutes // 60:02d}:{minutes % 60:02d}"


def _broker_chart_now_text():
    """Current broker/chart wall time for user-facing logs; internal clock stays UTC."""
    broker_now = datetime.now(timezone.utc) + timedelta(seconds=_BROKER_UTC_OFFSET_SECONDS)
    return f"{broker_now.strftime('%Y-%m-%d %H:%M:%S')} ({_broker_offset_text()})"


def _print_log_block(*lines):
    """Write a complete multi-line log event in one stdout operation."""
    print("\n".join(str(line) for line in lines), flush=True)


# Deduplicate repeated polling logs for the same unsafe SL/TP proposal.
# The actual broker-safety checks and modification attempts are never skipped.
_MODIFY_SLTP_UNSAFE_LOG_KEYS = set()
_MODIFY_SLTP_UNSAFE_LOG_KEYS_MAX = 5000

def _modify_sltp_unsafe_log_once(position_ticket, desired_sl, desired_tp, stops_level):
    key = (int(position_ticket), round(float(desired_sl or 0.0), 8),
           round(float(desired_tp or 0.0), 8))
    if key in _MODIFY_SLTP_UNSAFE_LOG_KEYS:
        return
    if len(_MODIFY_SLTP_UNSAFE_LOG_KEYS) >= _MODIFY_SLTP_UNSAFE_LOG_KEYS_MAX:
        _MODIFY_SLTP_UNSAFE_LOG_KEYS.clear()
    _MODIFY_SLTP_UNSAFE_LOG_KEYS.add(key)
    print(
        f"Meta.ModifyPositionSLTP: ticket {position_ticket}: requested SL/TP is not safely modifiable "
        f"at current price (stops_level={stops_level}); keeping existing levels. "
        f"Repeated notices for this same target are suppressed; modification will be retried."
    )

def _clear_modify_sltp_unsafe_logs(position_ticket):
    ticket = int(position_ticket)
    _MODIFY_SLTP_UNSAFE_LOG_KEYS.difference_update(
        key for key in tuple(_MODIFY_SLTP_UNSAFE_LOG_KEYS) if key[0] == ticket
    )


class Meta:
    
    # برای دسترسی داشتن به پوزیشن های جاری در عملیات تریلینگ
    # Easy access to current position in trailing stop and verify TSL
    summary=None
    minPrice={}
    maxPrice={}
    # ارسال اعلان ها با تلگرام
    # Send Messages to Telegram
    teleBotMessage = False

    # Optional execution-based TP configuration. Existing method signatures
    # and the default Meta behavior remain unchanged.
    executionBasedTP = False
    executionTP_R = 1.0
    executionSignalEntry = None
    # It's for second entry that must exactly as same as firt entry tp
    newTpCache = 0
    # Position tickets already processed by the pending-fill TP reconciler.
    updatedFillTickets = set()
    # Cache only historical reconciliation for 15 seconds (live positions/orders
    # are queried on every call). This avoids repeated history scans in the 0.5s loop.
    pendingHistoryCache = {}

    def SetExecutionBasedTP(enabled=False, tp_r=1.0, signal_entry=None):
        Meta.executionBasedTP = enabled
        Meta.executionTP_R = tp_r
        Meta.executionSignalEntry = signal_entry
        # Do not clear newTpCache here: this method may also be called
        # before the second entry, which must reuse the first entry's actual-fill TP.

    def UpdateTPAfterFill(symbol, magic, buy, sl, fallback_tp=None, max_attempts=10, delay=0.05):
        """
        Method B: keep the original TP as an immediate fallback, then
        recalculate TP from the actual filled position price and update it.

        If the position is no longer visible before the update (for example
        the original TP/SL was hit immediately), no modification is made and
        the original order TP remains in effect.
        """
        if Meta.executionBasedTP != True:
            return None

        try:
            position = None

            for _ in range(max_attempts):
                positions = mt5.positions_get(symbol=symbol)

                if positions is not None:
                    matching = [
                        pos for pos in positions
                        if int(pos.magic) == int(magic)
                    ]

                    if len(matching) > 0:
                        # The latest matching position is the one just opened.
                        position = matching[-1]
                        break

                time.sleep(delay)

            if position is None:
                print("Execution TP update skipped: position not found after fill. Original TP remains active.")
                return None

            fill_price = float(position.price_open)
            current_sl = float(position.sl) if float(position.sl) > 0 else float(sl)

            # Slippage relative to the strategy signal entry.
            # Positive value = adverse movement against the trade.
            signal_entry = Meta.executionSignalEntry
            if signal_entry is None:
                slippage = None
            else:
                signal_entry = float(signal_entry)
                if buy:
                    slippage = fill_price - signal_entry
                else:
                    slippage = signal_entry - fill_price

            if buy:
                risk_distance = fill_price - current_sl
                if risk_distance <= 0:
                    print("Execution TP update skipped: invalid BUY fill/SL distance.")
                    return None
                new_tp = fill_price + (risk_distance * Meta.executionTP_R)
            else:
                risk_distance = current_sl - fill_price
                if risk_distance <= 0:
                    print("Execution TP update skipped: invalid SELL fill/SL distance.")
                    return None
                new_tp = fill_price - (risk_distance * Meta.executionTP_R)

            symbol_info = mt5.symbol_info(symbol)
            if symbol_info is not None:
                new_tp = round(new_tp, int(symbol_info.digits))

            filling_type = symbol_info.filling_mode if symbol_info is not None else mt5.ORDER_FILLING_RETURN
            
            # It's for second entry that must exactly as same as firt entry tp
            Meta.newTpCache = new_tp

            # Route the TP update through the same broker-stop validation and
            # retry logic used by all other position SL/TP modifications.
            result = Meta.ModifyPositionSLTP(
                int(position.ticket), symbol, sl=current_sl, tp=new_tp
            )

            _print_log_block(
                f"========== REAL FILL TP UPDATE | PID:{os.getpid()} =========",
                f"Symbol          : {symbol}",
                f"Direction       : {'BUY' if buy else 'SELL'}",
                f"Position Ticket : {position.ticket}",
                f"Signal Entry    : {'N/A' if signal_entry is None else signal_entry}",
                f"Actual Fill     : {fill_price}",
                f"Slippage        : {'N/A' if slippage is None else slippage}",
                f"SL              : {current_sl}",
                f"Old TP          : {fallback_tp}",
                f"TP_R            : {Meta.executionTP_R}",
                f"New TP          : {new_tp}",
                f"Real Risk       : {risk_distance}",
                f"Real Reward     : {abs(new_tp - fill_price)}",
                f"Real RR         : {abs(new_tp - fill_price) / abs(fill_price - current_sl)}",
                f"Update Result   : {'None' if result is None else result.comment}",
                "==========================================",
            )

            return result

        except BaseException as e:
            exceptMessage = f"An exception has occurred in Meta.UpdateTPAfterFill: {str(e)}"
            print(exceptMessage)
            if Meta.teleBotMessage:
                TeleBot().SendMessage(exceptMessage)
            return None

    def InitializeBrokerTimeOffset(symbol="XAUUSD", max_tick_age_seconds=180):
        """Detect MT5's broker-chart timestamp offset from a fresh live tick.

        Only the requested trading symbol is used. If its market is closed or
        its tick is stale, return False silently; the caller may retry later.
        A successful detection is logged once.
        """
        global _BROKER_UTC_OFFSET_SECONDS
        global _BROKER_UTC_OFFSET_DETECTED, _BROKER_UTC_OFFSET_LAST_CHECK

        _BROKER_UTC_OFFSET_LAST_CHECK = datetime.now(timezone.utc)
        try:
            # Never use another instrument as a clock reference. The offset
            # must come from the actual configured trading symbol (XAUUSD).
            candidate_symbols = [symbol]
            now_epoch = time.time()
            selected = None
            diagnostics = []
            for candidate_symbol in candidate_symbols:
                tick = mt5.symbol_info_tick(candidate_symbol)
                if tick is None:
                    diagnostics.append(f"{candidate_symbol}: no tick")
                    continue

                tick_time_msc = int(getattr(tick, "time_msc", 0) or 0)
                if tick_time_msc <= 0:
                    diagnostics.append(f"{candidate_symbol}: invalid time_msc")
                    continue

                tick_epoch = tick_time_msc / 1000.0
                raw_difference = tick_epoch - now_epoch
                candidate_offset = int(round(raw_difference / 900.0) * 900)
                corrected_tick_age = now_epoch - (tick_epoch - candidate_offset)

                if abs(candidate_offset) > 14 * 3600:
                    diagnostics.append(f"{candidate_symbol}: unreasonable offset {candidate_offset}s")
                    continue
                if corrected_tick_age < -5 or corrected_tick_age > max_tick_age_seconds:
                    diagnostics.append(
                        f"{candidate_symbol}: corrected tick age {corrected_tick_age:.1f}s"
                    )
                    continue

                selected = (candidate_offset, corrected_tick_age, candidate_symbol)
                break

            if selected is None:
                raise RuntimeError("No fresh tick suitable for offset detection (" + "; ".join(diagnostics) + ")")

            _BROKER_UTC_OFFSET_SECONDS, corrected_tick_age, detected_symbol = selected
            _BROKER_UTC_OFFSET_DETECTED = True
            print(
                f"BROKER TIME OFFSET DETECTED | {_broker_offset_text()} | "
                f"source={detected_symbol} | tick_age={max(0.0, corrected_tick_age):.1f}s"
            )
            return True
        except Exception:
            # A closed market / unavailable fresh tick is an expected waiting
            # state. The health checker retries every 3 seconds and logs the
            # unhealthy state once; do not print an error on every retry.
            _BROKER_UTC_OFFSET_DETECTED = False
            return False

    def GetBrokerOffsetSeconds():
        return int(_BROKER_UTC_OFFSET_SECONDS)

    def IsBrokerOffsetDetected():
        return bool(_BROKER_UTC_OFFSET_DETECTED)

    def GetFreshTickAgeSeconds(tick_time_msc, max_age_seconds=15.0, now_epoch=None):
        """Return a validated age for an MT5 tick, tolerating UTC or broker-wall epochs.

        MT5 integrations can expose tick epochs that differ by the broker's
        chart offset. Test both interpretations and accept only an age that is
        not materially in the future and is within the requested freshness
        window. This keeps chart-time formatting separate from feed freshness.
        Returns (age_seconds, interpretation) or (None, reason).
        """
        try:
            tick_epoch = int(tick_time_msc or 0) / 1000.0
            if tick_epoch <= 0:
                return None, "INVALID_TICK_TIME"
            now_value = time.time() if now_epoch is None else float(now_epoch)
            candidates = [(now_value - tick_epoch, "UTC_EPOCH")]
            if _BROKER_UTC_OFFSET_DETECTED:
                candidates.append((now_value - (tick_epoch - _BROKER_UTC_OFFSET_SECONDS), "BROKER_OFFSET_CORRECTED"))
            valid = [
                (age, basis) for age, basis in candidates
                if -5.0 <= age <= float(max_age_seconds)
            ]
            if valid:
                age, basis = min(valid, key=lambda item: abs(item[0]))
                return max(0.0, age), basis
            age, basis = min(candidates, key=lambda item: abs(item[0]))
            if age < -5.0:
                return None, f"TICK_TIMESTAMP_IN_FUTURE ({basis}; age={age:.1f}s)"
            return None, f"TICK_STALE ({basis}; age={age:.1f}s)"
        except Exception as exc:
            return None, f"TICK_AGE_ERROR ({type(exc).__name__}: {exc})"

    def GetBrokerTimezone():
        offset = int(_BROKER_UTC_OFFSET_SECONDS)
        return timezone(timedelta(seconds=offset), name=_broker_offset_text(offset))

    def BrokerChartTimeText(value, include_timezone=False):
        """Format a UTC timestamp using the detected current broker offset."""
        if value is None:
            return "UNKNOWN"
        try:
            if hasattr(value, "to_pydatetime"):
                value = value.to_pydatetime()
            if not isinstance(value, datetime):
                value = pd.Timestamp(value).to_pydatetime()
            if value.tzinfo is None:
                value = value.replace(tzinfo=timezone.utc)
            broker_value = value.astimezone(timezone.utc) + timedelta(seconds=_BROKER_UTC_OFFSET_SECONDS)
            fmt = "%Y-%m-%d %H:%M:%S"
            result = broker_value.strftime(fmt)
            return f"{result} {_broker_offset_text()}" if include_timezone else result
        except Exception:
            return str(value)

    def __init__(self) -> None:
        try:                
            colorama_init()
            # establish connection to MetaTrader 5 terminal
            if not mt5.initialize():
                print("MetaTrader initialize() failed, error code =",mt5.last_error())
        except BaseException as e:
            exceptMessage = f"An exception has occurred in Meta.__init__: {str(e)}"
            print(exceptMessage)
            if Meta.teleBotMessage:
                TeleBot().SendMessage(exceptMessage)
    
    def ConvertStringToDatetime(strDate):
        year,month,day=strDate.split("/")
        isValidDate=True
        try:
            convertedStrDate = datetime(int(year),int(month),int(day))
        except:
            isValidDate=False
        if isValidDate:
            return convertedStrDate       
        else:
            print("Your fromDate is not a correct format")

    def GetRates(symbol="BITCOIN", number_of_data = 10000, timeFrame=mt5.TIMEFRAME_D1, fromDate = None):
        # Shift the request into MT5 broker-chart epoch, then normalize the
        # returned broker-wall timestamps back to true UTC for strategy logic.
        if fromDate is None:
            fromDate = datetime.now(timezone.utc)
        elif isinstance(fromDate, str):
            fromDate = Meta.ConvertStringToDatetime(fromDate)
            if fromDate is not None:
                fromDate = fromDate.replace(tzinfo=timezone.utc)
        elif fromDate.tzinfo is None:
            # Naive caller-supplied datetimes are interpreted as UTC.
            fromDate = fromDate.replace(tzinfo=timezone.utc)
        else:
            fromDate = fromDate.astimezone(timezone.utc)
        request_epoch = fromDate.timestamp() + _BROKER_UTC_OFFSET_SECONDS
        mt5_from_date = datetime.fromtimestamp(request_epoch, tz=timezone.utc)
        df = pd.DataFrame()
        try:
            rates = mt5.copy_rates_from(symbol, timeFrame, mt5_from_date, number_of_data)
        except BaseException as e:
                exceptMessage = f"An exception has occurred in Meta.GetRates: {str(e)}"
                print(exceptMessage)
                if Meta.teleBotMessage:
                    TeleBot().SendMessage(exceptMessage)
        else:
            df = pd.DataFrame(rates)
            # MT5 returned epoch represents broker-chart wall time on the
            # tested terminal. Normalize it to true UTC; retain naive-UTC index
            # compatibility for existing SP2L calculations.
            df["time"] = pd.to_datetime(
                df["time"] - _BROKER_UTC_OFFSET_SECONDS,
                unit="s", utc=True
            ).dt.tz_localize(None)
            df = df.set_index("time")
        return df
    
    def GetTicks(symbol="BITCOIN", number_of_data = 10000, fromDate=None):
        # Tick requests use the same UTC convention as GetRates.
        if fromDate is None:
            fromDate = datetime.now(timezone.utc)
        elif isinstance(fromDate, str):
            fromDate = Meta.ConvertStringToDatetime(fromDate)
            if fromDate is not None:
                fromDate = fromDate.replace(tzinfo=timezone.utc)
        elif fromDate.tzinfo is None:
            fromDate = fromDate.replace(tzinfo=timezone.utc)
        else:
            fromDate = fromDate.astimezone(timezone.utc)
        request_epoch = fromDate.timestamp() + _BROKER_UTC_OFFSET_SECONDS
        mt5_from_date = datetime.fromtimestamp(request_epoch, tz=timezone.utc)
        df = pd.DataFrame()
        try:
            ticks = mt5.copy_ticks_from(symbol, mt5_from_date, number_of_data, mt5.COPY_TICKS_ALL)
        except BaseException as e:
                exceptMessage = f"An exception has occurred in Meta.GetTicks: {str(e)}"
                print(exceptMessage)
                if Meta.teleBotMessage:
                    TeleBot().SendMessage(exceptMessage)
        else:
            df = pd.DataFrame(ticks)
            # Normalize broker-chart epoch values to true UTC.
            df["time"] = pd.to_datetime(
                df["time"] - _BROKER_UTC_OFFSET_SECONDS,
                unit="s", utc=True
            ).dt.tz_localize(None)
            if "time_msc" in df.columns:
                df["time_msc"] = df["time_msc"] - (_BROKER_UTC_OFFSET_SECONDS * 1000)
            df = df.set_index("time")
        return df
    
    def FindFillingMode(symbol):
        for i in range(2):
            request = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": symbol,
            "volume": mt5.symbol_info(symbol).volume_min,
            "type": mt5.ORDER_TYPE_BUY,
            "price": mt5.symbol_info_tick(symbol).ask,
            "type_filling": i,
            "type_time": mt5.ORDER_TIME_GTC
            }
            try:
                result = mt5.order_check(request)            
                if result.comment == "Done":
                    break
            except BaseException as e:
                exceptMessage = f"An Exception has occurred in Meta.FindFillingMode: {str(e)}"
                print(exceptMessage)
                if Meta.teleBotMessage:
                    TeleBot().SendMessage(exceptMessage)
                break

        return i
    
    def RiskReward(symbol='BITCOIN', buy=True, risk=0.01, reward=0.02):    
            try:    
                leverage = mt5.account_info().leverage
                price = mt5.symbol_info(symbol).ask            
                decimalCount = str(price)[::-1].find(".") + 2
                varDown = risk/leverage
                varUp = reward/leverage
                if buy:
                    price = mt5.symbol_info(symbol).ask              
                    price_varDown = varDown * price
                    price_varUp = varUp * price                    
                    tp = np.round(price + price_varUp, decimalCount)
                    sl = np.round(price - price_varDown, decimalCount)
                else:                
                    price = mt5.symbol_info(symbol).bid
                    price_varDown = varDown * price
                    price_varUp = varUp * price                    
                    tp = np.round(price - price_varUp, decimalCount)
                    sl = np.round(price + price_varDown, decimalCount)
                print(f"price: {price} sl:{sl} tp:{tp}")
            except BaseException as e:
                exceptMessage = f"An exception has occurred in Meta.RiskReward: {str(e)}"
                print(exceptMessage)
                if Meta.teleBotMessage:
                    TeleBot().SendMessage(exceptMessage)
                return 0, 0
            else:
                return tp, sl
    '''
    مواردی که استاپ لاس توسط مکانیزم هایی نظیر
    atr
    محاسبه می شود و فقط تفاوت حد ضرر و سود از قیمت اصلی
    ارسال می شود توسط این تابع مقدار اصلی حد ضرر محاسبه می گردد
    '''
    def StopLossTakeProfitFromVar(symbol='BITCOIN', buy=True, vartp=0, varsl=0):
        if buy:
            price = mt5.symbol_info(symbol).ask 
            tp = price + vartp
            sl = price - varsl
        else:                
            price = mt5.symbol_info(symbol).bid
            tp = price - vartp
            sl = price + varsl
        return tp, sl
               
    def PlacePendingOrder(symbol, lot, buy, sell, price, sl, tp, magic=0, comment="No specific comment"):
        """Place a standard GTC pending order; no expiration/fallback handling."""
        try:
            filling_type = mt5.ORDER_FILLING_RETURN

            if buy:
                order_type = mt5.ORDER_TYPE_BUY_LIMIT
            elif sell:
                order_type = mt5.ORDER_TYPE_SELL_LIMIT
            else:
                print("ERROR: PlacePendingOrder requires buy=True or sell=True.")
                return None

            request = {
                "action": mt5.TRADE_ACTION_PENDING,
                "symbol": symbol,
                "volume": lot,
                "type": order_type,
                "price": price,
                "sl": sl,
                "tp": tp,
                "deviation": 10,
                "magic": magic,
                "comment": comment,
                "type_filling": filling_type,
                "type_time": mt5.ORDER_TIME_GTC,
            }

            send_log = (
                "PENDING ORDER SEND | "
                f"symbol={symbol} type={order_type} volume={lot} price={price} "
                f"SL={sl} TP={tp} magic={magic} pid={os.getpid()} type_time={request['type_time']}"
            )
            order_send_started = time.perf_counter()
            result = mt5.order_send(request)
            order_send_elapsed_ms = (time.perf_counter() - order_send_started) * 1000.0
            send_log += (
                f" | chart_time={_broker_chart_now_text()}"
                f" | order_send_elapsed_ms={order_send_elapsed_ms:.3f}"
            )

            if result is None:
                try:
                    api_error = mt5.last_error()
                except Exception as last_error_exc:
                    api_error = f"last_error() raised: {last_error_exc!r}"
                _print_log_block(
                    send_log,
                    f"PENDING ORDER_SEND RETURNED NONE | last_error={api_error!r}",
                )
            else:
                result_lines = [
                    send_log,
                    "PENDING ORDER_SEND RESULT | "
                    f"retcode={getattr(result, 'retcode', None)} | "
                    f"comment={getattr(result, 'comment', None)!r} | "
                    f"order={getattr(result, 'order', None)} | "
                    f"request_id={getattr(result, 'request_id', None)}",
                    f"Pending order: {getattr(result, 'comment', 'N/A')}",
                ]
                if hasattr(result, "request"):
                    result_lines.append(
                        f"price: {result.request.price} | SL: {result.request.sl} | "
                        f"TP: {result.request.tp} | magic: {magic}"
                    )
                _print_log_block(*result_lines)

            return result

        except BaseException as e:
            exceptMessage = f"An exception has occurred in Meta.PlacePendingOrder: {str(e)}"
            print(exceptMessage)
            if Meta.teleBotMessage:
                TeleBot().SendMessage(exceptMessage)
            return None

    def ModifyPendingOrder(order_ticket, symbol, price, sl=None, tp=None):
        """Modify an existing BUY_LIMIT/SELL_LIMIT pending order."""
        try:
            request = {
                "action": mt5.TRADE_ACTION_MODIFY,
                "order": int(order_ticket),
                "symbol": symbol,
                "price": float(price),
                "type_time": mt5.ORDER_TIME_GTC
            }

            if sl is not None:
                request["sl"] = float(sl)
            if tp is not None:
                request["tp"] = float(tp)

            result = mt5.order_send(request)

            if result is not None:
                print(
                    "Pending order modified:",
                    result.comment,
                    "ticket:", order_ticket,
                    "price:", price,
                    "SL:", sl,
                    "TP:", tp
                )

            return result

        except BaseException as e:
            exceptMessage = f"An exception has occurred in Meta.ModifyPendingOrder: {str(e)}"
            print(exceptMessage)
            if Meta.teleBotMessage:
                TeleBot().SendMessage(exceptMessage)
            return None

    def CancelPendingOrder(order_ticket, symbol=None):
        """Cancel one pending MT5 order."""
        try:
            request = {
                "action": mt5.TRADE_ACTION_REMOVE,
                "order": int(order_ticket)
            }
            if symbol is not None:
                request["symbol"] = symbol

            result = mt5.order_send(request)

            if result is not None:
                print(
                    "Pending order cancelled:",
                    result.comment,
                    "ticket:", order_ticket
                )

            return result

        except BaseException as e:
            exceptMessage = f"An exception has occurred in Meta.CancelPendingOrder: {str(e)}"
            print(exceptMessage)
            if Meta.teleBotMessage:
                TeleBot().SendMessage(exceptMessage)
            return None

    def GetPendingOrder(symbol, magic=0):
        """Return the first pending order for symbol/magic, or None."""
        try:
            orders = mt5.orders_get(symbol=symbol)
            if orders is None:
                return None

            for order in orders:
                if int(order.magic) == int(magic):
                    return order

            return None

        except BaseException as e:
            exceptMessage = f"An exception has occurred in Meta.GetPendingOrder: {str(e)}"
            print(exceptMessage)
            if Meta.teleBotMessage:
                TeleBot().SendMessage(exceptMessage)
            return None

    def SendOrder(symbol, lot, buy, sell, ticket=None,pct_tp=0.02, pct_sl=0.01, comment="No specific comment", magic=0, stopLossWithAtr=False, stopLossPure=False):    

        filling_type=Meta.FindFillingMode(symbol)
        #این سیاست اجرا به این معنی است که یک سفارش فقط در حجم مشخص شده قابل اجرا است.
        #در صورتی که مقدار لازم در حال حاضر در بازار موجود نباشد، دستور اجرا نخواهد شد
        #حجم مورد نظر را می توان از چندین پیشنهاد موجود تشکیل داد
        #FOK = Fill or Kill
        #filling_type = mt5.ORDER_FILLING_FOK

        #توافقی برای اجرای معامله با حداکثر حجم موجود در بازار در حجم مشخص شده در سفارش
        #در صورتی که درخواست به طور کامل پر نشود، سفارشی با حجم موجود اجرا می شود
        #و حجم باقیمانده لغو می شود
        #IOC = Immediate or Cancel
        #filling_type = mt5.ORDER_FILLING_IOC
        
        #خط مشی BOC نشان می دهد که سفارش را فقط می توان در Depth of Market (دفتر سفارش) قرار داد.
        #اگر سفارش بلافاصله پس از ثبت تکمیل شود، این سفارش لغو می شود.
        #این سیاست تضمین می کند که قیمت سفارش داده شده بدتر از بازار فعلی خواهد بود
        #BOC برای اجرای معاملات غیرفعال استفاده می‌شود: تضمین می‌شود که سفارش نمی‌تواند بلافاصله پس از ثبت اجرا شود و بنابراین بر نقدینگی جاری تأثیر نمی‌گذارد
        #این خط‌مشی پر کردن فقط برای سفارش‌های محدود و توقف پشتیبانی می‌شود
        #filling_type = mt5.ORDER_FILLING_BOC     

        #filling_type=mt5.ORDER_FILLING_RETURN

        #OPEN A buy TRADE
        if buy and ticket==None:
            # استراتژی هایی که استاپ لاس آن ها با مکانیزم نظیر
            # atr
            # محاسبه می شود به تابع دیگری ارجاع می شود
            # if magic == 5 or magic == 4 or magic == 7:
            if stopLossWithAtr == True:
                tp, sl = Meta.StopLossTakeProfitFromVar(symbol, True, pct_tp, pct_sl)
            else:
                if stopLossPure == False:
                    tp, sl = Meta.RiskReward(symbol, buy=True, risk=pct_sl, reward=pct_tp)
                else:
                    tp, sl = pct_tp, pct_sl
            
            try:
                askPrice = mt5.symbol_info_tick(symbol).ask
                print(f"askPrice:{askPrice}")

                # Method B: calculate an immediate fallback TP from the
                # pre-order quote, then recalculate TP from the actual fill
                # immediately after order_send().
                # RiskReward() is intentionally not used in this path.
                if Meta.executionBasedTP == True and stopLossPure == True and magic != 9:
                    # A new first-entry attempt starts a fresh TP-cache cycle.
                    Meta.newTpCache = 0
                    risk_distance = askPrice - sl
                    if risk_distance <= 0:
                        print("ERROR: execution price is not above BUY SL; order not sent.")
                        return None
                    tp = askPrice + (risk_distance * Meta.executionTP_R)

                    signal_text = "N/A" if Meta.executionSignalEntry is None else str(Meta.executionSignalEntry)
                    slippage = None if Meta.executionSignalEntry is None else askPrice - Meta.executionSignalEntry
                    real_rr = abs(tp - askPrice) / abs(askPrice - sl)
                    print("========== EXECUTION DEBUG ==========")
                    print("Symbol          :", symbol)
                    print("Direction       : BUY")
                    print("Signal Entry    :", signal_text)
                    print("Execution Entry :", askPrice)
                    print("Slippage        :", "N/A" if slippage is None else slippage)
                    print("SL              :", sl)
                    print("Risk Distance   :", risk_distance)
                    print("TP_R            :", Meta.executionTP_R)
                    print("TP        :", tp)
                    print("Quote RR         :", real_rr)
                    print("=====================================")
                request = {
                "action": mt5.TRADE_ACTION_DEAL,
                "symbol": symbol,
                "volume": lot,
                "type": mt5.ORDER_TYPE_BUY,
                "price": askPrice,
                "deviation": 10,               
                "sl": sl, 
                "magic": magic,
                "comment": comment,
                "type_filling": filling_type,
                "type_time": mt5.ORDER_TIME_GTC}

                #برای بعضی از استراتژی ها تیک پروفیت می گذارم
                if magic == 5 or magic == 1000 or magic==4 or magic==6 or magic == 7 or magic == 8 or magic == 9:
                    request['tp']=tp

                # It's for second entry that must exactly as same as firt entry tp
                if magic == 9 and Meta.newTpCache != 0:
                    request['tp'] = Meta.newTpCache
            
                result = mt5.order_send(request)

                # Method B: the original TP is already on the order as a fallback.
                # Immediately after fill, recalculate TP from the real position price.
                if (
                    result is not None
                    and Meta.executionBasedTP == True
                    and stopLossPure == True
                    and hasattr(result, "retcode")
                    and result.retcode in (mt5.TRADE_RETCODE_DONE, mt5.TRADE_RETCODE_PLACED)
                ):
                    Meta.UpdateTPAfterFill(
                        symbol,
                        magic,
                        True,
                        sl,
                        fallback_tp=tp
                    )
            except BaseException as e:
                exceptMessage = f"An exception has occurred in Meta.SendOrder open a buy trade: {str(e)}"
                print(exceptMessage)
                result = None
                if Meta.teleBotMessage:
                    TeleBot().SendMessage(exceptMessage)

            return result

        #OPEN A sell TRADE        
        if sell and ticket==None:
            # if magic == 5 or magic == 4 or magic == 7:
            if stopLossWithAtr == True:
                tp, sl = Meta.StopLossTakeProfitFromVar(symbol, False, pct_tp, pct_sl)
            else:
                if stopLossPure == False:
                    tp, sl = Meta.RiskReward(symbol, buy=False, risk=pct_sl, reward=pct_tp)
                else:
                    tp, sl = pct_tp, pct_sl
            try:
                bidPrice = mt5.symbol_info_tick(symbol).bid
                print(f"bidPrice:{bidPrice}")

                # Method B: calculate an immediate fallback TP from the
                # pre-order quote, then recalculate TP from the actual fill
                # immediately after order_send().
                # RiskReward() is intentionally not used in this path.
                if Meta.executionBasedTP == True and stopLossPure == True and magic != 9:
                    # A new first-entry attempt starts a fresh TP-cache cycle.
                    Meta.newTpCache = 0
                    risk_distance = sl - bidPrice
                    if risk_distance <= 0:
                        print("ERROR: execution price is not below SELL SL; order not sent.")
                        return None
                    tp = bidPrice - (risk_distance * Meta.executionTP_R)

                    signal_text = "N/A" if Meta.executionSignalEntry is None else str(Meta.executionSignalEntry)
                    slippage = None if Meta.executionSignalEntry is None else Meta.executionSignalEntry - bidPrice
                    real_rr = abs(tp - bidPrice) / abs(bidPrice - sl)
                    print("========== EXECUTION DEBUG ==========")
                    print("Symbol          :", symbol)
                    print("Direction       : SELL")
                    print("Signal Entry    :", signal_text)
                    print("Execution Entry :", bidPrice)
                    print("Slippage        :", "N/A" if slippage is None else slippage)
                    print("SL              :", sl)
                    print("Risk Distance   :", risk_distance)
                    print("TP_R            :", Meta.executionTP_R)
                    print("TP              :", tp)
                    print("Quote RR         :", real_rr)
                    print("=====================================")
                request = {
                "action": mt5.TRADE_ACTION_DEAL,
                "symbol": symbol,
                "volume": lot,
                "type": mt5.ORDER_TYPE_SELL,
                "price": bidPrice,
                "deviation": 10,                
                "sl": sl, 
                "magic": magic,
                "comment": comment,
                "type_filling": filling_type,
                "type_time": mt5.ORDER_TIME_GTC}

                if magic == 5 or magic == 1000 or magic==4 or magic==6 or magic == 7 or magic == 8 or magic == 9:
                    request['tp']=tp

                # It's for second entry that must exactly as same as firt entry tp
                if magic == 9 and Meta.newTpCache != 0:
                    request['tp'] = Meta.newTpCache
            
                result = mt5.order_send(request)

                # Method B: the original TP is already on the order as a fallback.
                # Immediately after fill, recalculate TP from the real position price.
                if (
                    result is not None
                    and Meta.executionBasedTP == True
                    and stopLossPure == True
                    and hasattr(result, "retcode")
                    and result.retcode in (mt5.TRADE_RETCODE_DONE, mt5.TRADE_RETCODE_PLACED)
                ):
                    Meta.UpdateTPAfterFill(
                        symbol,
                        magic,
                        False,
                        sl,
                        fallback_tp=tp
                    )
            except BaseException as e:
                exceptMessage = f"An exception has occurred in Meta.SendOrder open a sell trade: {str(e)}"
                print(exceptMessage)
                result = None
                if Meta.teleBotMessage:
                    TeleBot().SendMessage(exceptMessage)
            return result
        
        
        #CLOSE A buy TRADE
        if buy and ticket!=None:
            try:
                request = {
                "position": ticket,
                "action": mt5.TRADE_ACTION_DEAL,
                "symbol": symbol,
                "volume": lot,
                "type": mt5.ORDER_TYPE_SELL,
                "price": mt5.symbol_info_tick(symbol).bid,
                "deviation": 10,
                "magic": magic,
                "comment": comment,
                "type_filling": filling_type,
                "type_time": mt5.ORDER_TIME_GTC}
            
                result = mt5.order_send(request)
            except BaseException as e:
                exceptMessage = f"An exception has occurred in Meta.SendOrder close a buy trade: {str(e)}"
                print(exceptMessage)
                result = None
                if Meta.teleBotMessage:
                    TeleBot().SendMessage(exceptMessage)

            return result

        #CLOSE A sell TRADE    
        if sell and ticket!=None:
            try:
                request = {
                "position": ticket,
                "action": mt5.TRADE_ACTION_DEAL,
                "symbol": symbol,
                "volume": lot,
                "type": mt5.ORDER_TYPE_BUY,
                "price": mt5.symbol_info_tick(symbol).ask,
                "deviation": 10,
                "magic": magic,
                "comment": comment,
                "type_filling": filling_type,
                "type_time": mt5.ORDER_TIME_GTC}
            
                result = mt5.order_send(request)
            except BaseException as e:
                exceptMessage = f"An exception has occurred in Meta.SendOrder close a sell trade: {str(e)}"
                print(exceptMessage)
                result = None
                if Meta.teleBotMessage:
                    TeleBot().SendMessage(exceptMessage)

            return result
        
    def resume():
        """ پوزیشن های جاری را بر می گرداند. پوزیشن صفر پوزیشن خرید می باشد """            
        columns = ["ticket", "position", "symbol", "volume", "magic", "profit", "price", "tp", "sl","trade_size"]
        summary = pd.DataFrame()
        
        try:
            positionsList = mt5.positions_get()
            if len(positionsList) != 0:
                for element in positionsList:
                    element_pandas = pd.DataFrame([element.ticket, element.type, element.symbol, element.volume, element.magic,
                                                element.profit, element.price_open, element.tp,
                                                element.sl, mt5.symbol_info(element.symbol).trade_contract_size],
                                                index=columns).transpose()
                    summary = pd.concat((summary, element_pandas), axis=0)

                summary["profit %"] = summary.profit / (summary.price * summary.trade_size * summary.volume)
                summary = summary.reset_index(drop=True)
        except BaseException as e:
            exceptMessage = f"Error in Meta.resume: {str(e)}"
            print(exceptMessage)
            if Meta.teleBotMessage:
                TeleBot.SendMessage(exceptMessage)
        
        return summary    
    
    def TrailingStopLoss(magicList):
        Meta.summary = Meta.resume()
        if Meta.summary.shape[0] >0:
            for i in range(Meta.summary.shape[0]):
                difference = 0
                row = Meta.summary.iloc[i]
                symbol = row["symbol"]
                # اگر اینکار رو نکنیم تی پی
                # توسط تغییر استاپ لاس سفارش پاک می شود
                tp = row["tp"]
                magic = row['magic'] 
                # گرانول ریز کردن تریلینگ
                # اینگونه تریلینگ فقط برای استراتژی خاصی که آنرا صدا زده اجرا می شود 
                if magic in magicList:
                    """ تغییر پویای استاپ لاس برای سفارش های خرید """
                    if row["position"] == 0:
                        try:
                            if (symbol not in Meta.maxPrice.keys()):
                                Meta.maxPrice[symbol]={}
                            if (magic not in Meta.maxPrice[symbol].keys()):
                                Meta.maxPrice[symbol][magic]=row["price"]                        
                            current_price = (mt5.symbol_info(symbol).ask + mt5.symbol_info(symbol).bid ) / 2
                            from_sl_to_curent_price = current_price - row["sl"]
                            from_sl_to_max_price = Meta.maxPrice[symbol][magic] - row["sl"]
                            if current_price > Meta.maxPrice[symbol][magic]:
                                Meta.maxPrice[symbol][magic] = current_price
                            if from_sl_to_curent_price > from_sl_to_max_price:
                                difference = from_sl_to_curent_price - from_sl_to_max_price
                                new_sl = row["sl"] + difference
                                information = Meta.ModifyPositionSLTP(
                                    int(row["ticket"]), symbol, sl=new_sl, tp=tp
                                )
                                if information is not None:
                                    print(
                                        f"Buy StopLoss Trailing\tsymbol:{symbol}\tmagic:{magic}"
                                        f"\torder:{row['ticket']}\tSL request:{new_sl}"
                                        f"\tresult:{getattr(information, 'comment', 'N/A')}"
                                    )
                        except BaseException as e:
                            exceptMessage = f"An exception has occurred in Meta.Trailing_stop_loss buy order :{str(e)}"
                            print(exceptMessage)
                            if Meta.teleBotMessage:
                                TeleBot().SendMessage(exceptMessage)

                    """ تغییر پویای استاپ لاس برای سفارش های فروش """
                    if row["position"] == 1:
                        try:
                            if symbol not in Meta.minPrice.keys():
                                Meta.minPrice[symbol]={}
                            if (magic not in Meta.minPrice[symbol].keys()):
                                Meta.minPrice[symbol][magic]=row["price"]
                            current_price = (mt5.symbol_info(symbol).ask + mt5.symbol_info(symbol).bid ) / 2
                            from_sl_to_curent_price = row["sl"] - current_price
                            from_sl_to_min_price = row["sl"] - Meta.minPrice[symbol][magic]
                            if current_price < Meta.minPrice[symbol][magic]:
                                Meta.minPrice[symbol][magic] = current_price
                            if from_sl_to_curent_price > from_sl_to_min_price:
                                difference = from_sl_to_curent_price - from_sl_to_min_price 
                                new_sl = row["sl"] - difference
                                information = Meta.ModifyPositionSLTP(
                                    int(row["ticket"]), symbol, sl=new_sl, tp=tp
                                )
                                if information is not None:
                                    print(
                                        f"Sell StopLoss Trailing\t{symbol}\tmagic:{magic}"
                                        f"\torder:{row['ticket']}\tSL request:{new_sl}"
                                        f"\tresult:{getattr(information, 'comment', 'N/A')}"
                                    )
                        except BaseException as e:
                            exceptMessage = f"An exception has occurred in Meta.Trailing_stop_loss sell order :{str(e)}"
                            print(exceptMessage)
                            if Meta.teleBotMessage:
                                TeleBot.SendMessage(exceptMessage)
                        
    def VerifyTSL(magicList):
        #print("MAX", Meta.maxPrice)
        #print("MIN", Meta.minPrice)
        if len(Meta.summary)>0:
            buy_open_positions_symbols = Meta.summary.loc[(Meta.summary["position"]==0) & (Meta.summary["magic"].isin(magicList))]["symbol"]
            sell_open_positions_symbols = Meta.summary.loc[(Meta.summary["position"]==1) & (Meta.summary["magic"].isin(magicList))]["symbol"]
            # distinct (unique) the list's items
            buy_open_positions_symbols = list(set(buy_open_positions_symbols))
            sell_open_positions_symbols = list(set(sell_open_positions_symbols))
        else:
            buy_open_positions_symbols = []
            sell_open_positions_symbols = []
        
        if len(buy_open_positions_symbols)>0:
            for symbol in buy_open_positions_symbols:
                magicBuySymbol = Meta.summary.loc[(Meta.summary["position"]==0) & (Meta.summary["symbol"]==symbol) & (Meta.summary["magic"].isin(magicList))]["magic"]

                # اگر یک پوزیشن خرید به صورت دستی بسته شود یا استاپ لاس آن بخورد
                # بایستی مقادیر ماکزیمم آن در دیکشنری نیز حذف گردد
                # در این قسمت در صورتی که چند سفارش مختلف با استراتژی مختلف
                # برای یک رمزارز وجود داشته باشد مدیریت می شود
                # اما آخرین سفارش یک رمزارز در لیست خرید با شرط چند خط پایین تر حذف می شود
                if len(Meta.maxPrice[symbol]) != len(magicBuySymbol) and len(magicBuySymbol) >0:
                    magic_to_delete = []

                    for magic in Meta.maxPrice[symbol].keys():
                        if magic not in list(magicBuySymbol):
                            magic_to_delete.append(magic)

                    for magic in magic_to_delete:
                        del Meta.maxPrice[symbol][magic]
        # آخرین سفارش خرید یک رمزارز در لیست به شکل زیر از دیکشنری ماکزیمم پاک می شود
        if len(Meta.maxPrice) > len(buy_open_positions_symbols) and len(Meta.maxPrice) >0:
            symbol_to_delete = []

            for symbol in Meta.maxPrice.keys():
                if symbol not in list(buy_open_positions_symbols):
                    symbol_to_delete.append(symbol)

            for symbol in symbol_to_delete:
                del Meta.maxPrice[symbol]

        if len(sell_open_positions_symbols)>0:
            for symbol in sell_open_positions_symbols:
                magicSellSymbol = Meta.summary.loc[(Meta.summary["position"]==1) & (Meta.summary["symbol"]==symbol) & (Meta.summary["magic"].isin(magicList))]["magic"]

                if len(Meta.minPrice[symbol]) != len(magicSellSymbol) and len(magicSellSymbol) >0:
                    magic_to_delete = []

                    for magic in Meta.minPrice[symbol].keys():
                        if magic not in list(magicSellSymbol):
                            magic_to_delete.append(magic)

                    for magic in magic_to_delete:
                        del Meta.minPrice[symbol][magic]
                        
        if len(Meta.minPrice) > len(sell_open_positions_symbols) and len(Meta.minPrice) >0:
            symbol_to_delete = []

            for symbol in Meta.minPrice.keys():
                if symbol not in list(sell_open_positions_symbols):
                    symbol_to_delete.append(symbol)

            for symbol in symbol_to_delete:
                del Meta.minPrice[symbol]

        # در صورتی که لیست خرید ها خالی باشد دیکشنری ماکزیمم پاک می شود
        if len(buy_open_positions_symbols) == 0:
            Meta.maxPrice={}

        if len(sell_open_positions_symbols) == 0:
            Meta.minPrice={}
                            
    def WaitUntilMarketOpen(symbol, lot, buy, sell, ticket=None, pct_tp=0.02, pct_sl=0.01, magic=0, result=None, stopLossWithAtr=False, stopLossPure=False):

        passBecauseStopLossHit = False
        while (result.comment == "Market closed" and passBecauseStopLossHit == False):
            # برای استراتژی یک دقیقه باید هر ۵ ثانیه بازار را چک کنیم و مابقی هر یک دقیقه
            if magic !=3:
                time.sleep(60)
            else:
                time.sleep(5)
            # برای بستن پوزیشن های فعال
            if ticket != None:
                # اگر در حین صبر کردن، استاپ لاس سفارش بخوره دیگر نیاز نیست سفارش را ببندیم    
                resume = Meta.resume()
                if resume.shape[0] > 0:
                    try:
                        row = resume.loc[(resume["symbol"] == symbol) & (resume["magic"] == magic)]
                        if not row.empty:
                            before = mt5.account_info().balance
                            result = Meta.SendOrder(symbol, lot, buy, sell, ticket=ticket,pct_tp=pct_tp, pct_sl=pct_sl, comment=" No specific comment", magic=magic, stopLossWithAtr=stopLossWithAtr, stopLossPure=stopLossPure)
                        else:
                            passBecauseStopLossHit = True
                    except BaseException as e:
                        exceptMessage = f"An exception has occurred in Coinex.WaitUntilMarketOpen: {str(e)}"
                        print(exceptMessage)
                        if Meta.teleBotMessage:
                            TeleBot().SendMessage(exceptMessage)
                else:
                    passBecauseStopLossHit = True
            # برای باز کردن پوزیشن جدید در شرایط بسته بودن بازار
            else:
                result = Meta.SendOrder(symbol, lot, buy, sell, ticket=ticket,pct_tp=pct_tp, pct_sl=pct_sl, comment=" No specific comment", magic=magic, stopLossWithAtr=stopLossWithAtr, stopLossPure=stopLossPure)
                # فقط برای اینکه خالی نباشد
                # مقدار این متغیر برای بستن پوزیشن کاربرد دارد
                before = 1

        return result, passBecauseStopLossHit, before
            
    def ModifyPositionSLTP(position_ticket, symbol, sl=None, tp=None):
        """Safely modify SL/TP while respecting live broker stop-distance rules.

        Invalid proposed levels are handled conservatively: SL is only moved to
        a broker-valid level when doing so does not loosen the existing SL; an
        invalid TP proposal falls back to the existing TP. If MT5 still returns
        INVALID_STOPS, refresh the quote and retry with a larger safety margin.
        """
        try:
            positions = mt5.positions_get(symbol=symbol)
            if positions is None:
                print(f"Meta.ModifyPositionSLTP: position query failed for {symbol}.")
                return None

            target = next(
                (p for p in positions if int(getattr(p, "ticket", -1)) == int(position_ticket)),
                None
            )
            if target is None:
                print(f"Meta.ModifyPositionSLTP: position ticket {position_ticket} is no longer active.")
                return None

            symbol_info = mt5.symbol_info(symbol)
            if symbol_info is None:
                print(f"Meta.ModifyPositionSLTP: symbol info unavailable for {symbol}; modification skipped.")
                return None

            point = float(getattr(symbol_info, "point", 0.0) or 0.0)
            digits = int(getattr(symbol_info, "digits", 2))
            tick_size = float(getattr(symbol_info, "trade_tick_size", 0.0) or point or 0.0)
            stops_level = max(0, int(getattr(symbol_info, "trade_stops_level", 0) or 0))
            old_sl = float(getattr(target, "sl", 0.0) or 0.0)
            old_tp = float(getattr(target, "tp", 0.0) or 0.0)
            desired_sl = float(sl) if sl is not None else old_sl
            desired_tp = float(tp) if tp is not None else old_tp
            is_buy = int(getattr(target, "type", -1)) == int(mt5.POSITION_TYPE_BUY)

            def round_down_to_tick(value):
                import math
                step = tick_size if tick_size > 0 else (point if point > 0 else 10 ** (-digits))
                return round(math.floor((value + step * 1e-9) / step) * step, digits)

            def round_up_to_tick(value):
                import math
                step = tick_size if tick_size > 0 else (point if point > 0 else 10 ** (-digits))
                return round(math.ceil((value - step * 1e-9) / step) * step, digits)

            last_result = None
            # Re-query price on every attempt because the market can move while
            # a modification is being submitted. Extra margin grows only after
            # an explicit INVALID_STOPS response.
            invalid_stops_code = getattr(mt5, "TRADE_RETCODE_INVALID_STOPS", 10016)
            for attempt in range(3):
                tick = mt5.symbol_info_tick(symbol)
                if tick is None:
                    print(f"Meta.ModifyPositionSLTP: live tick unavailable for {symbol}; modification skipped.")
                    return None

                base_distance = stops_level * point
                extra_margin = (attempt + 1) * (point if point > 0 else 0.0)
                min_distance = base_distance + extra_margin
                candidate_sl = desired_sl
                candidate_tp = desired_tp

                if is_buy:
                    # BUY SL must be below Bid by the broker's minimum distance.
                    max_valid_sl = round_down_to_tick(float(tick.bid) - min_distance)
                    if candidate_sl > 0 and candidate_sl > max_valid_sl:
                        # Never loosen an existing BUY SL. If the broker-valid
                        # boundary is below the current SL, retain the old SL.
                        if old_sl > 0 and max_valid_sl < old_sl:
                            candidate_sl = old_sl
                        else:
                            candidate_sl = max_valid_sl
                    # BUY TP must remain above Ask. If the requested TP is too
                    # close/already crossed, retain the existing TP rather than
                    # pushing the target farther away automatically.
                    min_valid_tp = round_up_to_tick(float(tick.ask) + min_distance)
                    if candidate_tp > 0 and candidate_tp < min_valid_tp:
                        candidate_tp = old_tp
                else:
                    # SELL SL must be above Ask by the broker's minimum distance.
                    min_valid_sl = round_up_to_tick(float(tick.ask) + min_distance)
                    if candidate_sl > 0 and candidate_sl < min_valid_sl:
                        # Never loosen an existing SELL SL.
                        if old_sl > 0 and min_valid_sl > old_sl:
                            candidate_sl = old_sl
                        else:
                            candidate_sl = min_valid_sl
                    # SELL TP must remain below Bid. Keep existing TP if the
                    # requested target is too close/already crossed.
                    max_valid_tp = round_down_to_tick(float(tick.bid) - min_distance)
                    if candidate_tp > 0 and candidate_tp > max_valid_tp:
                        candidate_tp = old_tp

                candidate_sl = round(candidate_sl, digits) if candidate_sl > 0 else 0.0
                candidate_tp = round(candidate_tp, digits) if candidate_tp > 0 else 0.0

                # If no safe level can be changed, don't submit a request that
                # is known to fail or silently increase risk.
                if candidate_sl == old_sl and candidate_tp == old_tp:
                    _modify_sltp_unsafe_log_once(
                        position_ticket, desired_sl, desired_tp, stops_level
                    )
                    return None

                request = {
                    "action": mt5.TRADE_ACTION_SLTP,
                    "symbol": symbol,
                    "position": int(position_ticket),
                    "sl": candidate_sl,
                    "tp": candidate_tp,
                    "type_filling": symbol_info.filling_mode,
                    "type_time": mt5.ORDER_TIME_GTC,
                }
                last_result = mt5.order_send(request)
                if last_result is not None and getattr(last_result, "retcode", None) in (
                    mt5.TRADE_RETCODE_DONE,
                    getattr(mt5, "TRADE_RETCODE_NO_CHANGES", 10025),
                ):
                    _clear_modify_sltp_unsafe_logs(position_ticket)
                    print(
                        "Position SL/TP modified:", last_result.comment,
                        "ticket:", position_ticket,
                        "SL:", request["sl"], "TP:", request["tp"],
                        "attempt:", attempt + 1,
                    )
                    return last_result

                retcode = getattr(last_result, "retcode", None) if last_result is not None else None
                comment = getattr(last_result, "comment", "order_send returned None") if last_result is not None else "order_send returned None"
                if retcode == invalid_stops_code and attempt < 2:
                    print(
                        f"Meta.ModifyPositionSLTP: INVALID_STOPS for ticket {position_ticket}; "
                        f"refreshing price and retrying with a larger safety margin "
                        f"({attempt + 2} point(s))."
                    )
                    # Refresh the position in case its levels changed elsewhere.
                    refreshed = mt5.positions_get(symbol=symbol)
                    if refreshed is None:
                        return last_result
                    target = next((p for p in refreshed if int(getattr(p, "ticket", -1)) == int(position_ticket)), None)
                    if target is None:
                        return last_result
                    old_sl = float(getattr(target, "sl", 0.0) or 0.0)
                    old_tp = float(getattr(target, "tp", 0.0) or 0.0)
                    continue

                print(
                    f"Meta.ModifyPositionSLTP: modification failed; ticket:{position_ticket}; "
                    f"retcode:{retcode}; comment:{comment}; SL:{candidate_sl}; TP:{candidate_tp}"
                )
                return last_result

            return last_result

        except BaseException as e:
            exceptMessage = f"An exception has occurred in Meta.ModifyPositionSLTP: {str(e)}"
            print(exceptMessage)
            if Meta.teleBotMessage:
                TeleBot().SendMessage(exceptMessage)
            return None

    def ClosePosition(symbol, position_ticket, lot, magic=0, comment="SP2L duration close"):
        """Close one exact live position ticket through the central Meta layer."""
        try:
            positions = mt5.positions_get(symbol=symbol)
            if positions is None:
                print(f"Meta.ClosePosition: position query failed for {symbol}.")
                return None

            target = next(
                (p for p in positions if int(getattr(p, "ticket", -1)) == int(position_ticket)),
                None
            )
            if target is None:
                print(f"Meta.ClosePosition: position ticket {position_ticket} is no longer active.")
                return None

            tick = mt5.symbol_info_tick(symbol)
            if tick is None:
                print(f"Meta.ClosePosition: tick unavailable for {symbol}.")
                return None

            is_buy = int(getattr(target, "type", -1)) == int(mt5.POSITION_TYPE_BUY)
            close_type = mt5.ORDER_TYPE_SELL if is_buy else mt5.ORDER_TYPE_BUY
            close_price = float(tick.bid if is_buy else tick.ask)
            filling_type = Meta.FindFillingMode(symbol)

            request = {
                "action": mt5.TRADE_ACTION_DEAL,
                "position": int(position_ticket),
                "symbol": symbol,
                "volume": float(target.volume if target.volume else lot),
                "type": close_type,
                "price": close_price,
                "deviation": 10,
                "magic": int(magic),
                "comment": comment,
                "type_filling": filling_type,
                "type_time": mt5.ORDER_TIME_GTC,
            }

            result = mt5.order_send(request)
            if result is not None:
                print(
                    "Duration close request:",
                    result.comment,
                    "ticket:", position_ticket,
                    "price:", close_price,
                )
            return result

        except BaseException as e:
            exceptMessage = f"An exception has occurred in Meta.ClosePosition: {str(e)}"
            print(exceptMessage)
            if Meta.teleBotMessage:
                TeleBot().SendMessage(exceptMessage)
            return None

    def run(
        symbol, buy, sell, lot, pct_tp=0.02, pct_sl=0.01, magic=0,
        stopLossWithAtr=False, stopLossPure=False,
        pending_action=None, pending_ticket=None, pending_price=None,
        pending_sl=None, pending_tp=None, pending_comment="SP2L Limit Entry",
        position_action=None, position_ticket=None, position_sl=None, position_tp=None,
        pending_setup_time=None
    ):
        """Central execution gateway for market and pending orders.

        Existing calls retain their original market-order behavior. Pending-order
        actions are routed through this same entry point and isolated by symbol
        and magic, so an existing position/order cannot be duplicated or an
        unrelated strategy's order modified/cancelled.
        pending_action: None, 'get', 'has_position', 'state', 'place', 'modify', or 'cancel'. position_action: 'modify' or 'close'.
        """
        if position_action is not None:
            try:
                if position_action not in {"modify", "close"}:
                    print(f"Meta.run: unsupported position_action={position_action!r}")
                    return None
                if position_ticket is None:
                    print(f"Meta.run: {position_action} requires position_ticket.")
                    return None

                positions = mt5.positions_get(symbol=symbol)
                if positions is None:
                    print(
                        f"Meta.run: position action '{position_action}' aborted; "
                        f"MT5 position query failed for {symbol}."
                    )
                    return None

                matching_positions = [
                    p for p in positions
                    if int(getattr(p, "magic", -1)) == int(magic)
                    and int(getattr(p, "ticket", -1)) == int(position_ticket)
                ]
                if not matching_positions:
                    print(
                        f"Meta.run: position ticket {position_ticket} is not an active "
                        f"position for {symbol}, magic={magic}."
                    )
                    return None

                if position_action == "modify":
                    return Meta.ModifyPositionSLTP(
                        position_ticket, symbol, sl=position_sl, tp=position_tp
                    )

                return Meta.ClosePosition(
                    symbol, position_ticket, lot, magic=magic,
                    comment="SP2L duration close"
                )

            except BaseException as e:
                exceptMessage = f"An exception has occurred in Meta.run position dispatcher: {str(e)}"
                print(exceptMessage)
                if Meta.teleBotMessage:
                    TeleBot().SendMessage(exceptMessage)
                return None

        if pending_action is not None:
            try:
                if pending_action not in {"get", "has_position", "state", "place", "modify", "cancel"}:
                    print(f"Meta.run: unsupported pending_action={pending_action!r}")
                    return None

                pending_dispatch_started = time.perf_counter()
                positions = mt5.positions_get(symbol=symbol)
                orders = mt5.orders_get(symbol=symbol)
                pending_state_query_elapsed_ms = (time.perf_counter() - pending_dispatch_started) * 1000.0
                if pending_action == "place":
                    print(
                        "PENDING DISPATCH TIMING | "
                        f"symbol={symbol} magic={magic} "
                        f"positions_orders_query_ms={pending_state_query_elapsed_ms:.3f} "
                        f"positions_count={len(positions) if positions is not None else 'ERROR'} "
                        f"orders_count={len(orders) if orders is not None else 'ERROR'} "
                        f"chart_time={_broker_chart_now_text()}"
                    )
                # None means the MT5 query failed (an empty tuple means no items).
                # Fail closed rather than risk duplicate entries or unsafe cancellation.
                if positions is None or orders is None:
                    print(
                        f"Meta.run: pending action '{pending_action}' aborted; "
                        f"MT5 state query failed for {symbol}."
                    )
                    return None
                matching_positions = [p for p in positions if int(getattr(p, "magic", -1)) == int(magic)]
                matching_orders = [o for o in orders if int(getattr(o, "magic", -1)) == int(magic)]

                if pending_action == "state":
                    # Reconcile live state first, then broker history when both
                    # live snapshots are empty. A ticket-only history lookup can
                    # occasionally return an empty result even though the order
                    # is present in the account history, so use a date-range
                    # fallback and filter by ticket + symbol + magic.
                    historical_fill = False
                    historical_terminal = False
                    historical_state = None
                    history_checked = False
                    history_order_found = False
                    history_deal_count = 0
                    history_source = "not_needed"
                    history_error = None

                    if pending_ticket is not None and not matching_positions and not matching_orders:
                        cache_key = (str(symbol), int(magic), int(pending_ticket))
                        now_ts = time.time()
                        cached = Meta.pendingHistoryCache.get(cache_key)
                        if cached and (now_ts - cached.get("checked_at", 0.0)) < 15.0:
                            history_result = dict(cached.get("result", {}))
                            history_source = "cache"
                        else:
                            history_orders = None
                            history_deals = None
                            history_orders_query_ok = False
                            history_deals_query_ok = False
                            matching_history_orders = []
                            matching_history_deals = []
                            try:
                                history_orders = mt5.history_orders_get(ticket=int(pending_ticket))
                                history_deals = mt5.history_deals_get(ticket=int(pending_ticket))
                                history_orders_query_ok = history_orders is not None
                                history_deals_query_ok = history_deals is not None
                                if history_orders is not None:
                                    matching_history_orders = [
                                        h for h in history_orders
                                        if int(getattr(h, "ticket", -1)) == int(pending_ticket)
                                        and int(getattr(h, "magic", magic)) == int(magic)
                                        and str(getattr(h, "symbol", symbol)) == str(symbol)
                                    ]
                                if history_deals is not None:
                                    matching_history_deals = [
                                        d for d in history_deals
                                        if int(getattr(d, "order", -1)) == int(pending_ticket)
                                        and int(getattr(d, "magic", magic)) == int(magic)
                                        and str(getattr(d, "symbol", symbol)) == str(symbol)
                                    ]
                                history_source = "ticket"

                                # If ticket lookup is empty or failed, search only
                                # from shortly before this setup was created. This
                                # avoids downloading/scanning an unnecessarily large
                                # 30-day account history window.
                                if not matching_history_orders or history_deals is None or not matching_history_deals:
                                    date_to = datetime.now(timezone.utc) + timedelta(seconds=2)
                                    if pending_setup_time is not None:
                                        setup_dt = pd.to_datetime(pending_setup_time, utc=True, errors="coerce")
                                        if pd.notna(setup_dt):
                                            date_from = setup_dt.to_pydatetime() - timedelta(minutes=5)
                                        else:
                                            date_from = date_to - timedelta(days=2)
                                    else:
                                        # Compatibility fallback for older callers
                                        # that do not provide the setup timestamp.
                                        date_from = date_to - timedelta(days=2)
                                    if not matching_history_orders:
                                        range_orders = mt5.history_orders_get(date_from, date_to)
                                        if range_orders is not None:
                                            history_orders_query_ok = True
                                            matching_history_orders = [
                                                h for h in range_orders
                                                if int(getattr(h, "ticket", -1)) == int(pending_ticket)
                                                and int(getattr(h, "magic", magic)) == int(magic)
                                                and str(getattr(h, "symbol", symbol)) == str(symbol)
                                            ]
                                    if not matching_history_deals:
                                        range_deals = mt5.history_deals_get(date_from, date_to)
                                        if range_deals is not None:
                                            history_deals_query_ok = True
                                            matching_history_deals = [
                                                d for d in range_deals
                                                if int(getattr(d, "order", -1)) == int(pending_ticket)
                                                and int(getattr(d, "magic", magic)) == int(magic)
                                                and str(getattr(d, "symbol", symbol)) == str(symbol)
                                            ]
                                    history_source = "ticket+date_range"

                                history_checked = history_orders_query_ok and history_deals_query_ok
                                if matching_history_deals:
                                    historical_fill = True
                                    history_deal_count = len(matching_history_deals)
                                if matching_history_orders:
                                    history_order_found = True
                                    # There should normally be one order row per
                                    # ticket. Use the latest setup/update record.
                                    latest_order = max(
                                        matching_history_orders,
                                        key=lambda h: int(getattr(h, "time_done", 0) or getattr(h, "time_setup", 0) or 0)
                                    )
                                    historical_state = int(getattr(latest_order, "state", -1))
                                    filled_state = getattr(mt5, "ORDER_STATE_FILLED", 4)
                                    terminal_states = {
                                        filled_state,
                                        getattr(mt5, "ORDER_STATE_CANCELED", 2),
                                        getattr(mt5, "ORDER_STATE_REJECTED", 5),
                                        getattr(mt5, "ORDER_STATE_EXPIRED", 6),
                                    }
                                    historical_terminal = historical_state in terminal_states
                                    if historical_state == filled_state:
                                        historical_fill = True
                                history_result = {
                                    "history_checked": history_checked,
                                    "historical_fill": historical_fill,
                                    "historical_terminal": historical_terminal,
                                    "historical_state": historical_state,
                                    "history_order_found": history_order_found,
                                    "history_deal_count": history_deal_count,
                                    "history_source": history_source,
                                    "history_error": history_error,
                                }
                            except BaseException as history_exc:
                                # A history-query problem is not evidence of a
                                # cancel/expiry. Keep the state unresolved.
                                history_error = f"{type(history_exc).__name__}: {history_exc}"
                                history_result = {
                                    "history_checked": False,
                                    "historical_fill": False,
                                    "historical_terminal": False,
                                    "historical_state": None,
                                    "history_order_found": False,
                                    "history_deal_count": 0,
                                    "history_source": history_source,
                                    "history_error": history_error,
                                }
                            Meta.pendingHistoryCache[cache_key] = {
                                "checked_at": now_ts,
                                "result": dict(history_result),
                            }

                        history_checked = bool(history_result.get("history_checked", False))
                        historical_fill = bool(history_result.get("historical_fill", False))
                        historical_terminal = bool(history_result.get("historical_terminal", False))
                        historical_state = history_result.get("historical_state")
                        history_order_found = bool(history_result.get("history_order_found", False))
                        history_deal_count = int(history_result.get("history_deal_count", 0) or 0)
                        history_source = history_result.get("history_source", history_source)
                        history_error = history_result.get("history_error")

                    return {
                        "query_ok": True,
                        "position": matching_positions[0] if matching_positions else None,
                        "order": matching_orders[0] if matching_orders else None,
                        "history_checked": history_checked,
                        "historical_fill": historical_fill,
                        "historical_terminal": historical_terminal,
                        "historical_state": historical_state,
                        "history_order_found": history_order_found,
                        "history_deal_count": history_deal_count,
                        "history_source": history_source,
                        "history_error": history_error,
                    }

                if pending_action == "has_position":
                    return matching_positions[0] if matching_positions else None

                if pending_action == "get":
                    # A pending order disappears from orders_get() when filled.
                    # Reconcile the resulting position here, through the same
                    # central Meta.run path, and update TP from the real fill.
                    if not matching_orders and matching_positions and Meta.executionBasedTP:
                        for pos in matching_positions:
                            ticket_id = int(getattr(pos, "ticket", 0))
                            if ticket_id and ticket_id not in Meta.updatedFillTickets:
                                is_buy = int(getattr(pos, "type", -1)) == int(mt5.POSITION_TYPE_BUY)
                                actual_sl = float(getattr(pos, "sl", 0.0) or 0.0)
                                actual_tp = float(getattr(pos, "tp", 0.0) or 0.0)
                                if actual_sl > 0:
                                    Meta.UpdateTPAfterFill(
                                        symbol, magic, is_buy, actual_sl,
                                        fallback_tp=actual_tp, max_attempts=1, delay=0
                                    )
                                    Meta.updatedFillTickets.add(ticket_id)
                    return matching_orders[0] if matching_orders else None

                if pending_action == "place":
                    # A live position or an existing pending order for this
                    # symbol+magic means this setup must not create a duplicate.
                    if matching_positions:
                        print(f"Meta.run: pending entry blocked; position already exists for {symbol}, magic={magic}.")
                        return None
                    if matching_orders:
                        print(f"Meta.run: duplicate pending entry blocked for {symbol}, magic={magic}; existing ticket={matching_orders[0].ticket}.")
                        return matching_orders[0]
                    if pending_price is None or pending_sl is None or pending_tp is None:
                        print("Meta.run: place requires pending_price, pending_sl, and pending_tp.")
                        return None
                    place_started = time.perf_counter()
                    place_result = Meta.PlacePendingOrder(
                        symbol, lot, bool(buy), bool(sell), float(pending_price),
                        float(pending_sl), float(pending_tp), magic, pending_comment
                    )
                    print(
                        "PENDING DISPATCH COMPLETE | "
                        f"symbol={symbol} magic={magic} "
                        f"total_place_path_ms={(time.perf_counter() - pending_dispatch_started) * 1000.0:.3f} "
                        f"place_function_ms={(time.perf_counter() - place_started) * 1000.0:.3f} "
                        f"result_retcode={getattr(place_result, 'retcode', None) if place_result is not None else None} "
                        f"result_order={getattr(place_result, 'order', None) if place_result is not None else None} "
                        f"chart_time={_broker_chart_now_text()}"
                    )
                    return place_result

                # For modify/cancel, require the exact ticket to belong to this
                # symbol and magic. Never cancel/modify a different strategy's order.
                if pending_ticket is None:
                    print(f"Meta.run: {pending_action} requires pending_ticket.")
                    return None
                target = next((o for o in matching_orders if int(o.ticket) == int(pending_ticket)), None)
                if target is None:
                    # If the order has filled/cancelled since the last poll, do
                    # not touch positions or another pending order.
                    print(f"Meta.run: pending ticket {pending_ticket} is no longer active for {symbol}, magic={magic}.")
                    return None

                if pending_action == "modify":
                    if pending_price is None:
                        print("Meta.run: modify requires pending_price.")
                        return None
                    return Meta.ModifyPendingOrder(
                        pending_ticket, symbol, float(pending_price),
                        sl=pending_sl, tp=pending_tp
                    )

                return Meta.CancelPendingOrder(pending_ticket, symbol)

            except BaseException as e:
                exceptMessage = f"An exception has occurred in Meta.run pending-order dispatcher: {str(e)}"
                print(exceptMessage)
                if Meta.teleBotMessage:
                    TeleBot().SendMessage(exceptMessage)
                return None

        if buy == True or sell == True:
            resume = Meta.resume()
            if resume.shape[0] > 0:
                    try:
                        row = resume.loc[(resume["symbol"] == symbol) & (resume["magic"] == magic)]
                        if row.empty:
                            position = None
                            ticket = None
                            magicFromPositon = None
                        else:
                            position = row.values[0][1]
                            ticket = row.values[0][0]
                            magicFromPositon= row.values[0][4]
                    except BaseException as e:
                        exceptMessage = f"An exception has occurred in Meta.run: {str(e)}"
                        print(exceptMessage)
                        if Meta.teleBotMessage:
                            TeleBot().SendMessage(exceptMessage)
            else:
                position = None
                ticket = None
                magicFromPositon = None
            
            # برای بررسی بسته بودن بازار و چاپ پیام مناسب
            marketClosed = False
            # اگر قبل از بستن پوزیشن، استاپ لاس بخوره باید از حلقه صبر برای باز شدن بازار خارج شد
            passBecauseStopLossHit = False

            # سفارش تکراری خرید در یک استراتژی انجام نده
            if buy == True and position == 0 and magic == magicFromPositon:
                buy = False
                
            # اگر سفارش خرید داشتی و الان باید ببندیش                
            elif buy == False and position == 0 and magic == magicFromPositon:
                before = mt5.account_info().balance
                result = Meta.SendOrder(symbol, lot, True, False, ticket=ticket,pct_tp=pct_tp, pct_sl=pct_sl, comment=" No specific comment", magic=magic, stopLossWithAtr=stopLossWithAtr, stopLossPure=stopLossPure)
                
                # درصورتی که بازار بسته بشه بایستی صبر کرد تا زمانی که بازار باز شود و سفارش را ببندیم
                if result.comment == "Market closed":
                    print("Market closed!")
                    marketClosed = True
                    result, passBecauseStopLossHit, before = Meta.WaitUntilMarketOpen(symbol, lot, True, False, ticket, pct_tp, pct_sl, magic, result, stopLossWithAtr=stopLossWithAtr, stopLossPure=stopLossPure)                
                if (marketClosed and passBecauseStopLossHit == False):
                    print("Market open!")
                    marketClosed = False
                if passBecauseStopLossHit:
                    print(f"I try to close a buy trade (magic:{magic}) but stoploss hit! market maybe close or open!")
                    passBecauseStopLossHit = False

                if result != None:
                    after = mt5.account_info().balance
                    print("-"*75)
                    print("Date: ", _broker_chart_now_text(), "\tSYMBOL:", symbol)
                    print(f"{Fore.LIGHTCYAN_EX}CLOSE {Style.RESET_ALL}BUY POSITION: {result.comment}")
                    pct = np.round(100*(after-before)/before, 6)
                    print(f"your profit:{pct}")
                    if Meta.teleBotMessage:
                        TeleBot().SendMessage(f"CLOSE BUY {symbol}: {result.comment}")
                    if result.comment != "Request executed":
                        print("WARNINGS", result.comment)
                    print("-"*75)   
                else:
                    print(f"{Fore.YELLOW}Warning: {Style.RESET_ALL}The close buy SendOrder result for magic {magic} is None!")
                
            elif sell == True and position == 1 and magic == magicFromPositon:
                sell = False
                
            elif sell == False and position == 1 and magic == magicFromPositon:
                before = mt5.account_info().balance
                result = Meta.SendOrder(symbol, lot, False, True, ticket=ticket,pct_tp=pct_tp, pct_sl=pct_sl, comment=" No specific comment", magic=magic, stopLossWithAtr=stopLossWithAtr, stopLossPure=stopLossPure)

                # درصورتی که بازار بسته بشه بایستی صبر کرد تا زمانی که بازار باز شود و سفارش را ببندیم
                if result.comment == "Market closed":
                    print("Market closed!")
                    marketClosed = True
                    result, passBecauseStopLossHit, before = Meta.WaitUntilMarketOpen(symbol, lot, False, True, ticket, pct_tp, pct_sl, magic, result, stopLossWithAtr=stopLossWithAtr, stopLossPure=stopLossPure)                
                if (marketClosed and passBecauseStopLossHit == False):
                    print("Market open!")
                    marketClosed = False
                if passBecauseStopLossHit:
                    print(f"I try to close a buy trade (magic:{magic}) but stoploss hit! market maybe close or open!")
                    passBecauseStopLossHit = False

                if result != None:
                    print("-"*75)
                    print("Date: ", _broker_chart_now_text(), "\tSYMBOL:", symbol)
                    print(f"{Fore.LIGHTCYAN_EX}CLOSE {Style.RESET_ALL}SELL POSITION: {result.comment}")
                    after = mt5.account_info().balance                    
                    pct = np.round(100*(after-before)/before, 6)
                    print(f"your profit:{pct}")
                    if Meta.teleBotMessage:
                        TeleBot().SendMessage(f"CLOSE SELL {symbol}: {result.comment}")
                    if result.comment != "Request executed":
                        print("WARNINGS", result.comment)                   
                    print("-"*75)
                else:
                    print(f"{Fore.YELLOW}Warning: {Style.RESET_ALL}The close sell SendOrder result for magic {magic} is None!")

            elif buy == True:
                result =  Meta.SendOrder(symbol, lot, True, False, ticket=None,pct_tp=pct_tp, pct_sl=pct_sl, comment=" No specific comment", magic=magic, stopLossWithAtr=stopLossWithAtr, stopLossPure=stopLossPure)


                if result != None:
                    # درصورتی که بازار بسته بشه بایستی صبر کرد تا زمانی که بازار باز شود و سفارش بگذاریم
                    if result.comment == "Market closed":
                        print("Market closed!")
                        # در سفارش گذاری نیاز به دو متغیر بعد از ریزالت نیست
                        # فقط چون نخواستم دوباره تابع تعریف کنم گذاشتم بمونه
                        result, passBecauseStopLossHit, before = Meta.WaitUntilMarketOpen(symbol, lot, True, False, None, pct_tp, pct_sl, magic, result, stopLossWithAtr=stopLossWithAtr, stopLossPure=stopLossPure)                

                    print("-"*75)
                    print("Date: ", _broker_chart_now_text(), "\tSYMBOL:", symbol)
                    print(f"{Fore.GREEN if buy == True else Fore.WHITE}BUY: {buy} \t  {Fore.RED if sell == True else Fore.WHITE}SELL: {sell} {Style.RESET_ALL} \t Magic: {magic}")
                    print(f"OPEN BUY POSITION: {result.comment}")
                    print(f"price: {result.request.price} \t SL: {result.request.sl} \t TP: {result.request.tp}")
                    if Meta.teleBotMessage:
                        TeleBot().SendMessage(f"OPEN Buy {symbol}: {result.comment} price:{result.request.price} sl:{result.request.sl} tp:{result.request.tp}")
                    if result.comment != "Request executed":
                        print("WARNINGS", result.comment)
                    print("-"*75)
                else:
                    print(f"{Fore.YELLOW}Warning: {Style.RESET_ALL}The open buy SendOrder result is None!")

            elif sell == True:
                result = Meta.SendOrder(symbol, lot, False, True, ticket=None,pct_tp=pct_tp, pct_sl=pct_sl, comment=" No specific comment", magic=magic, stopLossWithAtr=stopLossWithAtr, stopLossPure=stopLossPure)


                if result != None:
                    # درصورتی که بازار بسته بشه بایستی صبر کرد تا زمانی که بازار باز شود و سفارش بگذاریم
                    if result.comment == "Market closed":
                        print("Market closed!")
                        # در سفارش گذاری نیاز به دو متغیر بعد از ریزالت نیست
                        # فقط چون نخواستم دوباره تابع تعریف کنم گذاشتم بمونه
                        result, passBecauseStopLossHit, before = Meta.WaitUntilMarketOpen(symbol, lot, False, True, None, pct_tp, pct_sl, magic, result, stopLossWithAtr=stopLossWithAtr, stopLossPure=stopLossPure)                
                        
                    print("-"*75)
                    print("Date: ", _broker_chart_now_text(), "\tSYMBOL:", symbol)
                    print(f"{Fore.GREEN if buy == True else Fore.WHITE}BUY: {buy} \t  {Fore.RED if sell == True else Fore.WHITE}SELL: {sell} {Style.RESET_ALL} \t Magic: {magic}")
                    print(f"OPEN SELL POSITION: {result.comment}")
                    print(f"price: {result.request.price} \t SL: {result.request.sl} \t TP: {result.request.tp}")
                    if Meta.teleBotMessage:
                        TeleBot().SendMessage(f"OPEN SELL {symbol}: {result.comment} price:{result.request.price} sl:{result.request.sl} tp:{result.request.tp}")
                    if result.comment != "Request executed":
                        print("WARNINGS",  result.comment)
                    print("-"*75)
                else:
                    print(f"{Fore.YELLOW}Warning: {Style.RESET_ALL}The open sell SendOrder result is None!")
   
    def LoginAccount(login, password, server):
        if mt5.login(login=login,password=password,server=server):
            print("logged in succesffully")
        else:
            print("login failed, error code: {}".format(mt5.last_error()))

    def InitializeWithLogin(login, password, server):        
        if not mt5.initialize():
            print("initialize() failed, error code {}", mt5.last_error())
        else:
            Meta.LoginAccount(login, password, server)
        