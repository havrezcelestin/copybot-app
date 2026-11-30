"""Indicateurs techniques en ``Decimal``, calculés de façon CAUSALE.

Chaque fonction renvoie une série de même longueur que l'entrée : la valeur à l'index i
n'utilise QUE les données d'index ≤ i (ou < i quand c'est précisé). Elle vaut ``None``
tant qu'il n'y a pas assez d'historique. Calculer la série sur 2 000 bougies ou sur ses
1 000 premières donne donc exactement les mêmes 1 000 premières valeurs : c'est vérifié
par les tests, et c'est ce qui garantit l'absence d'accès au futur.

Conventions de Wilder (ATR, RSI) :
- vrai range : TR₀ = haut₀ − bas₀ ; ensuite TRᵢ = max(hautᵢ − basᵢ, |hautᵢ − clôtureᵢ₋₁|,
  |basᵢ − clôtureᵢ₋₁|) ;
- ATR(n) : la 1re valeur (index n − 1) est la moyenne des n premiers TR ; ensuite
  ATRᵢ = (ATRᵢ₋₁ × (n − 1) + TRᵢ) / n ;
- RSI(n) : variations dᵢ = clôtureᵢ − clôtureᵢ₋₁ ; la 1re moyenne des hausses et des baisses
  (index n) est la moyenne simple de d₁…dₙ ; ensuite lissage de Wilder ;
  RSI = 100 − 100 / (1 + hausse moyenne / baisse moyenne) ; 100 si aucune baisse, 50 si ni
  hausse ni baisse.
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal

from copybot.backtest.models import Candle

Series = list[Decimal | None]
ZERO, ONE, HUNDRED = Decimal(0), Decimal(1), Decimal(100)


def _check(n: int) -> None:
    if not isinstance(n, int) or isinstance(n, bool) or n < 1:
        raise ValueError("la période doit être un entier ≥ 1")


def sma(values: Sequence[Decimal], n: int) -> Series:
    """Moyenne mobile simple des n dernières valeurs (index ≥ n − 1)."""
    _check(n)
    out: Series = [None] * len(values)
    total = ZERO
    for i, v in enumerate(values):
        total += v
        if i >= n:
            total -= values[i - n]
        if i >= n - 1:
            out[i] = total / n
    return out


def true_range(candles: Sequence[Candle]) -> list[Decimal]:
    out = []
    for i, c in enumerate(candles):
        if i == 0:
            out.append(c.high - c.low)
        else:
            pc = candles[i - 1].close
            out.append(max(c.high - c.low, abs(c.high - pc), abs(c.low - pc)))
    return out


def atr_wilder(candles: Sequence[Candle], n: int) -> Series:
    _check(n)
    tr = true_range(candles)
    out: Series = [None] * len(candles)
    if len(tr) < n:
        return out
    atr = sum(tr[:n], ZERO) / n
    out[n - 1] = atr
    for i in range(n, len(tr)):
        atr = (atr * (n - 1) + tr[i]) / n
        out[i] = atr
    return out


def rsi_wilder(closes: Sequence[Decimal], n: int) -> Series:
    _check(n)
    out: Series = [None] * len(closes)
    if len(closes) <= n:
        return out
    diffs = [closes[i] - closes[i - 1] for i in range(1, len(closes))]  # diffs[k] = d_{k+1}
    gain = sum((max(d, ZERO) for d in diffs[:n]), ZERO) / n
    loss = sum((max(-d, ZERO) for d in diffs[:n]), ZERO) / n
    out[n] = _rsi(gain, loss)
    for i in range(n + 1, len(closes)):
        d = diffs[i - 1]
        gain = (gain * (n - 1) + max(d, ZERO)) / n
        loss = (loss * (n - 1) + max(-d, ZERO)) / n
        out[i] = _rsi(gain, loss)
    return out


def _rsi(gain: Decimal, loss: Decimal) -> Decimal:
    if loss == 0:
        return HUNDRED if gain > 0 else Decimal(50)
    return HUNDRED - HUNDRED / (ONE + gain / loss)


def highest_previous(values: Sequence[Decimal], n: int) -> Series:
    """Plus haut des n valeurs PRÉCÉDENTES (index i − n … i − 1), sans la valeur courante."""
    _check(n)
    return [max(values[i - n : i]) if i >= n else None for i in range(len(values))]


def lowest_previous(values: Sequence[Decimal], n: int) -> Series:
    """Plus bas des n valeurs PRÉCÉDENTES (index i − n … i − 1), sans la valeur courante."""
    _check(n)
    return [min(values[i - n : i]) if i >= n else None for i in range(len(values))]


def rate_of_change(closes: Sequence[Decimal], n: int) -> Series:
    """Rendement sur n bougies : clôtureᵢ / clôtureᵢ₋ₙ − 1."""
    _check(n)
    return [closes[i] / closes[i - n] - ONE if i >= n else None for i in range(len(closes))]


def realized_volatility(closes: Sequence[Decimal], n: int, periods_per_year: int = 365) -> Series:
    """Écart-type (échantillon, n − 1) des n derniers rendements logarithmiques, annualisé.

    Disponible à partir de l'index n (il faut n rendements, donc n + 1 clôtures).
    """
    _check(n)
    if n < 2:
        raise ValueError("au moins 2 rendements pour une volatilité")
    logs = [None] + [(closes[i] / closes[i - 1]).ln() for i in range(1, len(closes))]
    out: Series = [None] * len(closes)
    factor = Decimal(periods_per_year).sqrt()
    for i in range(n, len(closes)):
        window = logs[i - n + 1 : i + 1]
        mean = sum(window, ZERO) / n
        var = sum(((x - mean) ** 2 for x in window), ZERO) / (n - 1)
        out[i] = var.sqrt() * factor
    return out
