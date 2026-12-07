"""Registre d'essais du protocole v3 (section 0) : chaque configuration évaluée y est inscrite.

Fichier JSON Lines en ajout seul. Chaque ligne porte le numéro de l'essai, l'empreinte de la ligne
précédente et sa propre empreinte SHA-256 (JSON canonique). Effacer, modifier ou réordonner une
ligne casse la chaîne : ``verify`` le détecte. Le nombre d'essais sert au Sharpe dégonflé (critère F1).
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

GENESIS = "0" * 64


def canonical(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _digest(body: dict[str, Any]) -> str:
    return hashlib.sha256(canonical(body).encode("utf-8")).hexdigest()


class RegistryError(ValueError):
    pass


class TrialRegistry:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def records(self) -> list[dict[str, Any]]:
        if not self.path.is_file():
            return []
        return [json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def verify(self) -> list[dict[str, Any]]:
        """Relit toute la chaîne ; lève ``RegistryError`` à la première incohérence."""
        prev, out = GENESIS, []
        for n, rec in enumerate(self.records(), start=1):
            body = {k: v for k, v in rec.items() if k != "hash"}
            if rec.get("n") != n:
                raise RegistryError(f"ligne {n} : numéro {rec.get('n')} inattendu (ligne effacée ou déplacée)")
            if rec.get("prev") != prev:
                raise RegistryError(f"essai {n} : maillon précédent incorrect (chaîne rompue)")
            if _digest(body) != rec.get("hash"):
                raise RegistryError(f"essai {n} : contenu modifié après inscription")
            prev = rec["hash"]
            out.append(rec)
        return out

    def head(self) -> str:
        recs = self.verify()
        return recs[-1]["hash"] if recs else GENESIS

    def count(self) -> int:
        return len(self.verify())

    def keys(self) -> set[str]:
        return {r["key"] for r in self.verify()}

    def append(self, key: str, data: dict[str, Any], *, now: datetime | None = None) -> dict[str, Any]:
        recs = self.verify()
        if any(r["key"] == key for r in recs):
            raise RegistryError(f"essai déjà inscrit : {key}")
        body = {
            "n": len(recs) + 1,
            "time_utc": (now or datetime.now(timezone.utc)).isoformat(timespec="seconds"),
            "key": key,
            "data": data,
            "prev": recs[-1]["hash"] if recs else GENESIS,
        }
        rec = {**body, "hash": _digest(body)}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(canonical(rec) + "\n")
        return rec
