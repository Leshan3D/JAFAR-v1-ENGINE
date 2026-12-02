"""Local intelligence runs. The dashboard and command-line share a job and report."""
import argparse
import fcntl
import ipaddress
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from flask import Blueprint, Response, jsonify, request, render_template

from research_report import add_sizing, build_report, markdown
from watchlist import WATCHLIST

ROOT = Path(__file__).resolve().parent
UNIVERSE = [cfg["asset"] for cfg in WATCHLIST]


def root_dir(data):
    return Path(data).resolve() / "research_runs"


def read(path, default=None):
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return default


def save(path, obj):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as f:
        json.dump(obj, f)
    os.replace(f.name, path)


def start(data, assets):
    if not isinstance(assets, list) or any(not isinstance(a,str) or a not in UNIVERSE for a in assets):
        raise ValueError("Choose symbols from the engine watchlist.")
    root = root_dir(data)
    root.mkdir(parents=True, exist_ok=True)
    with (root / "active.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("An intelligence run is already in progress.") from None
        job = {"id":uuid4().hex, "status":"running", "assets":list(dict.fromkeys(assets or UNIVERSE)),
               "started_at":datetime.now(timezone.utc).isoformat()}
        directory = root / job["id"]
        directory.mkdir()
        save(directory / "job.json",job)
        save(root / "current.json", job["id"])
        # The inherited descriptor keeps the lock even across a dashboard restart.
        with (directory / "run.log").open("w") as log:
            subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "_worker", str(directory)],
                             pass_fds=(lock.fileno(),), stdin=subprocess.DEVNULL,
                             stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    return job


def status(data):
    root = root_dir(data)
    current = read(root/"current.json")
    if not current:
        return {"status":"idle"}
    job = read(root/current/"job.json")
    if job["status"] == "running":
        with (root/"active.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return job
            job = read(root/current/"job.json")
            if job["status"] == "running":
                job.update(status="failed",error="The worker stopped before completing this run.")
    return job


def worker(directory):
    job = read(directory/"job.json")
    try:
        data = directory.parent.parent
        for name in ("oi_track.json","kronos_track.json"):
            if (data/name).is_file():
                shutil.copyfile(data/name,directory/name)
        env = dict(os.environ, DATA_DIR=str(directory), JAFAR_ONLY=",".join(job["assets"]),
                   TRADING_MODE="off", PYTHONUNBUFFERED="1")
        subprocess.run([sys.executable,str(ROOT/"build_snapshot.py")],cwd=directory,env=env,
                       check=True, timeout=3600)
        signals = read(directory/"signals.json")
        if not signals:
            raise ValueError("Engine produced no signals.")
        report = build_report(signals)
        save(directory/"report.json",report)
        save(directory.parent/"latest.json", job["id"])
        job.update(status="complete")
    except Exception as exc:
        job.update(status="failed",error=f"{exc}. See research_runs/{job['id']}/run.log")
    finally:
        save(directory/"job.json",job)


def current_report(data):
    root = root_dir(data)
    last = read(root/"latest.json")
    if last:
        return read(root/last/"report.json")
    signals = read(Path(data)/"signals.json",[])
    return build_report(signals) if signals else None


def routes(data):
    bp = Blueprint("research",__name__)

    @bp.get("/api/research")
    def state():
        return jsonify(status(data))

    @bp.post("/api/research")
    def begin():
        # This local operator action can launch a costly provider scan.
        host = urlsplit(request.host_url)
        origin = request.headers.get("Origin")
        try:
            local = ipaddress.ip_address(request.remote_addr).is_loopback
        except (ValueError,TypeError):
            local = False
        if (not local or host.hostname not in ("localhost","127.0.0.1","::1")
                or (origin and origin != request.host_url.rstrip("/"))):
            return jsonify(error="Start research runs from the local dashboard."),403
        body = request.get_json(silent=True)
        if not isinstance(body,dict) or "assets" not in body:
            return jsonify(error="Expected a JSON asset selection."),400
        try:
            return jsonify(start(data,body["assets"])),202
        except ValueError as exc:
            return jsonify(error=str(exc)),400
        except RuntimeError as exc:
            return jsonify(error=str(exc)),409

    @bp.get("/research/report")
    def view():
        try:
            report = current_report(data)
        except (OSError, ValueError):
            return "Report temporarily unavailable. Retry after publication.",503
        if report and ("equity" in request.args or "leverage" in request.args):
            try:
                add_sizing(report, float(request.args.get("equity","")), float(request.args.get("leverage","")))
            except (ValueError, OverflowError):
                return "Enter positive finite values for equity and leverage.",400
        if request.args.get("format")=="md":
            if not report:
                return "No report available.",404
            return Response(markdown(report),mimetype="text/markdown",headers={
                "Content-Disposition":'attachment; filename="jafar-intelligence.md"'})
        return render_template("report.html",report=report)
    return bp


if __name__ == "__main__":
    if len(sys.argv)==3 and sys.argv[1]=="_worker":
        worker(Path(sys.argv[2]))
    else:
        parser=argparse.ArgumentParser(description=__doc__)
        parser.add_argument("command",choices=["run","show"])
        parser.add_argument("assets",nargs="*")
        args=parser.parse_args()
        data=os.getenv("DATA_DIR") or ROOT
        if args.command=="run":
            try:
                job=start(data,[s.upper() for s in args.assets])
            except (ValueError,RuntimeError) as exc:
                parser.exit(1,str(exc)+"\n")
            print("Research run "+job["id"],file=sys.stderr)
            path=root_dir(data)/job["id"]
            while (job:=read(path/"job.json"))["status"]=="running":
                if status(data).get("status")=="failed":
                    parser.exit(1,"Research worker stopped. Inspect its run.log.\n")
                time.sleep(1)
            if job["status"]=="failed":
                parser.exit(1,job["error"]+"\n")
            report=read(path/"report.json")
        else:
            report=current_report(data)
        if not report:
            parser.exit(1,"No report yet. Start a research run.\n")
        print(markdown(report),end="")
