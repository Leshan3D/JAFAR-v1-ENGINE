"""Compare completed market observations around a single timestamp or release date."""
import csv
import math
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

import requests

from research_terminal import UNIVERSE, read

FRED = {"DGS2", "DGS10", "SP500"}
SYMBOLS = sorted(set(UNIVERSE) | FRED | {"SPY", "QQQ", "CL=F"})
UTC = timezone.utc


def stamp(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def compare(points, event, source, unit, interval, url=None, captured=None):
    """points carry bar start, end and value. Daily points carry a session date."""
    today = datetime.now(UTC)
    if captured:
        today = min(today, captured)
    daily = interval == "1d"
    target = event.date() if daily and isinstance(event, datetime) else event
    cutoff = today.date() if daily else today
    completed = sorted((start, end, float(value)) for start, end, value in points
                       if value is not None and math.isfinite(float(value)) and
                       (end < cutoff if daily else end <= cutoff))
    before = [row for row in completed if (row[1] < target if daily else row[1] <= target)]
    after = [row for row in completed if (row[0] > target if daily else row[0] >= target)]
    if not before or not after:
        return None
    pre, post = before[-1], after[0]
    if target - pre[1] > timedelta(days=6) or post[0] - target > timedelta(days=6):
        return None
    delta = post[2] - pre[2]
    change = delta * 100 if unit == "yield %" else (100 * delta / pre[2] if pre[2] > 0 else None)
    result = {"source":source, "interval":interval, "unit":unit, "before":pre[2], "after":post[2],
              "before_end":pre[1].isoformat(), "after_end":post[1].isoformat(),
              "change":round(change, 4) if change is not None else None,
              "change_unit":"bp" if unit == "yield %" else "%", "url":url}
    same_day = [row for row in completed if daily and row[0] == target]
    if same_day:
        result["event_date_close"] = same_day[-1][2]
    return result


def snapshot_window(data, symbol, event, snapshot_dir=None):
    filename = "snapshot_"+re.sub(r"[=/.-]", "_", symbol)+".json"
    snapshot = read(Path(snapshot_dir or data)/filename, {})
    interval = snapshot.get("candle_interval")
    if interval not in ("1h", "1d") or (interval == "1h" and not isinstance(event, datetime)):
        return None
    points = []
    for bar in snapshot.get("price_data", []):
        try:
            start = stamp(bar["timestamps"])
            if interval == "1d":
                start = end = start.date()
            else:
                start = start.replace(tzinfo=start.tzinfo or UTC).astimezone(UTC)
                end = start + timedelta(hours=1)
            points.append((start, end, float(bar["close"])))
        except (TypeError, KeyError, ValueError):
            continue
    captured = snapshot.get("input_sources", {}).get("price", {}).get("received_at") or snapshot.get("snapshot_time")
    if captured:
        captured = stamp(captured)
        captured = captured.replace(tzinfo=captured.tzinfo or UTC)
    if interval == "1d" and isinstance(event, datetime) and not symbol.endswith("USDT"):
        event = event.astimezone(ZoneInfo("America/New_York"))
    return compare(points, event, "JAFAR • "+filename, "price", interval, captured=captured)


def historical_window(symbol, event):
    timed = isinstance(event, datetime)
    day = event.date() if timed else event
    start, end = day-timedelta(days=8), day+timedelta(days=9)
    if symbol in FRED:
        response = requests.get("https://fred.stlouisfed.org/graph/fredgraph.csv",
                                params={"id":symbol,"cosd":start,"coed":end}, timeout=12)
        response.raise_for_status()
        points = [(date.fromisoformat(day), date.fromisoformat(day), value)
                  for day, value in list(csv.reader(response.text.splitlines()))[1:] if value not in ("", ".")]
        return compare(points, event.astimezone(ZoneInfo("America/New_York")) if timed else event, "FRED • "+symbol, "price" if symbol=="SP500" else "yield %",
                       "1d", response.url)

    def unix(d):
        return int(datetime.combine(d, datetime.min.time(), UTC).timestamp())

    if symbol.endswith("USDT"):
        interval = "1h" if timed else "1d"
        response = requests.get("https://api.binance.com/api/v3/klines", params={
            "symbol":symbol,"interval":interval,"startTime":unix(start)*1000,
            "endTime":unix(end)*1000,"limit":500}, timeout=12)
        response.raise_for_status()
        points = []
        for bar in response.json():
            begin = datetime.fromtimestamp(bar[0]/1000, UTC)
            finish = datetime.fromtimestamp((bar[6]+1)/1000, UTC)
            if not timed:
                begin = finish = begin.date()
            points.append((begin, finish, bar[4]))
        return compare(points, event, "Binance spot • "+symbol, "price", interval, response.url)

    recent = (datetime.now(UTC).date() - day).days
    intervals = ["5m", "1d"] if timed and recent < 50 else ["1d"]
    for interval in intervals:
        response = requests.get("https://query1.finance.yahoo.com/v8/finance/chart/"+quote(symbol, safe=""),
                                params={"period1":unix(start), "period2":unix(end), "interval":interval},
                                headers={"User-Agent":"Mozilla/5.0"}, timeout=12)
        if interval != "1d" and response.status_code in (400, 422):
            continue
        response.raise_for_status()
        record = response.json()["chart"]["result"][0]
        zone = ZoneInfo(record["meta"]["exchangeTimezoneName"])
        points = []
        for ts, close in zip(record.get("timestamp", []), record["indicators"]["quote"][0].get("close", [])):
            begin = datetime.fromtimestamp(ts, UTC)
            if interval == "1d":
                begin = finish = begin.astimezone(zone).date()
            else:
                finish = begin + timedelta(minutes=5)
            points.append((begin, finish, close))
        result = compare(points, event.astimezone(zone) if timed else event, "Yahoo Finance • "+symbol, "price", interval, response.url)
        if result:
            return result
    return None


def window(data, when, symbols, snapshot_dir=None):
    if not 1 <= len(symbols) <= 4 or any(s not in SYMBOLS for s in symbols):
        raise ValueError("Choose one to four supported symbols.")
    if re.fullmatch(r"\d{4}-\d\d-\d\d", when):
        event = date.fromisoformat(when)
    else:
        event = stamp(when)
        if event.tzinfo is None:
            raise ValueError("Supply an event time with a UTC offset, or a date only.")
        event = event.astimezone(UTC)
    day = event.date() if isinstance(event, datetime) else event
    if not date(1970, 1, 1) <= day <= datetime.now(UTC).date():
        raise ValueError("Choose a historical event date.")
    rows = []
    for symbol in dict.fromkeys(symbols):
        try:
            result = snapshot_window(data, symbol, event, snapshot_dir) or historical_window(symbol, event)
            row = result or {"error":"Completed observations do not bracket this event yet."}
        except (requests.RequestException, ValueError, KeyError, TypeError, IndexError, OSError):
            row = {"error":"Historical observations unavailable for this series."}
        rows.append({"symbol":symbol, **row})
    return {"event": when, "rows":rows}
