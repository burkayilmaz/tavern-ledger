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

from tavern_ledger.engine import TavernGame
from tavern_ledger.models import GameContent
from tavern_ledger.state import StateError

SCHEMA_VERSION = 2
DEFAULT_SLOT = "autosave"
SLOT_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$")


def _migrate_v1_to_v2(payload: dict[str, Any]) -> dict[str, Any]:
    """Schema v1 had no status effects; add an empty status map to the state."""
    state = payload.get("state")
    if isinstance(state, dict):
        state.setdefault("statuses", {})
    return payload


# from_version -> migration function producing the next version
MIGRATIONS: dict[int, Callable[[dict[str, Any]], dict[str, Any]]] = {
    1: _migrate_v1_to_v2,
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
