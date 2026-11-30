"""Journal d'audit en JSON Lines (une ligne JSON par événement), en ajout seul.

- Le fichier est créé en mode exclusif : un journal existant n'est jamais
  écrasé ni réécrit (une nouvelle simulation = un nouveau dossier).
- Chaque ligne : ``{"seq": n, "time": <heure simulée>, "type": ..., "data": {...}}``.
- Encodage UTF-8 sans échappement des accents ; chaque ligne est écrite et
  vidée immédiatement (rien n'est perdu si la simulation s'interrompt).
"""

from __future__ import annotations

import json
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, TextIO

from pydantic import BaseModel

EVENT_TYPES = ("run_start", "signal", "intent", "order", "fill", "rejection", "kill_switch", "run_end")


def to_jsonable(obj: Any) -> Any:
    if isinstance(obj, BaseModel):
        data = obj.model_dump(mode="json")
        return data
    if isinstance(obj, Decimal):
        return str(obj)
    if isinstance(obj, datetime):
        return obj.isoformat()
    if isinstance(obj, dict):
        return {str(k): to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [to_jsonable(v) for v in obj]
    if isinstance(obj, Path):
        return str(obj)
    return obj


class Ledger:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path is not None else None
        self.records: list[dict[str, Any]] = []
        self._fh: TextIO | None = None
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            # « x » : échoue si le fichier existe déjà -> jamais d'écrasement.
            self._fh = self.path.open("x", encoding="utf-8", newline="\n")

    def log(self, event_type: str, time: datetime, data: Any) -> dict[str, Any]:
        if event_type not in EVENT_TYPES:
            raise ValueError(f"type d'événement inconnu : {event_type}")
        if self._fh is None and self.path is not None:
            raise RuntimeError("journal déjà fermé")
        record = {"seq": len(self.records) + 1, "time": time.isoformat(), "type": event_type, "data": to_jsonable(data)}
        self.records.append(record)
        if self._fh is not None:
            self._fh.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
            self._fh.flush()
        return record

    def of_type(self, event_type: str) -> list[dict[str, Any]]:
        return [r for r in self.records if r["type"] == event_type]

    def close(self) -> None:
        if self._fh is not None:
            self._fh.close()
            self._fh = None

    def __enter__(self) -> Ledger:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def read_journal(path: str | Path) -> list[dict[str, Any]]:
    with Path(path).open(encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]
