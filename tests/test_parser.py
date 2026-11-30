from datetime import datetime, timezone
from decimal import Decimal

import pytest

from copybot.models import Action, RawSignal, SizeType, SourceKind
from copybot.models import RejectReason as R
from copybot.parser.text_parser import SignalParser

T0 = datetime(2026, 1, 5, 14, 30, tzinfo=timezone.utc)
WHITELIST = ["AAPL", "MSFT", "NVDA", "TSLA", "BRK.B"]
D = Decimal


@pytest.fixture
def parser():
    return SignalParser(WHITELIST, currency="USD")


def _sig(payload, kind=SourceKind.CHANNEL):
    return RawSignal(source="channel:test", kind=kind, received_at=T0, payload=payload)


def ok(parser, text):
    res = parser.parse(_sig(text))
    assert res.ok, f"refus inattendu : {res.rejection}"
    assert res.rejection is None
    return res.intent


def ko(parser, payload, reason):
    res = parser.parse(_sig(payload))
    assert not res.ok, f"accepté à tort : {res.intent}"
    assert res.rejection.reason is reason, res.rejection.message
    assert res.rejection.message  # raison toujours lisible
    return res.rejection.message


# --------------------------------------------------------------------------- #
# Les 3 formats de taille, en Decimal
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "text, size_type, value",
    [
        ("BUY AAPL 10 actions", SizeType.QUANTITY, "10"),
        ("Achat AAPL 2,5 titres", SizeType.QUANTITY, "2.5"),
        ("buy AAPL 0.125 shares", SizeType.QUANTITY, "0.125"),
        ("BUY AAPL 1 action", SizeType.QUANTITY, "1"),
        ("BUY AAPL 1000 $", SizeType.NOTIONAL, "1000"),
        ("BUY AAPL 1000$", SizeType.NOTIONAL, "1000"),
        ("BUY AAPL $1000", SizeType.NOTIONAL, "1000"),
        ("BUY AAPL 1000 USD", SizeType.NOTIONAL, "1000"),
        ("BUY AAPL 750.50 dollars", SizeType.NOTIONAL, "750.50"),
        ("Achat AAPL 1 500 $", SizeType.NOTIONAL, "1500"),  # espace insécable FR
        ("BUY AAPL 5 %", SizeType.PERCENT_EQUITY, "5"),
        ("BUY AAPL 5%", SizeType.PERCENT_EQUITY, "5"),
        ("achat AAPL 2,5 pourcent", SizeType.PERCENT_EQUITY, "2.5"),
    ],
)
def test_size_formats(parser, text, size_type, value):
    intent = ok(parser, text)
    assert intent.size.type is size_type
    assert isinstance(intent.size.value, Decimal)
    assert intent.size.value == D(value)
    assert intent.symbol == "AAPL" and intent.action is Action.BUY


def test_decimal_is_exact(parser):
    # 0.1 + 0.2 en float donnerait 0.30000000000000004
    assert ok(parser, "BUY AAPL 0.3 shares").size.value == D("0.3")


def test_percent_on_sell_is_percent_of_position(parser):
    intent = ok(parser, "SELL TSLA 50 %")
    assert intent.size.type is SizeType.PERCENT_POSITION and intent.size.value == D(50)


@pytest.mark.parametrize("text", ["SELL TSLA all", "vends tout TSLA", "Vente totalité TSLA"])
def test_sell_everything(parser, text):
    intent = ok(parser, text)
    assert intent.action is Action.SELL
    assert intent.size.type is SizeType.PERCENT_POSITION and intent.size.value == D(100)


# --------------------------------------------------------------------------- #
# Synonymes achat / vente (FR / EN)
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("word", ["BUY", "buy", "Achat", "achète", "achete", "acheter", "Achetez", "j'achète"])
def test_buy_synonyms(parser, word):
    assert ok(parser, f"{word} MSFT 10 actions").action is Action.BUY


@pytest.mark.parametrize(
    "word", ["SELL", "sell", "Vente", "vends", "vendre", "Vendez", "close", "clôture", "exit", "sortie"]
)
def test_sell_synonyms(parser, word):
    assert ok(parser, f"{word} MSFT 10 actions").action is Action.SELL


@pytest.mark.parametrize(
    "text, symbol",
    [
        ("🚀 Achat $NVDA 1000 $ SL 120", "NVDA"),
        ("buy $nvda 10 actions", "NVDA"),
        ("achète 10 actions msft", "MSFT"),  # minuscules, mais dans la liste
        ("BUY BRK.B 3 actions.", "BRK.B"),
        ("Signal : ACHAT de AAPL, 10 actions", "AAPL"),
    ],
)
def test_symbol_detection(parser, text, symbol):
    assert ok(parser, text).symbol == symbol


def test_raw_text_kept_for_audit(parser):
    intent = ok(parser, "BUY AAPL 10 actions")
    assert intent.raw_text == "BUY AAPL 10 actions"
    assert intent.signal_id.startswith("sig_")


# --------------------------------------------------------------------------- #
# Stop-loss
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "text, stop",
    [
        ("BUY AAPL 10 actions SL 150", "150"),
        ("BUY AAPL 10 actions SL: 150.5", "150.5"),
        ("BUY AAPL 10 actions sl=150", "150"),
        ("BUY AAPL 10 actions stop-loss 149,90 $", "149.90"),
        ("Achat AAPL 10 actions stop à 150", "150"),
        ("BUY AAPL 1000 $ stoploss 150$", "150"),
    ],
)
def test_stop_loss_formats(parser, text, stop):
    intent = ok(parser, text)
    assert intent.stop_loss == D(stop)
    assert intent.size.type is not None  # le prix du stop n'est pas pris pour une taille


def test_no_stop_is_optional(parser):
    assert ok(parser, "BUY AAPL 10 actions").stop_loss is None


@pytest.mark.parametrize(
    "text",
    [
        "SELL AAPL 10 actions SL 150",
        "vends AAPL 10 actions stop 140",
    ],
)
def test_stop_loss_on_sell_refused(parser, text):
    msg = ko(parser, text, R.INVALID_STOP)
    assert "vente" in msg


@pytest.mark.parametrize(
    "text",
    [
        "BUY AAPL 10 actions SL",
        "BUY AAPL 10 actions SL abc",
        "BUY AAPL 10 actions SL 0",
        "BUY AAPL 10 actions SL -5",
        "BUY AAPL 10 actions SL 5%",
        "BUY AAPL 10 actions SL 1.2.3",
    ],
)
def test_malformed_stop_loss(parser, text):
    ko(parser, text, R.INVALID_STOP)


def test_two_stops_ambiguous(parser):
    ko(parser, "BUY AAPL 10 actions SL 150 stop 140", R.AMBIGUOUS)


# --------------------------------------------------------------------------- #
# Formulations vagues : refus strict avec raison claire
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "text",
    [
        "achète un peu d'Apple",
        "achète quelques AAPL",
        "buy some AAPL",
        "maybe buy AAPL 10 actions",
        "je pense acheter AAPL 10 actions",
        "peut-être acheter AAPL 10 actions",
        "BUY AAPL 10 actions ?",
        "BUY AAPL environ 1000 $",
        "BUY AAPL ~1000 $",
        "acheter AAPL bientôt",
    ],
)
def test_vague_wording_refused(parser, text):
    msg = ko(parser, text, R.AMBIGUOUS)
    assert "vague" in msg


def test_vague_message_is_explicit(parser):
    msg = ko(parser, "achète un peu d'Apple", R.AMBIGUOUS)
    assert "« un peu »" in msg


@pytest.mark.parametrize(
    "text, reason",
    [
        ("BUY AAPL 10", R.AMBIGUOUS),  # nombre sans unité
        ("BUY AAPL 10 actions 1000 $", R.AMBIGUOUS),  # deux tailles
        ("BUY AAPL MSFT 10 actions", R.AMBIGUOUS),  # deux symboles
        ("BUY puis SELL AAPL 10 actions", R.AMBIGUOUS),  # deux actions
        ("BUY AAPL 1,000 $", R.AMBIGUOUS),  # séparateur ambigu
        ("BUY AAPL 2.500 actions", R.AMBIGUOUS),
        ("BUY AAPL all", R.AMBIGUOUS),  # « tout » interdit à l'achat
    ],
)
def test_other_ambiguities(parser, text, reason):
    ko(parser, text, reason)


def test_short_selling_refused(parser):
    for text in ["SHORT TSLA 10 actions", "vente à découvert TSLA 10 actions"]:
        msg = ko(parser, text, R.SHORT_NOT_ALLOWED)
        assert "découvert" in msg


# --------------------------------------------------------------------------- #
# Cas invalides
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("text", ["", "   "])
def test_empty_message(parser, text):
    ko(parser, text, R.PARSE_ERROR)


def test_missing_action(parser):
    ko(parser, "AAPL 10 actions", R.MISSING_ACTION)


def test_missing_symbol(parser):
    ko(parser, "BUY 10 actions", R.MISSING_SYMBOL)


def test_missing_symbol_with_company_hint(parser):
    msg = ko(parser, "BUY Apple 10 actions", R.MISSING_SYMBOL)
    assert "AAPL" in msg  # indice, mais jamais de conversion automatique


@pytest.mark.parametrize("text", ["BUY GME 10 actions", "BUY $AMC 1000 $"])
def test_symbol_not_in_whitelist(parser, text):
    msg = ko(parser, text, R.SYMBOL_NOT_ALLOWED)
    assert "liste autorisée" in msg


def test_missing_size(parser):
    ko(parser, "BUY AAPL", R.MISSING_SIZE)


@pytest.mark.parametrize(
    "text",
    [
        "BUY AAPL 0 actions",
        "BUY AAPL -1000 $",
        "BUY AAPL −5 actions",  # signe moins unicode
        "BUY AAPL 0 %",
        "BUY AAPL 150 %",
        "SELL AAPL 120 %",
        "BUY AAPL 1000 €",  # mauvaise devise
    ],
)
def test_invalid_size(parser, text):
    ko(parser, text, R.INVALID_SIZE)


# --------------------------------------------------------------------------- #
# Signaux structurés (JSON)
# --------------------------------------------------------------------------- #


def _struct(parser, payload):
    return parser.parse(_sig(payload, kind=SourceKind.DISCLOSURE))


def test_structured_ok(parser):
    res = _struct(parser, {"action": "achat", "symbol": "$msft", "notional": "1500", "stop_loss": "300"})
    assert res.ok
    i = res.intent
    assert (i.action, i.symbol, i.size.type, i.size.value, i.stop_loss) == (
        Action.BUY,
        "MSFT",
        SizeType.NOTIONAL,
        D(1500),
        D(300),
    )
    assert i.source_kind is SourceKind.DISCLOSURE


def test_structured_float_converted_exactly(parser):
    res = _struct(parser, {"action": "BUY", "symbol": "AAPL", "quantity": 0.1})
    assert res.intent.size.value == D("0.1")


@pytest.mark.parametrize(
    "payload, reason",
    [
        ({"symbol": "AAPL", "quantity": 1}, R.MISSING_ACTION),
        ({"action": "hold", "symbol": "AAPL", "quantity": 1}, R.AMBIGUOUS),
        ({"action": "short", "symbol": "AAPL", "quantity": 1}, R.SHORT_NOT_ALLOWED),
        ({"action": "BUY", "quantity": 1}, R.MISSING_SYMBOL),
        ({"action": "BUY", "symbol": "GME", "quantity": 1}, R.SYMBOL_NOT_ALLOWED),
        ({"action": "BUY", "symbol": "AAPL"}, R.MISSING_SIZE),
        ({"action": "BUY", "symbol": "AAPL", "quantity": 1, "notional": 100}, R.AMBIGUOUS),
        ({"action": "BUY", "symbol": "AAPL", "quantity": 0}, R.INVALID_SIZE),
        ({"action": "BUY", "symbol": "AAPL", "notional": "-50"}, R.INVALID_SIZE),
        ({"action": "BUY", "symbol": "AAPL", "quantity": "abc"}, R.INVALID_SIZE),
        ({"action": "BUY", "symbol": "AAPL", "quantity": "NaN"}, R.INVALID_SIZE),
        ({"action": "BUY", "symbol": "AAPL", "quantity": True}, R.INVALID_SIZE),
        ({"action": "SELL", "symbol": "AAPL", "quantity": 1, "stop_loss": 100}, R.INVALID_STOP),
        ({"action": "BUY", "symbol": "AAPL", "quantity": 1, "stop_loss": "x"}, R.INVALID_STOP),
        ({"action": "BUY", "symbol": "AAPL", "quantity": 1, "stop_loss": -1}, R.INVALID_STOP),
    ],
)
def test_structured_invalid(parser, payload, reason):
    res = _struct(parser, payload)
    assert not res.ok and res.rejection.reason is reason, res.rejection


def test_rejection_links_to_signal(parser):
    sig = _sig("buy some AAPL")
    res = parser.parse(sig)
    assert res.rejection.subject_id == sig.id
    assert res.rejection.at == sig.received_at
