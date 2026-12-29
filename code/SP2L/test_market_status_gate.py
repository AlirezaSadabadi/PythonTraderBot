"""Regression tests for the entry gate without importing/running the trading bot."""
import ast
import datetime as dt
import json
import os
from pathlib import Path
import tempfile
import types
import unittest

SOURCE = Path(__file__).with_name("SP2L_Advanced_Bot_Optimized.py")
TREE = ast.parse(SOURCE.read_text(encoding="utf-8-sig"))
def isolated_function(name, namespace):
    node = next(n for n in TREE.body if isinstance(n, ast.FunctionDef) and n.name == name)
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(SOURCE), "exec"), namespace)
    return namespace[name]

def entry_gate(namespace):
    # Execute the actual entry gate in a single-iteration loop. No broker code.
    nodes = [n for n in ast.walk(TREE) if isinstance(n, ast.If)
             and isinstance(n.test, ast.Name) and n.test.id == "USE_MARKET_STATUS_FILTER"
             and any(isinstance(c, ast.Name) and c.id == "market_payload" for c in ast.walk(n))]
    assert len(nodes) == 1
    wrapper = ast.parse("def check(trade_setup, pending_setup=None):\n"
                        "    direction = trade_setup['direction']\n"
                        "    loop_start_time = 0\n"
                        "    last_setup_time = None\n"
                        "    for _ in range(1):\n"
                        "        pass\n"
                        "        return True, pending_setup\n"
                        "    return False, pending_setup\n")
    wrapper.body[0].body[3].body[0] = nodes[0]
    ast.fix_missing_locations(wrapper)
    exec(compile(wrapper, str(SOURCE), "exec"), namespace)
    return namespace["check"]

class MarketStatusGateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "market_status.json"
        self.calls = []
        self.state = {"query_ok": True, "order": None, "position": None}
        def meta_run(*a, **kw):
            self.calls.append(kw)
            return self.state
        self.ns = dict(os=os, json=json, datetime=dt.datetime, timezone=dt.timezone,
                       SYMBOL="XAUUSD", MARKET_STATUS_FILE=str(self.path),
                       MARKET_STATUS_MAX_AGE_SECONDS=120,
                       MARKET_STATUS_FILTER_LOG_ONLY=False, USE_MARKET_STATUS_FILTER=True,
                       _market_status_last_file_mtime_ns=None, _market_status_cached_payload=None,
                       _market_status_last_unavailable_signature=None,
                       Fore=types.SimpleNamespace(YELLOW=""), Style=types.SimpleNamespace(RESET_ALL=""),
                       _market_status_log_time=lambda:"test",
                       log_market_status_decision=lambda direction,payload,**kw:(payload["allow_"+direction.lower()],True),
                       Meta=types.SimpleNamespace(run=meta_run), symbol="XAUUSD", lot=0.01, MAGIC=1,
                       _clear_state_log=lambda *a:None, _log_state_once=lambda *a:None,
                       last_setup_time_ref=[None], LOOP_SECONDS=0,
                       time_module=types.SimpleNamespace(perf_counter=lambda:1,sleep=lambda _:None))
        isolated_function("read_market_status", self.ns)
        self.check=entry_gate(self.ns)
    def write(self, **overrides):
        p={"module":"market_status","symbol":"XAUUSD","updated_at":dt.datetime.now(dt.timezone.utc).isoformat(),
           "allow_buy":True,"allow_sell":False}
        p.update(overrides)
        self.path.write_text(json.dumps(p), encoding="utf-8")
        self.ns["_market_status_last_file_mtime_ns"]=None
    def entry(self, direction="BUY"):
        return self.check({"direction":direction,"setup_time":1})[0]
    def test_missing_blocks_buy_and_sell(self):
        self.assertFalse(self.entry())
        self.assertFalse(self.entry("SELL"))
    def test_stale_blocks(self):
        self.write(updated_at=(dt.datetime.now(dt.timezone.utc)-dt.timedelta(seconds=121)).isoformat())
        self.assertFalse(self.entry())
    def test_wrong_symbol_blocks(self):
        self.write(symbol="WRONG")
        self.assertFalse(self.entry())
    def test_malformed_blocks(self):
        self.path.write_text("{", encoding="utf-8")
        self.assertFalse(self.entry())
    def test_wrong_type_blocks(self):
        self.write(allow_buy="true")
        self.assertFalse(self.entry())
    def test_fresh_permission(self):
        self.write()
        self.assertTrue(self.entry())
        self.assertFalse(self.entry("SELL"))
    def test_log_only_keeps_unavailable_and_denied_eligible(self):
        self.ns["MARKET_STATUS_FILTER_LOG_ONLY"]=True
        self.assertTrue(self.entry())
        self.write(allow_buy=False)
        self.assertTrue(self.entry())
    def test_disabled_keeps_unavailable_eligible(self):
        self.ns["USE_MARKET_STATUS_FILTER"]=False
        self.assertTrue(self.entry())
    def test_missing_on_reprice_cancels_and_reconciles(self):
        entered,pending=self.check({"direction":"BUY","setup_time":1,"limit_order_update":True},{"limit_order_ticket":42})
        self.assertFalse(entered)
        self.assertIsNone(pending)
        self.assertEqual([x["pending_action"] for x in self.calls],["cancel","state"])
        self.assertEqual(self.calls[0]["pending_ticket"],42)
    def test_uncertain_cancel_preserves_pending_setup(self):
        self.state={"query_ok":False}
        original={"limit_order_ticket":42}
        entered,pending=self.check({"direction":"BUY","setup_time":1,"limit_order_update":True},original)
        self.assertFalse(entered)
        self.assertEqual(pending,original)
    def test_recovery_after_missing(self):
        self.assertFalse(self.entry())
        self.write()
        self.assertTrue(self.entry())

if __name__ == "__main__":
    unittest.main()
