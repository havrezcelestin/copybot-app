"""Alertes téléphone : seulement les nouveautés, jamais deux fois, sans spam, et aucun appel réseau dans les tests."""

import json
from datetime import date, datetime, timezone

import pytest

from copybot.forward import alertes as al

TODAY = date(2026, 12, 20)


def status(**kw):
    s = {
        "started": True,
        "capital": 100,
        "summary": {"value": 101.0, "return_pct": 1.0, "orders": 2},
        "orders": [
            {"date": "2026-12-19", "symbol": "BTC/USDT", "side": "achat", "value": 30.0},
            {"date": "2026-12-12", "symbol": "ETH/USDT", "side": "achat", "value": 20.0},
        ],
        "challenger": {
            "summary": {"value": 99.0, "return_pct": -1.0, "orders": 1},
            "orders": [{"date": "2026-12-15T00:00+00:00", "symbol": "SOL/USDT", "side": "achat", "value": 10.0}],
        },
        "carnet": {
            "main": {"incidents": [], "weeks": []},
            "challenger": {"incidents": [], "weeks": []},
            "evolution": {"next_review": "2027-03-10", "duel": {"status": "en cours"}},
        },
        "health": {"warnings": []},
    }
    s.update(kw)
    return s


def titles(msgs):
    return [m.title for m in msgs]


def welcomed(st, today=TODAY):
    """Mémoire après un premier envoi réussi (bienvenue)."""
    msgs, mem = al.build(st, None, today)
    assert titles(msgs) == ["Notifications activées ✅"]  # aucune rafale d'anciennes nouvelles
    mem["welcomed"] = True
    return mem


def test_first_run_is_only_a_welcome_then_nothing_twice():
    st = status()
    mem = welcomed(st)
    msgs, mem2 = al.build(st, mem, TODAY)
    assert msgs == [] and mem2 == mem  # rien de neuf : rien à dire
    assert al.build(st, None, TODAY)[1]["main"]["peak"] == 101.0


def test_new_orders_are_grouped_per_bot():
    st = status()
    mem = welcomed(st)
    st["orders"] = [
        {"date": "2026-12-21", "symbol": "SOL/USDT", "side": "vente", "value": 5.0},
        {"date": "2026-12-21", "symbol": "ETH/USDT", "side": "achat", "value": 6.0},
        {"date": "2026-12-21", "symbol": "BTC/USDT", "side": "achat", "value": 7.0},
        *st["orders"],
    ]
    msgs, mem = al.build(st, mem, TODAY)
    assert titles(msgs) == ["Bot principal : achat BTC, ETH et vente SOL"]
    assert msgs[0].body.startswith("3 ordre(s) fictif(s)") and "101,00 USDT (+1,00 %)" in msgs[0].body
    assert al.build(st, mem, TODAY)[0] == []
    # le dernier ordre vu a disparu de la liste (liste tronquée) : tout ce qui est affiché est nouveau
    st["orders"] = [{"date": "2026-12-22", "symbol": "BTC/USDT", "side": "vente", "value": 7.0}]
    assert al.build(st, {**mem, "main": {**mem["main"], "last_order": "inconnu"}}, TODAY)[0][0].tags == [
        "money_with_wings"
    ]


def test_problems_alert_once_and_info_is_ignored():
    st = status()
    mem = welcomed(st)
    inc = st["carnet"]["main"]["incidents"]
    inc[:] = [
        {"day": "2026-12-19", "level": "alerte", "kind": "chute", "symbol": None, "text": "Chute de 33 %."},
        {"day": "2026-12-18", "level": "attention", "kind": "grosse_perte", "symbol": "SOL/USDT", "text": "Perte."},
        {"day": "2026-12-17", "level": "info", "kind": "frais", "symbol": None, "text": "Frais."},
    ]
    msgs, mem = al.build(st, mem, TODAY)
    assert titles(msgs) == ["⚠️ Bot principal : attention", "🚨 Bot principal : alerte"]  # du plus ancien au plus récent
    assert [m.priority for m in msgs] == [4, 5]
    assert al.build(st, mem, TODAY)[0] == []


def test_record_at_most_weekly_and_leader_change():
    st = status()
    mem = welcomed(st)
    st["summary"] = {"value": 102.0, "return_pct": 2.0, "orders": 2}
    msgs, mem = al.build(st, mem, TODAY)
    assert titles(msgs) == ["🏆 Bot principal : nouveau record"]
    st["summary"] = {"value": 103.0, "return_pct": 3.0, "orders": 2}
    assert al.build(st, mem, date(2026, 12, 23))[0] == []  # moins de 7 jours : silence
    st["challenger"]["summary"] = {"value": 98.0, "return_pct": -2.0, "orders": 1}
    msgs, mem = al.build(st, mem, date(2026, 12, 27))
    assert titles(msgs) == ["🏆 Bot principal : nouveau record"]
    st["challenger"]["summary"] = {"value": 110.0, "return_pct": 10.0, "orders": 1}
    msgs, mem = al.build(st, mem, date(2026, 12, 28))
    assert titles(msgs) == ["🏆 Challenger : nouveau record", "🔄 Duel : changement de meneur"]
    assert "Challenger passe devant" in msgs[1].body


def test_weekly_report_duel_decision_and_review_reminders():
    st = status()
    mem = welcomed(st)
    week = {
        "week": "2026-12-14",
        "days": 7,
        "return_pct": 1.5,
        "market_pct": -2.0,
        "orders": 3,
        "problems": 1,
        "verdict": "Mieux que le marché.",
    }
    st["carnet"]["main"]["weeks"] = [{"week": "2026-12-21", "days": 3}, week]
    st["carnet"]["challenger"]["weeks"] = [{**week, "return_pct": -0.5}]
    msgs, mem = al.build(st, mem, TODAY)
    assert titles(msgs) == ["📒 Bilan de la semaine du 2026-12-14"]
    assert "Bot principal +1,50 % (marché −2,00 %)" in msgs[0].body and "Challenger −0,50 %" in msgs[0].body
    st["carnet"]["evolution"]["duel"]["status"] = "promotion possible (P1, P2 et P3 remplies)"
    msgs, mem = al.build(st, mem, TODAY)
    assert titles(msgs) == ["🏁 Duel : décision possible"] and "sans ton accord" in msgs[0].body
    msgs, mem = al.build(st, mem, date(2027, 3, 4))
    assert titles(msgs) == ["🗓️ Revue du suivi"] and msgs[0].body.startswith("Dans 6 jour(s)")
    assert al.build(st, mem, date(2027, 3, 5))[0] == []
    msgs, mem = al.build(st, mem, date(2027, 3, 10))
    assert msgs[0].body.startswith("C'est aujourd'hui")
    # revue ratée de 7 jours : le jour même, un seul rappel
    m2 = welcomed(st)
    assert [m.body[:17] for m in al.build(st, m2, date(2027, 3, 10))[0]] == ["C'est aujourd'hui"]


def test_stale_data_once_a_day_and_cap_per_run():
    st = status()
    mem = welcomed(st)
    st["health"] = {"warnings": ["Prix BTC en retard."]}
    msgs, mem = al.build(st, mem, TODAY)
    assert titles(msgs) == ["⚠️ Données en retard"]
    assert al.build(st, mem, TODAY)[0] == []
    st["carnet"]["main"]["incidents"] = [
        {"day": f"2026-12-{d:02d}", "level": "attention", "kind": "frais", "symbol": None, "text": f"n{d}"}
        for d in range(1, 11)
    ]
    msgs, _ = al.build(st, mem, TODAY)
    assert len(msgs) == al.MAX_PER_RUN and msgs[-1].title == "Et encore…" and "5 autre(s)" in msgs[-1].body


def test_start_message_and_missing_challenger():
    st = status(started=False, summary=None, orders=[], challenger=None)
    st["carnet"] = {}
    mem = welcomed(st)
    st.update(started=True, summary={"value": 100.0, "return_pct": 0.0, "orders": 0})
    msgs, mem = al.build(st, mem, TODAY)
    assert titles(msgs) == ["C'est parti 🚀"] and "challenger" not in mem


class FakeResp:
    def __init__(self, code):
        self.status = code

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_send_posts_json_to_https_only():
    sent = []

    def opener(req, timeout):
        sent.append((req.full_url, req.get_method(), json.loads(req.data.decode("utf-8"))))
        return FakeResp(200)

    msgs = [al.Message("Titre é", "Corps", 4, ["warning"])]
    assert al.send(msgs, topic="sujet-secret_123", click="https://x.github.io/app/", opener=opener) == 1
    url, method, payload = sent[0]
    assert url == "https://ntfy.sh" and method == "POST"
    assert payload == {
        "topic": "sujet-secret_123",
        "title": "Titre é",
        "message": "Corps",
        "priority": 4,
        "tags": ["warning"],
        "click": "https://x.github.io/app/",
    }
    assert al.send(msgs, topic="sujet-secret_123", opener=lambda r, timeout: FakeResp(500)) == 0
    for bad in ("court", "avec espace 123", "accentué-123456", "a/b-1234567890"):
        with pytest.raises(ValueError):
            al.send(msgs, topic=bad, opener=opener)
    with pytest.raises(ValueError):
        al.send(msgs, topic="sujet-secret_123", server="http://ntfy.sh", opener=opener)


def run(tmp_path, monkeypatch, topic, st, opener=None, do_send=True, day=20):
    sp = tmp_path / "status.json"
    sp.write_text(json.dumps(st), encoding="utf-8")
    monkeypatch.setenv("NTFY_TOPIC", topic)
    monkeypatch.delenv("NTFY_SERVER", raising=False)
    now = datetime(2026, 12, day, 3, 20, tzinfo=timezone.utc)
    msgs, n = al.run(sp, tmp_path / "f" / al.MEMORY_FILE, now=now, do_send=do_send, opener=opener)
    return msgs, n, json.loads(sp.read_text(encoding="utf-8"))


def test_run_dry_run_touches_nothing(tmp_path, monkeypatch):
    msgs, n, st = run(tmp_path, monkeypatch, "sujet-secret_123", status(), do_send=False)
    assert titles(msgs) == ["Notifications activées ✅"] and n == 0
    assert "notifications" not in st and not (tmp_path / "f").exists()


def test_run_without_topic_tracks_silently_then_welcomes(tmp_path, monkeypatch):
    msgs, n, st = run(tmp_path, monkeypatch, "", status())
    assert n == 0 and st["notifications"] == {"enabled": False, "sent": 0, "history": []}
    mem = json.loads((tmp_path / "f" / al.MEMORY_FILE).read_text(encoding="utf-8"))
    assert "welcomed" not in mem and mem["main"]["last_order"].startswith("2026-12-19")
    # activation plus tard : bienvenue seulement, pas de rafale des ordres déjà passés
    calls = []
    later = status()
    later["orders"].insert(0, {"date": "2026-12-21", "symbol": "BTC/USDT", "side": "vente", "value": 31.0})

    def opener(req, timeout):
        calls.append(json.loads(req.data)["title"])
        return FakeResp(200)

    msgs, n, st = run(tmp_path, monkeypatch, "sujet-secret_123", later, opener=opener, day=21)
    assert calls == ["Notifications activées ✅"] and n == 1
    assert st["notifications"]["enabled"] is True and st["notifications"]["history"][0]["title"] == calls[0]
    # ensuite, les nouveautés passent
    later["orders"].insert(0, {"date": "2026-12-22", "symbol": "ETH/USDT", "side": "achat", "value": 9.0})
    msgs, n, st = run(tmp_path, monkeypatch, "sujet-secret_123", later, opener=opener, day=22)
    assert calls[-1] == "Bot principal : achat ETH" and [h["title"] for h in st["notifications"]["history"]] == [
        "Bot principal : achat ETH",
        "Notifications activées ✅",
    ]


def test_run_partial_failure_keeps_welcome_pending(tmp_path, monkeypatch):
    msgs, n, st = run(tmp_path, monkeypatch, "sujet-secret_123", status(), opener=lambda r, timeout: FakeResp(503))
    mem = json.loads((tmp_path / "f" / al.MEMORY_FILE).read_text(encoding="utf-8"))
    assert n == 0 and "welcomed" not in mem and st["notifications"]["history"] == []


def test_cli_alerts(tmp_path, monkeypatch, capsys):
    from copybot.forward import cli as fcli

    sp = tmp_path / "status.json"
    sp.write_text(json.dumps(status()), encoding="utf-8")
    monkeypatch.delenv("NTFY_TOPIC", raising=False)

    def args(**kw):
        base = {
            "dir": str(tmp_path / "f"),
            "paper_command": "alerts",
            "status": str(sp),
            "send": False,
            "app_url": None,
        }
        return type("A", (), {**base, **kw})

    assert fcli.run_paper(args()) == 0
    assert "rien n'est envoyé ; ajoutez --send" in capsys.readouterr().out
    assert fcli.run_paper(args(send=True)) == 0
    assert "Notifications désactivées" in capsys.readouterr().out
    assert fcli.run_paper(args(send=True)) == 0
    assert "Notifications activées" in capsys.readouterr().out  # toujours en attente : pas encore envoyée
    monkeypatch.setattr(al, "send", lambda msgs, **kw: len(msgs))
    monkeypatch.setenv("NTFY_TOPIC", "sujet-secret_123")
    assert fcli.run_paper(args(send=True, app_url="https://x.github.io/app/")) == 0
    assert "1 alerte(s) envoyée(s)" in capsys.readouterr().out
    assert fcli.run_paper(args(send=True)) == 0
    assert "Rien d'important aujourd'hui" in capsys.readouterr().out
    assert fcli.run_paper(args(app_url="http://x")) == 1
    assert fcli.run_paper(args(status=str(tmp_path / "absent.json"))) == 1

    def boom(msgs, **kw):
        raise OSError("réseau coupé")

    monkeypatch.setattr(al, "send", boom)
    sp.write_text(json.dumps(status(health={"warnings": ["retard"]})), encoding="utf-8")
    assert fcli.run_paper(args(send=True)) == 1
    assert "alertes non envoyées : réseau coupé" in capsys.readouterr().err
