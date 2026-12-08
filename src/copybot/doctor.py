"""Diagnostic global en une passe : ``copybot doctor``.

Contrôles (aucun appel réseau, base ouverte en lecture seule) :
1. environnement : version de Python, dépendances obligatoires et facultatives ;
2. configuration : fichier valide, mode simulation ;
3. base DuckDB : présence, ouverture, intégrité (doublons, bougies impossibles, alignement) ;
4. fraîcheur et qualité des séries de recherche (BTC/USDT, ETH/USDT, SOL/USDT en 1d) ;
5. intégrité des journaux JSONL des simulations (``outputs/**/journal.jsonl``) ;
6. protocole v1 et réserve finale : empreinte de la pré-inscription (aucune modification),
   seuils du code identiques, journal de la réserve, dernier verdict de ``copybot research``.

Statuts : OK, ATTENTION (à surveiller, n'empêche rien), ÉCHEC (à corriger). Code de retour 1 s'il
y a au moins un ÉCHEC, 0 sinon.
"""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
UTC = timezone.utc
OK, WARN, FAIL = "OK", "ATTENTION", "ÉCHEC"

# Empreinte SHA-256 de docs/phase3_preregistration.md (fins de ligne normalisées en \n), annexe A1
# comprise. Toute modification du protocole v1 la change : doctor le signale en ÉCHEC. Une nouvelle
# annexe légitime exige de mettre à jour cette valeur DÉLIBÉRÉMENT, dans un changement séparé.
PREREG_V1_SHA256 = "409ae9489d69fb998cb206b15449f78285be8c0421c7cdc4b4ec87e3de78a7be"

# Empreinte de docs/phase3_preregistration_v2.md (validé le 7 décembre 2026, annexes A1 à A3 comprises), même règle que la v1.
PREREG_V2_SHA256 = "b1a2a2206ae1671bbf9ae9832fa3b3d7ed66085152ab4059e2689a6a03650a78"
# Empreinte de docs/phase3_preregistration_v3.md (écrit et figé le 7 décembre 2026), même règle.
PREREG_V3_SHA256 = "cf02758907eeb5acef56606b30c0004d551aad82f192441bf58ddb92c2029c70"
PREREG_V4_SHA256 = "9b56bc5f84fbf3284f1fc7f0196378b7676d2bcb4cef32b1ad24164e3b8329fc"
PREREG_V5_SHA256 = "85b61b9f886da92a2b06793b4e0877902676785c6516eec5d59fbe87d1ed4461"
EVOLUTION_SHA256 = "a92d905e9c9fa390b7cca3964a19e6a2ca49af38858e171681cbeefa5d254ef2"  # docs/evolution_protocol.md

# Seuils du protocole v1 tels que pré-inscrits (section 4) : comparés à ceux du code.
PREREG_V1_THRESHOLDS = {
    "min_sharpe": 1.0,
    "max_drawdown_pct": 20.0,
    "min_profit_factor": 1.3,
    "min_trades": 30,
    "min_positive_windows": 0.6,
    "min_holdout_sharpe": 0.5,
    "train_bars": 730,
    "test_bars": 180,
    "step_bars": 180,
    "min_train_trades": 3,
}

REQUIRED = ("pydantic", "pandas", "duckdb", "ccxt")
OPTIONAL = ("streamlit", "plotly", "pytest", "ruff")


@dataclass(frozen=True)
class Check:
    section: str
    name: str
    status: str
    detail: str


def normalized_sha256(path: Path) -> str:
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------- #


def check_environment() -> list[Check]:
    out = []
    v = sys.version_info
    out.append(
        Check("Environnement", "Python", OK if v >= (3, 11) else FAIL, f"{v.major}.{v.minor}.{v.micro} (3.11 minimum)")
    )
    for pkg in REQUIRED + OPTIONAL:
        try:
            version = importlib.metadata.version(pkg)
            out.append(Check("Environnement", pkg, OK, version))
        except importlib.metadata.PackageNotFoundError:
            status = FAIL if pkg in REQUIRED else WARN
            hint = 'pip install -e ".[data]"' if pkg in REQUIRED else 'pip install -e ".[dashboard,dev]"'
            out.append(Check("Environnement", pkg, status, f"absent ({hint})"))
    return out


def check_config(config_path: str | None):
    from copybot.config import ConfigError, load_settings

    try:
        settings = load_settings(config_path)
    except ConfigError as exc:
        return None, [Check("Configuration", "settings.toml", FAIL, str(exc).splitlines()[0])]
    return settings, [
        Check("Configuration", "settings.toml", OK, f"valide, mode {settings.simulation.mode} (simulation uniquement)")
    ]


def check_database(
    db: Path, settings, *, now: datetime, pairs: list[str], exchange: str, timeframe: str = "1d"
) -> list[Check]:
    from copybot.data.quality import check_series
    from copybot.data.store import CandleStore
    from copybot.data.timeframes import last_closed_open_ms, tf_ms, to_ms

    if not db.is_file():
        return [Check("Base de données", str(db.name), FAIL, f"introuvable ({db}) : copybot data fetch")]
    try:
        store = CandleStore(db, read_only=True)
    except Exception as exc:  # fichier verrouillé, corrompu, version incompatible…
        return [Check("Base de données", str(db.name), FAIL, f"ouverture impossible : {exc}")]
    out = []
    with store:
        integ = store.integrity()
        if not integ.get("ok"):
            out.append(Check("Base de données", "intégrité", FAIL, json.dumps(integ, ensure_ascii=False)))
        else:
            out.append(
                Check(
                    "Base de données",
                    "intégrité",
                    OK,
                    f"{integ['candles']} bougies, {integ['series']} séries, 0 doublon, 0 bougie impossible, "
                    f"0 horodatage non aligné, {integ['ingest_runs']} collectes journalisées",
                )
            )
        expected = last_closed_open_ms(now, timeframe)
        d = settings.data
        for pair in pairs:
            df = store.load(exchange, pair, timeframe)
            name = f"{exchange} {pair} {timeframe}"
            if df.empty:
                out.append(
                    Check(
                        "Données",
                        name,
                        FAIL,
                        f"absente : copybot data fetch --exchange {exchange} --symbols {pair} --timeframes {timeframe}",
                    )
                )
                continue
            last = df["ts_utc"].iloc[-1].to_pydatetime()
            lag = (expected - to_ms(last)) // tf_ms(timeframe)
            status = OK if lag <= 0 else (WARN if lag <= 3 else FAIL)
            fresh = "à jour" if lag <= 0 else f"en retard de {lag} bougie(s) clôturée(s)"
            rep = check_series(
                df,
                timeframe,
                robust_z=float(d.outlier_robust_z),
                min_move_pct=float(d.outlier_min_move_pct),
                stale_min=d.stale_min_candles,
            )
            if not rep.ok:
                status = FAIL
            warnings = ", ".join(f"{k} {v}" for k, v in rep.counts.items()) or "aucun avertissement"
            out.append(
                Check(
                    "Données",
                    name,
                    status,
                    f"dernière bougie {last:%Y-%m-%d} ({fresh}), {rep.candles} bougies, "
                    f"complétude {rep.completeness_pct:.2f} %, {'aucune erreur' if rep.ok else 'ERREURS'} "
                    f"({warnings})",
                )
            )
    return out


def check_journals(root: Path) -> list[Check]:
    files = sorted(root.rglob("journal.jsonl")) if root.is_dir() else []
    if not files:
        return [Check("Journaux", "journal.jsonl", OK, f"aucun journal de simulation dans {root}")]
    bad = []
    for f in files:
        try:
            records = [json.loads(line) for line in f.read_text(encoding="utf-8").splitlines() if line.strip()]
            seq_ok = [r["seq"] for r in records] == list(range(1, len(records) + 1))
            bounds_ok = bool(records) and records[0]["type"] == "run_start" and records[-1]["type"] == "run_end"
            if not (seq_ok and bounds_ok):
                bad.append(f"{f.relative_to(root)} (séquence ou bornes)")
        except (OSError, ValueError, KeyError) as exc:
            bad.append(f"{f.relative_to(root)} ({type(exc).__name__})")
    if bad:
        return [Check("Journaux", "journal.jsonl", FAIL, f"{len(bad)}/{len(files)} invalides : {'; '.join(bad[:5])}")]
    return [
        Check(
            "Journaux",
            "journal.jsonl",
            OK,
            f"{len(files)} journaux valides (JSON, séquence continue, début et fin présents)",
        )
    ]


def check_execution(path: Path) -> list[Check]:
    """Journal d'exécution (simulation) : chaîne d'empreintes, ajout seul, modes autorisés."""
    from copybot.execution.gate import ALLOWED_MODES
    from copybot.execution.journal import ExecutionJournal, JournalError

    if not path.is_file():
        return [Check("Exécution (simulation)", "journal", OK, "pas encore de journal (aucune session créée)")]
    try:
        with ExecutionJournal(path, read_only=True) as j:
            v = j.verify()
            modes = {r["mode"] for r in j.query("SELECT DISTINCT mode FROM sessions")}
            sessions = j.count("sessions")
            mode = j.journal_mode
    except (JournalError, Exception) as exc:  # fichier verrouillé ou illisible
        return [Check("Exécution (simulation)", "journal", FAIL, f"lecture impossible : {exc}")]
    out = [
        Check(
            "Exécution (simulation)",
            "journal",
            OK if v.ok else FAIL,
            f"{v.detail}, mode {mode}, {sessions} session(s)" if v.ok else f"ALTÉRÉ : {v.detail}",
        )
    ]
    bad = sorted(modes - set(ALLOWED_MODES))
    out.append(
        Check(
            "Exécution (simulation)",
            "modes",
            OK if not bad else FAIL,
            "dry_run / paper uniquement, aucun mode réel" if not bad else f"modes interdits : {bad}",
        )
    )
    return out


def check_protocol_v2(docs: Path) -> list[Check]:
    """Protocole v2 : pré-inscription figée, réserve v2 (journal séparé)."""
    prereg = docs / "phase3_preregistration_v2.md"
    if not prereg.is_file():
        return [Check("Protocole v2", "pré-inscription", FAIL, f"introuvable : {prereg}")]
    digest = normalized_sha256(prereg)
    out = [
        Check(
            "Protocole v2",
            "pré-inscription",
            OK if digest == PREREG_V2_SHA256 else FAIL,
            "inchangée (empreinte SHA-256 conforme)"
            if digest == PREREG_V2_SHA256
            else f"MODIFIÉE : empreinte {digest[:12]}… ≠ {PREREG_V2_SHA256[:12]}…",
        )
    ]
    log = docs / "phase3_v2_holdout_log.md"
    out.append(
        Check(
            "Protocole v2",
            "réserve finale",
            OK,
            f"consultée (voir {log.name})"
            if log.is_file()
            else "lue par le protocole v3 (voir phase3_v3_holdout_log.md)"
            if (docs / "phase3_v3_holdout_log.md").is_file()
            else "INTACTE : jamais consultée",
        )
    )
    return out


def check_protocol_v3(docs: Path) -> list[Check]:
    """Protocole v3 : pré-inscription figée, registre d'essais intact, gel et réserve."""
    from copybot.backtest.research_v3 import Paths
    from copybot.backtest.trials import RegistryError, TrialRegistry

    paths = Paths(docs)
    if not paths.prereg.is_file():
        return [Check("Protocole v3", "pré-inscription", FAIL, f"introuvable : {paths.prereg}")]
    digest = normalized_sha256(paths.prereg)
    out = [
        Check(
            "Protocole v3",
            "pré-inscription",
            OK if digest == PREREG_V3_SHA256 else FAIL,
            "inchangée (empreinte SHA-256 conforme)"
            if digest == PREREG_V3_SHA256
            else f"MODIFIÉE : empreinte {digest[:12]}… ≠ {PREREG_V3_SHA256[:12]}…",
        )
    ]
    try:
        n = TrialRegistry(paths.registry).count()
        out.append(Check("Protocole v3", "registre d'essais", OK, f"{n} essais, chaîne d'empreintes intacte"))
    except RegistryError as exc:
        out.append(Check("Protocole v3", "registre d'essais", FAIL, f"ALTÉRÉ : {exc}"))
    out.append(
        Check(
            "Protocole v3",
            "réserve finale",
            OK,
            f"consultée (voir {paths.holdout_log.name})"
            if paths.holdout_log.is_file()
            else ("finalistes gelés, réserve non lue" if paths.finalists.is_file() else "INTACTE : jamais consultée"),
        )
    )
    return out


def check_protocol_v4(docs: Path) -> list[Check]:
    """Protocole v4 (day trading) : pré-inscription figée, registre intact, gel et réserve entrevue."""
    from copybot.backtest.research_v4 import Paths
    from copybot.backtest.trials import RegistryError, TrialRegistry

    paths = Paths(docs)
    if not paths.prereg.is_file():
        return [Check("Protocole v4", "pré-inscription", FAIL, f"introuvable : {paths.prereg}")]
    digest = normalized_sha256(paths.prereg)
    out = [
        Check(
            "Protocole v4",
            "pré-inscription",
            OK if digest == PREREG_V4_SHA256 else FAIL,
            "inchangée (empreinte SHA-256 conforme)"
            if digest == PREREG_V4_SHA256
            else f"MODIFIÉE : empreinte {digest[:12]}… ≠ {PREREG_V4_SHA256[:12]}…",
        )
    ]
    try:
        n = TrialRegistry(paths.registry).count()
        out.append(Check("Protocole v4", "registre d'essais", OK, f"{n} essais, chaîne d'empreintes intacte"))
    except RegistryError as exc:
        out.append(Check("Protocole v4", "registre d'essais", FAIL, f"ALTÉRÉ : {exc}"))
    out.append(
        Check(
            "Protocole v4",
            "réserve entrevue",
            OK,
            f"consultée (voir {paths.holdout_log.name})"
            if paths.holdout_log.is_file()
            else ("finalistes gelés, réserve non lue" if paths.finalists.is_file() else "jamais consultée par v4"),
        )
    )
    return out


def check_evolution(docs: Path) -> list[Check]:
    """Protocole d'évolution sous contrôle : règles du carnet de bord et de promotion figées."""
    path = docs / "evolution_protocol.md"
    if not path.is_file():
        return [Check("Évolution sous contrôle", "règles", FAIL, f"introuvable : {path}")]
    digest = normalized_sha256(path)
    ok = digest == EVOLUTION_SHA256
    detail = (
        "inchangées (empreinte SHA-256 conforme)"
        if ok
        else f"MODIFIÉES : empreinte {digest[:12]}… ≠ {EVOLUTION_SHA256[:12]}…"
    )
    return [Check("Évolution sous contrôle", "règles", OK if ok else FAIL, detail)]


def check_protocol_v5(docs: Path) -> list[Check]:
    """Protocole v5 (ordres limites) : pré-inscription figée, registre intact, gel et réserve entrevue."""
    from copybot.backtest.research_v5 import Paths
    from copybot.backtest.trials import RegistryError, TrialRegistry

    paths = Paths(docs)
    if not paths.prereg.is_file():
        return [Check("Protocole v5", "pré-inscription", FAIL, f"introuvable : {paths.prereg}")]
    digest = normalized_sha256(paths.prereg)
    out = [
        Check(
            "Protocole v5",
            "pré-inscription",
            OK if digest == PREREG_V5_SHA256 else FAIL,
            "inchangée (empreinte SHA-256 conforme)"
            if digest == PREREG_V5_SHA256
            else f"MODIFIÉE : empreinte {digest[:12]}… ≠ {PREREG_V5_SHA256[:12]}…",
        )
    ]
    try:
        n = TrialRegistry(paths.registry).count()
        out.append(Check("Protocole v5", "registre d'essais", OK, f"{n} essais, chaîne d'empreintes intacte"))
    except RegistryError as exc:
        out.append(Check("Protocole v5", "registre d'essais", FAIL, f"ALTÉRÉ : {exc}"))
    out.append(
        Check(
            "Protocole v5",
            "réserve entrevue",
            OK,
            f"consultée (voir {paths.holdout_log.name})"
            if paths.holdout_log.is_file()
            else ("finalistes gelés, réserve non lue" if paths.finalists.is_file() else "jamais consultée par v5"),
        )
    )
    return out


def check_forward(root: Path, now: datetime | None = None) -> list[Check]:
    """Suivi fictif (copybot paper) et challenger horaire : journaux intacts et à jour."""
    return _check_main_forward(root, now) + _check_challenger(root / "challenger")


def _check_challenger(root: Path) -> list[Check]:
    from copybot.backtest.trials import RegistryError, TrialRegistry
    from copybot.forward.challenger import Paths

    paths = Paths(root)
    if not paths.config.is_file():
        return []
    try:
        n = TrialRegistry(paths.journal).count()
    except RegistryError as exc:
        return [Check("Suivi fictif", "challenger (non validé)", FAIL, f"journal ALTÉRÉ : {exc}")]
    return [Check("Suivi fictif", "challenger (non validé)", OK, f"{n} jours inscrits, chaîne intacte")]


def _check_main_forward(root: Path, now: datetime | None = None) -> list[Check]:
    from copybot.backtest.trials import RegistryError, TrialRegistry
    from copybot.forward.tracker import Paths, load_config

    paths = Paths(root)
    if not paths.config.is_file():
        return [Check("Suivi fictif", "suivi", OK, "aucun suivi démarré (copybot paper init)")]
    cfg = load_config(paths)
    try:
        recs = TrialRegistry(paths.journal).verify()
    except RegistryError as exc:
        return [Check("Suivi fictif", "journal", FAIL, f"ALTÉRÉ : {exc}")]
    now = now or datetime.now(timezone.utc)
    if not recs:
        start = cfg.start_dt
        late = (now - start).days > 4
        return [
            Check(
                "Suivi fictif",
                "journal",
                WARN if late else OK,
                f"aucun jour inscrit, début le {cfg.start}" + (" : lancez copybot paper update" if late else ""),
            )
        ]
    last = datetime.fromisoformat(recs[-1]["key"]).replace(tzinfo=timezone.utc)
    age = (now - last).days
    return [
        Check(
            "Suivi fictif",
            "journal",
            OK if age <= 4 else WARN,
            f"{len(recs)} jours inscrits, chaîne intacte, dernier jour {recs[-1]['key']}"
            + ("" if age <= 4 else f" (il y a {age} jours : tâche planifiée arrêtée ?)"),
        )
    ]


def check_protocol(docs: Path, research_dir: Path) -> list[Check]:
    from copybot.backtest.research import Protocol

    out = []
    prereg = docs / "phase3_preregistration.md"
    if not prereg.is_file():
        out.append(Check("Protocole v1", "pré-inscription", FAIL, f"introuvable : {prereg}"))
    else:
        digest = normalized_sha256(prereg)
        out.append(
            Check(
                "Protocole v1",
                "pré-inscription",
                OK if digest == PREREG_V1_SHA256 else FAIL,
                "inchangée (empreinte SHA-256 conforme)"
                if digest == PREREG_V1_SHA256
                else f"MODIFIÉE : empreinte {digest[:12]}… ≠ {PREREG_V1_SHA256[:12]}…",
            )
        )
    p = Protocol()
    diffs = {k: (getattr(p, k), v) for k, v in PREREG_V1_THRESHOLDS.items() if getattr(p, k) != v}
    out.append(
        Check(
            "Protocole v1",
            "seuils du code",
            OK if not diffs else FAIL,
            "identiques à la pré-inscription" if not diffs else f"différents : {diffs}",
        )
    )

    log = docs / "phase3_holdout_log.md"
    if not log.is_file():
        out.append(
            Check(
                "Protocole v1",
                "réserve finale",
                OK,
                "INTACTE : jamais consultée (aucune famille n'a rempli les critères 1 à 7)",
            )
        )
    else:
        rows = [
            line for line in log.read_text(encoding="utf-8").splitlines() if line.startswith("| 20")
        ]  # lignes datées
        families = [r.split("|")[2].strip() for r in rows]
        dup = sorted({f for f in families if families.count(f) > 1})
        status = WARN if dup else OK
        out.append(
            Check(
                "Protocole v1",
                "réserve finale",
                status,
                f"consultée {len(rows)} fois ({', '.join(families)})"
                + (f" ; PLUSIEURS FOIS pour {', '.join(dup)}" if dup else ""),
            )
        )

    reports = sorted(research_dir.glob("*/research_report.json")) if research_dir.is_dir() else []
    conform = []
    for r in reports:
        try:
            data = json.loads(r.read_text(encoding="utf-8"))
            if data.get("protocol_conforms"):
                conform.append((data.get("generated_utc", ""), r.parent.name, data))
        except (OSError, ValueError):
            continue
    if not conform:
        out.append(Check("Protocole v1", "dernier verdict", WARN, "aucun rapport conforme : copybot research"))
    else:
        when, name, data = max(conform)
        verdicts = ", ".join(f"{f['family']} {f['verdict']}" for f in data.get("families", []))
        out.append(Check("Protocole v1", "dernier verdict", OK, f"{name} ({when[:10]}) : {verdicts}"))
    return out


# --------------------------------------------------------------------------- #


def run_doctor(
    config_path: str | None = None,
    db: str | Path | None = None,
    *,
    now: datetime | None = None,
    docs: Path | None = None,
    outputs: Path | None = None,
    forward_dir: Path | None = None,
) -> list[Check]:
    now = now or datetime.now(UTC)
    checks = check_environment()
    settings, cfg_checks = check_config(config_path)
    checks += cfg_checks
    if settings is None:
        return checks
    from copybot.backtest.research import Protocol

    p = Protocol()
    db_path = Path(db) if db else settings.data.db_path
    checks += check_database(
        db_path, settings, now=now, pairs=[p.symbol, *p.other_pairs], exchange=p.exchange, timeframe=p.timeframe
    )
    out_root = outputs or settings.output.directory
    checks += check_journals(out_root)
    checks += check_execution(settings.exec.db_path)
    checks += check_protocol(docs or PROJECT_ROOT / "docs", settings.backtest.output_dir.parent / "research")
    checks += check_protocol_v2(docs or PROJECT_ROOT / "docs")
    checks += check_protocol_v3(docs or PROJECT_ROOT / "docs")
    checks += check_protocol_v4(docs or PROJECT_ROOT / "docs")
    checks += check_protocol_v5(docs or PROJECT_ROOT / "docs")
    checks += check_evolution(docs or PROJECT_ROOT / "docs")
    checks += check_forward(forward_dir or PROJECT_ROOT / "data" / "forward", now=now)
    return checks


def summary(checks: list[Check]) -> dict[str, Any]:
    counts = {s: sum(c.status == s for c in checks) for s in (OK, WARN, FAIL)}
    return {"ok": counts[FAIL] == 0, "counts": counts}


def print_report(checks: list[Check]) -> None:
    icons = {OK: "✓", WARN: "!", FAIL: "✗"}
    section = None
    for c in checks:
        if c.section != section:
            section = c.section
            print(f"\n{section}")
        print(f"  {icons[c.status]} {c.status:<10} {c.name:<22} {c.detail}")
    s = summary(checks)
    print(
        f"\nBilan : {s['counts'][OK]} OK, {s['counts'][WARN]} attention, {s['counts'][FAIL]} échec(s)"
        + (" — tout est en ordre." if s["ok"] else " — à corriger.")
    )
