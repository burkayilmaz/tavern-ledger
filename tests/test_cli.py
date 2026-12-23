from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from tavern_ledger.content import load_bundled_content
from tavern_ledger.engine import TavernGame
from tavern_ledger.persistence import SaveRepository

CONTENT = load_bundled_content()


def run_cli(*args: str, input_text: str | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "tavern_ledger", *args],
        input=input_text,
        text=True,
        capture_output=True,
        timeout=30,
    )


def test_play_status_and_quit_creates_autosave(tmp_path: Path) -> None:
    result = run_cli(
        "play", "--seed", "42", "--save-dir", str(tmp_path), input_text="status\nquit\n"
    )

    assert result.returncode == 0, result.stderr
    output = result.stdout
    assert "Tavern Ledger" in output
    assert "Night 1/7" in output
    assert "Goal: 220g" in output
    assert "House Ale" in output
    assert "Farewell" in output

    with SaveRepository(tmp_path / "saves.db") as repo:
        game = repo.load_game("autosave", CONTENT)
    assert game.state.seed == 42
    assert game.state.night == 1
    assert game.state.phase == "event"


def test_play_choice_updates_state_and_autosaves(tmp_path: Path) -> None:
    expected = TavernGame.new(CONTENT, seed=42)
    choices = expected.available_choices()
    choice_index = next(index for index, (_, ok, _) in enumerate(choices) if ok)
    expected_messages = expected.choose(choice_index)

    result = run_cli(
        "play",
        "--seed",
        "42",
        "--save-dir",
        str(tmp_path),
        input_text=f"{choice_index + 1}\nquit\n",
    )

    assert result.returncode == 0, result.stderr
    assert any(message in result.stdout for message in expected_messages)

    with SaveRepository(tmp_path / "saves.db") as repo:
        saved = repo.load_game("autosave", CONTENT)
    assert saved.state.player.gold == expected.state.player.gold
    assert saved.state.player.reputation == expected.state.player.reputation
    assert saved.state.encounter_index == 1
    assert saved.state.to_dict() == expected.state.to_dict()


def test_slots_and_inspect_commands(tmp_path: Path) -> None:
    empty = run_cli("slots", "--save-dir", str(tmp_path / "empty"))
    assert empty.returncode == 0
    assert "No saved games yet" in empty.stdout

    game = TavernGame.new(CONTENT, seed=7)
    game.state.player.gold = 88
    game.state.player.hp = 21
    with SaveRepository(tmp_path / "saves.db") as repo:
        repo.save_game("demo", game)
        repo.save_game("other", TavernGame.new(CONTENT, seed=8))

    slots = run_cli("slots", "--save-dir", str(tmp_path))
    assert slots.returncode == 0
    assert "demo" in slots.stdout
    assert "other" in slots.stdout
    assert "88" in slots.stdout
    assert "21/32" in slots.stdout

    inspect = run_cli("inspect", "demo", "--save-dir", str(tmp_path))
    assert inspect.returncode == 0
    assert "Gold: 88g" in inspect.stdout
    assert "HP: 21/32" in inspect.stdout

    missing = run_cli("inspect", "nope", "--save-dir", str(tmp_path))
    assert missing.returncode == 1
    assert "No save found" in missing.stdout


def test_inspect_shows_active_status_effects(tmp_path: Path) -> None:
    game = TavernGame.new(CONTENT, seed=42)
    game.state.statuses = {"inspired": 2, "bruised": 1}
    with SaveRepository(tmp_path / "saves.db") as repo:
        repo.save_game("buffed", game)

    result = run_cli("inspect", "buffed", "--save-dir", str(tmp_path))

    assert result.returncode == 0
    assert "Statuses:" in result.stdout
    assert "Inspired (2)" in result.stdout
    assert "Bruised (1)" in result.stdout


def test_play_load_slot_and_combat_actions(tmp_path: Path) -> None:
    game = TavernGame.new(CONTENT, seed=5)
    game.state.current_event_id = "rowdy_mercenary"
    game.state.phase = "event"
    with SaveRepository(tmp_path / "saves.db") as repo:
        repo.save_game("fight", game)

    result = run_cli(
        "play",
        "--load",
        "fight",
        "--save-dir",
        str(tmp_path),
        input_text="1\n1\nquit\n",
    )

    assert result.returncode == 0, result.stderr
    output = result.stdout
    assert "Loaded slot 'fight'" in output
    assert "A Rowdy Mercenary" in output
    assert "Combat" in output
    assert "Rowdy Patron" in output
    assert "strike" in output or "misses" in output
    assert "Farewell" in output

    with SaveRepository(tmp_path / "saves.db") as repo:
        saved = repo.load_game("autosave", CONTENT)
    assert saved.state.phase == "combat"
    assert saved.state.combat is not None
    assert saved.state.combat.enemy_id == "rowdy_patron"


def test_play_save_command_and_invalid_slot_error(tmp_path: Path) -> None:
    result = run_cli(
        "play",
        "--seed",
        "42",
        "--save-dir",
        str(tmp_path),
        input_text="save my-hero\nsave bad slot\nquit\n",
    )
    assert result.returncode == 0, result.stderr
    assert "Game saved to slot 'my-hero'" in result.stdout
    assert "Save error" in result.stdout

    with SaveRepository(tmp_path / "saves.db") as repo:
        assert repo.exists("my-hero")
        assert repo.exists("autosave")


def test_play_load_missing_slot_returns_error(tmp_path: Path) -> None:
    result = run_cli("play", "--load", "missing", "--save-dir", str(tmp_path))
    assert result.returncode == 1
    assert "Error" in result.stdout
    assert "No save found" in result.stdout


def test_validate_content_command(tmp_path: Path) -> None:
    ok = run_cli("validate-content")
    assert ok.returncode == 0
    assert "Content OK: 16 events, 8 items, 3 enemies" in ok.stdout

    bad_file = tmp_path / "bad.json"
    bad_file.write_text("{not json", encoding="utf-8")
    bad = run_cli("validate-content", "--content", str(bad_file))
    assert bad.returncode == 1
    assert "Content error" in bad.stdout


def test_help_command_inside_game(tmp_path: Path) -> None:
    result = run_cli(
        "play", "--seed", "42", "--save-dir", str(tmp_path), input_text="help\n1\nquit\n"
    )
    assert result.returncode == 0, result.stderr
    assert "Commands" in result.stdout
    assert "load [slot]" in result.stdout


def test_version_flag() -> None:
    result = run_cli("--version")
    assert result.returncode == 0
    assert "tavern-ledger" in result.stdout
