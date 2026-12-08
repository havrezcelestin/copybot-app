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
  countUp($("balance"), value, esc(d.currency));
  const h = new Date().getHours();
  $("hello").textContent = (h < 6 ? "Bonne nuit" : h < 18 ? "Bonjour" : "Bonsoir") + " · argent fictif";
  if (s) {
    const gain = s.value - d.capital;
    $("delta").innerHTML = `<span class="pill ${cls(s.return_pct)}">${arrow(s.return_pct)} ${pct(s.return_pct)}</span>
      <span class="${cls(gain)}">${gain >= 0 ? "+" : "−"}${money(Math.abs(gain))} USDT</span>
      <span class="since">depuis le ${dfmt(d.start, { day: "numeric", month: "short" })}</span>`;
  } else {
    $("delta").innerHTML = `<span class="pill flat">+0,00 %</span><span class="since">aucun risque pris pour l'instant</span>`;
  }
  $("startCard").style.display = s ? "none" : "block";
  $("chartCard").style.display = s ? "block" : "none";
  if (!s) timeline(d.start);

  $("cBot").textContent = s ? money(s.value) : money(d.capital);
  $("cBotD").innerHTML = s ? `<span class="${cls(s.return_pct)}">${pct(s.return_pct)}</span>` : `<span class="flat">en attente</span>`;
  $("cBh").textContent = s ? money(s.basket_value) : money(d.capital);
  $("cBhD").innerHTML = s ? `<span class="${cls(s.basket_return_pct)}">${pct(s.basket_return_pct)}</span>` : `<span class="flat">en attente</span>`;
  $("ddBot").innerHTML = s ? `<span class="down">−${nf(1).format(s.max_drawdown_pct)} %</span>` : "—";
  $("ddBh").innerHTML = s ? `<span class="down">−${nf(1).format(s.basket_max_drawdown_pct)} %</span>` : "—";
  const diff = s ? s.return_pct - s.basket_return_pct : null;
  $("vsText").innerHTML = !s
    ? "Le bot sera comparé à quelqu'un qui aurait simplement acheté BTC, ETH et SOL puis attendu."
    : diff >= 0
      ? `Le bot fait <b class="up">${nf(2).format(diff)} points de mieux</b> que si tu avais acheté et attendu.`
      : `Le bot fait <b class="down">${nf(2).format(-diff)} points de moins</b> que si tu avais acheté et attendu.`;

  renderSignal(d.signal);
  if (s) drawChart(d.curve);
  renderPositions(d);
  renderOrders(d.orders || []);
  renderHealth(d);
}

const arrow = (x) => (x > 0 ? "▲" : x < 0 ? "▼" : "•");

function countUp(el, target, unit) {
  const from = el.dataset.v ? +el.dataset.v : target * 0.97;
  el.dataset.v = target;
  const t0 = performance.now();
  const step = (t) => {
    const k = Math.min(1, (t - t0) / 700), e = 1 - Math.pow(1 - k, 3);
    el.innerHTML = `${money(from + (target - from) * e)}<small>${unit}</small>`;
    if (k < 1) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}

function timeline(start) {
  const t0 = new Date(start + "T00:00:00Z").getTime();
  const first = new Date(t0 + 2 * 86400000).toISOString().slice(0, 10);
  const now = Date.now();
  const long = { weekday: "long", day: "numeric", month: "long" };
  const steps = [
    ["Bot prêt", "100 USDT fictifs, stratégie figée", true],
    [`Début du suivi`, dfmt(start, long), now >= t0],
    ["Premiers chiffres", dfmt(first, long), false],
  ];
  const cur = steps.findIndex((x) => !x[2]);
  $("timeline").innerHTML = steps.map(([t, s, done], i) => `
    <div class="step ${done ? "done" : i === cur ? "now" : ""}"><div class="b">${done ? "✓" : i + 1}</div>
      <div><div class="t">${t}</div><div class="s">${s}</div></div></div>`).join("");
}

const COLORS = { BTC: "#f7931a", ETH: "#7d93ff", SOL: "#2ee6a6", Cash: "#4a5468" };

function renderSignal(sig) {
  const on = sig && sig.invested_pct > 0;
  const big = $("stateBig");
  big.textContent = on ? `INVESTI À ${nf(0).format(sig.invested_pct)} %` : "EN CASH, À L'ABRI";
  big.className = "big " + (on ? "on" : "off");
  $("stateSub").textContent = sig ? `clôture du ${dfmt(sig.date, { day: "numeric", month: "short" })}` : "";
  $("stateText").textContent = sig && sig.text ? sig.text : "";
  const w = sig ? sig.target_weights_pct || {} : {};
  const parts = Object.entries(w).filter(([, v]) => v > 0).map(([s, v]) => [coin(s), v]);
  const cash = Math.max(0, 100 - parts.reduce((a, [, v]) => a + v, 0));
  if (cash > 0.05) parts.push(["Cash", cash]);
  $("alloc").innerHTML = `<div class="alloc">${parts.map(([k, v]) => `<i style="width:${v}%;background:${COLORS[k] || "#888"}"></i>`).join("")}</div>
    <div class="alloc-legend">${parts.map(([k, v]) => `<span><i class="dot" style="background:${COLORS[k] || "#888"}"></i>${k} ${nf(0).format(v)} %</span>`).join("")}</div>`;
  const m = $("btcMeter");
  if (sig && sig.btc && sig.btc.sma) {
    const diff = ((sig.btc.close / sig.btc.sma) - 1) * 100;
    const pos = Math.max(3, Math.min(97, 50 + diff * 2));
    m.innerHTML = `<div class="row"><span>BTC <b class="num">${money(sig.btc.close)} $</b></span><span>moyenne ${sig.btc.n} j <b class="num">${money(sig.btc.sma)} $</b></span></div>
      <div class="track"><div class="mid"></div><div class="knob" style="left:${pos}%;background:${diff > 0 ? "var(--up)" : "var(--warn)"}"></div></div>
      <div class="row" style="margin:9px 0 0"><span>← cash</span><span class="${diff > 0 ? "up" : "down"}" style="font-weight:700">${pct(diff)} vs moyenne</span><span>investi →</span></div>`;
  } else m.innerHTML = "";
}

function renderPositions(d) {
  const total = d.summary ? d.summary.value : d.capital;
  $("posTotal").textContent = `${money(total)} USDT`;
  const items = (d.positions || []).map((p) => `
    <div class="item"><div class="coin ${coin(p.symbol)}">${coin(p.symbol)}</div>
      <div class="mid"><div class="t">${coin(p.symbol)}</div><div class="sub num">${nf(6).format(p.qty)} · ${money(p.price)}&nbsp;$</div>
        <div class="bar" style="margin-top:7px"><i style="width:${Math.min(100, p.weight_pct)}%;background:${COLORS[coin(p.symbol)] || ""}"></i></div></div>
      <div class="right"><div class="t num">${money(p.value)}</div><div class="sub num">${nf(1).format(p.weight_pct)} %</div></div></div>`);
  const cashW = total ? (d.cash / total) * 100 : 100;
  items.push(`<div class="item"><div class="coin USDT">$</div>
      <div class="mid"><div class="t">Cash</div><div class="sub">à l'abri, ne bouge pas</div>
        <div class="bar" style="margin-top:7px"><i style="width:${Math.min(100, cashW)}%;background:var(--basket)"></i></div></div>
      <div class="right"><div class="t num">${money(d.cash)}</div><div class="sub num">${nf(1).format(cashW)} %</div></div></div>`);
  $("positions").innerHTML = items.join("");

  const sig = d.signal || {};
  const vols = sig.vol30_pct || {};
  const lim = sig.vol_target_pct || 30;
  $("vols").innerHTML = Object.keys(vols).map((sym) => {
    const v = vols[sym], hot = v > lim;
    return `<div class="gauge" style="margin-top:12px"><div class="row" style="margin-bottom:6px"><span><b>${coin(sym)}</b></span>
      <span class="num ${hot ? "" : "up"}" style="${hot ? "color:var(--warn)" : ""}">${nf(1).format(v)} % par an${hot ? " · agité" : " · calme"}</span></div>
      <div class="bar"><i style="width:${Math.min(100, v)}%;background:${hot ? "linear-gradient(90deg,#ffb547,#ff7a59)" : ""}"></i></div></div>`;
  }).join("") || `<div class="empty">Pas encore de données.</div>`;
  $("volText").textContent = sig.vol_target_pct
    ? `Quand une crypto bouge plus de ${nf(0).format(lim)} % par an, le bot y met moins d'argent pour limiter les chutes.`
    : "";
}

function renderOrders(orders) {
  $("ordCount").textContent = orders.length ? `${orders.length} au total` : "";
  let last = "";
  $("orders").innerHTML = orders.length
    ? orders.map((o) => {
      const head = o.date !== last ? `<div class="day">${dfmt(o.date, { weekday: "short", day: "numeric", month: "long", year: "numeric" })}</div>` : "";
      last = o.date;
      return `${head}<div class="item"><div class="coin ${coin(o.symbol)}">${coin(o.symbol)}</div>
        <div class="mid"><div class="t">${coin(o.symbol)}<span class="tag ${o.side}">${o.side.toUpperCase()}</span></div>
          <div class="sub num">${nf(6).format(o.qty)} à ${money(o.price)}&nbsp;$</div></div>
        <div class="right"><div class="t num ${o.side === "achat" ? "" : ""}">${o.side === "achat" ? "−" : "+"}${money(o.value)}</div><div class="sub num">frais ${nf(4).format(o.fee)}</div></div></div>`;
    }).join("")
    : `<div class="empty"><div class="e">🕊️</div>Aucun ordre fictif pour l'instant.<br>Le bot n'achète que quand le BTC repasse au-dessus de sa moyenne.</div>`;
}

function renderHealth(d) {
  const h = d.health || {};
  const gen = new Date(d.generated_utc);
  const ageH = (Date.now() - gen.getTime()) / 3600000;
  const rows = [
    ["Dernière mise à jour", gen.toLocaleString("fr-FR", { dateStyle: "medium", timeStyle: "short" }),
      ageH < 36 ? "ok" : "wa", ageH < 36 ? "À jour" : "En retard"],
    ["Journal infalsifiable", `${h.journal ? h.journal.days : 0} jour(s) · ${h.journal ? esc(h.journal.detail) : ""}`,
      h.journal && h.journal.ok ? "ok" : "ko", h.journal && h.journal.ok ? "Intact" : "Altéré"],
    ...Object.entries(h.last_candles || {}).map(([sym, day]) => [`Prix ${coin(sym)}`, `dernière clôture ${dfmt(day)}`, "ok", "OK"]),
    ["Argent réel", "aucun ordre réel possible, aucune clé", "ok", "Aucun"],
  ];
  const warn = (h.warnings || []).map((w) => [`Attention`, esc(w), "wa", "!"]);
  $("health").innerHTML = [...rows, ...warn].map(([k, v, c, t]) => `
    <div class="item"><div class="mid"><div class="t">${k}</div><div class="sub">${v}</div></div><div class="${c}">${t}</div></div>`).join("");
  $("strategy").innerHTML = `Le bot achète BTC, ETH et SOL <b>seulement quand le BTC est au-dessus de sa moyenne des 50 derniers jours</b>, sinon il reste en cash. Il mise moins quand le marché est très agité. Il décide une fois par jour.<br><br>Stratégie figée : <code>${esc(d.strategy)}</code>`;
}

// ------------------------------------------------------------------ graphique
function drawChart(curve) {
  const svg = $("chart");
  const pts0 = [{ date: DATA.start, value: DATA.capital, basket: DATA.capital }, ...curve];
  const pts = RANGE ? pts0.slice(-RANGE - 1) : pts0;
  const W = svg.clientWidth || 340, H = 180, P = 10;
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
      <stop offset="0" stop-color="${up ? "#22e39a" : "#ff5d73"}" stop-opacity=".28"/><stop offset="1" stop-color="${up ? "#22e39a" : "#ff5d73"}" stop-opacity="0"/></linearGradient></defs>
    <line x1="${P}" x2="${W - P}" y1="${base}" y2="${base}" stroke="rgba(255,255,255,.12)" stroke-dasharray="3 5"/>
    <path d="${path("basket")}" fill="none" stroke="var(--basket)" stroke-width="1.6" stroke-dasharray="4 4" opacity=".75"/>
    <path d="${path("value")}L${x(pts.length - 1)},${H}L${x(0)},${H}Z" fill="url(#g)"/>
    <path d="${path("value")}" fill="none" stroke="${col}" stroke-width="2.6" stroke-linejoin="round" stroke-linecap="round"
      style="filter:drop-shadow(0 6px 10px ${up ? "rgba(34,227,154,.35)" : "rgba(255,93,115,.35)"})"/>
    <circle cx="${x(pts.length - 1)}" cy="${y(pts[pts.length - 1].value)}" r="4.5" fill="${col}" stroke="#141a2c" stroke-width="2.5"/>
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
setInterval(() => { if (!document.hidden) load(false); }, 15 * 60 * 1000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) load(false); });

// ------------------------------------------------------------------ hors ligne
if ("serviceWorker" in navigator) navigator.serviceWorker.register("sw.js").catch(() => {});
load(false);
