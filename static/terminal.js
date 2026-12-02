"use strict";
const byId = id => document.getElementById(id);
const node = (tag, text, cls) => {
  const el = document.createElement(tag);
  if (text != null) el.textContent = text;
  if (cls) el.className = cls;
  return el;
};
const fmt = n => typeof n === "number" && Number.isFinite(n)
  ? n.toLocaleString(undefined, {maximumFractionDigits:n && Math.abs(n)<1 ? 6 : 2}) : "—";
const readable = value => String(value ?? "—").replaceAll("_"," ");
const clock = () => new Date().toISOString().slice(11,19);
const empty = text => node("p",text,"empty");
function line(name, value) {
  const el = node("div",null,"line");
  el.append(node("span",name),node("span",value ?? "—","num"));
  return el;
}
async function get(path, options) {
  const response = await fetch(path, {cache:"no-store",...options});
  if (!response.ok) throw new Error("HTTP " + response.status);
  return response.json();
}

let assets = [], selected = "", limit = 60;
const active = () => assets.find(a => a.key === selected);
function paintChart() {
  const canvas = byId("chart"), ctx = canvas.getContext("2d");
  const w = canvas.clientWidth, h = canvas.clientHeight, ratio = window.devicePixelRatio || 1;
  canvas.width = Math.round(w*ratio); canvas.height = Math.round(h*ratio);
  ctx.scale(ratio,ratio);
  const bars = (active()?.bars || []).slice(-limit).filter(b =>
    [b.open,b.high,b.low,b.close].every(Number.isFinite));
  byId("chart-empty").hidden = bars.length > 0;
  byId("chart-period").textContent = bars.length ? bars.length + " × " + (active().candle_interval || "bars") : "—";
  canvas.setAttribute("aria-label", bars.length ? active().label + " price chart, last close " + fmt(bars.at(-1).close) : "No price history");
  const right = Math.max(45,w-82), bottom=h-25;
  const low=Math.min(...bars.map(b=>b.low)), high=Math.max(...bars.map(b=>b.high));
  const pad=(high-low)*.08 || Math.abs(low)*.001 || 1;
  const y = value => 8 + (high+pad-value)/(high-low+2*pad)*(bottom-8);
  ctx.font="10px monospace";
  for(let i=0;i<5;i++){
    const yy=8+(bottom-8)*i/4;
    ctx.strokeStyle="#49383c";ctx.beginPath();ctx.moveTo(0,yy);ctx.lineTo(right,yy);ctx.stroke();
    if(bars.length){ctx.fillStyle="#c2afa9";ctx.fillText(fmt(high+pad-(high-low+2*pad)*i/4),right+6,yy+4);}
  }
  if(!bars.length)return;
  const step=right/bars.length;
  bars.forEach((bar,i)=>{
    const x=(i+.5)*step, width=Math.max(1,step*.6);
    ctx.fillStyle=ctx.strokeStyle=bar.close>=bar.open?"#82c89c":"#fa887d";
    ctx.beginPath();ctx.moveTo(x,y(bar.low));ctx.lineTo(x,y(bar.high));ctx.stroke();
    ctx.fillRect(x-width/2,Math.min(y(bar.open),y(bar.close)),width,Math.max(1,Math.abs(y(bar.open)-y(bar.close))));
  });
  ctx.fillStyle="#c2afa9";
  const stamp = b => String(b.timestamps ?? "").replace("T"," ").slice(5,16);
  ctx.fillText(stamp(bars[0]),0,h-5);
  ctx.textAlign="right";ctx.fillText(stamp(bars.at(-1)),right,h-5);
}

function renderMarket() {
  const a=active(), sig=a?.signal || {};
  const markets=assets.map(item=>{
    const btn=node("button",null,"market"), name=node("span");
    name.append(node("strong",item.ticker),node("small",item.label));
    const mark=node("span",item.icon || item.ticker.slice(0,2),"asset-mark");
    mark.setAttribute("aria-hidden","true");
    btn.style.setProperty("--asset",item.brand_color || "#d8a6c7");
    if (item.key==="NVDA"){mark.textContent="";mark.classList.add("nvidia");}
    btn.append(mark,name,node("span",fmt(item.current_price),"num"));
    btn.setAttribute("aria-pressed",String(item.key===selected));
    btn.onclick=()=>{selected=item.key;renderMarket();byId("markets").querySelector('[aria-pressed=true]')?.focus({preventScroll:true});};
    return btn;
  });
  byId("markets").replaceChildren(...(markets.length?markets:[empty("Market snapshots will appear here.")]));
  byId("asset-name").textContent=a?.label || "Price history";
  byId("symbol").textContent=a ? [a.asset,a.candle_interval].filter(Boolean).join(" · ") : "";
  byId("price").textContent=fmt(a?.current_price);
  const asOf=a?.data_as_of ? String(a.data_as_of).replace("T"," ").slice(0,16) : "";
  const utcMs = asOf ? Date.parse(asOf.replace(" ","T")+"Z") : NaN;
  const stale=a?.is_stale || (a?.stale_after_seconds && (Date.now()-utcMs)/1000>a.stale_after_seconds);
  byId("asof").textContent=asOf ? (stale?"Stale · ":"")+asOf+" UTC" : "";
  byId("action").textContent=readable(sig.action);
  const evidence=byId("factors"), feed=byId("news");
  if(!a){evidence.replaceChildren(empty("Waiting for signal evidence."));feed.replaceChildren(empty("Waiting for headlines."));paintChart();return;}
  evidence.replaceChildren(line("Composite score",fmt(sig.composite_score)),
    ...(sig.factors||[]).map(f=>line(readable(f.factor),fmt(f.score))),
    line("Sentiment",readable(a.overall_sentiment)),
    line("Confidence",Number.isFinite(a.avg_confidence)?fmt(a.avg_confidence*100)+"%":"—"),
    line("Polymarket",readable(a.polymarket_signals?.signal)));
  if(a.macro_context)for(const [key,label] of [["DGS10","10Y yield"],["DGS2","2Y yield"],["DFII10","Real yield"],["FEDFUNDS","Fed funds"],["T10YIE","Breakeven"],["yield_curve_status","Yield curve"]]){
    if(a.macro_context[key]!=null)evidence.append(line(label,String(a.macro_context[key])));
  }
  const stories=(a.news_headlines||[]).map((story,i)=>{
    const row=node("div",null,"headline");
    row.append(node("p",typeof story==="string"?story:story.title||story.headline));
    const scored=a.news_sentiment?.[i];
    if(scored?.sentiment)row.append(node("small",readable(scored.sentiment)));
    return row;
  });
  feed.replaceChildren(...(stories.length?stories:[empty("No headlines in this snapshot.")]));
  if(a.news_scope)feed.append(line("News scope",readable(a.news_scope)));
  if(a.news_sources_hit?.length)feed.append(line("Sources",a.news_sources_hit.join(", ")));
  paintChart();
}

async function loadMarkets(){
  const data=await get("/api/assets");
  if(!Array.isArray(data))throw new Error("Invalid snapshot response");
  assets=data;
  if(!active())selected=assets[0]?.key || "";
  byId("tracked").textContent=String(assets.length);
  const fg=assets.find(a=>a.fear_greed?.value!=null)?.fear_greed;
  byId("fng").textContent=fg ? [fg.value,fg.classification].filter(v=>v!=null).join(" · ") : "—";
  renderMarket();
}
function proposal(p){
  const row=node("article",null,"proposal"), head=node("div",null,"proposal-head");
  head.append(node("h3",[p.symbol,readable(p.intent||p.side)].join(" · ")),node("span",readable(p.status),"tag"));
  row.append(head,line("Quantity / entry",fmt(p.qty)+" / "+fmt(p.entry)),
    line("Mode / signal",readable(p.mode)+" / "+readable(p.action)));
  if(p.reason || p.error)row.append(node("p",p.reason||p.error,"muted"));
  const details=node("details");
  details.append(node("summary","Order details"),line("Notional (USDT)",fmt(p.notional_usdt)),
    line("Stop / TP1 / TP2",[p.stop_loss,p.take_profit_1,p.take_profit_2].map(fmt).join(" / ")),
    line("Expires",p.expires_at),node("pre",p.rationale||""));
  row.append(details);
  if(p.status==="pending"){
    const controls=node("div",null,"decision");
    for(const action of ["approve","reject"]){
      const btn=node("button",action==="approve"?"Approve order":"Reject");
      btn.onclick=async()=>{
        if(action==="approve"&&!window.confirm("Execute "+readable(p.intent||p.side)+" "+p.symbol+" in "+p.mode+" mode?"))return;
        controls.querySelectorAll("button").forEach(b=>b.disabled=true);
        try{
          const result=await get("/api/orders/"+encodeURIComponent(p.id)+"/"+action,{method:"POST"});
          if(!result.ok)window.alert(result.error||"Action failed");
        }catch(error){window.alert("Could not confirm order status: "+error.message);}
        await loadOrders();
      };
      controls.append(btn);
    }
    row.append(controls);
  }
  return row;
}
async function loadOrders(){
  const list=byId("orders-list");
  try{
    const data=await get("/api/proposals"), pending=data.pending||[];
    byId("pending").textContent=String(pending.length);
    const rows=pending.concat((data.recent||[]).filter(p=>p.status!=="pending"));
    list.replaceChildren(...(rows.length?rows.map(proposal):[empty("No trade proposals yet.")]));
    if(data.open_positions?.length){
      list.append(node("h3","Open positions"));
      for(const p of data.open_positions)list.append(line(p.symbol+" · "+p.side,fmt(p.remaining_qty??p.qty)));
    }
  }catch{byId("pending").textContent="—";list.replaceChildren(empty("Trade desk unavailable. Refresh to retry."));}
}
async function loadMode(){
  try{const data=await get("/api/trader/status");byId("mode").textContent=readable(data.mode).toUpperCase()+(data.kill_switch?" · HALTED":"");}
  catch{byId("mode").textContent="Unavailable";}
}
async function refresh(){
  const btn=byId("refresh");if(btn.disabled)return;
  btn.disabled=true;
  try{
    await Promise.all([loadMarkets(),loadMode(),loadOrders()]);
    byId("last-read").textContent="Dashboard read "+clock()+" UTC";
  }catch{byId("last-read").textContent="Market refresh failed. Retry to update.";}
  finally{btn.disabled=false;}
}
byId("ranges").onclick=event=>{
  const btn=event.target.closest("button");if(!btn)return;
  limit=Number(btn.dataset.limit);
  for(const b of byId("ranges").children)b.setAttribute("aria-pressed",String(b===btn));
  paintChart();
};
function setNav(){
  const section=location.hash||"#terminal";
  document.querySelectorAll("nav a").forEach(link=>{
    if(link.hash===section)link.setAttribute("aria-current","location");else link.removeAttribute("aria-current");
  });
}
function tick(){byId("utc").textContent=clock();}
new ResizeObserver(paintChart).observe(byId("chart").parentElement);
window.addEventListener("hashchange",setNav);setNav();tick();renderMarket();
byId("refresh").onclick=refresh;refresh();setInterval(tick,1000);
setInterval(refresh,300000);setInterval(loadOrders,30000);
