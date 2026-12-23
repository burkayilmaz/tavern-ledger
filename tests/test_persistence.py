from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from tavern_ledger.content import load_bundled_content
from tavern_ledger.engine import TavernGame
from tavern_ledger.persistence import (
    DEFAULT_SLOT,
    SCHEMA_VERSION,
    InvalidSlotError,
    SaveDataError,
    SaveNotFoundError,
    SaveRepository,
    SaveVersionError,
    validate_slot,
)

CONTENT = load_bundled_content()


def make_game(seed: int = 42) -> TavernGame:
    return TavernGame.new(CONTENT, seed=seed)


def test_save_and_load_roundtrip(tmp_path: Path) -> None:
    db = tmp_path / "nested" / "saves.db"
    game = make_game(seed=42)
    game.state.player.gold = 123
    game.state.player.inventory["oak_cudgel"] = 1

    with SaveRepository(db) as repo:
        repo.save_game("slot-1", game)
        assert repo.exists("slot-1")
        loaded = repo.load_game("slot-1", CONTENT)

        assert loaded.state.to_dict() == game.state.to_dict()
        assert loaded.to_save_dict() == game.to_save_dict()


def test_saved_mid_combat_game_continues_identically(tmp_path: Path) -> None:
    game = make_game(seed=9)
    game.state.current_event_id = "rowdy_mercenary"
    game.choose(0)
    game.attack()

    with SaveRepository(tmp_path / "saves.db") as repo:
        repo.save_game("brawl", game)
        restored = repo.load_game("brawl", CONTENT)

    assert restored.state.to_dict() == game.state.to_dict()
    assert game.attack() == restored.attack()
    assert game.state.to_dict() == restored.state.to_dict()


def test_autosave_overwrites_same_slot(tmp_path: Path) -> None:
    game = make_game(seed=42)
    db = tmp_path / "saves.db"
    with SaveRepository(db) as repo:
        repo.save_game(DEFAULT_SLOT, game)
        game.state.player.gold = 77
        repo.save_game(DEFAULT_SLOT, game)
        loaded = repo.load_game(DEFAULT_SLOT, CONTENT)
        assert loaded.state.player.gold == 77
        assert len(repo.list_slots()) == 1


def test_list_slots_includes_summary_and_delete(tmp_path: Path) -> None:
    game = make_game(seed=42)
    game.state.player.gold = 66
    with SaveRepository(tmp_path / "saves.db") as repo:
        repo.save_game("alpha", game)
        game.state.player.gold = 99
        repo.save_game("beta", game)

        slots = {info.slot: info for info in repo.list_slots()}
        assert set(slots) == {"alpha", "beta"}
        assert slots["alpha"].gold == 66
        assert slots["alpha"].night == 1
        assert slots["alpha"].hp == 32
        assert slots["alpha"].max_hp == 32
        assert slots["alpha"].phase == "event"
        assert slots["alpha"].schema_version == SCHEMA_VERSION
        assert slots["beta"].gold == 99

        assert repo.delete("alpha") is True
        assert repo.delete("alpha") is False
        assert not repo.exists("alpha")
        assert {info.slot for info in repo.list_slots()} == {"beta"}

        with pytest.raises(SaveNotFoundError, match="No save found"):
            repo.load_game("alpha", CONTENT)


@pytest.mark.parametrize(
    "slot",
    ["", " ", "has space", "../evil", "slash/name", "-starts-with-dash", "a" * 33, "türkçe"],
)
def test_invalid_slot_names_are_rejected(tmp_path: Path, slot: str) -> None:
    with SaveRepository(tmp_path / "saves.db") as repo:
        with pytest.raises(InvalidSlotError):
            repo.save_game(slot, make_game())
        with pytest.raises(InvalidSlotError):
            repo.load_game(slot, CONTENT)
        with pytest.raises(InvalidSlotError):
            repo.delete(slot)
        with pytest.raises(InvalidSlotError):
            repo.exists(slot)


def test_validate_slot_accepts_valid_names() -> None:
    assert validate_slot("autosave") == "autosave"
    assert validate_slot("Slot_01-run") == "Slot_01-run"
    assert validate_slot("a" * 32) == "a" * 32


def test_schema_version_mismatch_is_reported(tmp_path: Path) -> None:
    db = tmp_path / "saves.db"
    with SaveRepository(db) as repo:
        repo.save_game("old", make_game())
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE saves SET schema_version = 999 WHERE slot = 'old'")
    with SaveRepository(db) as repo:
        with pytest.raises(SaveVersionError, match="schema version 999"):
            repo.load_payload("old")
        with pytest.raises(SaveVersionError, match="schema version 999"):
            repo.load_game("old", CONTENT)
        info = repo.list_slots()[0]
        assert info.schema_version == 999
        assert info.night is None  # no summary for foreign versions
        with pytest.raises(SaveVersionError, match="Only schema version"):
            repo.save("x", {}, schema_version=999)


def create_legacy_db(db_path: Path, payload: object, version: int = 1) -> None:
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE saves (
                slot TEXT PRIMARY KEY,
                schema_version INTEGER NOT NULL,
                updated_at TEXT NOT NULL,
                payload TEXT NOT NULL
            )
            """
        )
        conn.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        conn.execute("INSERT INTO meta VALUES ('schema_version', ?)", (str(version),))
        conn.execute(
            "INSERT INTO saves VALUES ('legacy', ?, '2026-01-01T00:00:00+00:00', ?)",
            (version, json.dumps(payload)),
        )


def test_v1_save_is_migrated_to_v2_on_load(tmp_path: Path) -> None:
    game = make_game(seed=42)
    game.state.player.gold = 77
    payload = game.to_save_dict()
    payload["state"].pop("statuses")  # v1 saves had no status effects
    db = tmp_path / "legacy.db"
    create_legacy_db(db, payload, version=1)

    with SaveRepository(db) as repo:
        migrated_payload = repo.load_payload("legacy")
        assert migrated_payload["state"]["statuses"] == {}
        loaded = repo.load_game("legacy", CONTENT)
        assert loaded.state.statuses == {}
        assert loaded.state.player.gold == 77
        assert loaded.state.to_dict() == game.state.to_dict()

        slots = repo.list_slots()
        assert len(slots) == 1
        assert slots[0].slot == "legacy"
        assert slots[0].schema_version == 1
        assert (slots[0].night, slots[0].gold, slots[0].hp) == (1, 77, 32)

        # Saving the migrated game writes it at the current schema version.
        repo.save_game("upgraded", loaded)
        upgraded = {info.slot: info for info in repo.list_slots()}["upgraded"]
        assert upgraded.schema_version == SCHEMA_VERSION

    with sqlite3.connect(db) as conn:
        meta_value = conn.execute(
            "SELECT value FROM meta WHERE key = 'schema_version'"
        ).fetchone()[0]
        stored_version = conn.execute(
            "SELECT schema_version FROM saves WHERE slot = 'legacy'"
        ).fetchone()[0]
    assert meta_value == str(SCHEMA_VERSION)
    assert stored_version == 1  # read-time migration leaves legacy rows untouched


def test_schema_version_without_migration_path_is_rejected(tmp_path: Path) -> None:
    db = tmp_path / "ancient.db"
    create_legacy_db(db, {"state": {}}, version=0)

    with SaveRepository(db) as repo:
        with pytest.raises(SaveVersionError, match="no migration path to 2"):
            repo.load_payload("legacy")
        assert repo.list_slots()[0].night is None


def test_corrupted_migration_payload_is_reported(tmp_path: Path) -> None:
    db = tmp_path / "bad-migration.db"
    create_legacy_db(db, {}, version=1)

    with SaveRepository(db) as repo:
        # Migration succeeds (no state to patch), but game state validation fails clearly.
        with pytest.raises(SaveDataError, match="invalid game state"):
            repo.load_game("legacy", CONTENT)


def test_newer_database_version_is_rejected(tmp_path: Path) -> None:
    db = tmp_path / "saves.db"
    with SaveRepository(db) as repo:
        repo.save_game("slot", make_game())
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE meta SET value = '999' WHERE key = 'schema_version'")
    with pytest.raises(SaveVersionError, match="newer version"):
        SaveRepository(db)


def test_corrupted_save_data_is_reported(tmp_path: Path) -> None:
    db = tmp_path / "saves.db"
    with SaveRepository(db) as repo:
        repo.save_game("bad-json", make_game())
        repo.save_game("bad-state", make_game())
        repo.save("bad-shape", {"state": {"phase": "nonsense"}})
        repo.save("bad-payload", [])
        repo.save_game("fatal", make_game())
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE saves SET payload = '{not json' WHERE slot = 'bad-json'")
        conn.execute("UPDATE saves SET payload = '[]' WHERE slot = 'bad-payload'")
        conn.execute("UPDATE saves SET payload = 'not json' WHERE slot = 'fatal'")

    with SaveRepository(db) as repo:
        with pytest.raises(SaveDataError, match="invalid JSON"):
            repo.load_payload("bad-json")
        with pytest.raises(SaveDataError, match="must be a JSON object"):
            repo.load_payload("bad-payload")
        with pytest.raises(SaveDataError, match="invalid game state"):
            repo.load_game("bad-shape", CONTENT)
        slots = {info.slot: info for info in repo.list_slots()}
        assert slots["fatal"].night is None
        assert slots["bad-json"].gold is None
        # list_slots must not crash on corrupted payloads
        assert "bad-shape" in slots and slots["bad-shape"].night is None


def test_save_rejects_non_serializable_payload(tmp_path: Path) -> None:
    with SaveRepository(tmp_path / "saves.db") as repo:
        with pytest.raises(SaveDataError, match="not JSON serializable"):
            repo.save("slot", {"bad": object()})


def test_payload_is_stored_as_plain_json(tmp_path: Path) -> None:
    db = tmp_path / "saves.db"
    game = make_game()
    with SaveRepository(db) as repo:
        repo.save_game("slot", game)
    with sqlite3.connect(db) as conn:
        raw = conn.execute("SELECT payload FROM saves WHERE slot = 'slot'").fetchone()[0]
    decoded = json.loads(raw)
    assert list(decoded) == ["state", "rng_state"]
    assert decoded["state"]["phase"] == "event"
