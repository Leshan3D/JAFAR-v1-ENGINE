(() => {
  const el = id => document.getElementById(id);
  let timer, lastComplete;
  const params = new URLSearchParams();
  async function showReport() {
    const r = await fetch("/research/report?"+params, {cache:"no-store"});
    if (!r.ok) throw Error("Could not load the report.");
    el("research-output").innerHTML = await r.text();
    el("report-export").href = "/research/report?format=md&"+params;
    el("report-export").hidden = !el("research-output").querySelector("[data-report]");
  }
  function display(job) {
    const running = job.status === "running";
    el("run-research").disabled = running;
    el("run-status").textContent = running ? "Collecting and scoring " + job.assets.join(", ") + "…"
      : job.status === "failed" ? job.error : job.status === "complete" ? "Run complete" : "";
    return running;
  }
  async function poll() {
    try {
      const r = await fetch("/api/research", {cache:"no-store"});
      if (!r.ok) throw Error("Run status unavailable.");
      const job = await r.json();
      display(job);
      if (job.status === "complete" && lastComplete !== job.id) {
        await showReport(); lastComplete = job.id;
      }
    } catch (err) { el("run-status").textContent = err.message; }
    clearTimeout(timer); timer = setTimeout(poll, 4000);
  }
  el("scope").onchange = () => { el("custom-scope").hidden = el("scope").value !== "custom"; };
  el("run-form").onsubmit = async event => {
    event.preventDefault();
    const scope = el("scope").value;
    const assets = (scope === "custom" ? el("custom-scope").value : scope).toUpperCase().split(/[,\s]+/).filter(Boolean);
    if (scope === "custom" && !assets.length) {el("run-status").textContent = "Enter one or more symbols."; return;}
    el("run-research").disabled = true;
    try {
      const r = await fetch("/api/research", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({assets})});
      const job = await r.json();
      if (!r.ok) throw Error(job.error || "Could not start the engine.");
      display(job);
    } catch (err) { el("run-status").textContent = err.message; el("run-research").disabled = false; }
  };
  const redraw = () => showReport().catch(err => {el("run-status").textContent=err.message;});
  el("size-form").onsubmit = event => {
    event.preventDefault();
    params.set("equity",el("scenario-equity").value);
    params.set("leverage",el("scenario-leverage").value);
    redraw();
  };
  el("clear-sizing").onclick = () => {
    params.delete("equity"); params.delete("leverage"); el("size-form").reset(); redraw();
  };
  el("command-form").onsubmit = event => {
    event.preventDefault();
    const [cmd,...args] = el("research-command").value.trim().toLowerCase().split(/[,\s]+/);
    const output = el("research-output"), info = el("command-help");
    const help = "Commands: run [symbols], rank, watch, show [symbol], export, help";
    info.textContent = help;
    if (cmd === "run") {
      if (el("run-research").disabled) { info.textContent = "Run already in progress."; return; }
      el("scope").value = args.length ? "custom" : "";
      el("scope").onchange();
      el("custom-scope").value = args.join(", ").toUpperCase();
      el("run-form").requestSubmit(); return;
    }
    if (cmd === "help") return;
    if (!["rank","watch","show","export"].includes(cmd)) { info.textContent = help; return; }
    if (!output.querySelector("[data-report]")) {info.textContent="Run the engine to create a report first."; return;}
    if (cmd === "export") {el("report-export").click(); return;}
    let target;
    if (cmd === "show" && args.length) {
      target = [...output.querySelectorAll("[data-asset]")].find(d => d.dataset.asset === args[0].toUpperCase());
      if (!target) {info.textContent = "Symbol is outside this report."; return;}
      target.open = true;
    } else {
      target = cmd === "show" ? output : output.querySelector(cmd === "rank" ? '[data-section="0"]' : '[data-section="1"]');
    }
    target?.scrollIntoView({block:"center"});
  };
  showReport().catch(err => {el("research-output").textContent = err.message;});
  poll();
})();
