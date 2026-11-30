"""Pipeline : yeux -> parseur -> risque -> bras -> suivi, sur une horloge simulée.

Déroulement d'une simulation :
1. Tous les signaux des connecteurs sont chargés et fusionnés par heure de
   réception (à heure égale, dans l'ordre des sources).
2. La simulation avance d'un instant à l'autre : chaque clôture de barre de
   prix et chaque réception de signal. À chaque instant :
   a. le courtier exécute les ordres échus et les stop-loss (``step``) ;
   b. les signaux reçus à cet instant sont dédoublonnés, parsés, contrôlés
      par le module de risque, puis soumis au courtier.
3. Chaque étape est écrite dans le journal JSONL.

Un signal reçu avant le début ou après la fin des prix simulés est refusé
(on ne trade jamais sans prix).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime

from copybot import __version__
from copybot.arms.paper_broker import PaperBroker
from copybot.arms.risk import RiskManager
from copybot.arms.slippage import SlippageModel
from copybot.clock import SimClock
from copybot.eyes import SignalSource, sources_from_settings
from copybot.market.informed import informed_feed_from_settings
from copybot.market.price_feed import BarPriceFeed, price_feed_from_settings
from copybot.models import Fill, Order, RawSignal, Rejection, RejectReason, TradeIntent
from copybot.parser.text_parser import SignalParser
from copybot.tracking.ledger import Ledger


@dataclass(frozen=True)
class StagedRejection:
    stage: str  # "ingestion", "parser", "risk" ou "broker"
    rejection: Rejection


@dataclass
class RunResult:
    settings: object
    broker: PaperBroker
    signals: list[RawSignal]
    intents: dict[str, TradeIntent] = field(default_factory=dict)  # id -> intention
    orders: dict[str, Order] = field(default_factory=dict)  # id -> ordre (hors stops)
    rejections: list[StagedRejection] = field(default_factory=list)
    ledger: Ledger | None = None
    start: datetime | None = None
    end: datetime | None = None

    @property
    def fills(self) -> list[Fill]:
        return self.broker.fills

    @property
    def signals_by_id(self) -> dict[str, RawSignal]:
        return {s.id: s for s in self.signals}

    def rejections_at(self, stage: str) -> list[Rejection]:
        return [r.rejection for r in self.rejections if r.stage == stage]


class Pipeline:
    def __init__(
        self,
        settings,
        *,
        feed: BarPriceFeed | None = None,
        sources: Iterable[SignalSource] | None = None,
        ledger: Ledger | None = None,
    ) -> None:
        if settings.simulation.mode != "paper":  # défense en profondeur
            raise RuntimeError("le pipeline ne fonctionne qu'en mode simulation (paper)")
        self.settings = settings
        self.sources = list(sources) if sources is not None else sources_from_settings(settings)
        if feed is None:
            feed = price_feed_from_settings(settings)
            if settings.market.informed_signals:  # prix influencés par les trades d'origine
                feed = informed_feed_from_settings(feed, settings, [s for src in self.sources for s in src.load()])
        self.feed = feed
        self.ledger = ledger if ledger is not None else Ledger()
        self.parser = SignalParser.from_settings(settings)
        self.slippage = SlippageModel.from_settings(settings)
        self.broker = PaperBroker(settings, self.feed, self.slippage)
        self.risk = RiskManager(settings, self.feed, self.slippage)

    def run(self) -> RunResult:
        start = self.settings.simulation.start
        bar_times = [t for t in self.feed.all_times() if t >= start]
        if not bar_times:
            raise RuntimeError("aucun prix simulé après le début de la simulation")
        end = bar_times[-1]

        signals: list[RawSignal] = []
        for source in self.sources:
            signals.extend(source.load())
        signals.sort(key=lambda s: s.received_at)  # tri stable : ordre des sources conservé

        result = RunResult(self.settings, self.broker, signals, ledger=self.ledger, start=start, end=end)
        self.ledger.log(
            "run_start",
            start,
            {
                "version": __version__,
                "mode": self.settings.simulation.mode,
                "seed": self.settings.simulation.seed,
                "sources": [repr(s) for s in self.sources],
                "signals": len(signals),
                "end": end,
                "settings": self.settings.model_dump(mode="json"),
            },
        )

        # Signaux hors de la période de prix : refusés d'emblée.
        in_range: list[RawSignal] = []
        for sig in signals:
            if start <= sig.received_at <= end:
                in_range.append(sig)
            else:
                self.ledger.log("signal", max(start, min(sig.received_at, end)), sig)
                when = "avant le début" if sig.received_at < start else "après la fin"
                reason = RejectReason.STALE_SIGNAL if sig.received_at < start else RejectReason.NO_PRICE
                self._reject(
                    result,
                    "ingestion",
                    Rejection(
                        subject_id=sig.id,
                        reason=reason,
                        message=f"signal reçu {when} de la période de prix simulés",
                        at=sig.received_at,
                    ),
                    at=max(start, min(sig.received_at, end)),
                )

        timeline = sorted(set(bar_times) | {s.received_at for s in in_range})
        clock = SimClock(start)
        seen: set[str] = set()
        queue = iter(in_range)
        nxt = next(queue, None)

        for t in timeline:
            clock.advance_to(t)
            self._step_broker(result, t)
            while nxt is not None and nxt.received_at == t:
                self._handle_signal(result, nxt, seen, t)
                nxt = next(queue, None)

        self.ledger.log(
            "run_end",
            end,
            {
                "fills": len(self.broker.fills),
                "rejections": len(result.rejections),
                "final_equity": self.broker.equity_at(end),
                "kill_switch_at": self.broker.kill_switch_at,
            },
        )
        return result

    # ------------------------------------------------------------------ #

    def _step_broker(self, result: RunResult, t: datetime) -> None:
        was_killed = self.broker.kill_switch_active
        for event in self.broker.step(t):
            if isinstance(event, Fill):
                self.ledger.log("fill", event.filled_at, event)
            else:
                self._reject(result, "broker", event, at=event.at)
        if self.broker.kill_switch_active and not was_killed:
            point = self.broker.equity_curve[-1]
            self.ledger.log(
                "kill_switch",
                self.broker.kill_switch_at,
                {
                    "drawdown_pct": point.drawdown_pct,
                    "equity": point.equity,
                    "threshold_pct": self.settings.risk.max_drawdown_pct,
                    "message": "arrêt d'urgence : plus aucun achat jusqu'à la fin de la simulation",
                },
            )

    def _handle_signal(self, result: RunResult, sig: RawSignal, seen: set[str], t: datetime) -> None:
        self.ledger.log("signal", t, sig)
        if sig.id in seen:
            self._reject(
                result,
                "ingestion",
                Rejection(
                    subject_id=sig.id,
                    reason=RejectReason.DUPLICATE,
                    message="signal déjà reçu (même source, même contenu)",
                    at=t,
                ),
                at=t,
            )
            return
        seen.add(sig.id)

        parsed = self.parser.parse(sig)
        if not parsed.ok:
            self._reject(result, "parser", parsed.rejection, at=t)
            return
        intent = parsed.intent
        result.intents[intent.id] = intent
        self.ledger.log("intent", t, intent)

        decision = self.risk.evaluate(intent, self.broker, t)
        if isinstance(decision, Rejection):
            self._reject(result, "risk", decision, at=t)
            return
        self.broker.submit(decision)
        result.orders[decision.id] = decision
        self.ledger.log("order", t, decision)
        # Latence nulle : exécuter tout de suite, au même instant simulé.
        if decision.execute_at == t:
            self._step_broker(result, t)

    def _reject(self, result: RunResult, stage: str, rejection: Rejection, *, at: datetime) -> None:
        result.rejections.append(StagedRejection(stage, rejection))
        self.ledger.log("rejection", at, {"stage": stage, **rejection.model_dump(mode="json")})


def run_simulation(settings, *, ledger: Ledger | None = None, **kwargs) -> RunResult:
    return Pipeline(settings, ledger=ledger, **kwargs).run()
