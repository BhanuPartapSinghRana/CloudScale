"use strict";
const $ = id => document.getElementById(id);
const icons = {
  refresh: "M20 11a8 8 0 1 0-2 6M20 5v6h-6",
  traffic: "M4 7h15l-4-4M20 17H5l4 4",
  check: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M8 12l3 3 5-6",
  time: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 7v5l3 2",
  node: "M3 4h18v6H3zM3 14h18v6H3zM6 7h1m-1 10h1",
  pulse: "M1 12h6l3-9 4 18 3-9h6",
  play: "M6 4l13 8-13 8z"
};
document.querySelectorAll("[data-icon]").forEach(el => {
  el.innerHTML = '<svg aria-hidden="true" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linejoin="round" stroke-linecap="round"><path d="' + icons[el.dataset.icon] + '"/></svg>';
});
let windowSize = 60, live = true, expanded = false, last, seq = 0;
const utc = seconds => new Date(seconds * 1000).toISOString().slice(11,19);
const number = n => n.toLocaleString("en-US");

function plot() {
  if (!last) return;
  const {series, start, step} = last;
  const svg = $("chart"), w = svg.clientWidth - 62, h = svg.clientHeight - 36;
  const top = Math.max(4, Math.ceil(Math.max(...series)/4) * 4);
  const x = i => 40 + w * i / 29;
  const y = value => 10 + h * (1 - value/top);
  const path = series.map((n,i) => (i ? "L" : "M") + x(i) + " " + y(n)).join("");
  let html = '<defs><linearGradient id="fill" x2="0" y2="1"><stop stop-color="#428cff" stop-opacity=".29"/><stop offset="100%" stop-color="#428cff" stop-opacity=".015"/></linearGradient></defs>';
  for (let j=0; j<=4; j++) {
    const value = j*top/4, py = y(value);
    html += `<path d="M40 ${py}h${w}" stroke="#dce4f0" stroke-dasharray="4 4"/><text x="30" y="${py+4}" text-anchor="end">${value >= 10000 ? Math.round(value/1000)+"k" : value}</text>`;
  }
  for (const i of (w < 410 ? [0,10,20,29] : [0,5,10,15,20,25,29])) {
    html += `<text x="${x(i)}" y="${h+34}" text-anchor="middle">${utc(start+(i+1)*step).slice(0,5)}</text>`;
  }
  svg.innerHTML = `<g font-size="11.5" fill="#657894">${html}</g>
    <path d="${path}V${y(0)}H40Z" fill="url(#fill)"/>
    <path d="${path}" fill="none" stroke="#266bf2" stroke-linejoin="round" stroke-width="2.7"/>
    <circle id="point" cx="${x(29)}" cy="${y(series[29])}" r="5" fill="#266bf2" stroke="white" stroke-width="2"/>`;
  $("tip").hidden = true;
  function mark(i) {
    $("point").setAttribute("cx", x(i));
    $("point").setAttribute("cy", y(series[i]));
  }
  svg.onpointermove = e => {
    const i = Math.max(0,Math.min(29,Math.round((e.offsetX-40)*29/w)));
    mark(i);
    $("tip").textContent = utc(start+(i+1)*step) + " · " + number(series[i]) + " requests";
    $("tip").hidden = false;
    $("tip").style.left = Math.max(0,Math.min(x(i)-65, svg.clientWidth-$("tip").offsetWidth)) + "px";
  };
  svg.onpointerleave = () => { mark(29); $("tip").hidden = true; };
}

function table() {
  if (!last) return;
  const filter = $("filter").value;
  const rows = last.events.filter(r => filter === "all" || (filter === "ok") === (r.status < 400));
  const visible = rows.slice(0, expanded ? 30 : 6);
  $("records").replaceChildren();
  visible.forEach(r => {
    const row = $("records").insertRow();
    for (const item of [utc(r.time), "GET  "+r.route, r.status, r.ms.toFixed(1)+" ms", r.node, r.zone]) {
      let cell = row.insertCell();
      if (typeof item === "number") {
        cell = cell.appendChild(document.createElement("span"));
        cell.className = item < 400 ? "ok" : "bad";
      }
      cell.textContent = item;
    }
  });
  $("summary").textContent = rows.length ? `Showing ${visible.length} of ${rows.length} recent requests` : "No matching requests";
  $("more").hidden = rows.length <= 6;
  $("more").textContent = expanded ? "Show less" : "Show all";
}

async function get(url) {
  const response = await fetch(url, {signal: AbortSignal.timeout(18000)});
  if (!response.ok) throw Error("Request failed");
  return response.json();
}
function health(id, ok) {
  $(id).textContent = ok ? "Healthy" : "Unavailable";
  $(id).className = ok ? "ok" : "bad";
}
async function refresh() {
  const id = ++seq;
  $("refresh").disabled = true;
  try {
    const data = await get("/api/overview?minutes=" + windowSize);
    if (id !== seq) return;
    last = data;
    $("warning").hidden = true;
    $("environment").textContent = data.sample ? "Sample data" : data.environment;
    $("updated").textContent = "Updated " + utc(Date.now()/1000) + " UTC" + (live ? "  ·  Refreshes every 15s" : "  ·  Updates paused");
    $("count").textContent = number(data.count);
    $("success").textContent = data.count ? (100 - 100*data.failures/data.count).toFixed(2)+"%" : "—";
    $("latency").innerHTML = data.latency == null ? "—" : data.latency.toFixed(1)+"<span> ms</span>";
    $("nodes").textContent = data.nodes;
    $("engine").textContent = data.database;
    $("zone").textContent = data.zone;
    $("unit").textContent = "Per " + (data.step < 60 ? data.step+" sec" : data.step/60+" min");
    health("api", true); health("db", true);
    plot(); table();
  } catch {
    if (id !== seq) return;
    $("warning").hidden = false;
    $("warning").textContent = "Could not fetch telemetry. Displayed metrics may be stale.";
    $("updated").textContent = "Connection interrupted";
    health("db", false);
    try { await get("/healthz"); if (id === seq) health("api", true); }
    catch { if (id === seq) health("api", false); }
  } finally { if (id === seq) $("refresh").disabled = false; }
}
$("refresh").onclick = refresh;
$("probe").onclick = async () => {
  $("probe").disabled = true;
  $("result").textContent = "Testing application and database…";
  const begin = performance.now();
  try {
    await get("/api/probe");
    $("result").textContent = "Passed in " + Math.round(performance.now()-begin) + " ms · " + utc(Date.now()/1000) + " UTC";
  } catch { $("result").textContent = "Check failed · " + utc(Date.now()/1000) + " UTC"; }
  finally { $("probe").disabled = false; refresh(); }
};
$("live").onclick = () => {
  live = !live;
  $("live").setAttribute("aria-pressed", live);
  $("live").querySelector("span").textContent = live ? "Live" : "Paused";
  refresh();
};
const periods = document.querySelectorAll("[data-window]");
periods.forEach(btn => btn.onclick = () => {
  windowSize = Number(btn.dataset.window);
  periods.forEach(b => b.setAttribute("aria-pressed", btn === b));
  refresh();
});
$("filter").onchange = () => { expanded = false; table(); };
$("more").onclick = () => { expanded = !expanded; table(); };
function activeTab() {
  document.querySelectorAll(".tab").forEach(a => a.classList.toggle("current", a.hash === (location.hash || "#overview")));
}
window.addEventListener("hashchange",activeTab);
activeTab();
new ResizeObserver(plot).observe($("plot"));
setInterval(() => { if (live && !document.hidden && !$("refresh").disabled) refresh(); }, 15000);
refresh();
