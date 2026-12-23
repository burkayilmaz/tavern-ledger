"""SQLite save slots with schema versioning for Tavern Ledger."""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from tavern_ledger.engine import TavernGame, calculate_score
from tavern_ledger.models import GameContent
from tavern_ledger.state import StateError

SCHEMA_VERSION = 3
DEFAULT_SLOT = "autosave"
SLOT_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$")


def _migrate_v1_to_v2(payload: dict[str, Any]) -> dict[str, Any]:
    """Schema v1 had no status effects; add an empty status map to the state."""
    state = payload.get("state")
    if isinstance(state, dict):
        state.setdefault("statuses", {})
    return payload


def _migrate_v2_to_v3(payload: dict[str, Any]) -> dict[str, Any]:
    """Schema v2 had no run stats or achievements."""
    state = payload.get("state")
    if isinstance(state, dict):
        player = state.get("player")
        gold = player.get("gold") if isinstance(player, dict) else 0
        max_gold = gold if isinstance(gold, int) and not isinstance(gold, bool) and gold >= 0 else 0
        state.setdefault(
            "stats",
            {
                "combats_won": 0,
                "combats_fled": 0,
                "items_used": 0,
                "encounters_resolved": 0,
                "max_gold": max_gold,
            },
        )
        state.setdefault("achievements", [])
    return payload


# from_version -> migration function producing the next version
MIGRATIONS: dict[int, Callable[[dict[str, Any]], dict[str, Any]]] = {
    1: _migrate_v1_to_v2,
    2: _migrate_v2_to_v3,
}


class PersistenceError(RuntimeError):
    """Base class for save/load errors."""


class InvalidSlotError(PersistenceError):
    """Raised when a slot name is empty or contains unsafe characters."""


class SaveNotFoundError(PersistenceError):
    """Raised when a slot does not exist."""


class SaveVersionError(PersistenceError):
    """Raised when a save uses an unsupported schema version."""


class SaveDataError(PersistenceError):
    """Raised when saved JSON or game state is corrupted."""


@dataclass(frozen=True)
class SaveSlotInfo:
    slot: str
    schema_version: int
    updated_at: str
    night: int | None = None
    gold: int | None = None
    hp: int | None = None
    max_hp: int | None = None
    phase: str | None = None


@dataclass(frozen=True)
class LeaderboardEntry:
    slot: str
    seed: int
    ending_id: str
    victory: bool
    nights: int
    gold: int
    reputation: int
    hp: int
    score: int
    played_at: str


def validate_slot(slot: str) -> str:
    if not isinstance(slot, str) or not SLOT_PATTERN.match(slot):
        raise InvalidSlotError(
            "Slot must be 1-32 characters: letters, digits, underscore or hyphen, "
            "starting with a letter or digit"
        )
    return slot


class SaveRepository:
    """Versioned SQLite repository storing one JSON payload per save slot."""

    def __init__(self, db_path: str | Path) -> None:
        self.path = Path(db_path).expanduser()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.path))
        self._conn.row_factory = sqlite3.Row
        self._ensure_schema()

    def _ensure_schema(self) -> None:
        with self._conn:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS saves (
                    slot TEXT PRIMARY KEY,
                    schema_version INTEGER NOT NULL,
                    updated_at TEXT NOT NULL,
                    payload TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS scores (
                    slot TEXT NOT NULL,
                    seed INTEGER NOT NULL,
                    ending_id TEXT NOT NULL,
                    victory INTEGER NOT NULL,
                    nights INTEGER NOT NULL,
                    gold INTEGER NOT NULL,
                    reputation INTEGER NOT NULL,
                    hp INTEGER NOT NULL,
                    score INTEGER NOT NULL,
                    played_at TEXT NOT NULL,
                    PRIMARY KEY (slot, seed)
                )
                """
            )
            row = self._conn.execute(
                "SELECT value FROM meta WHERE key = 'schema_version'"
            ).fetchone()
            if row is None:
                self._conn.execute(
                    "INSERT INTO meta (key, value) VALUES ('schema_version', ?)",
                    (str(SCHEMA_VERSION),),
                )
            elif int(row["value"]) > SCHEMA_VERSION:
                raise SaveVersionError(
                    f"Save database {self.path} was created by a newer version "
                    f"(schema {row['value']} > {SCHEMA_VERSION})"
                )
            elif int(row["value"]) < SCHEMA_VERSION:
                self._conn.execute(
                    "UPDATE meta SET value = ? WHERE key = 'schema_version'",
                    (str(SCHEMA_VERSION),),
                )

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None  # type: ignore[assignment]

    def __enter__(self) -> SaveRepository:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def save(
        self,
        slot: str,
        payload: dict[str, Any],
        *,
        schema_version: int = SCHEMA_VERSION,
    ) -> None:
        validate_slot(slot)
        if schema_version != SCHEMA_VERSION:
            raise SaveVersionError(
                f"Only schema version {SCHEMA_VERSION} can be written (got {schema_version})"
            )
        try:
            text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        except (TypeError, ValueError) as exc:
            raise SaveDataError(f"Save payload is not JSON serializable: {exc}") from exc
        updated_at = datetime.now(UTC).isoformat(timespec="seconds")
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO saves (slot, schema_version, updated_at, payload)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(slot) DO UPDATE SET
                    schema_version = excluded.schema_version,
                    updated_at = excluded.updated_at,
                    payload = excluded.payload
                """,
                (slot, schema_version, updated_at, text),
            )

    def save_game(self, slot: str, game: TavernGame) -> None:
        self.save(slot, game.to_save_dict())

    def _decode_payload(self, slot: str, raw_payload: str, version: int) -> dict[str, Any]:
        try:
            payload = json.loads(raw_payload)
        except ValueError as exc:
            raise SaveDataError(f"Slot '{slot}' contains invalid JSON: {exc}") from exc
        if not isinstance(payload, dict):
            raise SaveDataError(f"Slot '{slot}' payload must be a JSON object")
        if version > SCHEMA_VERSION:
            raise SaveVersionError(
                f"Slot '{slot}' uses schema version {version}, newer than supported "
                f"{SCHEMA_VERSION}"
            )
        while version < SCHEMA_VERSION:
            migration = MIGRATIONS.get(version)
            if migration is None:
                raise SaveVersionError(
                    f"Slot '{slot}' uses schema version {version}; "
                    f"no migration path to {SCHEMA_VERSION}"
                )
            try:
                payload = migration(payload)
            except (KeyError, TypeError, ValueError) as exc:
                raise SaveDataError(
                    f"Slot '{slot}' could not be migrated from schema version {version}: {exc}"
                ) from exc
            version += 1
        return payload

    def load_payload(self, slot: str) -> dict[str, Any]:
        validate_slot(slot)
        row = self._conn.execute(
            "SELECT schema_version, payload FROM saves WHERE slot = ?", (slot,)
        ).fetchone()
        if row is None:
            raise SaveNotFoundError(f"No save found in slot '{slot}'")
        return self._decode_payload(slot, row["payload"], row["schema_version"])

    def load_game(self, slot: str, content: GameContent) -> TavernGame:
        payload = self.load_payload(slot)
        try:
            return TavernGame.from_save_dict(content, payload)
        except StateError as exc:
            raise SaveDataError(f"Slot '{slot}' contains invalid game state: {exc}") from exc

    def exists(self, slot: str) -> bool:
        validate_slot(slot)
        row = self._conn.execute(
            "SELECT 1 FROM saves WHERE slot = ?", (slot,)
        ).fetchone()
        return row is not None

    def delete(self, slot: str) -> bool:
        validate_slot(slot)
        with self._conn:
            cursor = self._conn.execute("DELETE FROM saves WHERE slot = ?", (slot,))
        return cursor.rowcount > 0

    def record_game_score(
        self,
        slot: str,
        game: TavernGame,
        *,
        played_at: str | None = None,
    ) -> int:
        """Record a finished game on the local per-seed leaderboard.

        One row per (slot, seed); a lower score never overwrites a higher one.
        Returns the score of the submitted run.
        """
        validate_slot(slot)
        state = game.state
        if not state.is_over() or state.outcome is None:
            raise PersistenceError("Only finished games can be recorded on the leaderboard")
        score = calculate_score(state, game.config)
        timestamp = played_at or datetime.now(UTC).isoformat(timespec="seconds")
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO scores (
                    slot, seed, ending_id, victory, nights, gold, reputation, hp,
                    score, played_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(slot, seed) DO UPDATE SET
                    ending_id = excluded.ending_id,
                    victory = excluded.victory,
                    nights = excluded.nights,
                    gold = excluded.gold,
                    reputation = excluded.reputation,
                    hp = excluded.hp,
                    score = excluded.score,
                    played_at = excluded.played_at
                WHERE excluded.score >= scores.score
                """,
                (
                    slot,
                    state.seed,
                    state.outcome,
                    1 if state.phase == "victory" else 0,
                    state.night,
                    state.player.gold,
                    state.player.reputation,
                    state.player.hp,
                    score,
                    timestamp,
                ),
            )
        return score

    def leaderboard(
        self, *, seed: int | None = None, limit: int = 10
    ) -> list[LeaderboardEntry]:
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            raise ValueError("limit must be a positive integer")
        query = (
            "SELECT slot, seed, ending_id, victory, nights, gold, reputation, hp, score, "
            "played_at FROM scores "
        )
        params: list[Any] = []
        if seed is not None:
            query += "WHERE seed = ? "
            params.append(seed)
        query += "ORDER BY score DESC, nights ASC, played_at ASC, slot ASC LIMIT ?"
        params.append(limit)
        rows = self._conn.execute(query, params).fetchall()
        return [
            LeaderboardEntry(
                slot=row["slot"],
                seed=row["seed"],
                ending_id=row["ending_id"],
                victory=bool(row["victory"]),
                nights=row["nights"],
                gold=row["gold"],
                reputation=row["reputation"],
                hp=row["hp"],
                score=row["score"],
                played_at=row["played_at"],
            )
            for row in rows
        ]

    def list_slots(self) -> list[SaveSlotInfo]:
        rows = self._conn.execute(
            "SELECT slot, schema_version, updated_at, payload FROM saves "
            "ORDER BY updated_at DESC, slot ASC"
        ).fetchall()
        slots: list[SaveSlotInfo] = []
        for row in rows:
            summary: dict[str, Any] = {}
            if row["schema_version"] <= SCHEMA_VERSION:
                try:
                    payload = self._decode_payload(
                        row["slot"], row["payload"], row["schema_version"]
                    )
                    state = payload.get("state", {})
                    player = state.get("player", {}) if isinstance(state, dict) else {}
                    summary = {
                        "night": state.get("night"),
                        "phase": state.get("phase"),
                        "gold": player.get("gold"),
                        "hp": player.get("hp"),
                        "max_hp": player.get("max_hp"),
                    }
                except (ValueError, AttributeError, SaveDataError, SaveVersionError):
                    summary = {}
            slots.append(
                SaveSlotInfo(
                    slot=row["slot"],
                    schema_version=row["schema_version"],
                    updated_at=row["updated_at"],
                    night=summary.get("night") if isinstance(summary.get("night"), int) else None,
                    gold=summary.get("gold") if isinstance(summary.get("gold"), int) else None,
                    hp=summary.get("hp") if isinstance(summary.get("hp"), int) else None,
                    max_hp=(
                        summary.get("max_hp")
                        if isinstance(summary.get("max_hp"), int)
                        else None
                    ),
                    phase=(
                        summary.get("phase")
                        if isinstance(summary.get("phase"), str)
                        else None
                    ),
                )
            )
        return slots
