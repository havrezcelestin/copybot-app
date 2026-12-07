"""Inférence statistique du protocole v2 (critères 1 et 9, annexe A2). AUCUN appel réseau.

- ``paired_block_bootstrap`` : le Sharpe de la stratégie dépasse-t-il celui de sa référence
  autrement que par hasard ? Bootstrap circulaire par blocs, rendements appariés, test centré.
- ``deflated_sharpe`` : Sharpe dégonflé de Bailey et López de Prado (2014), qui tient compte du
  nombre d'essais, de l'asymétrie et des queues épaisses des rendements.

Les montants restent en ``Decimal`` ailleurs ; ici on ne manipule que des rendements, en flottants,
comme dans ``metrics.py``. Tout est déterministe (graine fixée).
"""

from __future__ import annotations

import math
import random
import statistics
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

PERIODS_PER_YEAR = 365.25  # bougies journalières d'un marché ouvert 24 h/24, 7 j/7 (comme metrics.py)
V2_BLOCK = 30
V2_DRAWS = 5000
V2_SEED = 42
V2_MAX_P_VALUE = 0.10
V2_TRIALS = 19
V2_MIN_DSR = 0.90
EULER_GAMMA = 0.5772156649015329


def daily_returns(values: Sequence[Decimal | float]) -> list[float]:
    """Rendements simples d'une clôture à la suivante (annexe A2, point 1)."""
    if any(v <= 0 for v in values):
        raise ValueError("une valeur de portefeuille nulle ou négative ne permet pas de calculer un rendement")
    return [float(b / a - 1) for a, b in zip(values, values[1:])]


def sharpe(returns: Sequence[float], periods_per_year: float = PERIODS_PER_YEAR) -> float:
    """Sharpe annualisé : moyenne / écart-type de population × √(périodes par an). 0 si l'écart-type est nul."""
    if len(returns) < 2:
        raise ValueError("au moins 2 rendements sont nécessaires")
    sd = statistics.pstdev(returns)
    return statistics.fmean(returns) / sd * math.sqrt(periods_per_year) if sd > 0 else 0.0


def _sharpe_from_sums(s: float, s2: float, n: int, ann: float) -> float:
    mean = s / n
    var = max(s2 / n - mean * mean, 0.0)
    return mean / math.sqrt(var) * ann if var > 1e-30 else 0.0


@dataclass(frozen=True)
class BootstrapResult:
    strategy_sharpe: float
    reference_sharpe: float
    observed_diff: float
    p_value: float
    draws: int
    block: int
    seed: int
    n: int

    @property
    def passed(self) -> bool:
        """Critère 1 : Sharpe supérieur ET probabilité de hasard < 10 %."""
        return self.observed_diff > 0 and self.p_value < V2_MAX_P_VALUE


def paired_block_bootstrap(
    strategy: Sequence[float],
    reference: Sequence[float],
    *,
    block: int = V2_BLOCK,
    draws: int = V2_DRAWS,
    seed: int = V2_SEED,
    periods_per_year: float = PERIODS_PER_YEAR,
) -> BootstrapResult:
    """Bootstrap circulaire par blocs fixes, mêmes blocs pour les deux séries (annexe A2, point 3).

    p = (1 + #{d* − d ≥ d}) / (tirages + 1), où d = Sharpe(stratégie) − Sharpe(référence).
    Les sommes par bloc sont lues dans des sommes cumulées sur la série doublée : chaque tirage
    coûte un calcul par bloc, pas par jour.
    """
    n = len(strategy)
    if n != len(reference):
        raise ValueError(f"séries de longueurs différentes : {n} ≠ {len(reference)}")
    if n < 2:
        raise ValueError("au moins 2 rendements sont nécessaires")
    if block < 1 or draws < 1:
        raise ValueError("le bloc et le nombre de tirages doivent être ≥ 1")
    block = min(block, n)
    ann = math.sqrt(periods_per_year)

    def prefix(xs):
        out, acc = [0.0], 0.0
        for x in list(xs) * 2:  # série doublée : un bloc qui dépasse la fin reprend au début
            acc += x
            out.append(acc)
        return out

    px, px2 = prefix(strategy), prefix(x * x for x in strategy)
    py, py2 = prefix(reference), prefix(y * y for y in reference)
    sr_x, sr_y = sharpe(strategy, periods_per_year), sharpe(reference, periods_per_year)
    d = sr_x - sr_y

    k = -(-n // block)
    lengths = [block] * (k - 1) + [n - block * (k - 1)]
    rng = random.Random(seed)
    extreme = 0
    for _ in range(draws):
        sx = sx2 = sy = sy2 = 0.0
        for length in lengths:
            a = rng.randrange(n)
            b = a + length
            sx += px[b] - px[a]
            sx2 += px2[b] - px2[a]
            sy += py[b] - py[a]
            sy2 += py2[b] - py2[a]
        d_star = _sharpe_from_sums(sx, sx2, n, ann) - _sharpe_from_sums(sy, sy2, n, ann)
        if d_star - d >= d - 1e-12:  # tolérance : des séries identiques donnent p = 1, pas un artefact d'arrondi
            extreme += 1
    return BootstrapResult(sr_x, sr_y, d, (1 + extreme) / (draws + 1), draws, block, seed, n)


@dataclass(frozen=True)
class DeflatedSharpe:
    sharpe: float  # journalier, non annualisé
    sr0: float  # Sharpe maximal attendu par hasard parmi N essais
    skewness: float
    kurtosis: float  # non excédentaire (loi normale : 3)
    t: int
    n_trials: int
    trials_variance: float
    dsr: float

    @property
    def passed(self) -> bool:
        return self.dsr >= V2_MIN_DSR


def moments(returns: Sequence[float]) -> tuple[float, float, float, float]:
    """Moyenne, écart-type, asymétrie et kurtosis non excédentaire (moments de population)."""
    n = len(returns)
    mean = statistics.fmean(returns)
    m2 = sum((x - mean) ** 2 for x in returns) / n
    if m2 <= 0:
        raise ValueError("rendements constants : asymétrie et kurtosis indéfinies")
    m3 = sum((x - mean) ** 3 for x in returns) / n
    m4 = sum((x - mean) ** 4 for x in returns) / n
    return mean, math.sqrt(m2), m3 / m2**1.5, m4 / m2**2


def expected_max_sharpe(trials_variance: float, n_trials: int) -> float:
    """SR0 = √V × ((1 − γ) Φ⁻¹(1 − 1/N) + γ Φ⁻¹(1 − 1/(N e))) ; 0 pour un seul essai."""
    if n_trials < 1 or trials_variance < 0:
        raise ValueError("il faut au moins 1 essai et une variance ≥ 0")
    if n_trials == 1 or trials_variance == 0:
        return 0.0
    inv = statistics.NormalDist().inv_cdf
    z = (1 - EULER_GAMMA) * inv(1 - 1 / n_trials) + EULER_GAMMA * inv(1 - 1 / (n_trials * math.e))
    return math.sqrt(trials_variance) * z


def deflated_sharpe(
    returns: Sequence[float], trial_sharpes: Sequence[float], n_trials: int = V2_TRIALS
) -> DeflatedSharpe:
    """Sharpe dégonflé (annexe A2, point 4). ``trial_sharpes`` : Sharpe JOURNALIERS des combinaisons."""
    if len(returns) < 3:
        raise ValueError("au moins 3 rendements sont nécessaires")
    if len(trial_sharpes) < 2:
        raise ValueError("au moins 2 Sharpe d'essais sont nécessaires pour une variance")
    mean, sd, skew, kurt = moments(returns)
    sr = mean / sd
    var = statistics.variance(trial_sharpes)
    sr0 = expected_max_sharpe(var, n_trials)
    t = len(returns)
    return DeflatedSharpe(sr, sr0, skew, kurt, t, n_trials, var, dsr_from_stats(sr, sr0, skew, kurt, t))


def dsr_from_stats(sr: float, sr0: float, skew: float, kurt: float, t: int) -> float:
    """DSR = Φ((SR − SR0) √(T − 1) / √(1 − asymétrie × SR + (kurtosis − 1) / 4 × SR²))."""
    denom = 1 - skew * sr + (kurt - 1) / 4 * sr * sr
    if denom <= 0:
        raise ValueError("dénominateur du Sharpe dégonflé ≤ 0 : distribution trop extrême")
    return statistics.NormalDist().cdf((sr - sr0) * math.sqrt(t - 1) / math.sqrt(denom))
