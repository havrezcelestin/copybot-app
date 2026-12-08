"use strict";
// App téléphone de copybot : lit status.json (argent FICTIF) et l'affiche. Aucune bibliothèque externe.

const $ = (id) => document.getElementById(id);
const nf = (d = 2) => new Intl.NumberFormat("fr-FR", { minimumFractionDigits: d, maximumFractionDigits: d });
const money = (x) => (x == null ? "—" : nf(2).format(x));
const pct = (x) => (x == null ? "—" : Math.abs(x) < 0.005 ? "0,00 %" : (x > 0 ? "+" : "−") + nf(2).format(Math.abs(x)) + " %");
const neg1 = (v) => (v == null ? "—" : v < 0.05 ? "0 %" : "−" + nf(1).format(v) + " %"); // pire chute
const ago = (date) => {
  const h = (Date.now() - date.getTime()) / 3600000;
  return h < 1 ? "à l'instant" : h < 48 ? `il y a ${Math.round(h)} h` : `il y a ${Math.round(h / 24)} jours`;
};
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
  document.querySelectorAll("nav button").forEach((x) => {
    x.classList.toggle("on", x === b);
    if (x === b) x.setAttribute("aria-current", "page"); else x.removeAttribute("aria-current");
  });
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
let BOT = "main", ORD_BOT = "main";
const SHOW = { pb: 10, en: 15, ord: 60 };
$("ordPick").addEventListener("click", (e) => {
  const b = e.target.closest("button");
  if (!b) return;
  ORD_BOT = b.dataset.b; SHOW.ord = 60;
  document.querySelectorAll("#ordPick button").forEach((x) => x.classList.toggle("on", x === b));
  if (DATA) renderOrders(DATA);
});
$("ordMore").addEventListener("click", () => { SHOW.ord += 60; renderOrders(DATA); });
$("pbMore").addEventListener("click", () => { SHOW.pb += 10; renderCarnet(DATA); });
$("enMore").addEventListener("click", () => { SHOW.en += 15; renderCarnet(DATA); });
$("botPick").addEventListener("click", (e) => {
  const b = e.target.closest("button");
  if (!b) return;
  BOT = b.dataset.b; SHOW.pb = 10; SHOW.en = 15;
  document.querySelectorAll("#botPick button").forEach((x) => x.classList.toggle("on", x === b));
  if (DATA) renderCarnet(DATA);
});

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
  const gen = new Date(d.generated_utc), late = Date.now() - gen.getTime() > 36 * 3600000;
  $("hello").textContent = (late ? "⚠ En retard · " : "Mis à jour ") + ago(gen);
  $("hello").title = h < 6 ? "Bonne nuit" : h < 18 ? "Bonjour" : "Bonsoir";
  $("hello").classList.toggle("late", late);
  if (s) {
    const gain = s.value - d.capital;
    $("delta").innerHTML = `<span class="pill ${cls(s.return_pct)}">${arrow(s.return_pct)} ${pct(s.return_pct)}</span>
      <span class="${cls(gain)}">${gain >= 0 ? "+" : "−"}${money(Math.abs(gain))} USDT</span>
      <span class="since">depuis le ${dfmt(d.start, { day: "numeric", month: "short" })}</span>${dayChange(d)}`;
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
  $("ddBot").innerHTML = s ? `<span class="down">${neg1(s.max_drawdown_pct)}</span>` : "—";
  $("ddBh").innerHTML = s ? `<span class="down">${neg1(s.basket_max_drawdown_pct)}</span>` : "—";
  const diff = s ? s.return_pct - s.basket_return_pct : null;
  $("vsText").innerHTML = !s
    ? "Le bot sera comparé à quelqu'un qui aurait simplement acheté BTC, ETH et SOL puis attendu."
    : diff >= 0
      ? `Le bot fait <b class="up">${nf(2).format(diff)} points de mieux</b> que si tu avais acheté et attendu.`
      : `Le bot fait <b class="down">${nf(2).format(-diff)} points de moins</b> que si tu avais acheté et attendu.`;

  renderSignal(d.signal);
  renderDuel(d);
  $("statsCard").style.display = s ? "block" : "none";
  if (s) { drawChart(d.curve); renderStats(d); }
  renderPositions(d);
  renderOrders(d);
  renderHealth(d);
  renderCarnet(d);
  renderSince(d);
  renderSim(d);
  renderNotif(d);
}

// ------------------------------------------------------------------ depuis ta dernière visite
// Ce téléphone garde un petit résumé de ce que tu as vu (rien ne sort du téléphone).
const SEEN_KEY = "copybot-seen";
function snapshot(d) {
  const c = d.carnet || {};
  const pb = (b) => ((c[b] || {}).incidents || []).filter((i) => i.level !== "info").length;
  return {
    at: d.generated_utc, value: d.summary ? d.summary.value : d.capital,
    orders: ((d.summary || {}).orders || 0) + (((d.challenger || {}).summary || {}).orders || 0),
    problems: pb("main") + pb("challenger"),
  };
}
function renderSince(d) {
  let seen = null;
  try { seen = JSON.parse(localStorage.getItem(SEEN_KEY) || "null"); } catch (e) { seen = null; }
  const now = snapshot(d);
  if (!seen || seen.at === now.at || typeof seen.value !== "number") { $("sinceCard").style.display = "none"; return; }
  const dv = now.value - seen.value, chips = [];
  chips.push(`<span class="chip"><span class="${cls(dv)}">${dv >= 0 ? "+" : "−"}${money(Math.abs(dv))} USDT</span> pour le bot</span>`);
  const no = Math.max(0, now.orders - seen.orders), np = Math.max(0, now.problems - seen.problems);
  chips.push(`<span class="chip">${no ? no + " nouvel(s) ordre(s)" : "aucun nouvel ordre"}</span>`);
  if (np) chips.push(`<span class="chip"><span class="down">${np} problème(s) noté(s)</span></span>`);
  $("sinceWhen").textContent = ago(new Date(seen.at));
  $("sinceRow").innerHTML = chips.join("");
  $("sinceCard").style.display = "block";
}
const markSeen = () => { if (DATA) localStorage.setItem(SEEN_KEY, JSON.stringify(snapshot(DATA))); };
document.addEventListener("visibilitychange", () => { if (document.visibilityState === "hidden") markSeen(); });
window.addEventListener("pagehide", markSeen);

// ------------------------------------------------------------------ simulateur « et si j'avais mis… »
function renderSim(d) {
  const s = d.summary;
  $("simCard").style.display = s ? "block" : "none";
  if (!s) return;
  const raw = +localStorage.getItem("copybot-sim") || 100;
  if (document.activeElement !== $("simIn")) $("simIn").value = raw;
  const x = Math.min(1e6, Math.max(1, +$("simIn").value || 100));
  const bot = x * (1 + s.return_pct / 100), bh = x * (1 + s.basket_return_pct / 100);
  $("simOut").innerHTML = `
    <div class="stat"><div class="k">Avec le bot</div><div class="v num">${money(bot)} €</div><div class="s num"><span class="${cls(bot - x)}">${bot >= x ? "+" : "−"}${money(Math.abs(bot - x))} €</span></div></div>
    <div class="stat"><div class="k">Acheter et garder</div><div class="v num">${money(bh)} €</div><div class="s num"><span class="${cls(bh - x)}">${bh >= x ? "+" : "−"}${money(Math.abs(bh - x))} €</span></div></div>`;
  $("simText").textContent = `Depuis le ${dfmt(d.start)}, frais compris. C'est un calcul sur de l'argent fictif (l'USDT suit le dollar, pas l'euro) : ce n'est ni une promesse ni un conseil.`;
}
$("simIn").addEventListener("input", () => {
  const v = +$("simIn").value;
  if (v >= 1 && v <= 1e6) localStorage.setItem("copybot-sim", String(v));
  if (DATA) renderSim(DATA);
});
$("shareBtn").addEventListener("click", async () => {
  if (!DATA || !DATA.summary) return;
  const s = DATA.summary;
  const text = `copybot (argent FICTIF) : ${pct(s.return_pct)} depuis le ${dfmt(DATA.start)}, contre ${pct(s.basket_return_pct)} pour acheter et garder. Pire chute ${neg1(s.max_drawdown_pct)}.`;
  try {
    if (navigator.share) await navigator.share({ title: "copybot", text, url: location.href.split("?")[0] });
    else { await navigator.clipboard.writeText(text); $("shareBtn").textContent = "Copié ✓"; setTimeout(() => ($("shareBtn").textContent = "Partager le résumé"), 1800); }
  } catch (e) { /* partage annulé */ }
});

// ------------------------------------------------------------------ notifications et lexique
function nextUpdate() {
  // le suivi tourne chaque jour vers 3 h 17 UTC (GitHub peut décaler de quelques minutes)
  const n = new Date(), t = new Date(Date.UTC(n.getUTCFullYear(), n.getUTCMonth(), n.getUTCDate(), 3, 17));
  if (t <= n) t.setUTCDate(t.getUTCDate() + 1);
  return t;
}
function renderNotif(d) {
  const n = d.notifications;
  const on = !!(n && n.enabled);
  $("notifState").textContent = on ? "activées" : "désactivées";
  if (!on) {
    $("notif").innerHTML = `<div class="notif-off">Reçois un message quand le bot achète ou vend, en cas de gros problème, pour le bilan de la semaine et les revues. Gratuit, sans compte :
      <ol><li>Installe l'application <b>ntfy</b> sur ton téléphone.</li><li>Abonne-toi à un nom de sujet long et secret (ex. 20 lettres et chiffres au hasard).</li>
      <li>Sur GitHub, dans le dépôt de l'app : Settings → Secrets and variables → Actions → New repository secret, nom <code>NTFY_TOPIC</code>, valeur = ton sujet.</li></ol></div>`;
    return;
  }
  const hist = n.history || [];
  $("notif").innerHTML = `<div class="list">${hist.length ? hist.map((m) => `<div class="item"><div class="mid"><div class="t">${esc(m.title)}</div>
      <div class="why">${esc(m.body)}</div><div class="sub">${esc(new Date(m.time).toLocaleString("fr-FR", { dateStyle: "medium", timeStyle: "short" }))}</div></div></div>`).join("")
    : `<div class="item"><div class="mid"><div class="sub">Rien d'important pour l'instant : tu seras prévenu.</div></div></div>`}</div>`;
}
const LEXIQUE = [
  ["Argent fictif", "Le bot fait semblant d'acheter et de vendre avec 100 USDT imaginaires. Aucun vrai argent, aucun vrai ordre."],
  ["USDT", "Une crypto qui suit le dollar américain : 1 USDT ≈ 1 $. Sert d'unité pour compter."],
  ["Acheter et garder", "Ce qu'aurait donné le simple achat de BTC, ETH et SOL au début, sans rien toucher ensuite. C'est l'adversaire à battre."],
  ["Pire chute", "La plus grosse baisse depuis un sommet. −20 % veut dire que la valeur est tombée à 80 % de son meilleur niveau."],
  ["Moyenne des 50 jours", "Le prix moyen du BTC sur les 50 derniers jours. Au-dessus : le marché monte plutôt, le bot investit. En dessous : il reste en cash."],
  ["Aller-retour", "Un achat puis la vente correspondante. Gagnant ou perdant, il est noté dans le carnet."],
  ["Challenger", "Un second bot, NON validé, qui décide toutes les heures. Il est mis en duel avec le principal pour voir lequel tient le mieux."],
  ["Journal infalsifiable", "Chaque jour est enregistré avec une empreinte qui dépend des jours d'avant : on ne peut pas réécrire le passé sans que ça se voie."],
];
$("lexique").innerHTML = LEXIQUE.map(([k, v]) => `<details class="lex"><summary>${esc(k)}</summary><p>${esc(v)}</p></details>`).join("");

function dayChange(d) {
  const c = d.curve || [];
  if (c.length < 2) return "";
  const r = (c[c.length - 1].value / c[c.length - 2].value - 1) * 100;
  if (Math.abs(r) < 0.005) return "";
  return `<span class="since">dernier jour <b class="${cls(r)}">${pct(r)}</b></span>`;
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
  const c = d.challenger, cs = c && c.summary;
  $("chalPosCard").style.display = cs ? "block" : "none";
  if (cs) {
    $("chalPosTotal").textContent = `${money(cs.value)} USDT`;
    const rows = (c.positions || []).map((p) => [coin(p.symbol), p.value]);
    rows.push(["Cash", c.cash]);
    $("chalPositions").innerHTML = rows.map(([k, v]) => {
      const w = cs.value ? (v / cs.value) * 100 : 0;
      return `<div class="item"><div class="coin ${k === "Cash" ? "USDT" : k}">${k === "Cash" ? "$" : k}</div>
        <div class="mid"><div class="t">${k}</div><div class="bar" style="margin-top:7px"><i style="width:${Math.min(100, w)}%;background:${COLORS[k] || "var(--basket)"}"></i></div></div>
        <div class="right"><div class="t num">${money(v)}</div><div class="sub num">${nf(1).format(w)} %</div></div></div>`;
    }).join("");
  }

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

function renderOrders(d) {
  const hasChal = !!(d.challenger && (d.challenger.orders || []).length);
  $("ordPick").style.display = hasChal ? "flex" : "none";
  if (!hasChal) ORD_BOT = "main";
  const chal = ORD_BOT === "challenger";
  const all = chal ? d.challenger.orders || [] : d.orders || [];
  const total = chal ? (d.challenger.summary || {}).orders || all.length : all.length;
  const orders = all.slice(0, SHOW.ord);
  $("ordCount").textContent = !all.length ? "" : chal ? `${total} au total · heures UTC` : `${total} au total`;
  if (chal && total > all.length) $("ordCount").textContent = `${all.length} derniers sur ${total} · heures UTC`;
  $("ordMore").style.display = all.length > orders.length ? "block" : "none";
  let last = "";
  $("orders").innerHTML = orders.length
    ? orders.map((o) => {
      const day = o.date.slice(0, 10);
      const head = day !== last ? `<div class="day">${dfmt(day, { weekday: "short", day: "numeric", month: "long", year: "numeric" })}</div>` : "";
      last = day;
      const hour = o.date.length > 10 ? `${o.date.slice(11, 13)}h${o.date.slice(14, 16)} · ` : "";
      return `${head}<div class="item"><div class="coin ${coin(o.symbol)}">${coin(o.symbol)}</div>
        <div class="mid"><div class="t">${coin(o.symbol)}<span class="tag ${esc(o.side)}">${esc(o.side.toUpperCase())}</span></div>
          <div class="sub num">${hour}${nf(6).format(o.qty)} à ${money(o.price)}&nbsp;$</div></div>
        <div class="right"><div class="t num">${o.side === "achat" ? "−" : "+"}${money(o.value)}</div><div class="sub num">frais ${nf(4).format(o.fee)}</div></div></div>`;
    }).join("")
    : `<div class="empty"><div class="e">🕊️</div>Aucun ordre fictif pour l'instant.<br>${chal ? "Le challenger achète quand la tendance horaire repart à la hausse." : "Le bot n'achète que quand le BTC repasse au-dessus de sa moyenne."}</div>`;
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
    ["Prochaine mise à jour", `vers ${nextUpdate().toLocaleString("fr-FR", { weekday: "long", hour: "numeric", minute: "2-digit" })} (automatique)`, "ok", "Prévue"],
    ["Argent réel", "aucun ordre réel possible, aucune clé", "ok", "Aucun"],
  ];
  const warn = (h.warnings || []).map((w) => [`Attention`, esc(w), "wa", "!"]);
  $("health").innerHTML = [...rows, ...warn].map(([k, v, c, t]) => `
    <div class="item"><div class="mid"><div class="t">${k}</div><div class="sub">${v}</div></div><div class="${c}">${t}</div></div>`).join("");
  $("strategy").innerHTML = `Le bot achète BTC, ETH et SOL <b>seulement quand le BTC est au-dessus de sa moyenne des 50 derniers jours</b>, sinon il reste en cash. Il mise moins quand le marché est très agité. Il décide une fois par jour.<br><br>Stratégie figée : <code>${esc(d.strategy)}</code>`;
}

// ------------------------------------------------------------------ carnet de bord et évolution
const KIND = {
  grosse_perte: "Grosse perte", frais: "Frais", sortie_marche: "Vente au marché", chute: "Chute",
  retard_marche: "En retard sur le marché", hausse_ratee: "Hausse ratée", donnees: "Données",
};
function renderCarnet(d) {
  const all = d.carnet || {};
  const hasChal = !!all.challenger;
  $("botPick").style.display = hasChal ? "flex" : "none";
  if (!hasChal) BOT = "main";
  const c = all[BOT] || { stats: {}, entries: [], incidents: [], weeks: [], cycles: [] };
  const ev = all.evolution;
  const crit = (k) => {
    const m = k.ok == null ? ["wait", "…"] : k.code.startsWith("E") ? (k.ok ? ["ko", "!"] : ["ok", "✓"]) : (k.ok ? ["ok", "✓"] : ["ko", "✗"]);
    return `<div class="crit"><div class="mk ${m[0]}">${m[1]}</div><div><b>${esc(k.label)}</b><div class="why">${esc(k.detail)}</div></div></div>`;
  };
  // Évolution
  if (ev) {
    $("evoCount").innerHTML = `${ev.days_to_review} <span style="font-size:15px;color:var(--muted);font-weight:700">jours avant la revue</span>`;
    $("evoText").innerHTML = `Prochaine revue le <b>${dfmt(ev.next_review)}</b>. ${esc(ev.rule)}`;
    const du = ev.duel;
    $("evoDuel").innerHTML = !du ? "" : `<div class="vs" style="margin:12px 0 6px">Duel : <b>${esc(du.status)}</b></div>` +
      `<div class="day" style="padding-top:8px">Pour devenir le bot principal</div>` + du.criteria.map(crit).join("") +
      (du.elimination.length ? `<div class="day">Pour être éliminé (✓ = pas déclenché)</div>` + du.elimination.map(crit).join("") : "");
    $("evoPistes").innerHTML = (ev.pistes || []).length
      ? `<div class="day" style="padding-top:14px">Pistes proposées (rien n'est appliqué)</div>` +
        ev.pistes.map((p) => `<div class="piste"><b>${esc(p.label)} (${p.count})</b><br>${esc(p.piste)}</div>`).join("")
      : `<p class="explain">Pas encore de piste : il faut d'abord des jours de suivi.</p>`;
  }
  // Statistiques
  const s = c.stats || {};
  const tile = (k, v, sub, cl) => `<div class="stat"><div class="k">${k}</div><div class="v num ${cl || ""}">${v}</div><div class="s flat" style="font-weight:600">${sub || ""}</div></div>`;
  $("cbClosed").textContent = s.closed != null ? `${s.closed} terminés` : "";
  $("cbStats").innerHTML = !s.orders
    ? `<div class="empty" style="grid-column:1/-1"><div class="e">📒</div>Aucun ordre pour l'instant : le carnet se remplit dès le premier jour.</div>`
    : tile("Gagnants", s.win_rate_pct == null ? "—" : nf(0).format(s.win_rate_pct) + " %", `${s.wins} gagnants · ${s.losses} perdants`) +
      tile("Gain moyen", pct(s.avg_win_pct), "quand ça gagne", "up") +
      tile("Perte moyenne", pct(s.avg_loss_pct), "quand ça perd", "down") +
      tile("Frais payés", money(s.fees) + " $", `${s.orders} ordres`) +
      tile("Meilleur", pct(s.best_pct), "aller-retour", "up") +
      tile("Pire", pct(s.worst_pct), "aller-retour", "down");
  // Problèmes
  const pb = s.problems || {};
  $("cbPbCount").textContent = c.incidents.length ? `${pb.alerte || 0} alerte · ${pb.attention || 0} attention · ${pb.info || 0} info` : "";
  $("cbProblems").innerHTML = c.incidents.length
    ? c.incidents.slice(0, SHOW.pb).map((i) => `<div class="item"><div class="mid"><div class="t">${esc(KIND[i.kind] || i.kind)}</div>
        <div class="why">${esc(i.text)}</div><div class="sub">${dfmt(i.day)}</div></div><span class="lvl ${esc(i.level)}">${esc(i.level)}</span></div>`).join("")
    : `<div class="empty"><div class="e">✅</div>Aucun problème noté.</div>`;
  $("pbMore").style.display = c.incidents.length > SHOW.pb ? "block" : "none";
  // Semaines
  $("cbWeeks").innerHTML = (c.weeks || []).length
    ? c.weeks.slice(0, 6).map((w) => `<div class="item"><div class="mid"><div class="t">Semaine du ${dfmt(w.week, { day: "numeric", month: "short" })}</div>
        <div class="sub">${w.orders} ordres · ${w.wins} gagnant(s) · ${w.losses} perdant(s) · ${w.problems} problème(s)</div>
        <div class="why">${esc(w.verdict)}</div></div>
        <div class="right"><div class="t ${cls(w.return_pct)}">${pct(w.return_pct)}</div><div class="sub">marché ${pct(w.market_pct)}</div></div></div>`).join("")
    : `<div class="empty"><div class="e">🗓️</div>Le premier bilan arrive après la première semaine.</div>`;
  // Ordres expliqués
  $("cbEntries").innerHTML = (c.entries || []).length
    ? c.entries.slice(0, SHOW.en).map((e) => `<div class="item" style="align-items:flex-start"><div class="coin ${coin(e.symbol)}">${coin(e.symbol)}</div>
        <div class="mid"><div class="t">${e.side === "achat" ? "Achat" : "Vente"}<span class="tag ${esc(e.side)}">${esc(e.side.toUpperCase())}</span></div>
        <div class="why">${esc(e.reason)}</div>${e.note ? `<div class="why" style="color:var(--warn)">${esc(e.note)}</div>` : ""}
        <div class="sub">${new Date(e.time).toLocaleString("fr-FR", { dateStyle: "medium", timeStyle: "short", timeZone: "UTC" })} UTC · frais ${nf(4).format(e.fee)}</div></div>
        <div class="right"><div class="t num">${money(e.value)}</div>${e.realized != null ? `<div class="sub ${cls(e.realized)}">${e.realized >= 0 ? "+" : ""}${money(e.realized)}</div>` : ""}</div></div>`).join("")
    : `<div class="empty"><div class="e">🧾</div>Pas encore d'ordre.</div>`;
  $("enMore").style.display = (c.entries || []).length > SHOW.en ? "block" : "none";
}

// ------------------------------------------------------------------ duel (challenger NON VALIDÉ)
function renderDuel(d) {
  const c = d.challenger;
  $("duelCard").style.display = c ? "block" : "none";
  if (!c) return;
  const s = d.summary, cs = c.summary;
  const tile = (k, dot, v, r, dd) => `<div class="stat"><div class="k"><i class="dot" style="background:${dot}"></i>${k}</div>
    <div class="v num">${v}</div><div class="s">${r}</div>${dd ? `<div class="s flat" style="font-weight:600">${dd}</div>` : ""}</div>`;
  $("duelStats").innerHTML =
    tile("Bot principal", "var(--up)", money(s ? s.value : d.capital), s ? `<span class="${cls(s.return_pct)}">${pct(s.return_pct)}</span>` : `<span class="flat">en attente</span>`,
      s ? `pire chute ${neg1(s.max_drawdown_pct)}` : "") +
    tile("Challenger horaire", "var(--accent2)", money(cs ? cs.value : c.capital), cs ? `<span class="${cls(cs.return_pct)}">${pct(cs.return_pct)}</span>` : `<span class="flat">en attente</span>`,
      cs ? `pire chute ${neg1(cs.max_drawdown_pct)} · ${cs.orders} ordres` : "");
  $("duelText").innerHTML = !cs
    ? `Le challenger démarre le ${dfmt(c.start, { day: "numeric", month: "long" })}. Il regarde les prix <b>toutes les heures</b> et achète quand la tendance courte passe au-dessus de la longue, si le BTC est en forme. Meilleur essai des tests, mais <b>pas prouvé</b> : c'est l'avenir qui jugera.`
    : (cs.value >= (s ? s.value : d.capital)
      ? `Pour l'instant, <b>le challenger mène</b>. Quelques semaines ne prouvent rien : il faut au moins 6 mois.`
      : `Pour l'instant, <b>le bot principal mène</b>. Quelques semaines ne prouvent rien : il faut au moins 6 mois.`);
  const svg = $("duelChart");
  const a = new Map([[d.start, d.capital], ...(d.curve || []).map((x) => [x.date, x.value])]);
  const b = new Map([[c.start, c.capital], ...(c.curve || []).map((x) => [x.date, x.value])]);
  const dates = [...new Set([...a.keys(), ...b.keys()])].sort();
  if (dates.length < 2) { svg.style.display = "none"; $("duelLegend").innerHTML = ""; }
  else {
    svg.style.display = "block";
    const W = svg.clientWidth || 320, Hh = 120, P = 8;
    svg.setAttribute("viewBox", `0 0 ${W} ${Hh}`);
    const fill = (m) => { let last = null; return dates.map((t) => (m.has(t) ? (last = m.get(t)) : last)); };
    const va = fill(a), vb = fill(b);
    const all = [...va, ...vb].filter((x) => x != null);
    let lo = Math.min(...all), hi = Math.max(...all);
    if (hi - lo < 1e-9) { lo -= 1; hi += 1; }
    const x = (i) => P + (i / (dates.length - 1)) * (W - 2 * P), y = (v) => Hh - P - ((v - lo) / (hi - lo)) * (Hh - 2 * P);
    const path = (vs) => vs.map((v, i) => (v == null ? "" : `${i && vs[i - 1] != null ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`)).join("");
    svg.innerHTML = `<line x1="${P}" x2="${W - P}" y1="${y(d.capital)}" y2="${y(d.capital)}" stroke="rgba(255,255,255,.12)" stroke-dasharray="3 5"/>
      <path d="${path(va)}" fill="none" stroke="var(--up)" stroke-width="2.2"/><path d="${path(vb)}" fill="none" stroke="var(--accent2)" stroke-width="2.2"/>`;
    $("duelLegend").innerHTML = `<span><i class="dot" style="background:var(--up)"></i>Bot principal</span><span><i class="dot" style="background:var(--accent2)"></i>Challenger</span>`;
  }
  const ords = (c.orders || []).slice(0, 4);
  $("duelOrders").innerHTML = ords.map((o) => `<div class="item"><div class="coin ${coin(o.symbol)}">${coin(o.symbol)}</div>
    <div class="mid"><div class="t">${coin(o.symbol)}<span class="tag ${o.side}">${o.side.toUpperCase()}</span></div>
    <div class="sub">${new Date(o.date).toLocaleString("fr-FR", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", timeZone: "UTC" })} UTC · ${money(o.price)}&nbsp;$</div></div>
    <div class="right"><div class="t num">${money(o.value)}</div></div></div>`).join("");
}

// ------------------------------------------------------------------ bilans
let PERIOD = 7;
$("periods").addEventListener("click", (e) => {
  const b = e.target.closest("button");
  if (!b) return;
  PERIOD = +b.dataset.p;
  document.querySelectorAll("#periods button").forEach((x) => x.classList.toggle("on", x === b));
  if (DATA && DATA.summary) renderStats(DATA);
});

function renderStats(d) {
  const all = [{ date: d.start, value: d.capital, basket: d.capital }, ...d.curve];
  const pts = PERIOD ? all.slice(-PERIOD - 1) : all;
  const first = pts[0], last = pts[pts.length - 1];
  const r = (a, b) => (b / a - 1) * 100;
  const bot = r(first.value, last.value), mkt = r(first.basket, last.basket);
  const days = [];
  for (let i = 1; i < pts.length; i++) days.push({ date: pts[i].date, r: r(pts[i - 1].value, pts[i].value) });
  const moved = days.filter((x) => Math.abs(x.r) > 1e-9);
  const best = days.reduce((a, x) => (!a || x.r > a.r ? x : a), null);
  const worst = days.reduce((a, x) => (!a || x.r < a.r ? x : a), null);
  const pos = moved.filter((x) => x.r > 0).length;
  const short = { day: "numeric", month: "short" };
  $("statsRange").textContent = `${dfmt(first.date, short)} → ${dfmt(last.date, short)}`;
  const tile = (k, v, s) => `<div class="stat"><div class="k">${k}</div><div class="v num">${v}</div>${s ? `<div class="s">${s}</div>` : ""}</div>`;
  $("statsGrid").innerHTML = [
    tile("Le bot", `<span class="${cls(bot)}">${pct(bot)}</span>`, `<span class="${cls(last.value - first.value)}">${last.value - first.value >= 0 ? "+" : "−"}${money(Math.abs(last.value - first.value))} USDT</span>`),
    tile("Le marché", `<span class="${cls(mkt)}">${pct(mkt)}</span>`, `<span class="${bot >= mkt ? "up" : "down"}">${bot >= mkt ? "bot devant" : "bot derrière"}</span>`),
    tile("Meilleur jour", best && best.r > 0 ? `<span class="up">${pct(best.r)}</span>` : "—", best && best.r > 0 ? `<span class="flat">${dfmt(best.date, short)}</span>` : ""),
    tile("Pire jour", worst && worst.r < 0 ? `<span class="down">${pct(worst.r)}</span>` : "—", worst && worst.r < 0 ? `<span class="flat">${dfmt(worst.date, short)}</span>` : ""),
    tile("Jours gagnants", moved.length ? `${pos}<small style="font-size:13px;color:var(--muted)"> / ${moved.length}</small>` : "—",
      `<span class="flat">${days.length - moved.length ? `${days.length - moved.length} j en cash` : `sur ${days.length} jours`}</span>`),
    tile("Pire chute", `<span class="down">${neg1(maxDD(pts.map((x) => x.value)))}</span>`, `<span class="flat">marché ${neg1(maxDD(pts.map((x) => x.basket)))}</span>`),
  ].join("");
  renderMonths(all);
}

function maxDD(vals) {
  let peak = -Infinity, dd = 0;
  for (const v of vals) { peak = Math.max(peak, v); dd = Math.max(dd, (1 - v / peak) * 100); }
  return dd;
}

function renderMonths(all) {
  const by = new Map();
  for (const p of all) {
    const k = p.date.slice(0, 7);
    if (!by.has(k)) by.set(k, { first: p, last: p });
    by.get(k).last = p;
  }
  const keys = [...by.keys()];
  const rows = keys.map((k, i) => {
    const start = i ? by.get(keys[i - 1]).last : by.get(k).first;
    const end = by.get(k).last;
    return { k, bot: (end.value / start.value - 1) * 100, mkt: (end.basket / start.basket - 1) * 100 };
  }).filter((x, i) => i > 0 || keys.length === 1 || x.bot !== 0 || x.mkt !== 0).slice(-8);
  if (rows.length < 2) { $("months").innerHTML = ""; return; }
  const top = Math.max(1, ...rows.flatMap((x) => [x.bot, x.mkt])), bottom = Math.min(0, ...rows.flatMap((x) => [x.bot, x.mkt]));
  const span = top - bottom, zero = (top / span) * 100;
  const bar = (v, c) => {
    const h = Math.max(2, (Math.abs(v) / span) * 100);
    return v >= 0
      ? `<i style="height:${h}%;background:${c};position:absolute;bottom:${100 - zero}%;${c === "var(--basket)" ? "right:8%" : "left:8%"}"></i>`
      : `<i style="height:${h}%;background:${c};position:absolute;top:${zero}%;${c === "var(--basket)" ? "right:8%" : "left:8%"};border-radius:2px 2px 4px 4px;opacity:.85"></i>`;
  };
  $("months").innerHTML = `<div class="legend" style="margin-top:16px"><span><i class="dot" style="background:var(--up)"></i>Bot</span><span><i class="dot" style="background:var(--basket)"></i>Marché</span><span>par mois</span></div>
    <div class="months">${rows.map((x) => `
      <div class="m"><div class="pair"><div class="zero" style="top:${zero}%"></div>${bar(x.bot, x.bot >= 0 ? "var(--up)" : "var(--down)")}${bar(x.mkt, "var(--basket)")}</div>
      <div class="lbl">${new Date(x.k + "-01T00:00:00Z").toLocaleDateString("fr-FR", { month: "short", timeZone: "UTC" }).replace(".", "")}</div></div>`).join("")}</div>`;
}

// ------------------------------------------------------------------ graphique
function drawChart(curve) {
  const svg = $("chart");
  const pts0 = [{ date: DATA.start, value: DATA.capital, basket: DATA.capital }, ...curve];
  const pts = RANGE ? pts0.slice(-RANGE - 1) : pts0;
  const W = svg.clientWidth || 340, H = 180, P = 10;
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  if (pts.length < 2) { svg.innerHTML = ""; $("chartDates").innerHTML = ""; return; }
  const sh = { day: "numeric", month: "short" };
  $("chartDates").innerHTML = `<span>${dfmt(pts[0].date, sh)}</span><span>${dfmt(pts[pts.length - 1].date, sh)}</span>`;
  const rb = (pts[pts.length - 1].value / pts[0].value - 1) * 100, rm = (pts[pts.length - 1].basket / pts[0].basket - 1) * 100;
  svg.setAttribute("aria-label", `Du ${dfmt(pts[0].date)} au ${dfmt(pts[pts.length - 1].date)} : bot ${pct(rb)}, marché ${pct(rm)}`);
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
