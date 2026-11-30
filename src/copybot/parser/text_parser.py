"""Parseur : convertit un ``RawSignal`` en ``TradeIntent`` validé, ou en refus.

Formats de taille acceptés (toujours avec une unité explicite) :
- quantité : ``10 actions``, ``2,5 titres``, ``10 shares``
- montant  : ``1000 $``, ``$1000``, ``1000 USD``, ``1000 dollars``
- pourcentage : ``5 %``, ``5 pourcent``
  - pour un achat : % du capital (PERCENT_EQUITY) ;
  - pour une vente : % de la position détenue (PERCENT_POSITION).
- ``tout`` / ``all`` : vente de 100 % de la position (refusé pour un achat).

Stop-loss facultatif, en prix absolu : ``SL 120``, ``stop-loss: 120 $``,
``stop à 120``. Sa cohérence avec le prix du marché est vérifiée plus tard par
le module de risque (le parseur ne connaît pas les prix).

Les vérifications s'enchaînent dans cet ordre ; la première qui échoue donne la
raison du refus : texte vide, vente à découvert, formulation vague, action,
stop-loss, taille, nombres sans unité, symbole.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from pydantic import ValidationError

from copybot.models import (
    SYMBOL_RE,
    Action,
    RawSignal,
    Rejection,
    RejectReason,
    Size,
    SizeType,
    TradeIntent,
    normalize_symbol,
)
from copybot.parser import rules


class ParseFailure(Exception):
    def __init__(self, reason: RejectReason, message: str) -> None:
        super().__init__(message)
        self.reason = reason
        self.message = message


@dataclass(frozen=True)
class ParseResult:
    intent: TradeIntent | None = None
    rejection: Rejection | None = None

    @property
    def ok(self) -> bool:
        return self.intent is not None


@dataclass(frozen=True)
class ParsedFields:
    action: Action
    symbol: str
    size: Size
    stop_loss: Decimal | None


# --------------------------------------------------------------------------- #
# Outils
# --------------------------------------------------------------------------- #


def _blank(text: str, start: int, end: int) -> str:
    """Remplace une portion par des espaces (garde les positions intactes)."""
    return text[:start] + " " * (end - start) + text[end:]


def _to_decimal(num: str, sign: str | None = None) -> Decimal:
    """Convertit « 1 000,5 » / « 2.5 » en Decimal ; refuse les séparateurs ambigus."""
    raw = num.replace(" ", "").replace(" ", "")
    for sep in (",", "."):
        if sep in raw:
            int_part, dec_part = raw.split(sep, 1)
            # « 1,000 » ou « 2.500 » : milliers ou décimales ? On ne devine pas.
            if len(dec_part) == 3 and int_part.lstrip("0") != "":
                raise ParseFailure(
                    RejectReason.AMBIGUOUS,
                    f"nombre ambigu « {num} » : séparateur de milliers ou décimales ? "
                    f"Écrivez par exemple {int_part}{dec_part} ou {int_part}.{dec_part}0",
                )
    try:
        value = Decimal(raw.replace(",", "."))
    except InvalidOperation as exc:  # pragma: no cover - le regex l'empêche
        raise ParseFailure(RejectReason.PARSE_ERROR, f"nombre illisible « {num} »") from exc
    return -value if sign in ("-", "−") else value


# --------------------------------------------------------------------------- #
# Parseur
# --------------------------------------------------------------------------- #


class SignalParser:
    def __init__(self, whitelist: Iterable[str], currency: str = "USD") -> None:
        self.whitelist = frozenset(normalize_symbol(s) for s in whitelist)
        self.currency = currency.upper()

    @classmethod
    def from_settings(cls, settings) -> SignalParser:
        return cls(settings.risk.symbol_whitelist, settings.simulation.currency)

    # ----------------------------------------------------------------- API --- #

    def parse(self, signal: RawSignal) -> ParseResult:
        try:
            if isinstance(signal.payload, str):
                fields = self.parse_text(signal.payload)
                raw_text = signal.payload
            else:
                fields = self.parse_structured(signal.payload)
                raw_text = None
            intent = TradeIntent(
                signal_id=signal.id,
                source_kind=signal.kind,
                action=fields.action,
                symbol=fields.symbol,
                size=fields.size,
                stop_loss=fields.stop_loss,
                created_at=signal.received_at,
                raw_text=raw_text,
            )
            return ParseResult(intent=intent)
        except ParseFailure as exc:
            return self._reject(signal, exc.reason, exc.message)
        except ValidationError as exc:
            msg = "; ".join(e["msg"] for e in exc.errors())
            return self._reject(signal, RejectReason.PARSE_ERROR, f"intention invalide : {msg}")

    def parse_text(self, text: str) -> ParsedFields:
        if not text or not text.strip():
            raise ParseFailure(RejectReason.PARSE_ERROR, "message vide")

        if m := rules.SHORT_RE.search(text):
            raise ParseFailure(
                RejectReason.SHORT_NOT_ALLOWED,
                f"vente à découvert interdite (« {m.group(0)} ») : ce bot ne fait que des positions longues",
            )
        if m := rules.VAGUE_RE.search(text):
            raise ParseFailure(
                RejectReason.AMBIGUOUS,
                f"formulation vague (« {m.group(0)} ») : il faut une action, un symbole "
                "et une taille précise (ex. « BUY AAPL 10 actions »)",
            )

        action = self._find_action(text)
        work, stop_loss = self._extract_stop(text, action)
        work, size = self._extract_size(work, action)
        self._check_leftover_numbers(work)
        symbol = self._find_symbol(work, original=text)
        return ParsedFields(action=action, symbol=symbol, size=size, stop_loss=stop_loss)

    def parse_structured(self, payload: Mapping[str, Any]) -> ParsedFields:
        """Signal déjà structuré (ex. JSON d'une déclaration) : mêmes règles."""
        raw_action = str(payload.get("action", "")).strip()
        if not raw_action:
            raise ParseFailure(RejectReason.MISSING_ACTION, "champ « action » manquant")
        if rules.SHORT_RE.fullmatch(raw_action):
            raise ParseFailure(RejectReason.SHORT_NOT_ALLOWED, "vente à découvert interdite")
        if rules.BUY_RE.fullmatch(raw_action):
            action = Action.BUY
        elif rules.SELL_RE.fullmatch(raw_action):
            action = Action.SELL
        else:
            raise ParseFailure(RejectReason.AMBIGUOUS, f"action inconnue « {raw_action} »")

        raw_symbol = str(payload.get("symbol", "")).strip()
        if not raw_symbol:
            raise ParseFailure(RejectReason.MISSING_SYMBOL, "champ « symbol » manquant")
        symbol = self._check_symbol(raw_symbol)

        size_fields = {
            "quantity": SizeType.QUANTITY,
            "notional": SizeType.NOTIONAL,
            "percent": SizeType.PERCENT_EQUITY if action is Action.BUY else SizeType.PERCENT_POSITION,
        }
        present = [k for k in size_fields if payload.get(k) is not None]
        if not present:
            raise ParseFailure(RejectReason.MISSING_SIZE, "taille manquante (quantity, notional ou percent)")
        if len(present) > 1:
            raise ParseFailure(RejectReason.AMBIGUOUS, f"plusieurs tailles fournies : {present}")
        key = present[0]
        value = self._decimal_field(payload[key], key, RejectReason.INVALID_SIZE)
        size = self._make_size(size_fields[key], value)

        stop = payload.get("stop_loss")
        stop_loss = None
        if stop is not None:
            if action is Action.SELL:
                raise ParseFailure(RejectReason.INVALID_STOP, "stop-loss interdit sur une vente")
            stop_loss = self._decimal_field(stop, "stop_loss", RejectReason.INVALID_STOP)
            if stop_loss <= 0:
                raise ParseFailure(RejectReason.INVALID_STOP, "le stop-loss doit être un prix positif")
        return ParsedFields(action=action, symbol=symbol, size=size, stop_loss=stop_loss)

    # ------------------------------------------------------------- Étapes --- #

    def _find_action(self, text: str) -> Action:
        has_buy = rules.BUY_RE.search(text) is not None
        has_sell = rules.SELL_RE.search(text) is not None
        if has_buy and has_sell:
            raise ParseFailure(RejectReason.AMBIGUOUS, "le message contient à la fois achat et vente")
        if has_buy:
            return Action.BUY
        if has_sell:
            return Action.SELL
        raise ParseFailure(RejectReason.MISSING_ACTION, "aucune action reconnue (BUY/achat ou SELL/vente)")

    def _extract_stop(self, text: str, action: Action) -> tuple[str, Decimal | None]:
        matches = list(rules.STOP_RE.finditer(text))
        if not matches:
            return text, None
        if len(matches) > 1:
            raise ParseFailure(RejectReason.AMBIGUOUS, "plusieurs stop-loss dans le même message")
        m = matches[0]
        if action is Action.SELL:
            raise ParseFailure(
                RejectReason.INVALID_STOP,
                "stop-loss interdit sur une vente (pas de position courte à protéger)",
            )
        raw = (m.group("raw") or "").rstrip("$€")
        if not raw:
            raise ParseFailure(RejectReason.INVALID_STOP, "stop-loss sans prix (ex. « SL 120 »)")
        if raw.endswith("%"):
            raise ParseFailure(
                RejectReason.INVALID_STOP,
                f"stop-loss « {raw} » : un prix absolu est attendu, pas un pourcentage",
            )
        sign = raw[0] if raw[0] in "-−+" else None
        body = raw[1:] if sign else raw
        if not re.fullmatch(r"\d+(?:[.,]\d+)?", body):
            raise ParseFailure(RejectReason.INVALID_STOP, f"stop-loss mal formé « {raw} »")
        value = _to_decimal(body, sign)
        if value <= 0:
            raise ParseFailure(RejectReason.INVALID_STOP, f"stop-loss « {raw} » : le prix doit être positif")
        return _blank(text, m.start(), m.end()), value

    def _extract_size(self, text: str, action: Action) -> tuple[str, Size]:
        sizes: list[tuple[SizeType, Decimal, str]] = []
        work = text
        for m in rules.SIZE_RE.finditer(text):
            kind = m.lastgroup
            if kind == "qty":
                st, num, sign = SizeType.QUANTITY, m.group("q_num"), m.group("q_sign")
            elif kind == "pct":
                st = SizeType.PERCENT_EQUITY if action is Action.BUY else SizeType.PERCENT_POSITION
                num, sign = m.group("p_num"), m.group("p_sign")
            else:
                p = "s_" if kind == "cur_suffix" else "x_"
                cur = rules.CURRENCY_CODES[m.group(f"{p}cur").lower()]
                if cur != self.currency:
                    raise ParseFailure(
                        RejectReason.INVALID_SIZE,
                        f"montant en {cur} alors que le portefeuille est en {self.currency}",
                    )
                st, num, sign = SizeType.NOTIONAL, m.group(f"{p}num"), m.group(f"{p}sign")
            sizes.append((st, _to_decimal(num, sign), m.group(0).strip()))
            work = _blank(work, m.start(), m.end())

        all_match = rules.ALL_RE.search(work)
        if all_match:
            if action is Action.BUY:
                raise ParseFailure(
                    RejectReason.AMBIGUOUS,
                    f"achat « {all_match.group(0)} » refusé : précisez une quantité, un montant ou un %",
                )
            sizes.append((SizeType.PERCENT_POSITION, Decimal(100), all_match.group(0)))
            work = _blank(work, all_match.start(), all_match.end())

        if not sizes:
            self._check_leftover_numbers(work)  # « BUY AAPL 10 » -> nombre sans unité
            raise ParseFailure(
                RejectReason.MISSING_SIZE,
                "taille manquante : précisez « 10 actions », « 1000 $ » ou « 5 % »",
            )
        if len(sizes) > 1:
            found = ", ".join(f"« {s[2]} »" for s in sizes)
            raise ParseFailure(RejectReason.AMBIGUOUS, f"plusieurs tailles dans le message : {found}")

        st, value, label = sizes[0]
        return work, self._make_size(st, value, label)

    def _check_leftover_numbers(self, text: str) -> None:
        if m := rules.LEFTOVER_NUMBER_RE.search(text):
            raise ParseFailure(
                RejectReason.AMBIGUOUS,
                f"nombre sans unité « {m.group(0)} » : précisez actions, $ ou %",
            )

    def _find_symbol(self, text: str, original: str) -> str:
        candidates: list[str] = []
        work = text
        for m in rules.CASHTAG_RE.finditer(text):
            candidates.append(m.group("sym").upper())
            work = _blank(work, m.start(), m.end())

        for m in rules.WORD_RE.finditer(work):
            word = m.group(0).rstrip(".-'")
            upper = word.upper()
            if upper in rules.NOT_SYMBOLS or not SYMBOL_RE.match(upper):
                continue
            if word.isupper() and len(word) >= 2:
                candidates.append(upper)
            elif upper in self.whitelist:  # « achète 10 actions msft »
                candidates.append(upper)

        unique = list(dict.fromkeys(candidates))
        if not unique:
            hint = ""
            low = original.lower()
            for name, ticker in rules.COMPANY_HINTS.items():
                if re.search(rf"(?<![\w]){name}(?![\w])", low):
                    hint = f" (« {name} » est un nom d'entreprise : écrivez le symbole, ex. {ticker})"
                    break
            raise ParseFailure(RejectReason.MISSING_SYMBOL, "aucun symbole trouvé" + hint)
        if len(unique) > 1:
            raise ParseFailure(RejectReason.AMBIGUOUS, f"plusieurs symboles possibles : {', '.join(unique)}")
        return self._check_symbol(unique[0])

    # ------------------------------------------------------------- Aides --- #

    def _check_symbol(self, raw: str) -> str:
        try:
            symbol = normalize_symbol(raw)
        except ValueError as exc:
            raise ParseFailure(RejectReason.PARSE_ERROR, str(exc)) from exc
        if symbol not in self.whitelist:
            raise ParseFailure(
                RejectReason.SYMBOL_NOT_ALLOWED,
                f"symbole {symbol} hors de la liste autorisée ({', '.join(sorted(self.whitelist))})",
            )
        return symbol

    @staticmethod
    def _make_size(st: SizeType, value: Decimal, label: str | None = None) -> Size:
        shown = label or str(value)
        if value <= 0:
            raise ParseFailure(RejectReason.INVALID_SIZE, f"taille « {shown} » : elle doit être strictement positive")
        if st in (SizeType.PERCENT_EQUITY, SizeType.PERCENT_POSITION) and value > 100:
            raise ParseFailure(RejectReason.INVALID_SIZE, f"pourcentage « {shown} » supérieur à 100 %")
        return Size(type=st, value=value)

    @staticmethod
    def _decimal_field(value: Any, name: str, reason: RejectReason) -> Decimal:
        if isinstance(value, bool):
            raise ParseFailure(reason, f"champ « {name} » invalide : {value!r}")
        text = repr(value) if isinstance(value, float) else str(value).strip()
        try:
            result = Decimal(text.replace(",", "."))
        except InvalidOperation as exc:
            raise ParseFailure(reason, f"champ « {name} » mal formé : {value!r}") from exc
        if not result.is_finite():
            raise ParseFailure(reason, f"champ « {name} » non fini : {value!r}")
        return result

    @staticmethod
    def _reject(signal: RawSignal, reason: RejectReason, message: str) -> ParseResult:
        return ParseResult(
            rejection=Rejection(subject_id=signal.id, reason=reason, message=message, at=signal.received_at)
        )
