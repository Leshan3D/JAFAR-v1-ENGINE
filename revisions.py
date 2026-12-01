"""Archive the evidence available at publication and serialize proposal decisions."""
import fcntl
import gzip
import hashlib
import json
import os
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path


def utc_now():
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def decision_lock(directory):
    with open(Path(directory) / ".decisions.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


@lru_cache
def evaluator_hash():
    return hashlib.sha256(Path(__file__).with_name("signals.py").read_bytes()).hexdigest()


def publish(directory, snapshots, signals):
    import signals as engine
    import trader

    directory = Path(directory)
    with decision_lock(directory):
        with closing(sqlite3.connect(directory / "revisions.sqlite3")) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS revisions (
                       id INTEGER PRIMARY KEY, available_at TEXT, asset TEXT,
                       evaluator TEXT, config TEXT, payload BLOB)""")
            db.execute("CREATE INDEX IF NOT EXISTS by_time ON revisions(asset,available_at)")
            config = json.dumps({k: getattr(engine, k) for k in (
                "WEIGHTS", "KRONOS_GATE", "KRONOS_GATE_THRESH", "KRONOS_GATE_MIN_Z", "KRONOS_SIZE_FLOOR")})
            available = utc_now()
            for snap, signal in zip(snapshots, signals, strict=True):
                forecast = snap.get("kronos_forecast")
                if forecast:
                    snap.setdefault("input_sources", {})["kronos_forecast"] = {
                        "source": forecast.get("model", "Kronos"), "received_at": forecast.get("generated_at"),
                        "market_time": forecast.get("as_of")}
                data = gzip.compress(json.dumps({"snapshot": snap, "signal": signal}, default=str).encode())
                row = db.execute("INSERT INTO revisions VALUES(NULL,?,?,?,?,?)",
                                 (available, snap["asset"], evaluator_hash(), config, data))
                signal["revision"] = row.lastrowid
        tmp = directory / "signals.json.tmp"
        tmp.write_text(json.dumps(signals, default=str))
        os.replace(tmp, directory / "signals.json")
        trader.revalidate(directory, signals)
