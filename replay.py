"""Compare three strategies against an identical held-out stream of archived observations."""
import argparse
import gzip
import json
import math
import os
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from revisions import evaluator_hash
from signals import evaluate_snapshot
from trader import assess_quality, intent_for, size_multiplier


def instant(value):
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


@dataclass
class Account:
    cash: float = 1.0
    qty: float = 0.0
    peak: float = 1.0
    drawdown: float = 0.0
    fees: float = 0.0
    slippage: float = 0.0
    funding: float = 0.0
    fills: int = 0
    pending: tuple | None = None
    stop: float | None = None
    target: float | None = None

    def fill(self, delta, price, args):
        if abs(delta) < 1e-12:
            return
        fill_price = price * (1 + math.copysign(args.slippage_bps / 10000, delta))
        fee = abs(delta * fill_price) * args.fee_bps / 10000
        self.fees += fee
        self.slippage += abs(delta * (fill_price - price))
        self.cash -= delta * fill_price + fee
        self.qty += delta
        self.fills += 1

    def mark(self, price):
        equity = self.cash + self.qty * price
        self.peak = max(self.peak, equity)
        self.drawdown = max(self.drawdown, 1 - equity / self.peak)

    def observe(self, sig, now, received, price, args):
        stopped = (self.qty > 0 and (price <= self.stop or price >= self.target)
                   or self.qty < 0 and (price >= self.stop or price <= self.target))
        if stopped:
            self.fill(-self.qty, price, args)
            self.pending = None
        quality = assess_quality(sig)
        intent = intent_for(sig["action"]) if quality["ok"] and sig.get("is_stale") is False else None
        if self.pending:
            created, prior, fraction = self.pending
            if not intent or prior["action"] != sig["action"]:
                self.pending = None
            elif received > created and (received - created).total_seconds() >= args.delay_seconds:
                if intent == "TRIM_LONG":
                    self.fill(-max(self.qty, 0) * args.trim_fraction, price, args)
                elif self.qty == 0:
                    sign = 1 if intent == "OPEN_LONG" else -1
                    self.fill(sign * max(0, self.cash) * fraction / price, price, args)
                    self.stop = prior["levels"]["stop_loss"]
                    self.target = prior["levels"]["take_profit_1"]
                self.pending = None
        can_act = (self.qty > 0 if intent == "TRIM_LONG" else self.qty == 0)
        if self.pending is None and intent and can_act:
            fraction = (sig.get("position_size_frac") or 0) * size_multiplier(quality)
            self.pending = (now, sig, fraction)
        self.mark(price)


def run(args):
    start, end = instant(args.start), instant(args.end)
    if end <= start:
        raise ValueError("end must be later than start")
    accounts = {name: Account() for name in ("momentum", "rules", "kronos")}
    previous = None
    rate = 0.0
    observations = forecasts = missing_funding = 0
    uri = Path(args.archive).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        rows = db.execute("""SELECT available_at, payload FROM revisions
                          WHERE asset=? AND available_at>=? AND available_at<?
                          ORDER BY available_at,id""", (args.asset.upper(), start.isoformat(), end.isoformat()))
        for stamp, payload in rows:
            now = instant(stamp)
            snap = json.loads(gzip.decompress(payload))["snapshot"]
            if snap.get("asset_type") != "crypto":
                raise ValueError("Choose a crypto instrument for perpetual futures replay")
            price = snap.get("current_price")
            observed = (snap.get("input_sources", {}).get("price") or {}).get("received_at")
            if not price or price <= 0 or not observed or not snap.get("price_data"):
                continue
            received = instant(observed)
            if received > now or (previous and received <= previous[2]):
                continue
            observations += 1
            forecasts += int((snap.get("kronos_forecast") or {}).get("score") is not None)
            for variant, account in accounts.items():
                if previous:
                    years = (now - previous[0]).total_seconds() / (365 * 86400)
                    charge = account.qty * previous[1] * rate * years
                    account.cash -= charge
                    account.funding += charge
                sig = evaluate_snapshot(snap, variant=variant, now=now)
                account.observe(sig, now, received, price, args)
            previous = (now, price, received)
            annual = (snap.get("derivatives") or {}).get("funding_rate_annualized_pct")
            missing_funding += int(annual is None)
            rate = float(annual or 0) / 100
    if observations < 2:
        raise ValueError("Need at least two distinct archived price observations in the selected period")
    result = {}
    for variant, account in accounts.items():
        account.fill(-account.qty, previous[1], args)
        account.mark(previous[1])
        result[variant] = dict(net_return_pct=(account.cash-1)*100, max_drawdown_pct=account.drawdown*100,
                               trade_count_fills=account.fills, fees_pct_initial=100*account.fees,
                               slippage_pct_initial=100*account.slippage, net_funding_pct_initial=100*account.funding)
    return dict(asset=args.asset, start=start.isoformat(), end=end.isoformat(), observations=observations,
                with_kronos=forecasts, missing_funding=missing_funding, variants=result,
                evaluator=evaluator_hash(), fee_bps=args.fee_bps, slippage_bps=args.slippage_bps,
                delay_seconds=args.delay_seconds, trim_fraction=args.trim_fraction)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", default=str(Path(os.getenv("DATA_DIR", ".")) / "revisions.sqlite3"))
    parser.add_argument("--asset", default="BTCUSDT")
    parser.add_argument("--start", required=True, help="held-out start, UTC inclusive")
    parser.add_argument("--end", required=True, help="UTC exclusive")
    parser.add_argument("--fee-bps", type=float, default=5)
    parser.add_argument("--slippage-bps", type=float, default=2)
    parser.add_argument("--delay-seconds", type=float, default=60)
    parser.add_argument("--trim-fraction", type=float, default=0.5)
    args = parser.parse_args()
    if not all(math.isfinite(x) and x >= 0 for x in (args.fee_bps, args.slippage_bps, args.delay_seconds)):
        parser.error("Costs and delay must be finite and nonnegative")
    if not 0 < args.trim_fraction <= 1:
        parser.error("trim fraction must be in (0,1]")
    try:
        print(json.dumps(run(args), indent=2))
    except (ValueError, sqlite3.Error) as exc:
        parser.exit(2, f"Replay unavailable: {exc}\n")


if __name__ == "__main__":
    main()
