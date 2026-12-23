# tavern-ledger

[![CI](https://github.com/burkayilmaz/tavern-ledger/actions/workflows/ci.yml/badge.svg)](https://github.com/burkayilmaz/tavern-ledger/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![Rich](https://img.shields.io/badge/CLI-Rich-8A2BE2)
![SQLite](https://img.shields.io/badge/Saves-SQLite-003B57?logo=sqlite&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-green)

**Tavern Ledger** is a data-driven text RPG in Python. You inherit a creaky tavern, a
small stock of ale and stew, and a **220-gold debt** due in seven nights. Serve customers,
survive brawls and cellar goblins, and pay off the deed before the landlord comes knocking.

> A fun side project focused on clean software engineering: data-driven content, a
> deterministic engine, SQLite saves with schema versioning and a polished terminal UI.

## Gameplay

```text
──────────────────────────────── Tavern Ledger ─────────────────────────────────
Seed: 42  •  Type 'help' for commands.
╭──────────────────────────────────────────────────────────────────────────────╮
│ Night 1/7  •  Goal: 220g  •  Gold: 40g  •  HP: 32/32  •  Reputation: 0       │
╰──────────────────────────────────────────────────────────────────────────────╯
╭────────────────────────────── A Traveling Bard ──────────────────────────────╮
│ A traveling bard with a patched lute asks if she can play a few songs for    │
│ your guests.                                                                 │
╰──────────────────────────────────────────────────────────────────────────────╯
 [1]  Let her play for tips
 [2]  Ask for a rowdy drinking song
 [3]  Ask her to play one quiet tune
> 3
  The room settles into a warm hush, and you feel a spark of inspiration for the
  nights ahead. A few guests leave extra coins under their glasses.
  Effects: Gold +5, Reputation +1, +Inspired (2)
╭──────────────────────────────────────────────────────────────────────────────╮
│ Night 1/7  •  Goal: 220g  •  Gold: 45g  •  HP: 32/32  •  Reputation: 1       │
│ Statuses: Inspired (2)                                                       │
╰──────────────────────────────────────────────────────────────────────────────╯
```

- Each night has two encounters drawn from a weighted deck of **16 tavern events**.
- Choices can require items, gold or reputation; serving customers consumes stock and
  earns gold/reputation.
- Some choices trigger **turn-based combat** (3 enemies) with attack, defend, use item and
  flee actions.
- **Status effects** add buffs and debuffs for a number of encounters: `Inspired`
  (+2 attack), `Steady` (+2 defense), `Tipsy` (+1 attack / -1 defense) and `Bruised`
  (-1 defense). They modify your effective combat stats and tick down as encounters end;
  the healer can remove `Bruised` and `Tipsy`.
- At the end of each night you rest and recover HP. Reach **220 gold** any time to pay off
  the deed and win early. If your HP hits 0, or Night 7 ends below the debt, you lose.
- Everything is deterministic for a given `--seed`, so a run can be replayed exactly.

### Commands inside the game

| Input | Action |
|---|---|
| `1`, `2`, `3`, ... | Pick a numbered choice / combat action |
| `s` / `status` | Show night, gold, HP, reputation and inventory |
| `i` / `inventory` | Show inventory only |
| `save [slot]` | Save to a slot (default: `autosave`) |
| `load [slot]` | Load a slot without leaving the game |
| `h` / `help` | Show command help |
| `q` / `quit` | Save to `autosave` and exit |

The game auto-saves to `autosave` after every action.

## Quick start

Requirements: Python 3.11+.

```bash
make setup                               # create .venv and install project + dev deps
.venv/bin/tavern-ledger play --seed 42   # or: make play
```

More CLI commands:

```bash
.venv/bin/tavern-ledger play --seed 42              # deterministic new game
.venv/bin/tavern-ledger play --load autosave        # continue from autosave
.venv/bin/tavern-ledger play --save-dir ./saves     # custom save directory
.venv/bin/tavern-ledger slots                       # list saved games
.venv/bin/tavern-ledger inspect autosave            # preview a save without playing
.venv/bin/tavern-ledger validate-content            # validate bundled content
.venv/bin/tavern-ledger validate-content --content my-pack.json
```

Saves live in `~/.tavern-ledger/saves.db` by default (override with `--save-dir` or the
`TAVERN_LEDGER_SAVE_DIR` environment variable).

A simple heuristic (pick the best immediate value, fight or heal when needed) wins with
seed `42` on Night 6 with 227 gold and 17 HP — try to beat that.

## Content-driven design

All game content lives in
[`src/tavern_ledger/data/content.json`](src/tavern_ledger/data/content.json) and is
validated at load time before a game starts:

```json
{
  "id": "rowdy_mercenary",
  "title": "A Rowdy Mercenary",
  "text": "A mercenary with a chipped sword demands free drinks...",
  "weight": 2,
  "min_night": 1,
  "choices": [
    {
      "label": "Throw him out",
      "result": "You dust off your hands as the mercenary stumbles into the street.",
      "effects": {"reputation": 1},
      "combat": "rowdy_patron"
    },
    {
      "label": "Calm him with a glass of mulled wine",
      "result": "One sip of warm spiced wine and the mercenary forgets his quarrel.",
      "requirements": {"items": {"mulled_wine": 1}},
      "effects": {"gold": 10, "reputation": 2, "consume": {"mulled_wine": 1}}
    }
  ]
}
```

Effects can also add or remove statuses (e.g. `"add_statuses": ["inspired"]`), and the
top-level `statuses` object defines each status's modifiers and duration. The validator
rejects unknown items/enemies/statuses, malformed effects, duplicate ids, conflicting
add/remove status lists, too few events for the configured game length, and events with
**no unconditional choice** (so a player can never get soft-locked).

## Architecture

```mermaid
flowchart LR
    JSON["content.json<br/>items, enemies, events"] --> VAL["content.py<br/>validate & parse"]
    VAL --> ENGINE["engine.py<br/>event deck, choices,<br/>combat, night loop"]
    ENGINE <--> STATE["state.py<br/>serializable GameState"]
    CLI["cli.py (rich)"] --> ENGINE
    CLI --> REPO["persistence.py<br/>SQLite save slots"]
    REPO <--> STATE
    REPO --> ENGINE
```

| Module | Responsibility |
|---|---|
| `content.py` + `models.py` | Load JSON strictly (duplicate keys rejected), validate all references and build immutable dataclasses |
| `state.py` | Serializable `PlayerState`, `CombatState`, `GameState` (including active statuses) with strict `from_dict` validation |
| `engine.py` | Deterministic event deck, requirement checks, effects, status effect ticks, combat math, night rest/win/lose rules |
| `persistence.py` | SQLite save slots (`schema_version` 2, timestamps), JSON payloads with full RNG state, v1→v2 read-time migration |
| `cli.py` | Rich terminal UI, interactive loop, `play` / `slots` / `inspect` / `validate-content` |

Detailed design notes, formulas and save schema: [`docs/architecture.md`](docs/architecture.md).

## Testing

```bash
make test        # 74 pytest tests
make lint        # Ruff
```

Coverage:

- **Content (14):** bundled content loads, all error paths aggregated, unknown
  item/enemy/status references, status definitions, duplicate/conflicting status effects,
  duplicate JSON keys, too few events, missing unconditional choices.
- **Engine (29):** deterministic seeds, requirement gating, effect clamping, item
  add/consume, status apply/refresh/tick/expiry/removal, effective combat stats, night
  progression and rest heal, early victory, final-night defeat, damage formulas, combat
  actions (attack/defend/use/flee), defeat, save-dict round-trip.
- **Persistence (21):** SQLite round-trip, mid-combat RNG continuation, autosave overwrite,
  slot summary/listing/delete, invalid slot names, schema-version mismatches, v1→v2
  migration, missing migration paths, corrupted payload handling, non-serializable
  payloads.
- **CLI (10):** subprocess smoke tests for play/status/quit, choice autosave, slots,
  inspect, status display, load + combat actions, save command errors, missing slot
  errors, content validation, help and version.

CI (GitHub Actions) runs Ruff, the full test suite and a CLI smoke test on Python 3.11
and 3.12 for every push and pull request.

## Project structure

```text
.
├── src/tavern_ledger/
│   ├── data/content.json   # items, enemies, statuses, 16 events and balance config
│   ├── models.py           # immutable content dataclasses
│   ├── content.py          # strict loading + validation
│   ├── state.py            # serializable game state (incl. statuses)
│   ├── engine.py           # deterministic rules, effects, statuses, combat, night loop
│   ├── persistence.py      # versioned SQLite save slots + migrations
│   ├── cli.py              # Rich terminal interface + argparse commands
│   └── __main__.py         # python -m tavern_ledger
├── tests/                  # 74 pytest tests
├── docs/architecture.md    # state machine, formulas, save schema, design decisions
├── .github/workflows/ci.yml
├── Makefile
└── pyproject.toml
```

## Design decisions

- **Content is data, not code:** adding a new customer encounter or enemy is a JSON edit;
  the validator catches broken references before runtime.
- **Deterministic by construction:** a seeded `random.Random` drives weighted event draws
  and combat rolls; the full RNG state is stored in saves so a loaded game continues exactly
  where it left off.
- **No soft-locks:** validation guarantees every event has at least one choice with no
  requirements; events are dealt without repeats until the eligible deck runs out.
- **State validation + migrations on load:** corrupted, renamed or future-schema saves
  produce clear errors; older v1 saves are migrated in memory to schema v2 (empty status
  map) without touching the legacy row.
- **Small, dependency-light stack:** only `rich` beyond the standard library; SQLite comes
  from Python's stdlib.
- **Testable CLI:** the play loop accepts injected input, and subprocess tests cover the
  real installed entry point.

## Next steps

- Add multiple endings and achievements with a per-seed local leaderboard.
- Expand content packs and add a small modding guide.
- Add optional Textual TUI or web demo on top of the same engine.

## License

[MIT](LICENSE)
