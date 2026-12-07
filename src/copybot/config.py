"""Chargement et validation de la configuration (fichier TOML).

Gardes-fous appliqués dès le chargement :
- ``simulation.mode`` doit valoir exactement ``"paper"`` : tout autre mode
  empêche le programme de démarrer.
- Toute clé inconnue est refusée (une faute de frappe ne passe pas en silence).
- Les clés qui évoquent l'effet de levier, la vente à découvert ou des secrets
  (``leverage``, ``margin``, ``short``, ``api_key``, ``secret``, ``password``,
  ``token``) sont interdites avec un message explicite : ce prototype n'en
  utilise jamais.
- Les chemins relatifs sont résolus par rapport au fichier de configuration.
"""

from __future__ import annotations

import re
import tomllib
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from copybot.models import normalize_symbol

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "settings.toml"

FORBIDDEN_KEY_FRAGMENTS = (
    "leverage",
    "margin",
    "short",
    "api_key",
    "apikey",
    "secret",
    "password",
    "token",
)


class ConfigError(ValueError):
    """Configuration invalide ou dangereuse."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SimulationConfig(_Strict):
    mode: Literal["paper"]
    seed: int = 42
    initial_capital: Decimal = Field(gt=0)
    currency: str = Field(default="USD", min_length=3, max_length=3)
    start: AwareDatetime


class ExecutionConfig(_Strict):
    latency_seconds: int = Field(default=0, ge=0)
    slippage_model: Literal["none", "fixed_bps", "random_bps"] = "fixed_bps"
    slippage_bps: Decimal = Field(default=Decimal(5), ge=0, le=500)
    fee_per_order: Decimal = Field(default=Decimal(1), ge=0)
    fee_bps: Decimal = Field(default=Decimal(0), ge=0, le=500)
    allow_fractional: bool = True
    quantity_step: Decimal = Field(default=Decimal("0.0001"), gt=0)


class RiskConfig(_Strict):
    symbol_whitelist: list[str] = Field(min_length=1)
    max_position_pct: Decimal = Field(default=Decimal(20), gt=0, le=100)
    max_order_notional: Decimal = Field(gt=0)
    max_orders_per_day: int = Field(default=20, ge=1)
    max_signal_age_seconds: int | None = Field(default=None, ge=0)
    max_drawdown_pct: Decimal = Field(default=Decimal(25), gt=0, le=100)
    oversell_policy: Literal["reject", "clip"] = "reject"
    require_stop_loss: bool = False
    min_order_notional: Decimal = Field(default=Decimal(10), ge=0)

    @field_validator("symbol_whitelist")
    @classmethod
    def _symbols(cls, v: list[str]) -> list[str]:
        symbols = [normalize_symbol(s) for s in v]
        if len(set(symbols)) != len(symbols):
            raise ValueError("symbol_whitelist contient des doublons")
        return symbols

    @model_validator(mode="after")
    def _check(self):
        if self.min_order_notional >= self.max_order_notional:
            raise ValueError("min_order_notional doit être inférieur à max_order_notional")
        return self


class MarketConfig(_Strict):
    """Prix simulés : marche aléatoire reproductible (graine) ou fichier CSV."""

    source: Literal["synthetic", "csv"] = "synthetic"
    csv_file: Path | None = None
    bar_minutes: int = Field(default=60, ge=1, le=1440)
    horizon_days: int = Field(default=180, ge=1, le=3650)
    annual_drift: Decimal = Field(default=Decimal("0.08"), ge=-1, le=1)
    annual_volatility: Decimal = Field(default=Decimal("0.30"), ge=0, le=3)
    gap_probability: Decimal = Field(default=Decimal("0.01"), ge=0, le=1)
    gap_max_pct: Decimal = Field(default=Decimal(8), ge=0, lt=100)
    default_initial_price: Decimal = Field(default=Decimal(100), gt=0)
    initial_prices: dict[str, Decimal] = Field(default_factory=dict)
    # Modèle « source informée » (pédagogique) : après chaque trade d'origine, le prix dérive
    # dans le sens du trade d'un avantage total ``informed_alpha_pct`` qui se matérialise avec
    # une demi-vie ``informed_half_life_days``. Désactivé : les signaux n'apportent aucune information.
    informed_signals: bool = False
    informed_alpha_pct: Decimal = Field(default=Decimal(4), gt=0, le=50)
    informed_half_life_days: Decimal = Field(default=Decimal(7), gt=0, le=365)

    @field_validator("initial_prices")
    @classmethod
    def _prices(cls, v: dict[str, Decimal]) -> dict[str, Decimal]:
        out = {normalize_symbol(k): p for k, p in v.items()}
        if any(p <= 0 for p in out.values()):
            raise ValueError("les prix initiaux doivent être positifs")
        return out

    @model_validator(mode="after")
    def _check(self):
        if self.source == "csv" and self.csv_file is None:
            raise ValueError('market.csv_file est requis quand market.source = "csv"')
        return self


# Paire crypto AU COMPTANT au format ccxt : « BASE/COTATION » (ex. BTC/USDT).
# Les contrats à terme (« BTC/USDT:USDT ») sont refusés : pas de levier dans ce projet.
SPOT_PAIR_RE = re.compile(r"^[A-Z0-9]{2,15}/[A-Z0-9]{2,10}$")
DATA_TIMEFRAMES = ("1m", "5m", "15m", "30m", "1h", "2h", "4h", "6h", "8h", "12h", "1d")


class DataConfig(_Strict):
    """Collecte de vraies données crypto (phase 1). Données publiques : aucune clé."""

    exchange: str = Field(default="binance", pattern=r"^[a-z0-9_]+$")
    symbols: list[str] = Field(default_factory=lambda: ["BTC/USDT", "ETH/USDT"], min_length=1)
    timeframes: list[str] = Field(default_factory=lambda: ["1h", "4h", "1d"], min_length=1)
    history_start: AwareDatetime = datetime(2020, 1, 1, tzinfo=timezone.utc)
    db_path: Path = Path("data/market.duckdb")
    page_limit: int = Field(default=1000, ge=10, le=5000)
    max_retries: int = Field(default=5, ge=0, le=20)
    # Contrôles de qualité (bougies conservées mais signalées).
    outlier_robust_z: Decimal = Field(default=Decimal(12), gt=0)
    outlier_min_move_pct: Decimal = Field(default=Decimal(10), ge=0)
    stale_min_candles: int = Field(default=6, ge=2)

    @field_validator("symbols")
    @classmethod
    def _pairs(cls, v: list[str]) -> list[str]:
        out = []
        for raw in v:
            pair = raw.strip().upper()
            if not SPOT_PAIR_RE.match(pair):
                raise ValueError(
                    f"paire invalide {raw!r} : format au comptant « BASE/COTATION » attendu "
                    "(ex. BTC/USDT ; les contrats à terme sont refusés)"
                )
            out.append(pair)
        if len(set(out)) != len(out):
            raise ValueError("data.symbols contient des doublons")
        return out

    @field_validator("timeframes")
    @classmethod
    def _timeframes(cls, v: list[str]) -> list[str]:
        bad = [t for t in v if t not in DATA_TIMEFRAMES]
        if bad:
            raise ValueError(
                f"unités de temps non prises en charge : {bad} (autorisées : {', '.join(DATA_TIMEFRAMES)})"
            )
        if len(set(v)) != len(v):
            raise ValueError("data.timeframes contient des doublons")
        return v


class BacktestConfig(_Strict):
    """Phase 2 : backtest réaliste sur les bougies de la base (au comptant, sans levier)."""

    exchange: str = Field(default="bybit", pattern=r"^[a-z0-9_]+$")
    symbol: str = "BTC/USDT"
    timeframe: str = "1d"
    initial_capital: Decimal = Field(default=Decimal(10000), gt=0)
    # Frais en % du montant échangé : « taker » pour les ordres au marché (entrée, sortie, stop),
    # « maker » pour le take-profit (ordre limite qui attend dans le carnet).
    taker_fee_pct: Decimal = Field(default=Decimal("0.1"), ge=0, le=5)
    maker_fee_pct: Decimal = Field(default=Decimal("0.1"), ge=0, le=5)
    # Slippage défavorable (points de base) sur les ordres au marché et les stops.
    slippage_bps: Decimal = Field(default=Decimal(5), ge=0, le=500)
    quantity_step: Decimal = Field(default=Decimal("0.000001"), gt=0)  # pas de quantité de la paire
    min_notional: Decimal = Field(default=Decimal(5), ge=0)  # montant minimal d'un ordre (devise de cotation)
    close_at_end: bool = True  # liquide la position à la dernière clôture (frais et slippage inclus)
    output_dir: Path = Path("outputs/backtests")

    @field_validator("symbol")
    @classmethod
    def _pair(cls, v: str) -> str:
        pair = v.strip().upper()
        if not SPOT_PAIR_RE.match(pair):
            raise ValueError(f"paire au comptant attendue (ex. BTC/USDT) : {v!r}")
        return pair

    @field_validator("timeframe")
    @classmethod
    def _tf(cls, v: str) -> str:
        if v not in DATA_TIMEFRAMES:
            raise ValueError(f"unité de temps non prise en charge : {v!r}")
        return v


class ExecConfig(_Strict):
    """Module d'exécution (étape A) : SIMULATION UNIQUEMENT. Aucun mode réel n'existe dans ce code."""

    db_path: Path = Path("data/execution.sqlite")
    default_mode: Literal["dry_run", "paper"] = "dry_run"  # « demo » et « live » : hors périmètre
    require_stop_loss: bool = True
    max_risk_per_trade_pct: Decimal = Field(default=Decimal(1), gt=0, le=100)
    max_position_pct: Decimal = Field(default=Decimal(100), gt=0, le=100)
    max_orders_per_day: int = Field(default=4, ge=1, le=1000)
    max_daily_loss_pct: Decimal = Field(default=Decimal(5), gt=0, le=100)
    max_drawdown_pct: Decimal = Field(default=Decimal(25), gt=0, le=100)
    max_decision_delay_minutes: int = Field(default=120, ge=1, le=10080)
    max_price_deviation_pct: Decimal = Field(default=Decimal(5), gt=0, le=100)
    approval_days: int = Field(default=30, ge=1, le=365)


class SourcesConfig(_Strict):
    channel_file: Path | None = None
    channel_name: str = Field(default="channel:demo", min_length=1)
    disclosure_file: Path | None = None
    # Achat copié pour chaque déclaration d'achat (montant fixe, en devise du portefeuille).
    disclosure_copy_notional: Decimal = Field(default=Decimal(500), gt=0)
    # Vente partielle déclarée -> on vend ce % de notre position (vente totale -> 100 %).
    disclosure_partial_sale_pct: Decimal = Field(default=Decimal(50), gt=0, le=100)
    portfolio_file: Path | None = None
    # Écart de poids minimal (en points de %) pour générer un signal : filtre le bruit.
    portfolio_min_weight_change_pct: Decimal = Field(default=Decimal("0.5"), ge=0, le=100)
    # Premier instantané : acheter toutes ses positions (True) ou seulement s'en servir de référence.
    portfolio_mirror_initial: bool = True


class OutputConfig(_Strict):
    directory: Path = Path("outputs")


class Settings(_Strict):
    simulation: SimulationConfig
    execution: ExecutionConfig = ExecutionConfig()
    risk: RiskConfig
    market: MarketConfig = MarketConfig()
    data: DataConfig = DataConfig()
    backtest: BacktestConfig = BacktestConfig()
    exec: ExecConfig = ExecConfig()
    sources: SourcesConfig = SourcesConfig()
    output: OutputConfig = OutputConfig()

    @model_validator(mode="after")
    def _check(self):
        if self.risk.max_order_notional > self.simulation.initial_capital:
            raise ValueError("risk.max_order_notional ne peut pas dépasser le capital initial")
        return self


# --------------------------------------------------------------------------- #
# Chargement
# --------------------------------------------------------------------------- #


def _find_forbidden_keys(data: Any, prefix: str = "") -> list[str]:
    found: list[str] = []
    if isinstance(data, dict):
        for key, value in data.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            if any(frag in str(key).lower() for frag in FORBIDDEN_KEY_FRAGMENTS):
                found.append(path)
            found.extend(_find_forbidden_keys(value, path))
    return found


def _resolve_paths(data: dict[str, Any], base_dir: Path) -> None:
    """Résout les chemins relatifs par rapport au dossier du fichier de config."""
    for section, keys in (
        ("sources", ("channel_file", "disclosure_file", "portfolio_file")),
        ("output", ("directory",)),
        ("market", ("csv_file",)),
        ("data", ("db_path",)),
        ("backtest", ("output_dir",)),
        ("exec", ("db_path",)),
    ):
        block = data.get(section)
        if not isinstance(block, dict):
            continue
        for key in keys:
            value = block.get(key)
            if isinstance(value, str) and value:
                p = Path(value)
                block[key] = p if p.is_absolute() else (base_dir / p).resolve()


def settings_from_dict(data: dict[str, Any], base_dir: Path | None = None) -> Settings:
    """Valide un dictionnaire de configuration (utile pour les tests)."""
    forbidden = _find_forbidden_keys(data)
    if forbidden:
        raise ConfigError(
            "Clés interdites dans la configuration : "
            + ", ".join(forbidden)
            + ". Ce prototype fonctionne uniquement en simulation, sans levier, "
            "sans vente à découvert et sans identifiants de courtier."
        )

    mode = data.get("simulation", {}).get("mode")
    if mode != "paper":
        raise ConfigError(f'simulation.mode = {mode!r} refusé : seul le mode "paper" (simulation) est autorisé.')

    if base_dir is not None:
        _resolve_paths(data, base_dir)

    try:
        return Settings.model_validate(data)
    except ValidationError as exc:
        lines = [f"  - {'.'.join(str(p) for p in err['loc'])} : {err['msg']}" for err in exc.errors()]
        raise ConfigError("Configuration invalide :\n" + "\n".join(lines)) from exc


def load_settings(path: str | Path | None = None) -> Settings:
    """Lit et valide un fichier TOML ; lève ``ConfigError`` en cas de problème."""
    path = Path(path) if path is not None else DEFAULT_CONFIG_PATH
    if not path.is_file():
        raise ConfigError(f"Fichier de configuration introuvable : {path}")
    try:
        with path.open("rb") as fh:
            data = tomllib.load(fh)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"TOML invalide dans {path} : {exc}") from exc
    return settings_from_dict(data, base_dir=path.resolve().parent)
