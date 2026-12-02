# JAFAR Engine

JAFAR Engine analyzes market data, generates trade signals, and submits crypto trade proposals for human approval. Its name was inspired by BlackRock’s Aladdin.

## Overview

JAFAR Engine ingests multi-source market data, computes factor-based signals, applies a Kronos forecast layer as a gate/size modifier, surfaces candidates via discovery, tracks momentum fades, and turns actionable crypto signals into human-approved trade proposals. Runs as a long-lived service (hourly full runs, 15-min light refreshes), exposes a Flask dashboard, and integrates with Telegram for alerts/commands.

## Pull requests

Start each feature branch from the latest `main` and open its pull request against `main`. Once merged, the change becomes part of the default version of JAFAR Engine.

## Architecture

- **Data layer** (`build_snapshot.py`): builds per-asset snapshots from yfinance/market data, writes `snapshot_<ASSET>.json`, `snapshot_summary.json`, `signals.json`.
- **Signals** (`signals.py`): composite scoring, action (BUY/ACCUMULATE/SELL/REDUCE/HOLD), entry/SL/TP levels, sizing. Kronos is gate-only by default (`KRONOS_FACTOR_WEIGHT=0`) — used as a gate/size modifier (never forces auto-trades).
- **Kronos** (`kronos_layer.py`, `kronos_src/`): subprocess forecast layer in isolated venv; auto-runs on full builds and light refreshes; logs to `kronos_track.json`, outputs `forecasts.json` and per-snapshot `kronos_forecast`.
- **Trader** (`trader.py`): human-in-the-loop execution for crypto only. Creates pending proposals; approvals via dashboard (`/api/proposals`, approve/reject) or Telegram inline buttons. Modes: `paper` (default), `testnet`, `live` (requires confirmation). Whitelist enforced (BTCUSDT/ETHUSDT/SOLUSDT/ZECUSDT).
- **Service** (`run_service.py`): long-lived loop — full pipeline hourly, light price refresh every 15 min, alerts, Telegram bot thread. Persists `service_state.json`, `pending_orders.json`, `trade_log.json` (gitignored).
- **Discovery** (`discover.py`): MEXC USDT-M top gainers/losers (24h), cached in `discovery.json`.
- **Fade Tracker** (`fade_tracker.py`): tracks when top gainers lose momentum (peak >= 20% with >=15pt giveback/rollover), persists `fade_track.json`, emits per-symbol Telegram alerts with cooldowns.
- **Dashboard** (`dashboard/app.py`): Flask UI on `:5000` (signals, proposals, state).
- **Telegram** (`telegram_bot.py`, `alerts.py`): commands (`/status`, `/signals`, `/signal <A>`, `/price <A>`, `/news <A>`, `/discover`, `/fades`, `/positions`, `/run`, `/calendar`) and alerts with per-key cooldowns.
- **Alerts** (`alerts.py`): Telegram delivery with recipient adoption (`/start`) and cooldown state in `alert_state.json`.

## Quick Start

### Prereqs
- Python 3.14 (system). Do not use the repo’s `.venv/` (may be stale or from another OS).
- Packages: flask, pandas, numpy, yfinance, torch (preinstalled in environment). Kronos uses its own isolated venv at `~/.venvs/trading-kronos/` (pinned pandas 2.2.2).

### Commands
```bash
cd JAFAR-v1-ENGINE

# Full data layer run (auto-runs Kronos at end)
python3 build_snapshot.py

# Intelligence brief (HTML)
python3 "generate brief.py"

# Print entry/exit signals from existing snapshots
python3 signals.py

# Start Flask dashboard (:5000)
bash start_dashboard.sh

# Expose public tunnel (Cloudflare quick tunnel)
bash share_dashboard.sh  # prints https://*.trycloudflare.com

# Long-lived service (Railway/Docker style)
python3 run_service.py

# Trader CLI
python3 trader.py status
python3 trader.py plan
python3 trader.py list
python3 trader.py approve <id>
python3 trader.py reject <id>

# Discovery/Fades
python3 discover.py
python3 fade_tracker.py scan
python3 fade_tracker.py update
```

## Configuration

Primary config via `.env` (see `.env.example`). Key knobs:
- `KRONOS_ENABLED` (default 1), `KRONOS_FACTOR_WEIGHT` (default 0 = gate-only), `KRONOS_PRED_LEN`, `KRONOS_GATE`, `KRONOS_GATE_THRESH`, `KRONOS_SIZE_FLOOR`, `KRONOS_PRED_LEN_BY_ASSET`
- `TRADING_MODE` (`paper`|`testnet`|`live`|`off`), `TRADE_SYMBOLS`, `TRADE_MAX_NOTIONAL`, `TRADE_MAX_POSITIONS`, `TRADE_DAILY_LOSS_LIMIT`, `TRADE_APPROVAL_TTL_S`, `TRADE_LIVE_CONFIRM`
- `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` (optional; adopt via `/start`)
- `FADE_PEAK_THRESHOLD` (20.0), `FADE_GIVEBACK_MIN` (15.0), `FADE_MAX_AGE_H` (48.0)
- `KILL_SWITCH` path to halt execution

## Data & State

Runtime JSON files (gitignored): `snapshot_*.json`, `snapshot_summary.json`, `signals.json`, `discovery.json`, `fade_track.json`, `forecasts.json`, `kronos_track.json`, `pending_orders.json`, `trade_log.json`, `service_state.json`, `alert_state.json`. Regenerated at runtime — do not commit.

Outputs: `intelligence_brief_*.html`, logs in `service.log`.

## Safety & Notes

- **Local venv**: `.venv/` is not used — run with the system Python pinned in the wrappers.
- **Human-in-the-loop**: Engine never auto-fires trades; crypto proposals require explicit approval (dashboard/Telegram).
- **Whitelist**: Only BTCUSDT/ETHUSDT/SOLUSDT/ZECUSDT tradable. Equities/commodities (GC=F/BZ=F/DX-Y.NYB/META/NVDA/AMD) remain advisory.
- **Kill switch**: Presence of `KILL_SWITCH` file halts everything.
- **Ephemeral analysis**: `candidate.py` writes to `candidate_runs/` (scratch) and does not touch live snapshots.
- **Kronos isolation**: Runs as subprocess in its own venv (pandas version split) — do not import `model` from main interpreter.

## Links

- Repo: https://github.com/Leshan3D/JAFAR-v1-ENGINE
- Service: long-polling Telegram bot; dashboard on `0.0.0.0:5000`.

## Proposal validation and historical replay

Full and light refreshes archive the observed inputs, provenance, decision,
scoring configuration and evaluator hash in `revisions.sqlite3` in the service
data directory. Preserve this directory between deployments. Each proposal
references its originating revision. Publication and approval use a shared
Linux file lock. A changed action or ineligible signal expires the proposal.
Old pending proposals without a revision expire during upgrade.

`REDUCE` trims an existing long. Set `TRADE_TRIM_FRACTION` (default 0.5).
Approval caps the order at remaining holdings and uses a Binance one-way
reduce-only order. A flat or short account skips the trim.
`SELL` and `STRONG_SELL` can propose a separate `OPEN_SHORT` operation.

Replay an archived asset over a held-out UTC interval:

```sh
python3 replay.py --asset BTCUSDT --start 2026-11-01 --end 2026-12-01 \
  --fee-bps 5 --slippage-bps 2 --delay-seconds 60
python3 -m unittest -v test_decisions
```

Choose dates covered by your archive. Replay compares momentum, weighted rules,
and rules with the Kronos gate using the current evaluator. Each starts flat
with one unit of capital and at most one unlevered position. Fills use the first
newly observed snapshot price after the delay while the signal remains valid.
Stops and TP1 are checked at observations. Every fill incurs fees and adverse
slippage, including the terminal close. Funding uses the previous annualized
rate prorated over time. Missing rates contribute zero and are counted in the
report. This simulation approximates fills between refreshes and approval timing.

### Run intelligence locally

Open the dashboard on localhost, choose a scope in **Intelligence terminal**, and select **Run engine**.
Expand an asset to inspect its factor contributions and Kronos forecast. **Export Markdown** downloads
the same tables for Obsidian. Before your first research run the terminal can display existing saved signals.
Each manual run uses its own directory under `DATA_DIR/research_runs` and writes a local log.
Research runs do not create orders or overwrite the service snapshots.

From a shell, use the same research runner and optionally redirect its Markdown to your vault:

```sh
python3 research_terminal.py run BTCUSDT GC=F BZ=F > intelligence.md
python3 research_terminal.py show
```

### Ask JAFAR

Open the dashboard on localhost. **Ask JAFAR → Agent connection** selects the backend. Ask “Run BTC, gold and Brent and compare the setups”, then “Why is BTC on HOLD?”.
Each conversation pins the engine report, cites its ID and timestamp, and retains the previous report for comparisons after a new scan. **New chat** picks up the latest available evidence. The dashboard keeps up to 32 in-memory sessions and 16 recent messages per session.

- **Local OpenCode** uses the installed `opencode run` command and its configured provider login. The Model menu discovers choices with `opencode models` and puts available entries from OpenCode’s local Recent list first. It starts with your most recent available model and remembers an explicit choice in this browser. Type `/model` to switch, or use **Refresh models** after connecting another provider. The dashboard supplies report text on stdin and selects a dedicated agent with tool permissions denied.

  Start JAFAR as the same OS user as OpenCode. By default discovery and chat use the JAFAR checkout. Set `JAFAR_OPENCODE_DIR` to your OpenCode project path if your providers are configured in a different project, or `JAFAR_OPENCODE_BIN` to the CLI executable if it is outside the dashboard’s PATH. New installations use their own OpenCode configuration. For a new account use `/connect` inside OpenCode and refresh the menu. Model discovery only returns model IDs and recent choices over localhost. Provider access is checked by OpenCode when you send a message.
- **Model API** uses a streaming OpenAI-compatible chat completions endpoint. Set `JAFAR_CHAT_BASE_URL` and `JAFAR_CHAT_MODEL` in the dashboard process environment for another provider. Supply the key in the connection panel or set `JAFAR_CHAT_API_KEY`. The selected provider receives conversation text and research evidence.
- **Terminal agent** takes a trusted, read-only executable configured before starting the dashboard. For example, set `JAFAR_CHAT_AGENT_ARGV='["/absolute/path/to/my-analyst"]'`. The executable receives JSON messages on stdin and returns its answer on stdout. Configure its provider login locally. An agent can request a research scan by returning `RUN BTCUSDT,GC=F`.

The interface palette samples museum collection photographs. Faience blues come from [William the hippopotamus](https://www.metmuseum.org/art/collection/search/544227) and the [hippo goddess statuette](https://www.metmuseum.org/art/collection/search/544864). Rose accents come from the [head of Amenhotep I](https://www.metmuseum.org/art/collection/search/544453). Background and text shades are adjusted for legibility. The NVIDIA mark comes from [Simple Icons](https://github.com/simple-icons/simple-icons).

### Event research in the Analyst tab

Ask “What did the Fed announce on July 26, 2023, and how did the S&P 500 and two-year Treasury yield move?” The selected model can search, read an official statement, compare market observations, and answer follow-ups with the evidence from that conversation. Expand **Web sources consulted** to inspect the original links. **Measured market reaction** shows the prices or yields, observation times and source behind each change.

Search works with DuckDuckGo web results and a Google News headline fallback. To use Brave Search instead, set `BRAVE_SEARCH_API_KEY` in the dashboard process environment. Public search terms go to the search service. Full-page excerpts are available for supported official sources including the Fed, Treasury, White House, ECB and EIA. Headline-only results are labeled.

Event windows prefer JAFAR snapshot candles when they bracket the event. Historical fallbacks use Binance spot, Yahoo Finance and FRED. Intraday comparisons use a completed bar before the announcement and a completed bar beginning at or after it. Daily windows span the previous session through the next session after the event date. Yield changes are in basis points. One event can show timing and direction; claims about causation, investor flows or surprises need separate evidence.
