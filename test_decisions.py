import os
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import pandas as pd

import replay
import revisions
import signals
import trader


class Decisions(TestCase):
    def setUp(self):
        self.directory = self.enterContext(TemporaryDirectory())
        self.root = Path(self.directory)
        for name, value in (("DATA_DIR", self.directory), ("PENDING_FILE", str(self.root / "pending_orders.json")),
                            ("LOG_FILE", str(self.root / "trade_log.json"))):
            self.enterContext(patch.object(trader, name, value))
        self.enterContext(patch.dict(os.environ, {"TRADING_MODE": "paper", "TRADE_QUALITY_STRICT": "1"}))
        self.enterContext(patch.object(trader, "_confirm"))
        self.now = datetime.now(timezone.utc) - timedelta(minutes=1)

    def snapshot(self, stamp, price=174):
        bars = [dict(close=price-74+i, high=price-73+i, low=price-75+i) for i in range(75)]
        return dict(asset="BTCUSDT", asset_type="crypto", current_price=price, price_data=bars,
                    data_as_of=stamp.isoformat(), candle_interval="1h", fear_greed={"value": 10},
                    news_headlines=["headline"]*8, news_fetched_at=stamp.isoformat(),
                    avg_confidence=0.95, news_scope="asset_specific", sentiment_counts={"positive": 8},
                    input_sources={"price": {"source": "fixture", "received_at": stamp.isoformat()}},
                    derivatives={"funding_rate_annualized_pct": 10})

    def publish(self, action=None, stamp=None, price=174):
        stamp = stamp or self.now
        snap = self.snapshot(stamp, price)
        sig = signals.evaluate_snapshot(snap, now=stamp)
        if action:
            sig.update(action=action, levels=signals.build_levels(action, price, 1, "crypto"))
        with patch.object(revisions, "utc_now", return_value=stamp.isoformat()):
            revisions.publish(self.root, [snap], [sig])

    def plan(self):
        return trader.plan(notify=False)["planned"]

    def test_invalidate(self):
        self.publish("BUY")
        self.assertEqual(self.plan(), 1)
        prop = trader.load_pending()[0]
        self.publish("HOLD")
        self.assertEqual(trader.load_pending()[0]["status"], "expired")
        self.assertFalse(trader.approve(prop["id"], "telegram")["ok"])

    def test_approval_checks_latest(self):
        self.publish("BUY")
        self.plan()
        order = trader.load_pending()[0]["id"]
        trader._save(str(self.root / "signals.json"), [])
        self.assertFalse(trader.approve(order)["ok"])
        self.assertEqual(trader.load_log(), [])

    def test_legacy(self):
        trader._save(trader.PENDING_FILE, [dict(id="legacy", symbol="BTCUSDT", status="pending",
                                                expires_at=(self.now+timedelta(hours=1)).isoformat())])
        self.publish("BUY")
        self.assertIn("Legacy", trader.load_pending()[0]["reason"])

    def test_reduce(self):
        self.publish("REDUCE")
        self.assertEqual(self.plan(), 0)
        lot = dict(symbol="BTCUSDT", mode="paper", qty=0.3, side="SELL", status="filled")
        trader._save(trader.LOG_FILE, [lot])
        self.assertEqual(self.plan(), 0)
        lot["side"] = "BUY"
        trader._save(trader.LOG_FILE, [lot])
        self.assertEqual(self.plan(), 1)
        p = trader.load_pending()[0]
        self.assertEqual((p["intent"], p["qty"]), ("TRIM_LONG", 0.15))
        lot["qty"] = 0.07
        trader._save(trader.LOG_FILE, [lot])
        self.assertTrue(trader.approve(p["id"])["ok"])
        self.assertEqual(trader.position_quantity("BTCUSDT"), 0)
        self.assertEqual(trader.load_log()[-1]["qty"], 0.07)

    def test_reduce_only_payload(self):
        prop = dict(symbol="BTCUSDT", qty=0.0179, intent="TRIM_LONG")
        with patch.object(trader, "symbol_filters", return_value={"step": 0.001, "qty_prec": 3}), patch.object(trader, "_signed", return_value={}) as api:
            trader._execute_real(prop)
        api.assert_called_once_with("POST", "/fapi/v1/order", {
            "symbol": "BTCUSDT", "side": "SELL", "reduceOnly": "true", "quantity": "0.017",
            "type": "MARKET", "newOrderRespType": "RESULT"})

    def test_parallel_approvals(self):
        self.publish("SELL")
        self.plan()
        p = trader.load_pending()[0]
        self.assertEqual(p["intent"], "OPEN_SHORT")
        with ThreadPoolExecutor(2) as pool:
            result = list(pool.map(lambda _: trader.approve(p["id"]), range(2)))
        self.assertEqual(sum(r["ok"] for r in result), 1)

    def test_kronos(self):
        snap = self.snapshot(self.now)
        snap["kronos_forecast"] = {"z": -2.4, "score": -98}
        rules = signals.evaluate_snapshot(snap, variant="rules", now=self.now)
        gated = signals.evaluate_snapshot(snap, variant="kronos", now=self.now)
        self.assertEqual((rules["action"], gated["action"]), ("STRONG_BUY", "BUY"))
        self.assertLess(gated["position_size_frac"], rules["position_size_frac"])

    def test_light(self):
        import run_service as service
        self.publish("BUY")
        self.plan()
        p = trader.load_pending()[0]
        snap = self.snapshot(self.now)
        trader._save(str(self.root / "snapshot_BTCUSDT.json"), snap)
        cfg = dict(asset="BTCUSDT", asset_type="crypto", candle_limit=75, candle_interval="1h")
        feeds = Mock()
        feeds.fetch_binance_ohlcv.return_value = pd.DataFrame(snap["price_data"]).assign(
            timestamps=self.now.isoformat(), open=174, volume=1, amount=174)
        feeds.fetch_binance_futures_context.return_value = None
        with patch.dict(sys.modules, {"build_snapshot": SimpleNamespace(WATCHLIST=[cfg]), "fetch_price": feeds}), \
             patch.dict(os.environ, {"KRONOS_ON_LIGHT": "0"}), patch.object(service, "DATA_DIR", self.directory), \
             patch.object(service, "set_state"), patch.object(service, "plan_trades") as planner:
            service.do_light()
        planner.assert_called_once()
        self.assertFalse(trader.approve(p["id"])["ok"])

    def test_replay(self):
        start = self.now - timedelta(days=3)
        for i in range(6):
            self.publish(stamp=start+timedelta(minutes=5*i), price=174+i*0.5)
        args = SimpleNamespace(asset="BTCUSDT", archive=self.root/"revisions.sqlite3",
                               start=start.isoformat(), end=(start+timedelta(minutes=24)).isoformat(),
                               fee_bps=5, slippage_bps=2, delay_seconds=60, trim_fraction=0.5)
        result = replay.run(args)
        self.assertEqual(result["observations"], 5)
        rules = result["variants"]["rules"]
        self.assertEqual(rules["trade_count_fills"], 2)
        self.assertGreater(rules["fees_pct_initial"], 0)
        self.assertGreater(rules["net_funding_pct_initial"], 0)
        self.assertEqual(rules, result["variants"]["kronos"])
        args.delay_seconds = 1800
        self.assertEqual(replay.run(args)["variants"]["rules"]["trade_count_fills"], 0)
