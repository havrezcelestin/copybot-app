"""Cohérence entre deux plateformes pour une même paire (protocole v2, section 1).

On compare les rendements journaliers logarithmiques des jours COMMUNS aux deux séries (bougies
consécutives présentes des deux côtés), sur une période donnée :
- corrélation de Pearson des rendements (seuil v2 : ≥ 0,99) ;
- écart médian absolu entre les rendements, en points de base (seuil v2 : < 10 pb).

Ces mesures portent sur des prix, pas sur une stratégie : elles ne constituent pas un test.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass
from datetime import datetime

import pandas as pd

V2_MIN_CORRELATION = 0.99
V2_MAX_MEDIAN_DIFF_BPS = 10.0


@dataclass(frozen=True)
class Consistency:
    symbol: str
    days: int
    first: datetime | None
    last: datetime | None
    correlation: float | None
    median_abs_diff_bps: float | None
    mean_close_gap_pct: float | None
    passed: bool


def compare_series(a: pd.DataFrame, b: pd.DataFrame, symbol: str, *, start: datetime | None = None,
                   end: datetime | None = None, min_corr: float = V2_MIN_CORRELATION,
                   max_diff_bps: float = V2_MAX_MEDIAN_DIFF_BPS) -> Consistency:
    """``a`` et ``b`` : colonnes ts_utc (UTC) et close. ``end`` est exclu."""
    def prep(df: pd.DataFrame) -> pd.Series:
        s = df.set_index(pd.to_datetime(df["ts_utc"], utc=True))["close"].astype(float)
        if start is not None:
            s = s[s.index >= pd.Timestamp(start)]
        if end is not None:
            s = s[s.index < pd.Timestamp(end)]
        return s

    sa, sb = prep(a), prep(b)
    common = sa.index.intersection(sb.index).sort_values()
    if len(common) < 3:
        return Consistency(symbol, len(common), None, None, None, None, None, False)
    ca, cb = sa.loc[common], sb.loc[common]
    step = common.to_series().diff()
    consecutive = (step == step.min()).to_numpy()  # rendements seulement entre jours consécutifs communs
    ra = [math.log(ca.iloc[i] / ca.iloc[i - 1]) for i in range(1, len(common)) if consecutive[i]]
    rb = [math.log(cb.iloc[i] / cb.iloc[i - 1]) for i in range(1, len(common)) if consecutive[i]]
    if len(ra) < 2 or statistics.pstdev(ra) == 0 or statistics.pstdev(rb) == 0:
        return Consistency(symbol, len(ra), common[0].to_pydatetime(), common[-1].to_pydatetime(), None, None,
                           None, False)
    corr = statistics.correlation(ra, rb)
    med = statistics.median(abs(x - y) for x, y in zip(ra, rb, strict=True)) * 10_000
    gap = statistics.fmean(abs(x / y - 1) for x, y in zip(ca, cb, strict=True)) * 100
    return Consistency(symbol, len(ra), common[0].to_pydatetime(), common[-1].to_pydatetime(), corr, med, gap,
                       corr >= min_corr and med < max_diff_bps)
