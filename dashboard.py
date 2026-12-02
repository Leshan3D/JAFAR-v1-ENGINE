"""
JAFAR INTELLIGENCE — Live Dashboard Server
Flask backend serving real-time data from snapshot JSON files.
Auto-refreshes every 5 minutes via JavaScript polling.

Run: python dashboard_server.py
Then open: http://localhost:5000
"""

from flask import Flask, jsonify, render_template
import json
import os
import glob
from datetime import datetime, timezone

app = Flask(__name__)

# DATA_DIR lets the same code run locally (files next to the script) and in
# the container (snapshots live on the mounted volume).
SNAPSHOT_DIR = os.environ.get("DATA_DIR") or os.path.dirname(os.path.abspath(__file__))

from research_terminal import UNIVERSE, routes

from analyst import routes as analyst_routes

app.register_blueprint(routes(SNAPSHOT_DIR))
app.register_blueprint(analyst_routes(SNAPSHOT_DIR))

ASSET_META = {
    "BTCUSDT":   {"label": "Bitcoin",       "ticker": "BTC",   "color": "#F7931A", "icon": "₿"},
    "ETHUSDT":   {"label": "Ethereum",      "ticker": "ETH",   "color": "#627EEA", "icon": "Ξ"},
    "SOLUSDT":   {"label": "Solana",        "ticker": "SOL",   "color": "#9945FF", "icon": "◎"},
    "GC_F":      {"label": "Gold Futures",  "ticker": "GC=F",  "color": "#C9A84C", "icon": "Au"},
    "ZECUSDT":   {"label": "Zcash",         "ticker": "ZEC",   "color": "#F4B31D", "icon": "Z"},
    "BZ_F":      {"label": "Brent Crude Oil", "ticker": "BZ=F",  "color": "#6B6B6B", "icon": "🛢"},
    "NVDA":      {"label": "NVIDIA",        "ticker": "NVDA",  "color": "#76B900", "icon": "N"},
    "META":      {"label": "Meta Platforms","ticker": "META",  "color": "#0081FB", "icon": "M"},
    "AMD":       {"label": "AMD",           "ticker": "AMD",   "color": "#ED1C24", "icon": "A"},
    "DX_Y_NYB":  {"label": "US Dollar Index","ticker": "DXY",  "color": "#1A6BB5", "icon": "$"},
}


def load_snapshot(asset_key):
    fname = os.path.join(SNAPSHOT_DIR, f"snapshot_{asset_key}.json")
    if not os.path.exists(fname):
        return None
    with open(fname) as f:
        return json.load(f)


def load_summary():
    fname = os.path.join(SNAPSHOT_DIR, "snapshot_summary.json")
    if not os.path.exists(fname):
        return []
    with open(fname) as f:
        return json.load(f)


@app.route("/")
def index():
    artwork = next((f"terminal-art.{ext}" for ext in ("png", "jpg", "jpeg", "webp")
                    if os.path.isfile(os.path.join(app.static_folder, f"terminal-art.{ext}"))), None)
    return render_template("terminal.html", artwork=artwork, universe=UNIVERSE)


@app.route("/api/summary")
def api_summary():
    summary = load_summary()
    # Enrich with asset meta
    enriched = []
    for s in summary:
        asset_key = s.get("asset","").replace("=","_").replace("-","_").replace(".","_")
        meta = ASSET_META.get(asset_key, {})
        s["brand_color"] = meta.get("color", "#C9A84C")
        s["brand_icon"]  = meta.get("icon",  "•")
        s["brand_label"] = meta.get("label", s.get("label", asset_key))
        s["ticker"]      = meta.get("ticker", s.get("asset",""))
        enriched.append(s)
    return jsonify(enriched)


@app.route("/api/asset/<asset_key>")
def api_asset(asset_key):
    snap = load_snapshot(asset_key)
    if not snap:
        return jsonify({"error": f"No snapshot found for {asset_key}"}), 404
    meta = ASSET_META.get(asset_key, {})
    snap["brand_color"] = meta.get("color", "#C9A84C")
    snap["brand_icon"]  = meta.get("icon",  "•")
    return jsonify(snap)


@app.route("/api/assets")
def api_assets():
    assets = []
    signals = {s.get("asset"): s for s in _load_json_file("signals.json", [])}
    keys = dict.fromkeys(ASSET_META)
    for filename in sorted(glob.glob(os.path.join(SNAPSHOT_DIR, "snapshot_*.json"))):
        key = os.path.basename(filename)[9:-5]
        if key != "summary":
            keys[key] = None
    for key in keys:
        snap = load_snapshot(key)
        if snap:
            meta = ASSET_META.get(key, {"label": snap.get("label", key), "ticker": snap.get("asset", key),
                                        "icon": "◆", "color": "#c9a84c"})
            # Get last 60 close prices for sparkline
            price_data = snap.get("price_data", [])
            closes = [p["close"] for p in price_data[-60:] if "close" in p]
            assets.append({
                "key":             key,
                "asset":           snap.get("asset"),
                "label":           meta["label"],
                "ticker":          meta["ticker"],
                "icon":            meta["icon"],
                "brand_color":     meta["color"],
                "current_price":   snap.get("current_price"),
                "overall_sentiment": snap.get("overall_sentiment","UNKNOWN"),
                "sentiment_counts":  snap.get("sentiment_counts",{}),
                "avg_confidence":    snap.get("avg_confidence"),
                "fear_greed":        snap.get("fear_greed"),
                "polymarket_signals":snap.get("polymarket_signals"),
                "macro_context":     snap.get("macro_context"),
                "news_headlines":    snap.get("news_headlines",[])[:8],
                "news_sources_hit":  snap.get("news_sources_hit",[]),
                "news_sentiment":    snap.get("news_sentiment",[])[:8],
                "candle_count":      len(price_data),
                "closes":            closes,
                "bars": [{k: bar.get(k) for k in ("timestamps", "open", "high", "low", "close")}
                         for bar in price_data[-60:]],
                "signal": signals.get(snap.get("asset"), {}),
                "headline_count": len(snap.get("news_headlines") or []),
                "snapshot_time":     snap.get("snapshot_time",""),
                # Freshness: the dashboard's 5-min auto-refresh only re-reads
                # these JSON files, so it can display hours-old data while
                # looking live. Surface the real age so that's visible.
                "data_as_of":        snap.get("data_as_of"),
                "age_seconds":       snap.get("age_seconds"),
                "is_stale":          snap.get("is_stale"),
                "stale_after_seconds": snap.get("stale_after_seconds"),
                "candle_interval":   snap.get("candle_interval"),
                "news_scope":        snap.get("news_scope"),
                "news_scope_note":   snap.get("news_scope_note"),
                "errors":            snap.get("errors",[]),
            })
    return jsonify(assets)


@app.route("/api/fng")
def api_fng():
    # Pull from any crypto snapshot
    snap = load_snapshot("BTCUSDT")
    if snap and snap.get("fear_greed"):
        return jsonify(snap["fear_greed"])
    return jsonify({"value": None, "classification": "Unknown"})


# ── trade proposals (human-in-the-loop execution) ──────────

def _load_json_file(name, default):
    fname = os.path.join(SNAPSHOT_DIR, name)
    if not os.path.exists(fname):
        return default
    try:
        with open(fname) as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return default


@app.route("/api/proposals")
def api_proposals():
    pend = _load_json_file("pending_orders.json", [])
    log = _load_json_file("trade_log.json", [])
    pend = sorted(pend, key=lambda p: p.get("created_at", ""), reverse=True)
    return jsonify({
        "pending": [p for p in pend if p.get("status") == "pending"],
        "recent": pend[:20],
        "open_positions": [t for t in log
                           if t.get("status") == "filled" and not t.get("closed_at")],
        "log_recent": log[-10:],
    })


@app.route("/api/orders/<order_id>/approve", methods=["POST"])
def api_approve(order_id):
    import trader
    return jsonify(trader.approve(order_id, via="dashboard"))


@app.route("/api/orders/<order_id>/reject", methods=["POST"])
def api_reject(order_id):
    import trader
    return jsonify(trader.reject(order_id, via="dashboard"))


@app.route("/api/trader/status")
def api_trader_status():
    import trader
    return jsonify({
        "mode": trader.mode(),
        "base_url": trader._base_url(),
        "kill_switch": trader.kill_switch_on(),
        "equity": trader.account_equity(),
        "tradable": sorted(trader.TRADABLE),
    })


if __name__ == "__main__":
    print("="*60)
    print("  JAFAR INTELLIGENCE — Dashboard Server")
    print("="*60)
    print(f"  Looking for snapshots in: {SNAPSHOT_DIR}")
    print(f"  Open browser at: http://localhost:5000")
    print(f"  Auto-refreshes every 5 minutes")
    print(f"  Press Ctrl+C to stop")
    print("="*60)
    # PORT: Railway (and friends) inject the port the service must bind.
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=False)