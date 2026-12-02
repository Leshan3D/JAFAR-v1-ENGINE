# JAFAR Engine

JAFAR is a local market research and trading engine. It collects market data, scores each asset and produces a report showing what drove each signal. In the Analyst tab, you can ask a model to explain the report, look up an announcement, or measure how prices moved around it. The name was inspired by BlackRock’s Aladdin.

## Install and open the dashboard

Use Git, Python 3.12 with `venv`, and an internet connection for market feeds and model downloads. These commands target Linux, including Ubuntu under WSL2 on Windows. JAFAR uses Unix file locks. A CPU is sufficient.

The interactive dashboard described here is on `egyptian-terminal` while [PR #1](https://github.com/Leshan3D/JAFAR-v1-ENGINE/pull/1) is pending. Run these commands for a fresh install.

```bash
git clone --branch egyptian-terminal https://github.com/Leshan3D/JAFAR-v1-ENGINE.git
cd JAFAR-v1-ENGINE
python3.12 -m venv ../jafar-venv
source ../jafar-venv/bin/activate
python -m pip install --index-url https://download.pytorch.org/whl/cpu torch
python -m pip install -r requirements.txt
cp -n .env.example .env
python -m flask --app dashboard run --host 127.0.0.1 --port 5001
```

Leave that terminal running and open [the local dashboard](http://127.0.0.1:5001). The first research report works without an exchange account, chat provider or API key. For later launches, activate the same environment from the checkout and repeat the Flask command.

## Get your first report

1. Open **Research**, choose **NVDA** under **Run scope**, and select **Run engine**. A single asset keeps the first run small. The first scan attempts to download FinBERT, a roughly 400 MB model that scores financial headlines locally.
2. When the status says **Run complete**, read **Ranked actionable setups** and **HOLD / watch-list**. Expand the asset to see factor weights, contributions and data quality. A HOLD is a valid result.
3. Select **Export Markdown** to save the tables for Obsidian. Each manual run keeps its own report and log in `research_runs/<run-id>/`. The **Markets** watchlist reads the main pipeline’s snapshots, so it can still be empty after a successful manual research run.

For the same report in a terminal, activate the environment and run these commands from the checkout.

```bash
python research_terminal.py run BTCUSDT GC=F BZ=F > intelligence.md
python research_terminal.py show
```

## Connect the Analyst

Open **Analyst → Agent connection**. Each installation uses the provider credentials of the person running it. The selected provider receives your question, conversation context and relevant research evidence. [OpenCode installation guide](https://opencode.ai/docs/)

| Connection | Setup |
| --- | --- |
| **Local OpenCode** | Install the OpenCode CLI and use `/connect` inside OpenCode to connect a provider. Start JAFAR as the same OS user. Choose **Refresh models** and pick a model, or type `/model` in chat. The dropdown reads locally available models and recent choices. |
| **Model API** | Choose **Model API** and enter your own key, or set `JAFAR_CHAT_API_KEY` for the dashboard process. The default endpoint is OpenAI. For another OpenAI-compatible provider, set `JAFAR_CHAT_BASE_URL` to its API base and `JAFAR_CHAT_MODEL` to its model ID before launching Flask. |
| **Terminal agent** | Set `JAFAR_CHAT_AGENT_ARGV` to a JSON argument list such as `["/absolute/path/to/my-analyst"]`, then restart Flask. The trusted executable receives JSON messages on stdin and writes the answer to stdout. |

Try **“Why did NVDA get that score?”** after your first run. Each conversation keeps the report ID and timestamp it started with. **New chat** picks up the latest report. You can also ask for a fresh scan in the current conversation.

For an event study, try **“What did the Fed announce on July 26, 2023, and how did two-year Treasury yields and the S&P 500 move?”** Expand **Web sources consulted** to inspect the evidence and **Measured market reaction** to see observations, dates and units. Daily windows span the session before the event date through the following session. Treasury yield changes are in basis points. Claims about investor flows or causation need additional evidence.

## What happens under the hood

| Stage | What JAFAR does |
| --- | --- |
| Collect | `build_snapshot.py` gathers prices, headlines, sentiment, macro data, prediction-market odds and derivatives data for instruments in `watchlist.py`. It records source health and freshness alongside the observations. |
| Score | `signals.py` combines available factors into an action, score and trade levels. Optional Kronos forecasts can reduce conviction or move an opposing signal toward HOLD. The default forecast weight in the composite is zero. |
| Publish | The main pipeline writes per-asset snapshots and `signals.json`. It archives observed decisions in `revisions.sqlite3` for proposal validation and historical replay. Manual research runs use isolated directories with trading disabled. |
| Investigate | `analyst.py` gives the selected model the engine report. It can request a scan, search public sources, read supported official statements and compare completed market observations around an event. Price comparisons prefer JAFAR candles and can fall back to Binance, Yahoo Finance or FRED. |
| Approve | In service mode, `trader.py` turns eligible crypto signals into proposals for human approval. If a refresh changes BUY to HOLD, the pending buy expires. REDUCE trims an existing long. A qualifying SELL can propose a separate short. |

## Keep the watchlist up to date

For a one-time refresh of the **Markets** view, run `python build_snapshot.py` in a second activated terminal from the checkout. For continuous updates, keep the local dashboard running and start the service in that second terminal.

```bash
source ../jafar-venv/bin/activate
PORT=5001 TRADING_MODE=paper python run_service.py
```

The service detects the dashboard already listening on that port, runs the full pipeline at startup and then hourly, and refreshes prices and signals every 15 minutes by default. Paper mode simulates approved fills. The default execution whitelist contains BTCUSDT, ETHUSDT, SOLUSDT and ZECUSDT. Use **Trade desk** to review proposals.

## Optional configuration and replay

- **Storage.** By default, run from the checkout. To keep state elsewhere, set the same absolute `DATA_DIR` for the service and Flask processes before startup. Preserve the directory to retain your revision history, research reports and paper trade log.
- **Feeds and alerts.** `FRED_API_KEY` enables the pipeline’s FRED macro series. `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` enable Telegram integration. Analyst web search uses DuckDuckGo with a Google News headline fallback, or Brave when you supply `BRAVE_SEARCH_API_KEY`. Keep personal keys in your local environment or ignored `.env` file. [Configuration example](.env.example)
- **Kronos.** To enable forecasts, clone the upstream project into `kronos_src/`, install its requirements in a separate Python environment, and set `KRONOS_PYTHON` to that environment’s interpreter. Use `KRONOS_ENABLED=0` to skip forecasts. [Kronos source and installation](https://github.com/shiyu-coder/Kronos)
- **Replay.** After the service has collected revisions, choose a UTC interval covered by your archive. Replay compares momentum, weighted rules and rules with the Kronos gate using simulated fills. The command below uses November 2026 as an example.

```bash
python replay.py --asset BTCUSDT --start 2026-11-01 --end 2026-12-01 \
  --fee-bps 5 --slippage-bps 2 --delay-seconds 60
```

## If something looks wrong

| Symptom | What to check |
| --- | --- |
| The dashboard opens with empty tables | Start a manual run in **Research**. To populate **Markets**, run the main pipeline or the continuous service from the same checkout. |
| A scan fails or data looks stale | Open `research_runs/<run-id>/run.log` for a manual run. Check the failing feed, report timestamp and asset caveats. |
| OpenCode shows a different model list | Run `opencode models` as the dashboard user. Set `JAFAR_OPENCODE_DIR` if your providers belong to another project, or `JAFAR_OPENCODE_BIN` if the executable is outside PATH. Restart Flask and select **Refresh models**. |
| Chat or a research run is refused over a shared link | Open the dashboard through localhost on the machine running JAFAR. Chat and manual research are local operator features. |

See the [pipeline notes](PIPELINE.md) for the scoring inputs and the [deployment guide](DEPLOY.md) for running a persistent service. Open feature pull requests against `main`.

The terminal artwork pairs Baphomet and a crimson Eye of Providence with a neon triangle for Analyst and a fiery Lucifer sigil for Research. Images are served from the local installation. [Baphomet](https://www.wallpaperflare.com/baphomet-the-horned-god-with-flame-crown-and-pentagram-in-dark-red-illustration-wallpaper-jtpgb) · [Eye of Providence](https://www.wallpaperflare.com/statue-the-all-seeing-eye-pyramid-architecture-built-structure-wallpaper-szuii) · [Neon triangle](https://www.wallpaperflare.com/neon-illuminati-triangle-symbol-with-cryptic-notes-on-black-background-wallpaper-jtdsn) · [Lucifer sigil](https://www.wallpaperflare.com/glowing-lucifer-sigil-symbol-with-fiery-orange-lines-on-black-background-wallpaper-jscdp) · [NVIDIA mark from Simple Icons](https://github.com/simple-icons/simple-icons)
