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


def test_in_game_achievements_command(tmp_path: Path) -> None:
    result = run_cli(
        "play",
        "--seed",
        "42",
        "--save-dir",
        str(tmp_path),
        input_text="achievements\nquit\n",
    )

    assert result.returncode == 0, result.stderr
    assert "Achievements (0/9)" in result.stdout
    assert "Bouncer" in result.stdout
    assert "Win your first brawl." in result.stdout
    assert "locked" in result.stdout


def test_finishing_game_records_leaderboard_score(tmp_path: Path) -> None:
    game = TavernGame.new(CONTENT, seed=42)
    game.state.player.gold = CONTENT.config.debt - 5
    game.state.player.reputation = 12
    game.state.player.inventory = {"ale": 1}
    game.state.current_event_id = "old_regular"
    game.state.phase = "event"
    game.state.combat = None
    with SaveRepository(tmp_path / "saves.db") as repo:
        repo.save_game("final", game)

    result = run_cli(
        "play", "--load", "final", "--save-dir", str(tmp_path), input_text="1\n"
    )

    assert result.returncode == 0, result.stderr
    output = result.stdout
    assert "Legend of the Lane" in output
    assert "Achievement unlocked" in output
    assert "Score recorded on the local leaderboard" in output

    with SaveRepository(tmp_path / "saves.db") as repo:
        entries = repo.leaderboard(seed=42)
        assert len(entries) == 1
        entry = entries[0]
        assert entry.slot == "autosave"
        assert entry.ending_id == "tavern_legend"
        assert entry.victory is True
        assert entry.gold == 221
        assert entry.reputation == 14
        saved = repo.load_game("autosave", CONTENT)
        assert saved.state.phase == "victory"
        assert saved.state.outcome == "tavern_legend"
        assert "freeholder" in saved.state.achievements
        assert "legend_of_the_lane" in saved.state.achievements


def test_leaderboard_command_lists_and_filters_scores(tmp_path: Path) -> None:
    empty = run_cli("leaderboard", "--save-dir", str(tmp_path))
    assert empty.returncode == 0
    assert "No scores yet" in empty.stdout

    def finished(seed: int, ending: str, gold: int, reputation: int, night: int):
        game = TavernGame.new(CONTENT, seed=seed)
        game.state.phase = "victory"
        game.state.outcome = ending
        game.state.night = night
        game.state.player.gold = gold
        game.state.player.reputation = reputation
        game.state.current_event_id = None
        game.state.combat = None
        return game

    with SaveRepository(tmp_path / "saves.db") as repo:
        repo.record_game_score(
            "legend-run",
            finished(42, "tavern_legend", 250, 13, 6),
            played_at="2026-01-01T00:00:00+00:00",
        )
        repo.record_game_score(
            "golden-run",
            finished(7, "golden_taproom", 320, 3, 5),
            played_at="2026-01-01T00:01:00+00:00",
        )

    result = run_cli("leaderboard", "--save-dir", str(tmp_path))
    assert result.returncode == 0, result.stderr
    output = result.stdout
    assert "Local leaderboard" in output
    assert "Legend of the Lane" in output
    assert "The Golden Taproom" in output
    assert "legend-run" in output and "golden-run" in output

    filtered = run_cli("leaderboard", "--seed", "7", "--save-dir", str(tmp_path))
    assert filtered.returncode == 0
    assert "seed 7" in filtered.stdout
    assert "The Golden Taproom" in filtered.stdout
    assert "Legend of the Lane" not in filtered.stdout

    limited = run_cli("leaderboard", "--limit", "1", "--save-dir", str(tmp_path))
    assert limited.returncode == 0
    assert "legend-run" in limited.stdout
    assert "golden-run" not in limited.stdout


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


def test_packs_command_lists_bundled_packs(tmp_path: Path) -> None:
    result = run_cli("packs")
    assert result.returncode == 0, result.stderr
    assert "classic" in result.stdout
    assert "frostfair" in result.stdout
    assert "Tavern Ledger:" in result.stdout
    assert "The Frost Fair" in result.stdout


def test_play_frostfair_pack_and_save_load(tmp_path: Path) -> None:
    result = run_cli(
        "play",
        "--pack",
        "frostfair",
        "--seed",
        "42",
        "--save-dir",
        str(tmp_path),
        input_text="status\nquit\n",
    )
    assert result.returncode == 0, result.stderr
    output = result.stdout
    assert "Tavern Ledger: The Frost Fair" in output
    assert "Night 1/5" in output
    assert "Goal: 140g" in output
    assert "Spiced Cocoa" in output

    content = load_bundled_content("frostfair")
    with SaveRepository(tmp_path / "saves.db") as repo:
        saved = repo.load_game("autosave", content)
    assert saved.state.seed == 42
    assert saved.state.night == 1
    assert saved.state.phase == "event"
    assert saved.event is not None
    assert saved.event.id in {event.id for event in content.events}


def test_validate_content_frostfair_pack() -> None:
    result = run_cli("validate-content", "--pack", "frostfair")
    assert result.returncode == 0
    assert (
        "Content OK: 12 events, 7 items, 2 enemies (Tavern Ledger: The Frost Fair v3)"
        in result.stdout
    )

    unknown = run_cli("play", "--pack", "unknown", "--save-dir", "/tmp/unused")
    assert unknown.returncode == 1
    assert "Unknown bundled pack 'unknown'" in unknown.stdout


def test_version_flag() -> None:
    result = run_cli("--version")
    assert result.returncode == 0
    assert "tavern-ledger" in result.stdout
