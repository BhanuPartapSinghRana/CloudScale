"use strict";
const byId = id => document.getElementById(id);
const value = (id, v) => { byId(id).textContent = v; };
const prior = Number(new URLSearchParams(location.search).get("baseline"));
const baseline = Number.isFinite(prior) && prior > 0 && prior <= 1200 ? prior : 0;
let data;

function draw() {
  if (!data?.points.length) return;
  const svg = byId("curve");
  const pts = data.points;
  const w = svg.clientWidth-60, h = svg.clientHeight-36;
  const end = Math.max(30, pts[pts.length-1][0]);
  const max = Math.max(4, Math.ceil(Math.max(baseline,...pts.flatMap(p => p.slice(1))) / 4)*4);
  const x = s => 38+s*w/end;
  const y = n => 10+h*(1-n/max);
  let grid = "";
  for (let j=0; j<=4; j++) {
    const py = y(j*max/4), sec = j*end/4;
    grid += `<path d="M38 ${py}h${w}" stroke="#dbe4f1" stroke-dasharray="4 4"/>
      <text x="29" y="${py+4}" text-anchor="end">${j*max/4}</text>
      <text x="${x(sec)}" y="${h+33}" text-anchor="middle">${Math.round(sec)}s</text>`;
  }
  // Each measured rate covers the preceding interval. Stage boundaries
  // carry a new target but have no completed measurement of their own.
  const line = col => pts.map((p,i) => {
    if (!i) return "M"+x(p[0])+" "+y(p[col]);
    const prev = pts[i-1];
    if (col === 1) return "H"+x(p[0])+" V"+y(p[col]);
    if (p[2] == null || (p[1] > 0 && prev[1] !== p[1] && p[2] === 0)) return "H"+x(p[0]);
    return "V"+y(p[col])+" H"+x(p[0]);
  }).join(" ");
  svg.innerHTML = `<g fill="#5b6c86" font-size="12">${grid}</g>
    <path d="${line(2)}V${y(0)}H38Z" fill="#deebff" opacity=".55"/>
    <path d="${line(2)}" stroke="#2167e7" stroke-width="3" fill="none" stroke-linejoin="round"/>
    <path d="${line(1)}" stroke="#465875" stroke-width="1.6" fill="none" stroke-dasharray="6 5"/>
    ${baseline ? `<path d="M38 ${y(baseline)}h${w}" stroke="#bb6b09" stroke-width="1.6" stroke-dasharray="3 3"/>` : ""}`;
}
function render() {
  const d = data, s = d.current;
  const finished = d.phase === "Complete";
  const missedRepeat = finished && d.stages.some(r => r.phase.startsWith("Run ") && !r.passed);
  byId("comparison").hidden = !baseline;
  if (baseline) {
    const confirmed = finished && !missedRepeat && s.seconds >= 60 && s.passed;
    value("comparison", "┄ Previous hold · "+baseline+" req/s" + (confirmed ?
      "  ·  "+(s.rps/baseline).toFixed(2)+"× previous rate" : ""));
  }
  const stale = !finished && Date.now()/1000 - d.time > 12;
  value("phase", missedRepeat ? "Complete · Target missed" : stale ? "Updates delayed" : d.label);
  byId("phase").className = missedRepeat || stale ? "stale" : finished ? "complete" : "";
  value("note",d.note);
  value("target",s.target);
  value("delivered",s.rps.toFixed(2));
  value("p95",s.p95 ?? "—");
  byId("p95").className = s.p95 > 250 ? "bad" : "";
  value("lost",s.errors+" / "+(s.busy+s.late));
  byId("cpu").hidden = s.host_cpu_peak == null;
  if (s.host_cpu_peak != null) {
    const latest = s.host_cpu == null ? "" : " · Last sample "+s.host_cpu.toFixed(1)+"%";
    value("cpu", "Host CPU"+latest+" · Peak "+s.host_cpu_peak.toFixed(1)+"%");
    byId("cpu").className = s.host_cpu >= 95 ? "bad" : "";
  }
  byId("lost").className = s.errors || (s.strict && (s.busy+s.late)) ? "bad" : "";
  value("rule",s.strict
    ? "Each hold requires zero skips, zero errors, at least 99% throughput and p95 ≤ 250 ms. Maximum "+(s.workers || 16)+" probes in flight."
    : "Pass requires at least 99% throughput, zero errors and p95 ≤ 250 ms. A 60-second hold confirms the rate.");
  value("clock",(finished ? "Finished " : "Updated ")+new Date(d.time*1000).toISOString().slice(11,19)+" UTC");
  value("vol", "Last dashboard sample · "+d.volume.toLocaleString()+" requests in 30 s · "+d.success+"% success over 15 min");
  byId("rows").replaceChildren();
  for (const r of [...d.stages].reverse()) {
    const row=byId("rows").insertRow();
    const length = r.untested ? r.elapsed.toFixed(1)+"s / "+r.seconds+"s" : r.seconds+"s";
    for (const n of [r.phase+" · "+length,r.target,r.rps.toFixed(2),r.p95 ?? "—",r.peak+"/"+(r.workers||16),
                     r.max_dispatch_lag_ms ?? "—",r.errors,r.busy,r.late,r.busy+r.late]) row.insertCell().textContent=n;
    const status=row.insertCell().appendChild(document.createElement("span"));
    status.className=r.passed ? "ok":"bad";
    status.textContent=r.passed ? "Pass":"Miss";
  }
  draw();
}
// An already open dashboard can wait for a new run without a mid-test reload.
let waitingForRun = new URLSearchParams(location.search).get("watch") === "1";
async function update() {
  try {
    const res=await fetch("capacity-data.json",{cache:"no-store",signal:AbortSignal.timeout(5000)});
    if (!res.ok) throw Error();
    data=await res.json();
    if (!["Complete","Stopped","Cooling"].includes(data.phase)) waitingForRun=false;
    render();
    if (waitingForRun && data.phase === "Complete") value("phase","Waiting for next run");
  } catch { value("phase",data ? "Updates delayed" : "Waiting for test"); }
  if (waitingForRun || (data?.phase !== "Complete" && data?.phase !== "Stopped")) setTimeout(update,2000);
}
new ResizeObserver(draw).observe(byId("curve"));
update();
