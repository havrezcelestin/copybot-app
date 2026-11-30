"""Vocabulaire et expressions régulières du parseur (FR / EN).

Règle d'or : le parseur préfère refuser plutôt que deviner. Toute formulation
vague, contradictoire ou incomplète produit un refus avec une raison lisible.
"""

from __future__ import annotations

import re

_F = re.IGNORECASE


def _words(*words: str) -> re.Pattern[str]:
    """Mots entiers (insensible à la casse), plus longs d'abord."""
    alts = sorted((re.escape(w).replace(r"\ ", r"\s+") for w in words), key=len, reverse=True)
    return re.compile(r"(?<![\w$])(?:" + "|".join(alts) + r")(?![\w])", _F)


# --- Actions ---------------------------------------------------------------- #

BUY_RE = _words(
    "buy",
    "buying",
    "achat",
    "achats",
    "achète",
    "achete",
    "acheter",
    "achetez",
    "achetons",
    "j'achète",
    "j'achete",
)
SELL_RE = _words(
    "sell",
    "selling",
    "vente",
    "ventes",
    "vends",
    "vend",
    "vendre",
    "vendez",
    "vendons",
    "close",
    "clôture",
    "cloture",
    "clôturer",
    "cloturer",
    "exit",
    "sortie",
    "sortir",
)
# La vente à découvert est interdite : on la détecte avant tout le reste.
SHORT_RE = _words(
    "short",
    "shorter",
    "shorte",
    "shorté",
    "shorting",
    "à découvert",
    "a decouvert",
    "à decouvert",
    "a découvert",
)

# --- Formulations vagues ---------------------------------------------------- #

VAGUE_RE = re.compile(
    r"(?<![\w])(?:un\s+peu|quelques?|beaucoup|plein\s+d|some|a\s+bit|a\s+little|"
    r"a\s+few|a\s+lot|peut[\s-]?être|peut[\s-]?etre|maybe|perhaps|probablement|"
    r"probably|might|je\s+pense|j'envisage|thinking\s+(?:of|about)|bientôt|"
    r"bientot|soon|environ|approximativement|around|roughly)(?![\w])|[?~≈]",
    _F,
)

# « tout » : seulement pour une vente (= 100 % de la position).
ALL_RE = _words("all", "tout", "toute", "totalité", "totalite", "everything")

# --- Nombres et tailles ----------------------------------------------------- #

# Nombre avec signe facultatif ; milliers séparés par une espace insécable
# (typographie française) ; décimales avec « . » ou « , ».
_NUM = (
    r"(?P<{p}sign>[-−+])?\s*"
    r"(?P<{p}num>\d{{1,3}}(?:[  ]\d{{3}})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?)"
)

_QTY_UNIT = r"(?:actions?|titres?|shares?|parts?)(?![\w])"
_PCT_UNIT = r"(?:%|pour\s*cents?|pourcents?|percent|pct)(?![\w])"
_CUR_UNIT = r"(?P<{p}cur>\$|€|usd|eur|dollars?|euros?)(?![\w])"

SIZE_RE = re.compile(
    "|".join(
        [
            rf"(?P<qty>{_NUM.format(p='q_')}\s*{_QTY_UNIT})",
            rf"(?P<pct>{_NUM.format(p='p_')}\s*{_PCT_UNIT})",
            rf"(?P<cur_suffix>{_NUM.format(p='s_')}\s*{_CUR_UNIT.format(p='s_')})",
            rf"(?P<cur_prefix>(?P<x_cur>\$|€)\s*{_NUM.format(p='x_')})",
        ]
    ),
    _F,
)

CURRENCY_CODES = {
    "$": "USD",
    "usd": "USD",
    "dollar": "USD",
    "dollars": "USD",
    "€": "EUR",
    "eur": "EUR",
    "euro": "EUR",
    "euros": "EUR",
}

# Tout nombre restant après extraction = nombre sans unité -> ambigu.
LEFTOVER_NUMBER_RE = re.compile(r"(?<![\w.,])[-−+]?\d+(?:[.,]\d+)?(?![\w])")

# --- Stop-loss -------------------------------------------------------------- #

STOP_RE = re.compile(
    r"(?<![\w])(?:stop[\s-]*loss|stoploss|stop|sl)(?![\w])"
    r"\s*(?:[:=@]|à|at)?\s*"
    r"(?P<raw>[^\s]+)?"
    r"(?:\s*(?:\$|€|usd|eur)(?![\w]))?",
    _F,
)

# --- Symboles --------------------------------------------------------------- #

CASHTAG_RE = re.compile(r"\$(?P<sym>[A-Za-z][A-Za-z0-9.\-]{0,9})(?![\w])")
WORD_RE = re.compile(r"[^\W\d_][\w.\-']*")

# Mots en majuscules qui ne sont jamais des symboles.
NOT_SYMBOLS = {
    # mots d'action et d'unité
    "BUY",
    "SELL",
    "ACHAT",
    "ACHATS",
    "VENTE",
    "VENTES",
    "VENDS",
    "VEND",
    "VENDRE",
    "ACHETE",
    "ACHETER",
    "CLOSE",
    "CLOTURE",
    "EXIT",
    "SORTIE",
    "SL",
    "STOP",
    "LOSS",
    "STOPLOSS",
    "USD",
    "EUR",
    "DOLLARS",
    "EUROS",
    "ALL",
    "TOUT",
    "TOUTE",
    "ACTIONS",
    "ACTION",
    "TITRES",
    "SHARES",
    "PCT",
    # petits mots courants FR / EN
    "DE",
    "DU",
    "DES",
    "LE",
    "LA",
    "LES",
    "ET",
    "EN",
    "SUR",
    "POUR",
    "AU",
    "AUX",
    "UN",
    "UNE",
    "THE",
    "OF",
    "AND",
    "ON",
    "AT",
    "FOR",
    "TO",
    "WITH",
    "AVEC",
    "NOW",
    "SIGNAL",
    "ALERTE",
    "ALERT",
    "MARKET",
    "PRIX",
    "PRICE",
}

# Noms d'entreprises : servent UNIQUEMENT à donner un indice dans le message
# d'erreur. Le parseur ne convertit jamais un nom en symbole (trop risqué).
COMPANY_HINTS = {
    "apple": "AAPL",
    "microsoft": "MSFT",
    "nvidia": "NVDA",
    "amazon": "AMZN",
    "google": "GOOGL",
    "alphabet": "GOOGL",
    "tesla": "TSLA",
}
