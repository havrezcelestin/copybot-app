"""Alertes sur le téléphone pour le suivi FICTIF : seulement quand il se passe quelque chose d'important.

Principe :
- on compare l'app du jour (``status.json``) à une petite mémoire (``alertes.json``, à côté des
  journaux) pour ne prévenir que des NOUVEAUTÉS : jamais deux fois la même chose ;
- au plus ``MAX_PER_RUN`` messages par jour ; au-delà, un seul message « Et encore… » ;
- envoi par ntfy (application gratuite, sans compte) seulement si un « sujet » est configuré
  (variable d'environnement ``NTFY_TOPIC``, gardée secrète dans GitHub). Sans sujet : rien ne part,
  la mémoire avance quand même (pas de rafale d'anciennes nouvelles le jour où on active) ;
- le tout premier envoi est un message de bienvenue, sans rafale d'anciens problèmes.

Contenu des messages : uniquement des chiffres d'argent FICTIF (aucune donnée perso, aucune clé).
"""

from __future__ import annotations

import json
import os
import urllib.request
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

MAX_PER_RUN = 6
RECORD_EVERY_DAYS = 7  # un « nouveau record » au plus une fois par semaine et par bot
REVIEW_REMINDERS = (7, 0)  # jours avant la revue trimestrielle
HISTORY = 20  # derniers messages gardés (affichés dans l'app)
DEFAULT_SERVER = "https://ntfy.sh"
MEMORY_FILE = "alertes.json"
NAMES = {"main": "Bot principal", "challenger": "Challenger"}


@dataclass
class Message:
    title: str
    body: str
    priority: int = 3  # ntfy : 1 (min) à 5 (urgent) ; 3 = normal
    tags: list[str] = field(default_factory=list)


def _f(x: float | None, d: int = 2) -> str:
    if x is None:
        return "—"
    return f"{x:,.{d}f}".replace(",", " ").replace(".", ",")


def _pct(x: float | None) -> str:
    if x is None:
        return "—"
    if abs(x) < 0.005:
        return "0,00 %"
    return ("+" if x > 0 else "−") + _f(abs(x)) + " %"


def _order_key(o: dict) -> str:
    return f"{o['date']}|{o['symbol']}|{o['side']}|{o.get('value')}"


def _incident_key(i: dict) -> str:
    return f"{i['day']}|{i['kind']}|{i.get('symbol')}|{i['text']}"


def _new_orders(orders: list[dict], last_key: str | None) -> list[dict]:
    """Ordres plus récents que le dernier vu (les ordres sont rangés du plus récent au plus ancien)."""
    if last_key is None:
        return []
    out = []
    for o in orders:
        if _order_key(o) == last_key:
            return out
        out.append(o)
    return out  # dernier ordre vu sorti de la liste : tout est nouveau


def _bots(status: dict) -> dict[str, dict[str, Any]]:
    """Valeur, ordres et carnet de chaque bot présent."""
    carnet = status.get("carnet") or {}
    s = status.get("summary")
    out = {
        "main": {
            "value": s["value"] if s else None,
            "return_pct": s["return_pct"] if s else None,
            "orders": status.get("orders") or [],
            "carnet": carnet.get("main") or {},
        }
    }
    ch = status.get("challenger")
    if ch:
        cs = ch.get("summary")
        out["challenger"] = {
            "value": cs["value"] if cs else None,
            "return_pct": cs["return_pct"] if cs else None,
            "orders": ch.get("orders") or [],
            "carnet": carnet.get("challenger") or {},
        }
    return out


def _coin(symbol: str) -> str:
    return symbol.split("/")[0]


def _orders_message(name: str, new: list[dict], info: dict) -> Message:
    buys = sorted({_coin(o["symbol"]) for o in new if o["side"] == "achat"})
    sells = sorted({_coin(o["symbol"]) for o in new if o["side"] == "vente"})
    parts = (["achat " + ", ".join(buys)] if buys else []) + (["vente " + ", ".join(sells)] if sells else [])
    body = (
        f"{len(new)} ordre(s) fictif(s) : {' ; '.join(parts)}. "
        f"Valeur : {_f(info['value'])} USDT ({_pct(info['return_pct'])})."
    )
    tag = "chart_with_upwards_trend" if buys and not sells else "money_with_wings"
    return Message(f"{name} : {' et '.join(parts)}", body, 3, [tag])


def build(status: dict, memory: dict | None, today: date) -> tuple[list[Message], dict]:
    """Messages à envoyer aujourd'hui et nouvelle mémoire. Ne modifie ni ``status`` ni ``memory``."""
    mem: dict[str, Any] = json.loads(json.dumps(memory or {}))
    quiet = not mem.get("welcomed")  # premier envoi : bienvenue, sans rafale d'anciennes nouvelles
    msgs: list[Message] = []
    bots = _bots(status)

    if quiet:
        msgs.append(
            Message(
                "Notifications activées ✅",
                "Tu seras prévenu des achats et ventes fictifs, des problèmes importants, du bilan de la semaine, "
                "du duel et des revues. Argent fictif uniquement, aucun ordre réel.",
                3,
                ["white_check_mark"],
            )
        )

    # 1. démarrage du suivi
    if status.get("started") and not mem.get("started"):
        if not quiet:
            msgs.append(
                Message("C'est parti 🚀", "Le suivi fictif a ses premiers chiffres : ouvre l'app.", 3, ["rocket"])
            )
        mem["started"] = True

    for b, info in bots.items():
        name = NAMES[b]
        bm = mem.setdefault(b, {})
        # 2. nouveaux ordres : un seul message par bot, ordres regroupés
        new = _new_orders(info["orders"], bm.get("last_order"))
        if info["orders"]:
            bm["last_order"] = _order_key(info["orders"][0])
        if new and not quiet:
            msgs.append(_orders_message(name, new, info))
        # 3. problèmes importants (« attention » et « alerte ») jamais vus
        seen = set(bm.get("incidents", []))
        incidents = [i for i in info["carnet"].get("incidents", []) if i.get("level") in ("attention", "alerte")]
        if not quiet:
            for i in reversed(incidents):  # du plus ancien au plus récent
                if _incident_key(i) in seen:
                    continue
                urgent = i["level"] == "alerte"
                title = f"{'🚨' if urgent else '⚠️'} {name} : {i['level']}"
                msgs.append(Message(title, i["text"], 5 if urgent else 4, ["warning"]))
        bm["incidents"] = sorted(seen | {_incident_key(i) for i in incidents})[-300:]
        # 4. nouveau record de valeur (au plus une fois par semaine ; « peak » = vrai sommet,
        #    « announced » = dernier record annoncé : un record tombé pendant la pause est annoncé ensuite
        #    seulement si la valeur est encore au sommet)
        v = info["value"]
        if v is not None:
            peak = v if bm.get("peak") is None else max(v, bm["peak"])
            announced = bm.get("announced", bm.get("peak", v))
            last = bm.get("record_day")
            rested = last is None or (today - date.fromisoformat(last)).days >= RECORD_EVERY_DAYS
            if v >= peak and v > announced and rested and not quiet:
                body = f"{_f(v)} USDT fictifs ({_pct(info['return_pct'])} depuis le début)."
                msgs.append(Message(f"🏆 {name} : nouveau record", body, 3, ["trophy"]))
                bm["record_day"] = today.isoformat()
                announced = v
            bm["peak"], bm["announced"] = peak, announced if not quiet else peak

    # 5. bilan de la semaine (dès qu'une semaine complète de 7 jours est close)
    full = [w for w in bots["main"]["carnet"].get("weeks") or [] if w.get("days") == 7]
    if full:
        w = full[0]  # la plus récente
        if mem.get("last_week") != w["week"]:
            if not quiet:
                lines = [f"Bot principal {_pct(w['return_pct'])} (marché {_pct(w['market_pct'])})."]
                cweeks = (bots.get("challenger") or {}).get("carnet", {}).get("weeks") or []
                cw = next((x for x in cweeks if x["week"] == w["week"]), None)
                if cw:
                    lines.append(f"Challenger {_pct(cw['return_pct'])}.")
                lines.append(f"{w['orders']} ordre(s), {w['problems']} problème(s) noté(s). Verdict : {w['verdict']}")
                msgs.append(Message(f"📒 Bilan de la semaine du {w['week']}", " ".join(lines), 3, ["notebook"]))
            mem["last_week"] = w["week"]

    # 6. duel : changement de meneur, décision possible (promotion ou élimination)
    main_v = bots["main"]["value"]
    chal_v = (bots.get("challenger") or {}).get("value")
    if main_v is not None and chal_v is not None:
        leader = "challenger" if chal_v > main_v else "main"
        if mem.get("leader") not in (None, leader) and not quiet:
            body = (
                f"{NAMES[leader]} passe devant : {_f(main_v)} USDT (principal) contre {_f(chal_v)} USDT "
                "(challenger). Quelques semaines ne prouvent rien."
            )
            msgs.append(Message("🔄 Duel : changement de meneur", body, 3, ["arrows_counterclockwise"]))
        mem["leader"] = leader
    evo = (status.get("carnet") or {}).get("evolution") or {}
    st = (evo.get("duel") or {}).get("status")
    if st:
        decisive = "promotion" in st.lower() or "élimin" in st.lower()
        if mem.get("duel_status") not in (None, st) and decisive and not quiet:
            body = f"Selon les règles figées du protocole : {st}. Rien ne change sans ton accord."
            msgs.append(Message("🏁 Duel : décision possible", body, 4, ["checkered_flag"]))
        mem["duel_status"] = st

    # 7. revue trimestrielle : rappel 7 jours avant et le jour même
    nr = evo.get("next_review")
    if nr:
        days = (date.fromisoformat(nr) - today).days
        sent = mem.setdefault("review_sent", [])
        for k in REVIEW_REMINDERS:
            tag = f"{nr}|{k}"
            if 0 <= days <= k and tag not in sent:
                sent.append(tag)
                if quiet or (days == 0 and k != 0):
                    continue  # le jour même, seul le rappel « aujourd'hui » part
                when = "C'est aujourd'hui" if days == 0 else f"Dans {days} jour(s)"
                body = (
                    f"{when} ({nr}) : revue des problèmes et des pistes d'amélioration. Le système propose, tu décides."
                )
                msgs.append(Message("🗓️ Revue du suivi", body, 3, ["calendar"]))
        del sent[:-20]

    # 8. données en retard (au plus un message par jour)
    warnings = (status.get("health") or {}).get("warnings") or []
    if warnings and mem.get("stale_day") != today.isoformat():
        msgs.append(Message("⚠️ Données en retard", " ".join(warnings)[:300], 4, ["warning"]))
        mem["stale_day"] = today.isoformat()

    if len(msgs) > MAX_PER_RUN:
        extra = len(msgs) - (MAX_PER_RUN - 1)
        more = Message("Et encore…", f"{extra} autre(s) nouveauté(s) : ouvre l'app pour tout voir.", 3, ["bell"])
        msgs = msgs[: MAX_PER_RUN - 1] + [more]
    return msgs, mem


# --------------------------------------------------------------------------- #
# Envoi (ntfy) et mémoire
# --------------------------------------------------------------------------- #


def check_topic(topic: str) -> None:
    """Un sujet ntfy est lisible par qui le connaît : il doit être long et difficile à deviner."""
    if len(topic) < 12 or not all(c.isascii() and (c.isalnum() or c in "-_") for c in topic):
        raise ValueError("sujet ntfy invalide : au moins 12 caractères parmi lettres, chiffres, - et _")


def send(
    messages: list[Message], *, topic: str, server: str = DEFAULT_SERVER, click: str | None = None, opener=None
) -> int:
    """Publie chaque message (JSON, UTF-8) sur ntfy. Renvoie le nombre de messages acceptés."""
    check_topic(topic)
    if not server.startswith("https://"):
        raise ValueError("le serveur ntfy doit être en https")
    opener = opener or urllib.request.urlopen
    ok = 0
    for m in messages:
        payload: dict[str, Any] = {
            "topic": topic,
            "title": m.title,
            "message": m.body,
            "priority": m.priority,
            "tags": m.tags,
        }
        if click:
            payload["click"] = click
        req = urllib.request.Request(
            server.rstrip("/"),
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with opener(req, timeout=20) as resp:  # adresse https vérifiée ci-dessus
            if 200 <= resp.status < 300:
                ok += 1
    return ok


def load_memory(path: Path) -> dict | None:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def run(
    status_path: Path, memory_path: Path, *, now: datetime, do_send: bool, click: str | None = None, opener=None
) -> tuple[list[Message], int]:
    """Calcule les alertes du jour.

    Sans ``do_send`` (par défaut) : affiche seulement, ne touche à rien.
    Avec ``do_send`` : envoie si ``NTFY_TOPIC`` est défini, met à jour la mémoire et ajoute un petit
    bloc ``notifications`` dans status.json (pour l'app). Renvoie (messages, nombre envoyés).
    """
    status = json.loads(status_path.read_text(encoding="utf-8"))
    memory = load_memory(memory_path)
    msgs, mem = build(status, memory, now.date())
    if not do_send:
        return msgs, 0
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    sent = 0
    if topic and msgs:
        server = os.environ.get("NTFY_SERVER", "").strip() or DEFAULT_SERVER
        sent = send(msgs, topic=topic, server=server, click=click, opener=opener)
    if topic:
        if sent == len(msgs):
            mem["welcomed"] = True
        stamp = now.isoformat(timespec="minutes")
        new = [{"time": stamp, "title": m.title, "body": m.body} for m in msgs[:sent]]
        mem["history"] = (new + mem.get("history", []))[:HISTORY]
    else:
        mem.pop("welcomed", None)  # sans sujet : on suit les nouveautés en silence
        mem.pop("stale_day", None)
    memory_path.parent.mkdir(parents=True, exist_ok=True)
    memory_path.write_text(json.dumps(mem, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    status["notifications"] = {"enabled": bool(topic), "sent": sent, "history": mem.get("history", [])[:10]}
    tmp = status_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(status, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(status_path)
    return msgs, sent
