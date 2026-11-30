"""Contrôles de qualité des bougies.

Deux niveaux :
- **invalide** (``error``) : la bougie est impossible (prix nul ou négatif, haut sous le
  corps, volume négatif, valeur manquante, horodatage non aligné). À l'ingestion, elle
  est **rejetée** et journalisée ; elle n'entre jamais en base.
- **suspecte** (``warning``) : la bougie est possible mais inhabituelle (variation
  extrême, volume nul, prix figé) ; elle est **conservée et signalée**, car en crypto
  une forte variation peut être réelle. Les trous (bougies manquantes) sont aussi
  des avertissements : maintenance de plateforme, paire pas encore cotée…

Variation extrême : rendement logarithmique d'une bougie à l'autre dont le score
robuste |r − médiane| / (1,4826 × MAD) dépasse un seuil **et** dont l'amplitude
dépasse un pourcentage minimal. La MAD (écart absolu médian) n'est pas faussée par
les valeurs extrêmes elles-mêmes, contrairement à l'écart-type.
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import numpy as np
import pandas as pd

from copybot.data.timeframes import from_ms, is_aligned, tf_delta, tf_ms

ERROR, WARNING = "error", "warning"


@dataclass(frozen=True)
class QualityIssue:
    kind: str  # duplicate, misaligned, invalid_ohlc, gap, outlier, zero_volume, stale
    severity: str  # error / warning
    start: datetime
    end: datetime
    detail: str


@dataclass
class QualityReport:
    timeframe: str
    candles: int
    first: datetime | None
    last: datetime | None
    issues: list[QualityIssue] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not any(i.severity == ERROR for i in self.issues)

    @property
    def counts(self) -> dict[str, int]:
        return dict(sorted(Counter(i.kind for i in self.issues).items()))

    @property
    def missing_candles(self) -> int:
        return sum(int(i.detail.split()[0]) for i in self.issues if i.kind == "gap")

    @property
    def expected_candles(self) -> int:
        if self.first is None or self.last is None:
            return 0
        return int((self.last - self.first) / tf_delta(self.timeframe)) + 1

    @property
    def completeness_pct(self) -> float:
        exp = self.expected_candles
        return 100.0 if exp == 0 else 100.0 * (exp - self.missing_candles) / exp


# --------------------------------------------------------------------------- #
# Validation d'une bougie brute (ingestion)
# --------------------------------------------------------------------------- #


def validate_raw(row: Any, timeframe: str) -> tuple[tuple[int, float, float, float, float, float] | None, str]:
    """Renvoie (bougie normalisée, "") ou (None, raison du rejet)."""
    if not isinstance(row, (list, tuple)) or len(row) < 6:
        return None, "format inattendu (6 valeurs attendues : ts, open, high, low, close, volume)"
    ts, o, h, low, c, v = row[:6]
    if isinstance(ts, bool) or not isinstance(ts, (int, float)) or ts != int(ts):
        return None, f"horodatage invalide : {ts!r}"
    ts = int(ts)
    values = []
    for name, x in (("open", o), ("high", h), ("low", low), ("close", c), ("volume", v)):
        if x is None or isinstance(x, bool):
            return None, f"{name} manquant"
        try:
            fx = float(x)
        except (TypeError, ValueError):
            return None, f"{name} illisible : {x!r}"
        if not math.isfinite(fx):
            return None, f"{name} non fini : {x!r}"
        values.append(fx)
    o, h, low, c, v = values
    if not is_aligned(ts, timeframe):
        return None, f"horodatage {from_ms(ts).isoformat()} non aligné sur {timeframe}"
    if min(o, h, low, c) <= 0:
        return None, "prix nul ou négatif"
    if v < 0:
        return None, "volume négatif"
    if h < max(o, c) or low > min(o, c) or h < low:
        return None, f"bougie incohérente (o={o}, h={h}, l={low}, c={c})"
    return (ts, o, h, low, c, v), ""


# --------------------------------------------------------------------------- #
# Contrôle d'une série complète
# --------------------------------------------------------------------------- #


def check_series(df: pd.DataFrame, timeframe: str, *, robust_z: float = 12.0, min_move_pct: float = 10.0,
                 stale_min: int = 6, max_listed: int = 50) -> QualityReport:
    """``df`` : colonnes ts_utc (UTC aware), open, high, low, close, volume.

    ``max_listed`` limite le nombre de problèmes détaillés par type (les compteurs restent exacts
    pour les trous via le détail, les autres types sont tronqués avec un récapitulatif).
    """
    if df.empty:
        return QualityReport(timeframe, 0, None, None)
    df = df.sort_values("ts_utc", kind="stable").reset_index(drop=True)
    ts = pd.to_datetime(df["ts_utc"], utc=True)
    report = QualityReport(timeframe, len(df), ts.iloc[0].to_pydatetime(), ts.iloc[-1].to_pydatetime())
    issues = report.issues
    step = tf_delta(timeframe)

    def add(kind, severity, start, end, detail):
        issues.append(QualityIssue(kind, severity, pd.Timestamp(start).to_pydatetime(),
                                   pd.Timestamp(end).to_pydatetime(), detail))

    # Doublons
    dup = ts[ts.duplicated(keep=False)]
    for t, n in dup.value_counts().sort_index().items():
        add("duplicate", ERROR, t, t, f"{n} bougies avec le même horodatage")

    # Alignement
    # Millisecondes depuis l'époque, indépendamment de l'unité interne de pandas (ns, µs, ms…).
    ms = (ts - pd.Timestamp(0, tz="UTC")) // pd.Timedelta(milliseconds=1)
    for t in ts[(ms % tf_ms(timeframe)) != 0].head(max_listed):
        add("misaligned", ERROR, t, t, f"horodatage non aligné sur {timeframe}")

    # Cohérence OHLC
    o, h, low, c, v = (df[k].astype(float) for k in ("open", "high", "low", "close", "volume"))
    bad = (np.minimum.reduce([o, h, low, c]) <= 0) | (v < 0) | (h < np.maximum(o, c)) | (low > np.minimum(o, c))
    for i in np.flatnonzero(bad.to_numpy())[:max_listed]:
        add("invalid_ohlc", ERROR, ts[i], ts[i],
            f"o={o[i]} h={h[i]} l={low[i]} c={c[i]} v={v[i]}")

    # Trous
    uniq = ts.drop_duplicates()
    diffs = uniq.diff()
    for i in np.flatnonzero((diffs > step).to_numpy()):
        missing = int(diffs.iloc[i] / step) - 1
        start, end = uniq.iloc[i - 1] + step, uniq.iloc[i] - step
        add("gap", WARNING, start, end, f"{missing} bougie(s) manquante(s)")

    # Variations extrêmes (rendements log entre bougies consécutives)
    valid = (o > 0) & (c > 0)
    logret = np.log(c.where(valid)).diff()
    r = logret.dropna()
    if len(r) >= 30:
        med = float(r.median())
        mad = float((r - med).abs().median()) * 1.4826
        if mad > 0:
            z = (logret - med).abs() / mad
            move = (np.exp(logret.abs()) - 1) * 100  # amplitude (hausse ou baisse) pour le seuil
            signed = (np.exp(logret) - 1) * 100  # variation réelle, avec son signe, pour l'affichage
            flagged = np.flatnonzero(((z >= robust_z) & (move >= min_move_pct)).fillna(False).to_numpy())
            for i in flagged[:max_listed]:
                add("outlier", WARNING, ts[i], ts[i],
                    f"variation {signed[i]:+.1f} % (score robuste {z[i]:.0f}) : {c[i - 1]} -> {c[i]}")

    # Volume nul
    zero = np.flatnonzero((v == 0).to_numpy())
    for i in zero[:max_listed]:
        add("zero_volume", WARNING, ts[i], ts[i], "volume nul")
    if len(zero) > max_listed:
        add("zero_volume", WARNING, ts[zero[max_listed]], ts[zero[-1]],
            f"… et {len(zero) - max_listed} autre(s) bougie(s) sans volume")

    # Prix figés : >= stale_min bougies consécutives identiques (o=h=l=c constant) et sans volume
    flat = (o == h) & (h == low) & (low == c) & (v == 0)
    same = flat & (c == c.shift()) & flat.shift(fill_value=False)
    run_start, run_len = None, 0
    for i, (is_flat, is_same) in enumerate(zip(flat.to_numpy(), same.to_numpy())):
        if is_flat and is_same:
            run_len += 1
        else:
            if run_len + 1 >= stale_min and run_start is not None:
                add("stale", WARNING, ts[run_start], ts[i - 1], f"{run_len + 1} bougies figées à {c[run_start]}")
            run_start, run_len = (i, 0) if is_flat else (None, 0)
    if run_start is not None and run_len + 1 >= stale_min:
        add("stale", WARNING, ts[run_start], ts.iloc[-1], f"{run_len + 1} bougies figées à {c[run_start]}")

    issues.sort(key=lambda x: (x.start, x.kind))
    return report
