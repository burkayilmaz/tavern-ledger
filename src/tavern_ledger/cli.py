"""Rich terminal interface for Tavern Ledger."""

from __future__ import annotations

import argparse
import os
import random
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.rule import Rule
from rich.table import Table

from tavern_ledger import __version__
from tavern_ledger.content import (
    ContentError,
    bundled_pack_names,
    load_bundled_content,
    load_content,
)
from tavern_ledger.engine import ActionError, TavernGame
from tavern_ledger.models import GameContent
from tavern_ledger.persistence import (
    DEFAULT_SLOT,
    PersistenceError,
    SaveRepository,
)

DEFAULT_SAVE_DIR = Path(
    os.getenv("TAVERN_LEDGER_SAVE_DIR", str(Path.home() / ".tavern-ledger"))
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tavern-ledger",
        description="Tavern Ledger: a data-driven text RPG about saving your tavern.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    play_parser = subparsers.add_parser(
        "play", help="Start a new game or continue a saved slot"
    )
    play_parser.add_argument("--seed", type=int, default=None, help="RNG seed for a new game")
    play_parser.add_argument("--load", metavar="SLOT", default=None, help="Load a saved slot")
    play_parser.add_argument(
        "--pack", default="classic", help="Bundled content pack (default: classic)"
    )
    play_parser.add_argument("--save-dir", default=None, help="Directory for the saves database")
    play_parser.add_argument("--content", default=None, help="Path to a custom content JSON file")

    slots_parser = subparsers.add_parser("slots", help="List saved games")
    slots_parser.add_argument("--save-dir", default=None, help="Directory for the saves database")

    inspect_parser = subparsers.add_parser("inspect", help="Show a saved game without playing")
    inspect_parser.add_argument("slot", help="Save slot name")
    inspect_parser.add_argument("--save-dir", default=None, help="Directory for the saves database")
    inspect_parser.add_argument(
        "--pack", default="classic", help="Bundled content pack (default: classic)"
    )
    inspect_parser.add_argument(
        "--content", default=None, help="Path to a custom content JSON file"
    )

    leaderboard_parser = subparsers.add_parser(
        "leaderboard", help="Show the local per-seed leaderboard"
    )
    leaderboard_parser.add_argument("--seed", type=int, default=None, help="Filter by seed")
    leaderboard_parser.add_argument("--limit", type=int, default=10, help="Maximum entries")
    leaderboard_parser.add_argument(
        "--pack", default="classic", help="Pack used to label ending titles (default: classic)"
    )
    leaderboard_parser.add_argument(
        "--save-dir", default=None, help="Directory for the saves database"
    )

    subparsers.add_parser("packs", help="List bundled content packs")

    validate_parser = subparsers.add_parser(
        "validate-content", help="Validate a content JSON file (or the bundled content)"
    )
    validate_parser.add_argument("--content", default=None)
    validate_parser.add_argument(
        "--pack", default="classic", help="Bundled content pack (default: classic)"
    )
    return parser


def _save_dir(value: str | None) -> Path:
    return Path(value).expanduser() if value else DEFAULT_SAVE_DIR


def _load_content(path: str | None, pack: str = "classic") -> GameContent:
    return load_content(path) if path is not None else load_bundled_content(pack)


# ---------------------------------------------------------------------- rendering
def _status_markup(game: TavernGame, content: GameContent) -> str:
    parts: list[str] = []
    for status_id, remaining in game.active_statuses():
        status = content.statuses.get(status_id)
        if status is None:
            continue
        color = {"buff": "green", "debuff": "red", "mixed": "yellow"}.get(
            status.kind, "cyan"
        )
        parts.append(f"[{color}]{escape(status.name)} ({remaining})[/{color}]")
    return ", ".join(parts)


def render_header(console: Console, game: TavernGame, content: GameContent) -> None:
    cfg = game.config
    player = game.state.player
    line = (
        f"[bold]Night {game.state.night}/{cfg.max_nights}[/bold]  •  "
        f"Goal: [yellow]{cfg.debt}g[/yellow]  •  "
        f"Gold: [yellow]{player.gold}g[/yellow]  •  "
        f"HP: [red]{player.hp}/{player.max_hp}[/red]  •  "
        f"Reputation: [cyan]{player.reputation}[/cyan]"
    )
    statuses = _status_markup(game, content)
    if statuses:
        line += f"\nStatuses: {statuses}"
    console.print(Panel(line, border_style="blue", padding=(0, 1)))


def render_inventory(console: Console, game: TavernGame, content: GameContent) -> None:
    player = game.state.player
    if not player.inventory:
        console.print("[dim]Your inventory is empty.[/dim]")
        return
    table = Table(title="Inventory", show_header=True, header_style="bold magenta")
    table.add_column("Item")
    table.add_column("Qty", justify="right")
    table.add_column("Effect / notes")
    for item_id, count in sorted(player.inventory.items()):
        item = content.items.get(item_id)
        if item is None:
            continue
        if item.heal:
            note = f"Heals {item.heal} HP in combat"
        elif item.attack_bonus:
            note = f"+{item.attack_bonus} damage in brawls"
        else:
            note = item.description
        table.add_row(escape(item.name), str(count), escape(note))
    console.print(table)


def render_event(console: Console, game: TavernGame, content: GameContent) -> None:
    event = game.event
    if event is None:
        return
    console.print(
        Panel(
            escape(event.text),
            title=f"[bold]{escape(event.title)}[/bold]",
            border_style="yellow",
        )
    )
    table = Table(show_header=False, box=None, padding=(0, 1))
    for index, (choice, available, reason) in enumerate(game.available_choices(), start=1):
        marker = f"[{index}]"
        fight = " [bold red][combat][/bold red]" if choice.combat else ""
        if available:
            table.add_row(f"[bold cyan]{marker}[/bold cyan]", escape(choice.label) + fight)
        else:
            table.add_row(
                f"[dim]{marker}[/dim]",
                f"[dim]{escape(choice.label)}{fight} ({escape(reason)})[/dim]",
            )
    console.print(table)


def render_combat(console: Console, game: TavernGame, content: GameContent) -> None:
    combat = game.state.combat
    if combat is None:
        return
    enemy = content.enemies[combat.enemy_id]
    ratio = max(0.0, min(1.0, combat.enemy_hp / enemy.hp))
    filled = round(ratio * 20)
    bar = "█" * filled + "░" * (20 - filled)
    guard = "  •  [cyan]guarding[/cyan]" if combat.guarding else ""
    body = (
        f"{escape(enemy.description)}\n\n"
        f"[bold]{escape(enemy.name)}[/bold]  HP [red]{combat.enemy_hp}/{enemy.hp}[/red]\n"
        f"[red]{bar}[/red]{guard}\n"
        f"Your attack: [bold]{game.effective_attack()}[/bold]  •  "
        f"defense: [bold]{game.effective_defense()}[/bold]\n\n"
        "[bold cyan][1][/bold cyan] Attack   [bold cyan][2][/bold cyan] Defend   "
        "[bold cyan][3][/bold cyan] Use item   [bold cyan][4][/bold cyan] Flee"
    )
    console.print(Panel(body, title="Combat", border_style="red"))


def render_achievements(
    console: Console, game: TavernGame, content: GameContent
) -> None:
    unlocked = set(game.state.achievements)
    table = Table(
        title=f"Achievements ({len(unlocked)}/{len(content.achievements)})",
        header_style="bold magenta",
    )
    table.add_column("Status")
    table.add_column("Name")
    table.add_column("Description")
    for achievement_id, achievement in content.achievements.items():
        if achievement_id in unlocked:
            status = "[green]unlocked[/green]"
        else:
            status = "[dim]locked[/dim]"
        table.add_row(status, escape(achievement.name), escape(achievement.description))
    console.print(table)


def render_outcome(console: Console, game: TavernGame, content: GameContent) -> None:
    state = game.state
    player = state.player
    ending = content.endings.get(state.outcome or "")
    victory = bool(ending.victory) if ending is not None else state.phase == "victory"
    title = ending.title if ending is not None else "Game Over"
    text = ending.text if ending is not None else ""
    if state.phase == "defeat" and state.outcome == "debt_unpaid":
        text += f"\n\nYou needed {game.config.debt} gold and finished with {player.gold}."
    body = (
        f"{escape(text)}\n\n"
        f"Final gold: [yellow]{player.gold}[/yellow]  •  "
        f"HP: [red]{player.hp}/{player.max_hp}[/red]  •  "
        f"Reputation: [cyan]{player.reputation}[/cyan]\n"
        f"Achievements: [bold]{len(state.achievements)}/{len(content.achievements)}[/bold]"
    )
    panel_title = (
        f"[bold green]Victory — {escape(title)}[/bold green]"
        if victory
        else f"[bold red]Defeat — {escape(title)}[/bold red]"
    )
    console.print(
        Panel(body, title=panel_title, border_style="green" if victory else "red")
    )


def render_status(console: Console, game: TavernGame, content: GameContent) -> None:
    render_header(console, game, content)
    render_inventory(console, game, content)
    console.print(
        f"[dim]Seed: {game.state.seed}  •  "
        f"Encounter {game.state.encounter_index + 1}/{game.config.events_per_night} "
        f"tonight  •  Achievements: {len(game.state.achievements)}/"
        f"{len(content.achievements)}[/dim]"
    )

    if game.state.statuses:
        table = Table(title="Active effects", header_style="bold magenta")
        table.add_column("Status")
        table.add_column("Left", justify="right")
        table.add_column("Effect")
        for status_id, remaining in game.active_statuses():
            status = content.statuses.get(status_id)
            if status is None:
                continue
            table.add_row(escape(status.name), str(remaining), escape(status.description))
        console.print(table)


def render_current(console: Console, game: TavernGame, content: GameContent) -> None:
    if game.state.phase == "event":
        render_event(console, game, content)
    elif game.state.phase == "combat":
        render_combat(console, game, content)
    else:
        render_outcome(console, game, content)


def _print_messages(console: Console, messages: list[str]) -> None:
    for message in messages:
        console.print(f"  {escape(message)}")


def _show_help(console: Console) -> None:
    console.print(
        Panel(
            "[bold cyan]1..N[/bold cyan]  Choose a numbered option\n"
            "[bold cyan]s[/bold cyan] / status     Show status and inventory\n"
            "[bold cyan]i[/bold cyan] / inventory  Show inventory only\n"
            "[bold cyan]a[/bold cyan] / achievements Show unlocked achievements\n"
            "[bold cyan]save \\[slot][/bold cyan] Save the game (default: autosave)\n"
            "[bold cyan]load \\[slot][/bold cyan] Load a saved game (default: autosave)\n"
            "[bold cyan]h[/bold cyan] / help       Show this help\n"
            "[bold cyan]q[/bold cyan] / quit       Save and exit",
            title="Commands",
            border_style="cyan",
        )
    )


# ---------------------------------------------------------------------- play loop
InputFunc = Callable[[str], str]


def _handle_save_load(
    token: str,
    game: TavernGame,
    repo: SaveRepository,
    content: GameContent,
    console: Console,
) -> TavernGame:
    parts = token.split(maxsplit=1)
    command = parts[0]
    slot = parts[1].strip() if len(parts) > 1 and parts[1].strip() else DEFAULT_SLOT
    try:
        if command == "save":
            repo.save_game(slot, game)
            console.print(f"[green]Game saved to slot '{escape(slot)}'.[/green]")
            return game
        loaded = repo.load_game(slot, content)
        console.print(f"[green]Loaded slot '{escape(slot)}'.[/green]")
        render_header(console, loaded, content)
        render_current(console, loaded, content)
        return loaded
    except PersistenceError as exc:
        console.print(f"[red]Save error:[/red] {escape(str(exc))}")
        return game


def _pick_combat_item(console: Console, game: TavernGame, content: GameContent) -> str | None:
    usable = []
    for item_id, count in sorted(game.state.player.inventory.items()):
        item = content.items.get(item_id)
        if item is not None and item.heal > 0 and count > 0:
            usable.append((item_id, item, count))
    if not usable:
        console.print("[yellow]You have no usable items.[/yellow]")
        return None
    for index, (_item_id, item, count) in enumerate(usable, start=1):
        console.print(f"  [{index}] {escape(item.name)} x{count} (heals {item.heal} HP)")
    try:
        raw = input("Item number (Enter to cancel): ").strip()
    except (EOFError, KeyboardInterrupt):
        return None
    if not raw:
        return None
    if not raw.isdigit() or not (1 <= int(raw) <= len(usable)):
        console.print("[red]Invalid item number.[/red]")
        return None
    return usable[int(raw) - 1][0]


def _autosave(game: TavernGame, repo: SaveRepository, console: Console) -> None:
    try:
        repo.save_game(DEFAULT_SLOT, game)
    except PersistenceError as exc:
        console.print(f"[yellow]Autosave failed:[/yellow] {escape(str(exc))}")


def _record_score(game: TavernGame, repo: SaveRepository, console: Console) -> None:
    try:
        score = repo.record_game_score(DEFAULT_SLOT, game)
        console.print(
            f"[dim]Score recorded on the local leaderboard: {score}[/dim]"
        )
    except PersistenceError as exc:
        console.print(f"[yellow]Could not record score:[/yellow] {escape(str(exc))}")


def run_play(
    game: TavernGame,
    repo: SaveRepository,
    content: GameContent,
    console: Console,
    input_func: InputFunc | None = None,
) -> None:
    """Interactive event loop; separated from argparse for testability."""
    ask: InputFunc = input_func or (lambda prompt="": console.input(prompt))

    console.print(Rule(f"[bold yellow]{escape(content.title)}[/bold yellow]"))
    console.print(f"[dim]Seed: {game.state.seed}  •  Type 'help' for commands.[/dim]")
    render_header(console, game, content)
    render_current(console, game, content)

    while True:
        if game.state.is_over():
            _autosave(game, repo, console)
            return
        try:
            raw = ask("[bold cyan]> [/bold cyan]")
        except (EOFError, KeyboardInterrupt):
            console.print()
            _autosave(game, repo, console)
            console.print(f"[dim]Game saved to slot '{DEFAULT_SLOT}'. Farewell![/dim]")
            return

        token = raw.strip().lower()
        if not token:
            continue
        if token in {"q", "quit", "exit"}:
            _autosave(game, repo, console)
            console.print(f"[green]Game saved to slot '{DEFAULT_SLOT}'. Farewell![/green]")
            return
        if token in {"h", "help"}:
            _show_help(console)
            continue
        if token in {"s", "status"}:
            render_status(console, game, content)
            continue
        if token in {"i", "inventory"}:
            render_inventory(console, game, content)
            continue
        if token in {"a", "achievements"}:
            render_achievements(console, game, content)
            continue
        if token == "save" or token.startswith("save "):
            game = _handle_save_load(token, game, repo, content, console)
            continue
        if token == "load" or token.startswith("load "):
            game = _handle_save_load(token, game, repo, content, console)
            continue

        if not token.isdigit():
            console.print(f"[red]Unknown command:[/red] {escape(token)}. Type 'help' for commands.")
            continue

        number = int(token)
        try:
            if game.state.phase == "event":
                event = game.event
                if event is None or not (1 <= number <= len(event.choices)):
                    raise ActionError(f"Choose a number between 1 and {len(event.choices)}")
                messages = game.choose(number - 1)
            elif game.state.phase == "combat":
                if number == 1:
                    messages = game.attack()
                elif number == 2:
                    messages = game.defend()
                elif number == 3:
                    item_id = _pick_combat_item(console, game, content)
                    if item_id is None:
                        continue
                    messages = game.use_item(item_id)
                elif number == 4:
                    messages = game.flee()
                else:
                    raise ActionError("Choose a number between 1 and 4")
            else:
                continue
        except ActionError as exc:
            console.print(f"[red]Cannot do that:[/red] {escape(str(exc))}")
            continue

        _print_messages(console, messages)
        _autosave(game, repo, console)
        render_header(console, game, content)
        render_current(console, game, content)
        if game.state.is_over():
            _record_score(game, repo, console)


# ---------------------------------------------------------------------- commands
def _cmd_play(args: argparse.Namespace, console: Console) -> int:
    content = _load_content(args.content, args.pack)
    repo_path = _save_dir(args.save_dir) / "saves.db"
    with SaveRepository(repo_path) as repo:
        if args.load:
            try:
                game = repo.load_game(args.load, content)
            except PersistenceError as exc:
                console.print(f"[red]Error:[/red] {escape(str(exc))}")
                return 1
            console.print(f"[green]Loaded slot '{escape(args.load)}'.[/green]")
        else:
            seed = args.seed
            if seed is None:
                seed = random.SystemRandom().randrange(1, 1_000_000)
            game = TavernGame.new(content, seed=seed)
            repo.save_game(DEFAULT_SLOT, game)
        run_play(game, repo, content, console)
    return 0


def _cmd_slots(args: argparse.Namespace, console: Console) -> int:
    repo_path = _save_dir(args.save_dir) / "saves.db"
    with SaveRepository(repo_path) as repo:
        slots = repo.list_slots()
    if not slots:
        console.print("[dim]No saved games yet. Run 'tavern-ledger play' to begin.[/dim]")
        return 0
    table = Table(title="Saved games", header_style="bold magenta")
    table.add_column("Slot")
    table.add_column("Night", justify="right")
    table.add_column("Gold", justify="right")
    table.add_column("HP", justify="right")
    table.add_column("Phase")
    table.add_column("Updated (UTC)")
    for info in slots:
        table.add_row(
            escape(info.slot),
            str(info.night) if info.night is not None else "-",
            str(info.gold) if info.gold is not None else "-",
            f"{info.hp}/{info.max_hp}" if info.hp is not None and info.max_hp is not None else "-",
            escape(info.phase) if info.phase else "-",
            info.updated_at,
        )
    console.print(table)
    return 0


def _cmd_inspect(args: argparse.Namespace, console: Console) -> int:
    content = _load_content(args.content, args.pack)
    repo_path = _save_dir(args.save_dir) / "saves.db"
    with SaveRepository(repo_path) as repo:
        try:
            game = repo.load_game(args.slot, content)
        except PersistenceError as exc:
            console.print(f"[red]Error:[/red] {escape(str(exc))}")
            return 1
    render_header(console, game, content)
    render_inventory(console, game, content)
    render_current(console, game, content)
    console.print(
        f"[dim]Seed: {game.state.seed}  •  "
        f"Achievements: {len(game.state.achievements)}/{len(content.achievements)}  •  "
        f"Statuses: {len(game.state.statuses)}[/dim]"
    )
    return 0


def _cmd_leaderboard(args: argparse.Namespace, console: Console) -> int:
    content = _load_content(None, args.pack)
    repo_path = _save_dir(args.save_dir) / "saves.db"
    with SaveRepository(repo_path) as repo:
        entries = repo.leaderboard(seed=args.seed, limit=args.limit)
    if not entries:
        console.print(
            "[dim]No scores yet. Finish a game with 'tavern-ledger play' to record one.[/dim]"
        )
        return 0
    table = Table(
        title="Local leaderboard" + (f" — seed {args.seed}" if args.seed is not None else ""),
        header_style="bold magenta",
    )
    table.add_column("#", justify="right")
    table.add_column("Score", justify="right")
    table.add_column("Seed", justify="right")
    table.add_column("Ending")
    table.add_column("Night", justify="right")
    table.add_column("Gold", justify="right")
    table.add_column("Rep", justify="right")
    table.add_column("Slot")
    for rank, entry in enumerate(entries, start=1):
        ending = content.endings.get(entry.ending_id)
        ending_label = ending.title if ending is not None else entry.ending_id
        table.add_row(
            str(rank),
            str(entry.score),
            str(entry.seed),
            escape(ending_label),
            str(entry.nights),
            str(entry.gold),
            str(entry.reputation),
            escape(entry.slot),
        )
    console.print(table)
    return 0


def _cmd_packs(console: Console) -> int:
    table = Table(title="Bundled content packs", header_style="bold magenta")
    table.add_column("Pack")
    table.add_column("Title")
    table.add_column("Nights", justify="right")
    table.add_column("Events", justify="right")
    table.add_column("Debt", justify="right")
    table.add_column("Enemies", justify="right")
    table.add_column("Achievements", justify="right")
    for name in bundled_pack_names():
        content = load_bundled_content(name)
        config = content.config
        table.add_row(
            name,
            escape(content.title),
            str(config.max_nights),
            str(len(content.events)),
            str(config.debt),
            str(len(content.enemies)),
            str(len(content.achievements)),
        )
    console.print(table)
    return 0


def _cmd_validate_content(args: argparse.Namespace, console: Console) -> int:
    content = _load_content(args.content, args.pack)
    console.print(
        f"[green]Content OK:[/green] {len(content.events)} events, "
        f"{len(content.items)} items, {len(content.enemies)} enemies "
        f"({content.title} v{content.version})"
    )
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    console = Console()
    try:
        if args.command == "play":
            return _cmd_play(args, console)
        if args.command == "slots":
            return _cmd_slots(args, console)
        if args.command == "inspect":
            return _cmd_inspect(args, console)
        if args.command == "leaderboard":
            return _cmd_leaderboard(args, console)
        if args.command == "packs":
            return _cmd_packs(console)
        if args.command == "validate-content":
            return _cmd_validate_content(args, console)
    except ContentError as exc:
        console.print(f"[red]Content error:[/red] {escape(str(exc))}")
        return 1
    except PersistenceError as exc:
        console.print(f"[red]Save error:[/red] {escape(str(exc))}")
        return 1
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
