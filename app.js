"use strict";
// App téléphone de copybot : lit status.json (argent FICTIF) et l'affiche. Aucune bibliothèque externe.

const $ = (id) => document.getElementById(id);
const nf = (d = 2) => new Intl.NumberFormat("fr-FR", { minimumFractionDigits: d, maximumFractionDigits: d });
const money = (x) => (x == null ? "—" : nf(2).format(x));
const pct = (x) => (x == null ? "—" : (x > 0 ? "+" : "") + nf(2).format(x) + " %");
const cls = (x) => (x > 0 ? "up" : x < 0 ? "down" : "flat");
const dfmt = (iso, opts = { day: "numeric", month: "short", year: "numeric" }) =>
  new Date(iso + (iso.length === 10 ? "T00:00:00Z" : "")).toLocaleDateString("fr-FR", { timeZone: "UTC", ...opts });
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
const coin = (sym) => esc(String(sym).split("/")[0]);

let DATA = null;
let RANGE = 0;

// ------------------------------------------------------------------ navigation
$("nav").addEventListener("click", (e) => {
  const b = e.target.closest("button");
  if (!b) return;
  document.querySelectorAll("nav button").forEach((x) => x.classList.toggle("on", x === b));
  document.querySelectorAll("section[data-tab]").forEach((s) => s.classList.toggle("on", s.dataset.tab === b.dataset.t));
  window.scrollTo({ top: 0 });
});
$("ranges").addEventListener("click", (e) => {
  const b = e.target.closest("button");
  if (!b) return;
  RANGE = +b.dataset.r;
  document.querySelectorAll("#ranges button").forEach((x) => x.classList.toggle("on", x === b));
  if (DATA) drawChart(DATA.curve);
});
$("refresh").addEventListener("click", () => load(true));

// ------------------------------------------------------------------ chargement
async function load(manual) {
  $("refresh").classList.add("spin");
  try {
    const r = await fetch("status.json?t=" + Date.now(), { cache: "no-store" });
    if (!r.ok) throw new Error("HTTP " + r.status);
    DATA = await r.json();
    localStorage.setItem("copybot-status", JSON.stringify(DATA));
    banner("");
    render(DATA);
  } catch (err) {
    const cached = localStorage.getItem("copybot-status");
    if (cached) {
      DATA = JSON.parse(cached);
      render(DATA);
      banner("Hors ligne : dernières données enregistrées sur ce téléphone.", false);
    } else {
      banner("Impossible de charger les données (" + esc(err.message) + ").", true);
    }
  } finally {
    setTimeout(() => $("refresh").classList.remove("spin"), manual ? 400 : 0);
  }
}

function banner(text, error) {
  const b = $("banner");
  b.textContent = text;
  b.style.display = text ? "block" : "none";
  b.classList.toggle("err", !!error);
}

// ------------------------------------------------------------------ rendu
function render(d) {
  const s = d.summary;
  const value = s ? s.value : d.capital;
  $("balance").innerHTML = `${money(value)}<small>${esc(d.currency)}</small>`;
  if (s) {
    $("delta").innerHTML = `<span class="pill ${cls(s.return_pct)}">${pct(s.return_pct)}</span>
      <span class="${cls(s.return_pct)}">${s.value - d.capital >= 0 ? "+" : ""}${money(s.value - d.capital)}</span>
      <span class="since">depuis le ${dfmt(d.start)}</span>`;
  } else {
    $("delta").innerHTML = `<span class="pill flat">+0,00 %</span><span class="since">démarre le ${dfmt(d.start)}</span>`;
  }
  $("startCard").style.display = s ? "none" : "block";
  $("chartCard").style.display = s ? "block" : "none";
  if (!s) countdown(d.start);

  $("cBot").textContent = s ? money(s.value) : money(d.capital);
  $("cBotD").innerHTML = s ? `<span class="${cls(s.return_pct)}">${pct(s.return_pct)}</span>` : "";
  $("cBh").textContent = s ? money(s.basket_value) : money(d.capital);
  $("cBhD").innerHTML = s ? `<span class="${cls(s.basket_return_pct)}">${pct(s.basket_return_pct)}</span>` : "";
  $("ddBot").textContent = s ? "−" + nf(1).format(s.max_drawdown_pct) + " %" : "—";
  $("ddBh").textContent = s ? "−" + nf(1).format(s.basket_max_drawdown_pct) + " %" : "—";

  renderSignal(d.signal);
  if (s) drawChart(d.curve);
  renderPositions(d);
  renderOrders(d.orders || []);
  renderHealth(d);
}

function countdown(start) {
  const t0 = new Date(start + "T00:00:00Z").getTime();
  const days = Math.ceil((t0 - Date.now()) / 86400000);
  const first = new Date(t0 + 2 * 86400000).toISOString().slice(0, 10);
  $("countdown").textContent = days > 0 ? `J − ${days}` : "C'est parti";
  $("countdownText").textContent =
    `Début le ${dfmt(start, { weekday: "long", day: "numeric", month: "long" })} · premiers chiffres le ${dfmt(first, { weekday: "long", day: "numeric", month: "long" })}`;
}

function renderSignal(sig) {
  const on = sig && sig.invested_pct > 0;
  const big = $("stateBig");
  big.textContent = on ? "INVESTI" : "EN CASH";
  big.className = "big " + (on ? "on" : "off");
  $("stateSub").textContent = sig ? `${nf(0).format(sig.invested_pct)} % investi · clôture du ${dfmt(sig.date)}` : "";
  $("stateText").textContent = sig && sig.text ? sig.text : "";
  const m = $("btcMeter");
  if (sig && sig.btc && sig.btc.sma) {
    const diff = ((sig.btc.close / sig.btc.sma) - 1) * 100;
    const pos = Math.max(4, Math.min(96, 50 + diff * 2.5));
    m.innerHTML = `<div class="row"><span>BTC ${money(sig.btc.close)} $</span><span>moyenne ${sig.btc.n} j : ${money(sig.btc.sma)} $</span></div>
      <div class="bar" style="position:relative;overflow:visible"><i style="width:50%;background:var(--line)"></i>
      <span style="position:absolute;left:${pos}%;top:-4px;width:16px;height:16px;margin-left:-8px;border-radius:50%;
        background:${diff > 0 ? "var(--up)" : "var(--warn)"};box-shadow:0 0 0 4px rgba(0,0,0,.35)"></span></div>
      <div class="row" style="margin-top:8px"><span>en dessous → cash</span><span class="${cls(diff)}">${pct(diff)} vs moyenne</span><span>au-dessus → investi</span></div>`;
  } else m.innerHTML = "";
}

function renderPositions(d) {
  const items = (d.positions || []).map((p) => `
    <div class="item"><div class="coin ${coin(p.symbol)}">${coin(p.symbol)}</div>
      <div class="mid"><div class="t">${coin(p.symbol)}</div><div class="sub num">${nf(6).format(p.qty)} · ${money(p.price)} $</div>
        <div class="bar" style="margin-top:6px"><i style="width:${Math.min(100, p.weight_pct)}%"></i></div></div>
      <div class="right"><div class="t num">${money(p.value)}</div><div class="sub num">${nf(1).format(p.weight_pct)} %</div></div></div>`);
  const total = d.summary ? d.summary.value : d.capital;
  const cashW = total ? (d.cash / total) * 100 : 100;
  items.push(`<div class="item"><div class="coin USDT">$</div>
      <div class="mid"><div class="t">Cash</div><div class="sub">à l'abri, ne bouge pas</div>
        <div class="bar" style="margin-top:6px"><i style="width:${Math.min(100, cashW)}%;background:var(--basket)"></i></div></div>
      <div class="right"><div class="t num">${money(d.cash)}</div><div class="sub num">${nf(1).format(cashW)} %</div></div></div>`);
  $("positions").innerHTML = items.join("");

  const sig = d.signal || {};
  const vols = sig.vol30_pct || {};
  $("vols").innerHTML = Object.keys(vols).map((sym) => {
    const v = vols[sym];
    return `<div class="meter"><div class="row"><span>${coin(sym)}</span><span class="num">${nf(1).format(v)} % par an</span></div>
      <div class="bar"><i style="width:${Math.min(100, v)}%;background:${v > (sig.vol_target_pct || 30) ? "var(--warn)" : "var(--accent)"}"></i></div></div>`;
  }).join("") || `<div class="empty">Pas encore de données.</div>`;
  $("volText").textContent = sig.vol_target_pct
    ? `Quand une crypto bouge plus que ${nf(0).format(sig.vol_target_pct)} % par an, le bot y met moins d'argent, pour limiter les chutes.`
    : "";
}

function renderOrders(orders) {
  $("orders").innerHTML = orders.length
    ? orders.map((o) => `
      <div class="item"><div class="coin ${coin(o.symbol)}">${coin(o.symbol)}</div>
        <div class="mid"><div class="t">${coin(o.symbol)}<span class="tag ${o.side}">${o.side.toUpperCase()}</span></div>
          <div class="sub">${dfmt(o.date)}</div><div class="sub num">${nf(6).format(o.qty)} à ${money(o.price)}&nbsp;$</div></div>
        <div class="right"><div class="t num">${money(o.value)}</div><div class="sub num">frais ${nf(4).format(o.fee)}</div></div></div>`).join("")
    : `<div class="empty">Aucun ordre fictif pour l'instant.</div>`;
}

function renderHealth(d) {
  const h = d.health || {};
  const gen = new Date(d.generated_utc);
  const ageH = (Date.now() - gen.getTime()) / 3600000;
  const rows = [
    ["Dernière mise à jour", gen.toLocaleString("fr-FR", { dateStyle: "medium", timeStyle: "short" }),
      ageH < 36 ? "ok" : "wa", ageH < 36 ? "À jour" : "En retard"],
    ["Journal infalsifiable", `${h.journal ? h.journal.days : 0} jours · ${h.journal ? esc(h.journal.detail) : ""}`,
      h.journal && h.journal.ok ? "ok" : "ko", h.journal && h.journal.ok ? "Intact" : "Altéré"],
    ...Object.entries(h.last_candles || {}).map(([sym, day]) => [`Prix ${coin(sym)}`, `dernière clôture ${dfmt(day)}`, "ok", "OK"]),
  ];
  const warn = (h.warnings || []).map((w) => [`Attention`, esc(w), "wa", "!"]);
  $("health").innerHTML = [...rows, ...warn].map(([k, v, c, t]) => `
    <div class="item"><div class="mid"><div class="t">${k}</div><div class="sub">${v}</div></div><div class="${c}">${t}</div></div>`).join("");
  $("strategy").innerHTML = `Le bot achète BTC, ETH et SOL <b>seulement quand le BTC est au-dessus de sa moyenne des 50 derniers jours</b>, sinon il reste en cash. Il mise moins quand le marché est très agité. Stratégie figée : <code style="color:var(--muted)">${esc(d.strategy)}</code>.`;
}

// ------------------------------------------------------------------ graphique
function drawChart(curve) {
  const svg = $("chart");
  const pts0 = [{ date: DATA.start, value: DATA.capital, basket: DATA.capital }, ...curve];
  const pts = RANGE ? pts0.slice(-RANGE - 1) : pts0;
  const W = svg.clientWidth || 340, H = 190, P = 8;
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  if (pts.length < 2) { svg.innerHTML = ""; return; }
  const vals = pts.flatMap((p) => [p.value, p.basket]);
  let lo = Math.min(...vals), hi = Math.max(...vals);
  if (hi - lo < 1e-9) { lo -= 1; hi += 1; }
  const pad = (hi - lo) * 0.08; lo -= pad; hi += pad;
  const x = (i) => P + (i / (pts.length - 1)) * (W - 2 * P);
  const y = (v) => H - P - ((v - lo) / (hi - lo)) * (H - 2 * P);
  const path = (k) => pts.map((p, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(p[k]).toFixed(1)}`).join("");
  const up = pts[pts.length - 1].value >= pts[0].value;
  const col = up ? "var(--up)" : "var(--down)";
  const base = y(pts[0].value);
  $("botDot").style.background = col;
  svg.innerHTML = `
    <defs><linearGradient id="g" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="${up ? "#1fd18b" : "#ff5c6c"}" stop-opacity=".28"/><stop offset="1" stop-color="${up ? "#1fd18b" : "#ff5c6c"}" stop-opacity="0"/></linearGradient></defs>
    <line x1="${P}" x2="${W - P}" y1="${base}" y2="${base}" stroke="#2a3446" stroke-dasharray="3 5"/>
    <path d="${path("basket")}" fill="none" stroke="var(--basket)" stroke-width="1.6" stroke-dasharray="4 4" opacity=".75"/>
    <path d="${path("value")}L${x(pts.length - 1)},${H}L${x(0)},${H}Z" fill="url(#g)"/>
    <path d="${path("value")}" fill="none" stroke="${col}" stroke-width="2.4" stroke-linejoin="round" stroke-linecap="round"/>
    <line id="cur" y1="0" y2="${H}" stroke="#3a465c" stroke-width="1" opacity="0"/>
    <circle id="curDot" r="5" fill="${col}" stroke="#0b0e14" stroke-width="2" opacity="0"/>`;
  const tip = $("tip");
  const move = (clientX) => {
    const r = svg.getBoundingClientRect();
    const i = Math.round(((clientX - r.left) / r.width * W - P) / (W - 2 * P) * (pts.length - 1));
    const k = Math.max(0, Math.min(pts.length - 1, i));
    const p = pts[k];
    const cx = x(k), cy = y(p.value);
    svg.querySelector("#cur").setAttribute("x1", cx); svg.querySelector("#cur").setAttribute("x2", cx);
    svg.querySelector("#cur").setAttribute("opacity", 1);
    const dot = svg.querySelector("#curDot"); dot.setAttribute("cx", cx); dot.setAttribute("cy", cy); dot.setAttribute("opacity", 1);
    tip.innerHTML = `<b>${dfmt(p.date)}</b><br><span class="up">Bot ${money(p.value)}</span> · <span style="color:var(--basket)">Marché ${money(p.basket)}</span>`;
    const left = Math.max(0, Math.min(r.width - tip.offsetWidth, (cx / W) * r.width - tip.offsetWidth / 2));
    tip.style.transform = `translate(${left}px, -6px)`;
    tip.style.opacity = 1;
  };
  const end = () => { tip.style.opacity = 0; svg.querySelectorAll("#cur,#curDot").forEach((n) => n.setAttribute("opacity", 0)); };
  svg.onpointermove = (e) => move(e.clientX);
  svg.onpointerdown = (e) => move(e.clientX);
  svg.onpointerleave = end;
  svg.onpointerup = () => setTimeout(end, 1200);
}
window.addEventListener("resize", () => DATA && DATA.summary && drawChart(DATA.curve));
document.addEventListener("visibilitychange", () => { if (!document.hidden) load(false); });

// ------------------------------------------------------------------ hors ligne
if ("serviceWorker" in navigator) navigator.serviceWorker.register("sw.js").catch(() => {});
load(false);
