"""Évolution sous contrôle (docs/evolution_protocol.md) : revue trimestrielle, pistes, promotion et
élimination des challengers. Tout est en argent FICTIF. Ce module PROPOSE et MESURE ; il ne modifie
jamais une stratégie, un réglage ni un journal.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from copybot.backtest.research_v2 import max_drawdown_pct
from copybot.forward.carnet import Carnet

DUEL_START = date(2026, 12, 9)
REVIEW_EVERY = timedelta(days=91)
MIN_DAYS = 182
MIN_CYCLES = 30
DD_MARGIN = Decimal(10)  # P2
ELIM_DD = Decimal(50)  # E1
ELIM_MARKET = Decimal(20)  # E2, points sous le marché
ELIM_MAIN = Decimal(10)  # E2, points sous le bot principal

# Table FIXE des pistes (section 4 du protocole)
PISTES = {
    "frais": "Réduire le nombre d'ordres : signaux plus lents, ou rester investi plus longtemps.",
    "sortie_marche": "Réduire le nombre d'ordres : signaux plus lents, ou rester investi plus longtemps.",
    "grosse_perte": "Sortir plus tôt sur une perte (stop), à tester comme nouvelle idée.",
    "chute": "Réduire la taille quand la volatilité monte (comme le bot principal).",
    "retard_marche": "Filtre de tendance plus réactif, ou une part minimale toujours investie.",
    "hausse_ratee": "Filtre de tendance plus réactif, ou une part minimale toujours investie.",
    "donnees": "Problème technique : vérifier la tâche quotidienne, pas la stratégie.",
}
KIND_FR = {
    "grosse_perte": "grosses pertes",
    "frais": "gains mangés par les frais",
    "sortie_marche": "ventes au marché (limite ratée)",
    "chute": "chutes depuis un sommet",
    "retard_marche": "retards sur le marché",
    "hausse_ratee": "hausses ratées",
    "donnees": "problèmes de données",
}


def reviews(today: date) -> tuple[date | None, date]:
    """(dernière revue passée ou None, prochaine revue)."""
    k = max(0, (today - DUEL_START) // REVIEW_EVERY)
    last = DUEL_START + k * REVIEW_EVERY
    if last <= DUEL_START or last > today:
        return None, DUEL_START + REVIEW_EVERY
    return last, last + REVIEW_EVERY


@dataclass
class Bot:
    name: str
    capital: Decimal
    days: list[tuple[date, Decimal]]
    carnet: Carnet


def _ret(capital: Decimal, values: list[Decimal]) -> Decimal:
    return (values[-1] / capital - 1) * 100 if values else Decimal(0)


def _fr(x: Decimal) -> str:
    return str(x.quantize(Decimal("0.1"))).replace(".", ",")


def _crit(code: str, label: str, ok: bool | None, detail: str) -> dict[str, Any]:
    return {"code": code, "label": label, "ok": ok, "detail": detail}


def duel(main: Bot, chal: Bot, market: list[Decimal] | None) -> dict[str, Any]:
    """Règles de promotion et d'élimination, sur les jours communs aux deux bots."""
    common = sorted({d for d, _ in main.days} & {d for d, _ in chal.days})
    m = dict(main.days)
    c = dict(chal.days)
    mv = [main.capital] + [m[d] for d in common]
    cv = [chal.capital] + [c[d] for d in common]
    n = len(common)
    closed = chal.carnet.stats.get("closed", 0) if chal.carnet.stats else 0
    if n == 0:
        return {"days": 0, "closed": closed, "status": "en attente", "criteria": [], "elimination": []}
    m_ret, c_ret = _ret(main.capital, mv[1:]), _ret(chal.capital, cv[1:])
    m_dd, c_dd = max_drawdown_pct(mv), max_drawdown_pct(cv)
    mk = None
    if market and len(market) >= n:
        mkv = [chal.capital] + market[:n]
        mk = {"ret": _ret(chal.capital, mkv[1:]), "dd": max_drawdown_pct(mkv)}
    old = n >= MIN_DAYS and closed >= MIN_CYCLES
    wait = None if not old else True
    p1 = cv[-1] > mv[-1] * chal.capital / main.capital
    p2 = c_dd <= m_dd + DD_MARGIN
    p3 = mk is not None and (c_ret > mk["ret"] or c_dd <= mk["dd"] / 2)
    criteria = [
        _crit(
            "age",
            f"Au moins {MIN_DAYS} jours et {MIN_CYCLES} allers-retours",
            old,
            f"{n} jours, {closed} allers-retours terminés",
        ),
        _crit(
            "P1",
            "Finit plus haut que le bot principal",
            p1 if wait else None,
            f"challenger {_fr(c_ret)} % contre {_fr(m_ret)} %",
        ),
        _crit(
            "P2",
            "Pire chute pas plus profonde que le principal + 10 points",
            p2 if wait else None,
            f"−{_fr(c_dd)} % contre −{_fr(m_dd)} %",
        ),
        _crit(
            "P3",
            "Bat le marché, ou chute moitié moins forte",
            p3 if wait else None,
            "marché inconnu" if mk is None else f"marché {_fr(mk['ret'])} % (pire chute −{_fr(mk['dd'])} %)",
        ),
    ]
    e1 = c_dd >= ELIM_DD
    e2 = n >= MIN_DAYS and mk is not None and mk["ret"] - c_ret >= ELIM_MARKET and m_ret - c_ret >= ELIM_MAIN
    elimination = [
        _crit("E1", "Chute de 50 % depuis un sommet", e1, f"pire chute −{_fr(c_dd)} %"),
        _crit(
            "E2",
            "Après 182 jours : 20 points sous le marché et 10 sous le principal",
            e2 if n >= MIN_DAYS else None,
            f"{n} jours sur {MIN_DAYS}",
        ),
    ]
    if e1 or e2:
        status = "éliminé (règle E1 ou E2)"
    elif old and p1 and p2 and p3:
        status = "promotion possible (P1, P2 et P3 remplies)"
    elif not old:
        status = f"trop tôt pour juger ({n} / {MIN_DAYS} jours, {closed} / {MIN_CYCLES} allers-retours)"
    else:
        status = "ne remplit pas encore toutes les conditions de promotion"
    return {"days": n, "closed": closed, "status": status, "criteria": criteria, "elimination": elimination}


def pistes(carnets: dict[str, Carnet], since: date | None = None) -> list[dict[str, Any]]:
    """Pistes de la table fixe, classées par fréquence des problèmes (depuis ``since`` si donné)."""
    counts: dict[str, int] = {}
    for carnet in carnets.values():
        for i in carnet.incidents:
            if since is None or i.day >= since:
                counts[i.kind] = counts.get(i.kind, 0) + 1
    out, seen = [], set()
    for kind, n in sorted(counts.items(), key=lambda kv: -kv[1]):
        text = PISTES.get(kind)
        if text is None or text in seen:
            continue
        seen.add(text)
        out.append({"kind": kind, "label": KIND_FR.get(kind, kind), "count": n, "piste": text})
    return out


def status(main: Bot, chal: Bot | None, market: list[Decimal] | None, today: date) -> dict[str, Any]:
    last, nxt = reviews(today)
    carnets = {main.name: main.carnet}
    if chal:
        carnets[chal.name] = chal.carnet
    return {
        "duel_start": DUEL_START.isoformat(),
        "last_review": last.isoformat() if last else None,
        "next_review": nxt.isoformat(),
        "days_to_review": (nxt - today).days,
        "duel": duel(main, chal, market) if chal else None,
        "pistes": pistes(carnets, since=last - REVIEW_EVERY if last else None),
        "rule": "Le système propose, tu décides : rien n'est changé automatiquement.",
    }


def render_review(ev: dict[str, Any], bots: dict[str, Carnet], today: date) -> str:
    lines = [
        f"# Revue du suivi fictif — {today.isoformat()}",
        "",
        "Règles : `docs/evolution_protocol.md`. Argent FICTIF uniquement. Cette revue ne change rien : "
        "elle propose des pistes, une personne décide.",
        "",
        "## Bilan par bot",
        "",
        "| bot | ordres | allers-retours | gagnants | gain moyen | perte moyenne | frais | problèmes (info / attention / alerte) |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for name, c in bots.items():
        s = c.stats
        pb = s.get("problems", {})
        lines.append(
            f"| {name} | {s.get('orders', 0)} | {s.get('closed', 0)} | {s.get('win_rate_pct') or '—'} % | "
            f"{s.get('avg_win_pct') or '—'} % | {s.get('avg_loss_pct') or '—'} % | {s.get('fees', 0)} USDT | "
            f"{pb.get('info', 0)} / {pb.get('attention', 0)} / {pb.get('alerte', 0)} |"
        )
    lines += ["", "## Problèmes les plus fréquents et pistes", ""]
    if not ev["pistes"]:
        lines.append("Aucun problème notable : aucune piste.")
    for p in ev["pistes"]:
        lines.append(f"- **{p['label']}** ({p['count']}) → {p['piste']}")
    d = ev.get("duel")
    if d:
        lines += ["", f"## Duel : {d['status']}", ""]
        for c in d["criteria"] + d["elimination"]:
            mark = "—" if c["ok"] is None else ("oui" if c["ok"] else "non")
            lines.append(f"- {c['code']} {c['label']} : **{mark}** ({c['detail']})")
    lines += ["", f"Prochaine revue : {ev['next_review']}.", ""]
    return "\n".join(lines)
