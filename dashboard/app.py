"""Dashboard local de suivi des simulations copybot (Streamlit + Plotly).

Lancement :
    .venv\\Scripts\\streamlit.exe run dashboard/app.py

Il lit uniquement les dossiers d'exports produits par ``copybot run``
(``outputs/<simulation>/``) : aucun calcul de trading, aucun accès réseau.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:  # permet de lancer le dashboard sans installation
    sys.path.insert(0, str(ROOT / "src"))

from copybot.tracking.runs import (  # noqa: E402
    RunLoadError,
    list_runs,
    list_sweeps,
    load_run,
    load_sweep,
    rejections_by_stage_reason,
)

# --------------------------------------------------------------------------- #
# Couleurs : ordre catégoriel fixe (palette de référence validée), jamais recyclé.
# Une couleur suit toujours la même entité (une étape de refus garde sa couleur).
# --------------------------------------------------------------------------- #
SERIES = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100"]  # bleu, orange, aqua, jaune
LOSS = "#e34948"  # rouge (série) : drawdown et pertes
NEUTRAL = "#8a8985"
STAGE_ORDER = ["ingestion", "parser", "risk", "broker"]
STAGE_LABELS = {"ingestion": "Ingestion", "parser": "Parseur", "risk": "Risque", "broker": "Courtier"}
STAGE_COLORS = dict(zip(STAGE_ORDER, SERIES))
KIND_ORDER = ["CHANNEL", "DISCLOSURE", "PORTFOLIO"]
KIND_LABELS = {"CHANNEL": "Canal", "DISCLOSURE": "Déclarations", "PORTFOLIO": "Portefeuille"}
KIND_COLORS = dict(zip(KIND_ORDER, SERIES))
MAX_COMPARE = 3  # au-delà, les couleurs ne restent plus distinguables
# Palette complète (8 teintes, ordre fixe) pour les lignes des scénarios de latence.
SCENARIO_COLORS = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6", "#e34948"]

st.set_page_config(page_title="Copybot — suivi des simulations", page_icon="📈", layout="wide")


# --------------------------------------------------------------------------- #
# Outils
# --------------------------------------------------------------------------- #


def money(x, cur: str = "$", signed: bool = False) -> str:
    if x is None or pd.isna(x):
        return "—"
    s = f"{float(x):+,.2f}" if signed else f"{float(x):,.2f}"
    return s.replace(",", " ").replace(".", ",") + f" {cur}"


def pct(x, signed: bool = False) -> str:
    if x is None or pd.isna(x):
        return "—"
    s = f"{float(x):+.2f}" if signed else f"{float(x):.2f}"
    return s.replace(".", ",") + " %"


def base_layout(fig: go.Figure, height: int = 360, y_title: str = "", dates: bool = False) -> go.Figure:
    fig.update_layout(
        height=height,
        margin=dict(l=10, r=10, t=30, b=10),
        hovermode="x unified",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0, traceorder="normal"),
        yaxis_title=y_title,
        xaxis=dict(showgrid=False),
        yaxis=dict(gridcolor="rgba(128,128,128,0.18)", zeroline=False),
        bargap=0.35,
    )
    if dates:  # format numérique : évite les noms de mois en anglais
        fig.update_xaxes(tickformat="%d/%m/%y", hoverformat="%d/%m/%Y %H:%M")
    return fig


def chart(fig: go.Figure) -> None:
    st.plotly_chart(fig, width="stretch", theme="streamlit", config={"displaylogo": False, "locale": "fr"})


@st.cache_data(show_spinner=False)
def cached_load(path: str, mtime: float):  # mtime : recharge si le dossier change
    return load_run(path)


def load(path: Path):
    return cached_load(str(path), (path / "summary.json").stat().st_mtime)


# --------------------------------------------------------------------------- #
# Vue « Impact de la latence » (dossiers créés par copybot sweep-latency)
# --------------------------------------------------------------------------- #


def render_latency(base: Path) -> None:
    sweeps = list_sweeps(base)
    st.title("Impact de la latence")
    if not sweeps:
        st.write(f"Aucune comparaison de latences dans `{base}`. Lancez par exemple :")
        st.code(r".\.venv\Scripts\copybot.exe sweep-latency --seeds 42-61", language="powershell")
        return
    names = {p.relative_to(base).as_posix() if p != base else p.name: p for p in sweeps}
    chosen_name = st.sidebar.selectbox("Comparaison", list(names))
    try:
        data = load_sweep(names[chosen_name])
    except RunLoadError as exc:
        st.error(str(exc))
        return

    st.caption(
        f"`{chosen_name}` · {data.seeds} graine(s) · mêmes prix et mêmes signaux pour chaque scénario ; "
        "seuls la latence d'exécution et, pour « trade d'origine », le retard de la source changent."
    )
    st.info(
        "**Coût du retard** : écart moyen entre le prix obtenu et le prix au moment du trade d'origine, "
        "en points de base (100 pb = 1 %), positif = défavorable. Il additionne le retard de la source "
        "(ex. déclaration publiée 45 jours après), la latence d'exécution et le slippage.",
        icon="⏱️",
    )

    table = data.aggregate if data.multi_seed else data.comparison
    order = list(table["short"])
    if "informed" in table and (table["informed"] == "oui").any():
        st.success(
            "**Mode « source informée »** : après chaque trade d'origine, le prix dérive dans le sens "
            "du trade (avantage qui s'estompe avec une demi-vie). Ici, les signaux ont une vraie valeur : "
            "le retard a donc un coût réel.",
            icon="🧠",
        )
    else:
        st.caption(
            "Prix en marche aléatoire : les signaux copiés n'apportent aucune information. "
            "Comparez avec une comparaison lancée avec `--informed`."
        )

    if data.multi_seed:
        agg = data.aggregate
        st.subheader("Écart de rendement apparié avec « 0 · publication »")
        st.caption(
            "Même graine = mêmes prix : l'écart isole l'effet du retard. Barres d'erreur : ± 2 erreurs "
            "types (≈ intervalle de confiance à 95 %). Une barre qui croise 0 = effet non distinguable "
            "du hasard."
        )
        diff = agg[agg["scenario"] != agg["baseline"]]
        err = 2 * diff["return_diff_vs_baseline_std"] / diff["seeds"] ** 0.5
        fig = go.Figure(
            go.Bar(
                x=diff["short"],
                y=diff["return_diff_vs_baseline_mean"],
                marker_color=SERIES[0],
                error_y=dict(type="data", array=err, color=NEUTRAL, thickness=1.5, width=6),
                customdata=diff[["return_diff_vs_baseline_std", "return_diff_vs_baseline_t"]],
                hovertemplate="%{x} : %{y:+.2f} pt<br>écart-type %{customdata[0]:.2f}, t = %{customdata[1]:.2f}"
                "<extra></extra>",
            )
        )
        fig.add_hline(y=0, line=dict(color=NEUTRAL, width=1))
        fig.update_layout(hovermode="closest", showlegend=False)
        chart(base_layout(fig, 320, "points de %"))

        st.subheader(f"Rendement par graine ({data.seeds} tirages des prix)")
        comp = data.comparison
        fig = go.Figure()
        for short in order:
            vals = comp.loc[comp["short"] == short, "total_return_pct"]
            fig.add_trace(
                go.Box(
                    y=vals,
                    name=short,
                    marker_color=SERIES[0],
                    line=dict(width=1.5),
                    boxpoints="all",
                    jitter=0.4,
                    pointpos=0,
                    marker=dict(size=5, opacity=0.5),
                    hovertemplate="%{y:.2f} %<extra>" + short + "</extra>",
                )
            )
        fig.update_layout(hovermode="closest", showlegend=False)
        chart(base_layout(fig, 340, "rendement %"))
        cost_cols = {k: f"delay_cost_bps_{k.lower()}_mean" for k in KIND_ORDER}
    else:
        comp = data.comparison
        st.warning(
            "Une seule graine = un seul tirage des prix : les écarts ci-dessous peuvent être du pur hasard. "
            "Relancez avec `--seeds 42-61` pour une conclusion fiable.",
            icon="⚠️",
        )
        st.subheader("Rendement par scénario")
        fig = go.Figure(
            go.Bar(
                x=comp["short"],
                y=comp["total_return_pct"],
                marker_color=SERIES[0],
                hovertemplate="%{x} : %{y:.2f} %<extra></extra>",
            )
        )
        fig.add_hline(y=0, line=dict(color=NEUTRAL, width=1))
        fig.update_layout(hovermode="closest", showlegend=False)
        chart(base_layout(fig, 300, "rendement %"))

        curves = []
        for _, row in comp.iterrows():
            run_dir = data.path / str(row["run_dir"])
            if (run_dir / "equity_curve.csv").is_file():
                curves.append((row["short"], load(run_dir).equity))
        if curves:
            st.subheader("Courbes du capital")
            fig = go.Figure()
            for i, (name, eq) in enumerate(curves[: len(SCENARIO_COLORS)]):
                fig.add_trace(
                    go.Scatter(
                        x=eq["time"],
                        y=eq["equity"],
                        name=name,
                        mode="lines",
                        line=dict(color=SCENARIO_COLORS[i], width=2),
                        hovertemplate="%{y:,.2f}<extra>" + name + "</extra>",
                    )
                )
            chart(base_layout(fig, 380, "capital", dates=True))
        cost_cols = {k: f"delay_cost_bps_{k.lower()}" for k in KIND_ORDER}

    st.subheader("Coût moyen du retard par source")
    st.caption(
        "⚠️ Mesuré seulement sur les ordres **exécutés**. Les garde-fous filtrent les signaux de façon "
        "non aléatoire (ex. un achat est refusé par la limite de position quand le prix a déjà monté) : "
        "une valeur « favorable » peut venir de ce biais de sélection, pas d'un avantage réel. "
        "Voir le README, section « Analyse de l'impact de la latence »."
    )
    fig = go.Figure()
    for kind in KIND_ORDER:
        col = cost_cols[kind]
        if col in table and table[col].notna().any():
            fig.add_bar(
                x=table["short"],
                y=table[col],
                name=KIND_LABELS[kind],
                marker_color=KIND_COLORS[kind],
                hovertemplate="%{x} : %{y:.1f} pb<extra>" + KIND_LABELS[kind] + "</extra>",
            )
    fig.add_hline(y=0, line=dict(color=NEUTRAL, width=1))
    fig.update_layout(barmode="group", hovermode="closest")
    chart(base_layout(fig, 340, "points de base"))

    st.subheader("Tableau")
    st.dataframe(table, width="stretch", hide_index=True)
    st.caption(f"Fichiers : `{data.path}`")


# --------------------------------------------------------------------------- #
# Barre latérale : choix du dossier et des simulations
# --------------------------------------------------------------------------- #

st.sidebar.title("📈 Copybot")
st.sidebar.caption("Suivi des simulations (paper trading)")
default_base = str(ROOT / "outputs")
base = Path(
    st.sidebar.text_input(
        "Dossier des résultats",
        value=default_base,
        help="Dossier contenant les sous-dossiers créés par « copybot run », ou directement un dossier de simulation.",
    )
)
view = st.sidebar.radio("Vue", ["Simulation", "Impact de la latence"], horizontal=True)
if st.sidebar.button("🔄 Actualiser la liste", width="stretch"):
    st.cache_data.clear()
    st.rerun()

if view == "Impact de la latence":
    render_latency(base)
    st.stop()

runs = list_runs(base)

if not runs:
    st.title("Aucune simulation trouvée")
    st.write(f"Aucun dossier de simulation dans `{base}`.")
    st.code(".\\.venv\\Scripts\\copybot.exe run", language="powershell")
    st.stop()

labels = {r.label: r for r in runs}
default_idx = next((i for i, r in enumerate(runs) if r.name == "demo-seed42-lat0"), 0)
chosen = labels[st.sidebar.selectbox("Simulation", list(labels), index=default_idx)]
others = [lbl for lbl in labels if lbl != chosen.label]
compare = st.sidebar.multiselect(
    f"Comparer avec (max {MAX_COMPARE - 1})",
    others,
    max_selections=MAX_COMPARE - 1,
    placeholder="Aucune",
    help="Superpose les courbes de capital, par ex. pour comparer des latences.",
)

try:
    run = load(chosen.path)
except RunLoadError as exc:
    st.error(str(exc))
    st.stop()

s = run.summary
cur = "$" if s.get("currency") == "USD" else s.get("currency", "")
c = s["counts"]

# --------------------------------------------------------------------------- #
# En-tête et indicateurs
# --------------------------------------------------------------------------- #

st.title("Suivi de la simulation")
st.caption(
    f"`{run.info.name}` · {s['start'][:10]} → {s['end'][:10]} · graine {s['seed']} · "
    f"latence {s['latency_seconds']} s · {run.journal_lines} lignes de journal"
    + (" · 🧠 source informée" if s.get("informed_signals") else "")
)
st.info(
    "**Simulation uniquement** : portefeuille fictif, sans levier ni vente à découvert. "
    "Les signaux et les prix sont inventés ; rien ici n'est un conseil d'investissement.",
    icon="🧪",
)

# Deux rangées de trois : les montants restent lisibles même sur un écran étroit.
k = st.columns(3, border=True) + st.columns(3, border=True)
k[0].metric("Capital final", money(s["final_equity"], cur), pct(s["total_return_pct"], signed=True))
k[1].metric("PnL réalisé", money(s["realized_pnl"], cur, signed=True))
k[2].metric("PnL latent", money(s["unrealized_pnl"], cur, signed=True))
k[3].metric("Drawdown maximal", pct(s["max_drawdown_pct"]))
k[4].metric(
    "Exécutions", f"{c['fills']}", f"dont {c['stop_loss_fills']} stop-loss", delta_color="off", delta_arrow="off"
)
k[5].metric("Refus", f"{c['rejections']}", f"sur {c['signals']} signaux", delta_color="off", delta_arrow="off")
if s.get("kill_switch_at"):
    st.error(f"⛔ **Arrêt d'urgence** déclenché le {s['kill_switch_at']} : plus aucun achat ensuite.")

tab_cap, tab_pos, tab_ord, tab_rej, tab_cfg = st.tabs(
    ["Capital", "Positions", "Ordres et exécutions", "Refus", "Configuration"]
)

# --------------------------------------------------------------------------- #
# Capital
# --------------------------------------------------------------------------- #

with tab_cap:
    eq = run.equity
    initial = float(s["initial_capital"])
    fig = go.Figure()
    fig.add_hline(y=initial, line=dict(color=NEUTRAL, width=1, dash="dot"))
    series = [(run.info.name, eq)]
    for lbl in compare:
        try:
            series.append((labels[lbl].name, load(labels[lbl].path).equity))
        except RunLoadError as exc:
            st.warning(str(exc))
    for i, (name, df) in enumerate(series):
        fig.add_trace(
            go.Scatter(
                x=df["time"],
                y=df["equity"],
                name=name,
                mode="lines",
                line=dict(color=SERIES[i], width=2),
                hovertemplate="%{y:,.2f} " + cur + "<extra>" + name + "</extra>",
            )
        )
    if s.get("kill_switch_at"):
        ks = pd.Timestamp(s["kill_switch_at"])
        fig.add_vline(x=ks, line=dict(color=LOSS, width=1, dash="dash"))
        fig.add_annotation(
            x=ks, y=1, yref="paper", text="arrêt d'urgence", showarrow=False, xanchor="left", font=dict(color=LOSS)
        )
    fig.update_layout(showlegend=len(series) > 1)
    st.subheader("Courbe du capital" + (" (comparaison)" if len(series) > 1 else ""))
    st.caption(
        f"Pointillés : capital initial ({money(initial, cur)}). "
        "Pour comparer des latences, choisissez d'autres simulations dans la barre latérale."
    )
    chart(base_layout(fig, 380, f"Capital ({cur})", dates=True))

    dd = go.Figure(
        go.Scatter(
            x=eq["time"],
            y=-eq["drawdown_pct"],
            mode="lines",
            fill="tozeroy",
            name="Drawdown",
            line=dict(color=LOSS, width=2),
            fillcolor="rgba(227,73,72,0.15)",
            hovertemplate="%{y:.2f} %<extra>drawdown</extra>",
        )
    )
    max_dd = float(s.get("settings", {}).get("risk", {}).get("max_drawdown_pct", 0) or 0)
    if max_dd:
        dd.add_hline(
            y=-max_dd,
            line=dict(color=NEUTRAL, width=1, dash="dot"),
            annotation_text=f"seuil d'arrêt d'urgence (−{max_dd:g} %)",
            annotation_position="bottom left",
        )
    dd.update_layout(showlegend=False)
    st.subheader("Drawdown (baisse depuis le plus haut)")
    chart(base_layout(dd, 220, "%", dates=True))

    with st.expander("Tableau de la courbe du capital"):
        st.dataframe(eq, width="stretch", hide_index=True)

# --------------------------------------------------------------------------- #
# Positions
# --------------------------------------------------------------------------- #

with tab_pos:
    pos = run.positions
    if pos.empty:
        st.write("Aucune position.")
    else:
        pos = pos.assign(market_value=pos["quantity"] * pos["last_price"])
        open_pos = pos[pos["quantity"] > 0]
        left, right = st.columns([3, 2])
        with left:
            st.subheader("PnL par symbole")
            fig = go.Figure()
            fig.add_bar(
                x=pos["symbol"],
                y=pos["realized_pnl"],
                name="Réalisé",
                marker_color=SERIES[0],
                hovertemplate="%{x} : %{y:,.2f} " + cur + "<extra>réalisé</extra>",
            )
            fig.add_bar(
                x=pos["symbol"],
                y=pos["unrealized_pnl"],
                name="Latent",
                marker_color=SERIES[1],
                hovertemplate="%{x} : %{y:,.2f} " + cur + "<extra>latent</extra>",
            )
            fig.update_layout(barmode="group", hovermode="closest")
            fig.add_hline(y=0, line=dict(color=NEUTRAL, width=1))
            chart(base_layout(fig, 340, cur))
        with right:
            st.subheader("Positions ouvertes")
            if open_pos.empty:
                st.write("Aucune position ouverte en fin de simulation.")
            else:
                fig = go.Figure(
                    go.Bar(
                        y=open_pos["symbol"],
                        x=open_pos["market_value"],
                        orientation="h",
                        marker_color=SERIES[0],
                        name="Valeur",
                        hovertemplate="%{y} : %{x:,.2f} " + cur + "<extra></extra>",
                    )
                )
                fig.update_layout(hovermode="closest", showlegend=False, yaxis=dict(autorange="reversed"))
                chart(base_layout(fig, 340, ""))
        st.dataframe(
            pos,
            width="stretch",
            hide_index=True,
            column_config={
                "symbol": "Symbole",
                "quantity": "Quantité",
                "avg_cost": "Coût moyen",
                "last_price": "Dernier prix",
                "stop_loss": "Stop-loss",
                "realized_pnl": st.column_config.NumberColumn("PnL réalisé", format="%.2f"),
                "unrealized_pnl": st.column_config.NumberColumn("PnL latent", format="%.2f"),
                "market_value": st.column_config.NumberColumn("Valeur", format="%.2f"),
            },
        )

# --------------------------------------------------------------------------- #
# Ordres et exécutions
# --------------------------------------------------------------------------- #

with tab_ord:
    orders, fills = run.orders, run.fills
    if orders.empty:
        st.write("Aucun ordre.")
    else:
        f1, f2, f3 = st.columns(3)
        statuses = sorted(orders["status"].unique())
        kinds = [k_ for k_ in KIND_ORDER if k_ in set(orders["source_kind"])]
        sel_status = f1.multiselect("Statut", statuses, default=statuses)
        sel_kind = f2.multiselect("Source", kinds, default=kinds, format_func=lambda k_: KIND_LABELS.get(k_, k_))
        sel_sym = f3.multiselect("Symbole", sorted(orders["symbol"].unique()), placeholder="Tous")
        view = orders[orders["status"].isin(sel_status) & orders["source_kind"].isin(sel_kind)]
        if sel_sym:
            view = view[view["symbol"].isin(sel_sym)]

        st.subheader("Coût d'exécution par ordre (retard + slippage)")
        st.caption(
            "Écart entre le prix obtenu et le prix au moment de la décision, en points de base. Positif = défavorable."
        )
        fig = go.Figure()
        filled = view[view["status"] == "FILLED"]
        for kind in kinds:
            part = filled[filled["source_kind"] == kind]
            if part.empty:
                continue
            fig.add_trace(
                go.Scatter(
                    x=part["filled_at"],
                    y=part["cost_vs_reference_bps"],
                    mode="markers",
                    name=KIND_LABELS[kind],
                    marker=dict(color=KIND_COLORS[kind], size=10, line=dict(width=2, color="rgba(255,255,255,0.9)")),
                    customdata=part[["symbol", "action", "quantity", "fill_price"]],
                    hovertemplate=(
                        "%{customdata[1]} %{customdata[2]} %{customdata[0]} à %{customdata[3]}"
                        "<br>coût : %{y} pb<extra>" + KIND_LABELS[kind] + "</extra>"
                    ),
                )
            )
        fig.add_hline(y=0, line=dict(color=NEUTRAL, width=1))
        fig.update_layout(hovermode="closest")
        chart(base_layout(fig, 300, "points de base", dates=True))

        st.subheader(f"Ordres ({len(view)})")
        st.dataframe(
            view,
            width="stretch",
            hide_index=True,
            column_config={
                "requested_at": st.column_config.DatetimeColumn("Décision", format="YYYY-MM-DD HH:mm"),
                "execute_at": st.column_config.DatetimeColumn("Exécution prévue", format="YYYY-MM-DD HH:mm"),
                "filled_at": st.column_config.DatetimeColumn("Exécuté", format="YYYY-MM-DD HH:mm"),
            },
        )
    st.subheader(f"Exécutions ({len(fills)})")
    if not fills.empty:
        st.caption(
            "`STOP_LOSS` : ventes déclenchées par un stop-loss (sans latence, au prix d'ouverture en cas de saut)."
        )
        st.dataframe(
            fills,
            width="stretch",
            hide_index=True,
            column_config={
                "filled_at": st.column_config.DatetimeColumn("Exécuté", format="YYYY-MM-DD HH:mm"),
            },
        )

# --------------------------------------------------------------------------- #
# Refus
# --------------------------------------------------------------------------- #

with tab_rej:
    rej = run.rejections
    if rej.empty:
        st.write("Aucun refus.")
    else:
        stages = [st_ for st_ in STAGE_ORDER if st_ in set(rej["stage"])]
        cols = st.columns(len(STAGE_ORDER))
        for col, stage in zip(cols, STAGE_ORDER):
            col.metric(STAGE_LABELS[stage], int((rej["stage"] == stage).sum()))

        table = rejections_by_stage_reason(rej)
        order = table.groupby("reason")["count"].sum().sort_values(ascending=True).index.tolist()
        st.subheader("Refus par raison et par étape")
        fig = go.Figure()
        for stage in stages:
            part = table[table["stage"] == stage]
            fig.add_bar(
                y=part["reason"],
                x=part["count"],
                orientation="h",
                name=STAGE_LABELS[stage],
                marker=dict(color=STAGE_COLORS[stage], line=dict(width=2, color="rgba(255,255,255,0.9)")),
                hovertemplate="%{y} : %{x}<extra>" + STAGE_LABELS[stage] + "</extra>",
            )
        fig.update_layout(barmode="stack", hovermode="closest", yaxis=dict(categoryorder="array", categoryarray=order))
        chart(base_layout(fig, max(260, 34 * len(order) + 80), ""))

        f1, f2 = st.columns(2)
        sel_stage = f1.multiselect("Étape", stages, default=stages, format_func=STAGE_LABELS.get)
        sel_reason = f2.multiselect("Raison", sorted(rej["reason"].unique()), placeholder="Toutes")
        view = rej[rej["stage"].isin(sel_stage)]
        if sel_reason:
            view = view[view["reason"].isin(sel_reason)]
        st.subheader(f"Détail des refus ({len(view)})")
        st.dataframe(
            view[["at", "stage", "reason", "message", "source", "raw_signal"]],
            width="stretch",
            hide_index=True,
            column_config={
                "at": st.column_config.DatetimeColumn("Quand", format="YYYY-MM-DD HH:mm"),
                "stage": "Étape",
                "reason": "Raison",
                "message": "Explication",
                "source": "Source",
                "raw_signal": "Signal d'origine",
            },
        )

# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #

with tab_cfg:
    left, right = st.columns(2)
    with left:
        st.subheader("Métriques")
        st.json({k_: v for k_, v in s.items() if k_ != "settings"}, expanded=False)
    with right:
        st.subheader("Configuration de la simulation")
        st.json(s.get("settings", {}), expanded=False)
    st.caption(f"Fichiers : `{run.info.path}`")
