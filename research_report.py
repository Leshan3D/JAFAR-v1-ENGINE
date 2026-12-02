"""Build browser and Obsidian reports from one published set of engine decisions."""
import math
from datetime import datetime, timezone
from html import escape

from signals import ACTION_MAP, compute_freshness


def num(value, digits=2):
    return f"{value:,.{digits}f}" if isinstance(value, (int, float)) and math.isfinite(value) else "—"


def table(title, columns):
    return {"title": title, "columns": columns, "rows": []}


def reading(key, m):
    if key == "momentum":
        return f"{m.get('trend', '—')} · RSI {num(m.get('rsi'), 1)} · 5-bar return {num(m.get('ret_5bar'))}%"
    if key == "news":
        counts = m.get("counts") or {}
        return f"{counts.get('positive', 0)} positive / {counts.get('negative', 0)} negative / {counts.get('neutral', 0)} neutral · {m.get('scope') or 'unknown scope'}"
    if key == "fear_greed":
        return f"{m.get('value', '—')} · {m.get('classification') or 'unclassified'}"
    if key == "derivatives":
        return f"{m.get('venue') or 'perpetuals'} · funding {num(m.get('funding_rate_annualized_pct'))}%/yr · basis {num(m.get('basis_pct'))}%"
    if key == "kronos":
        return m.get("direction") or "—"
    return m.get("signal") or ("Macro backdrop" if key == "macro" else "—")


def build_report(signals, *, as_of=None):
    as_of = as_of or datetime.now(timezone.utc)
    setups = table("Ranked actionable setups", ["Rank", "Asset", "Intent", "Action", "Score", "Entry", "Stop", "TP1", "TP2", "Evidence quality", "Key driver"])
    watch = table("HOLD / watch-list", ["Asset", "Action", "Score", "Why on watch", "What flips it"])
    details, caveats = [], []
    for s in sorted(signals, key=lambda x: -abs(x.get("composite_score") or 0)):
        asset, action, score = s["asset"], s.get("action"), s.get("composite_score")
        levels = s.get("levels") or {}
        quality = s.get("data_quality") or {}
        meta = s.get("factor_meta") or {}
        gate = s.get("kronos_gate") or {}
        factors = s.get("factors") or []
        weight = sum(f["weight"] for f in factors) if all(isinstance(f.get("weight"), (int,float)) for f in factors) else None
        attribution = table("Factor attribution", ["Factor", "Reading", "Score", "Weight", "Contribution"])
        ranked = []
        for f in factors:
            key = f["factor"]
            contribution = f["weight"]*f["score"]/weight if weight and isinstance(f.get("score"),(int,float)) else None
            attribution["rows"].append([key, reading(key, meta.get(key) or {}), num(f.get("score"),1),
                                        num(f.get("weight")), num(contribution,1)])
            if contribution is not None:
                ranked.append((abs(contribution), f"{key} {contribution:+.1f}"))
        if factors:
            attribution["rows"].append(["Composite", "", num(score,1), num(weight), num(score,1)])
        drivers = ", ".join(text for _, text in sorted(ranked, reverse=True)[:2]) or "No scored factors"
        freshness = compute_freshness(s.get("data_as_of"), s.get("candle_interval") or "1h", now=as_of)
        flags = list(quality.get("flags") or [])
        if freshness["is_stale"] is not False:
            flags.append("stale price" if freshness["is_stale"] else "unknown price age")
        if flags or s.get("error"):
            caveats.append(f"{asset} — " + ", ".join([*flags, *([s['error']] if s.get('error') else [])]))
        intent = levels.get("bias")
        if intent in ("LONG","SHORT","TRIM_LONG") and freshness["is_stale"] is False and action not in ("ERROR","NO_DATA","HOLD"):
            setups["rows"].append([len(setups["rows"])+1,asset,intent,action,num(score,1),
                                   *[num(levels.get(k),4).rstrip("0").rstrip(".") for k in
                                     ("entry","stop_loss","take_profit_1","take_profit_2")],
                                   ", ".join(flags) or ("No quality flags" if quality else "Unknown"), drivers])
        else:
            flip = "Await usable price evidence"
            reason = drivers
            if freshness["is_stale"] is not False:
                reason, flip = flags[-1], "Refresh price evidence"
            elif gate.get("opposed"):
                reason, flip = "Opposing Kronos gate", "Re-evaluate the gate on the next forecast"
            elif action == "HOLD" and isinstance(score,(int,float)):
                buy = next(v for v,label in ACTION_MAP if label=="ACCUMULATE")
                floor = next(v for v,label in ACTION_MAP if label=="HOLD")
                flip = f"ACCUMULATE at ≥ {buy} ({buy-score:.1f} pts)" if buy-score <= score-floor else f"REDUCE below {floor} (>{score-floor:.1f} pts down)"
            watch["rows"].append([asset,action,num(score,1),reason,flip])
        k = meta.get("kronos") or {}
        notes = [f"Price {num(s.get('current_price'))} · market time {s.get('data_as_of') or 'unknown'}",
                 "Kronos: "+(f"{k.get('direction','—')} · forecast {num(k.get('forecast_close'))} over {k.get('pred_len','—')} bars · z {num(k.get('z'))} · " +
                              (f"{gate.get('action_before')} → {gate.get('action_after')}" if gate else "no gate applied") if k else "unavailable")]
        tables = [attribution]
        mexc = s.get("mexc_levels") or {}
        if mexc:
            venue = table("MEXC reference levels", ["Entry","Stop","TP1","TP2"])
            venue["rows"].append([num(mexc.get(v)) for v in ("entry","stop_loss","take_profit_1","take_profit_2")])
            tables.append(venue)
        details.append({"asset":asset,"title":f"{asset} · {action} · {num(score,1)}","tables":tables,"notes":notes,
                        "levels":{key:levels.get(key) for key in ("bias","entry","stop_loss")}})
    return {"as_of":as_of.isoformat(), "tables":[setups,watch],"assets":details,"caveats":caveats}


def add_sizing(report, equity, leverage):
    if not all(math.isfinite(x) and x > 0 for x in (equity, leverage)):
        raise ValueError("Equity and leverage must be positive finite numbers.")
    for asset in report["assets"]:
        levels = asset.get("levels", {})
        entry, stop = levels.get("entry"), levels.get("stop_loss")
        if levels.get("bias") not in ("LONG", "SHORT") or not entry or not stop or entry == stop:
            continue
        distance = abs(entry - stop)
        t = table("Illustrative sizing", ["Scenario", "Underlying units", "Notional", "Margin", "Loss at stop"])
        for name, qty in (("1% equity risk", equity*.01/distance), ("2% equity risk", equity*.02/distance),
                          ("5% margin cap", equity*.05*leverage/entry)):
            t["rows"].append([name, num(qty,5), num(qty*entry), num(qty*entry/leverage), num(qty*distance)])
        asset["tables"].append(t)
        asset["notes"].append(f"Sizing assumes {num(equity)} quote-currency equity and {num(leverage)}× leverage. "
                              "Underlying units, before fees and slippage. Venue contract multipliers may differ.")


def markdown(report):
    def cell(value):
        return escape(str(value), quote=False).replace("\\","\\\\").replace("|","\\|").replace("\n"," ")
    lines = ["# JAFAR Engine intelligence", "", f"Report time: {report['as_of']}", ""]
    def emit(t):
        lines.extend(["### "+t["title"], "", "| "+" | ".join(t["columns"])+" |",
                      "| "+" | ".join("---" for _ in t["columns"])+" |"])
        for row in t["rows"]:
            lines.append("| "+" | ".join(cell(v) for v in row)+" |")
        if not t["rows"]:
            lines.extend(["", "No matching assets."])
        lines.append("")
    for t in report["tables"]:
        emit(t)
    for asset in report["assets"]:
        lines.extend(["## "+cell(asset["title"]), "", *map(cell,asset["notes"]), ""])
        for t in asset["tables"]:
            emit(t)
    lines.extend(["## Caveats", "", *["- "+cell(s) for s in report["caveats"] or ["No recorded caveats."]]])
    return "\n".join(lines)+"\n"
