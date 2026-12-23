# Architecture & Design Notes

## Game loop state machine

```text
                       choose(combat choice)
        ┌─────────┐ ─────────────────────────▶ ┌─────────┐
        │  event  │                            │ combat  │
        └─────────┘ ◀───────────────────────── └─────────┘
             │            win / flee              │
             │ non-combat choice                  │ hp <= 0
             ▼                                    ▼
     advance encounter                      ┌────────┐
             │                              │ defeat │
             ├─ gold >= debt ──▶ victory    └────────┘
             ├─ night > max ───▶ defeat
             └─ next encounter / rest + new night
```

### Phases

| Phase | Meaning |
|---|---|
| `event` | Player is choosing one of the current event's choices |
| `combat` | Player is fighting the enemy triggered by a combat choice |
| `victory` | Debt reached; game over with `outcome = "debt_paid"` |
| `defeat` | Player died (`defeated`) or Night 7 ended below debt (`debt_unpaid`) |

### Flow details

1. **New game:** role stats and inventory come from `content.config`. A weighted event is
   drawn from events whose `min_night <= night <= max_night` and not yet used; if the
   eligible deck is exhausted, the used list resets.
2. **Event choice:** requirements are checked first (items, `gold_min`, `reputation_min`).
   Unavailable choices remain visible in the CLI with the reason. A choice with `combat`
   starts combat instead of applying effects; victory applies enemy rewards + choice effects.
3. **After an encounter:** if `gold >= debt` → victory; otherwise increment
   `encounter_index`. When a night's encounters are complete: if `night >= max_nights` →
   defeat (`debt_unpaid`); else increment night, rest (`hp = min(max_hp, hp + rest_heal)`),
   reset encounter index and draw the next event.
4. **Combat turn:** player acts (attack/defend/use item/flee); if the enemy survives it
   counterattacks. Flee costs 1 reputation and ends the encounter without rewards/effects.
   Defeat sets phase `defeat` with outcome `defeated`.

## Combat formulas

```text
player damage = max(1, player.attack + best_weapon_bonus - enemy.defense + rng.randint(0, 1))
enemy damage  = max(0, enemy.attack - player.defense + rng.randint(0, 1))
                if guarding: (damage + 1) // 2   # ceil half, applied once then cleared
```

- `best_weapon_bonus`: maximum `attack_bonus` among weapon items in inventory (not stacked).
- Using a consumable removes one from inventory, heals `min(max_hp, hp + item.heal)`, then
  the enemy counterattacks.
- Enemies: Rowdy Patron (14 HP, 4 ATK, 0 DEF, 18g), Cellar Goblin (16 HP, 5 ATK, 1 DEF,
  22g), Rival Enforcer (22 HP, 6 ATK, 1 DEF, 35g).

## Effects & clamping

| Effect | Behaviour |
|---|---|
| `gold` | Added; clamped to `>= 0` |
| `reputation` | Added; clamped to `>= 0` |
| `hp` | Added; clamped to `0..max_hp` |
| `add_items` | Adds counts to inventory |
| `consume` | Removes up to available count (requirements normally guarantee stock) |

Effect summaries show only actual deltas (e.g., paying 8 gold with 5 gold shows `Gold -5`).

## Content schema

```json
{
  "meta": {"title": "Tavern Ledger", "version": 1},
  "config": {
    "max_nights": 7,
    "events_per_night": 2,
    "starting_gold": 40,
    "debt": 220,
    "starting_hp": 32,
    "max_hp": 32,
    "player_attack": 6,
    "player_defense": 1,
    "rest_heal": 3,
    "starting_inventory": {"ale": 4, "stew": 3, "mulled_wine": 1, "bandage": 2, "herbs": 1}
  },
  "items": {"<id>": {"name", "description", "kind", "value", "heal?", "attack_bonus?"}},
  "enemies": {"<id>": {"name", "description", "hp", "attack", "defense", "gold_reward?", "reputation_reward?"}},
  "events": [
    {
      "id": "unique-id",
      "title": "Event title",
      "text": "Narrative text",
      "weight": 1,
      "min_night": 1,
      "max_night": 7,
      "choices": [
        {
          "label": "Choice label",
          "result": "Narrative result",
          "requirements": {"items": {"ale": 1}, "gold_min": 0, "reputation_min": 0},
          "effects": {"gold": 0, "reputation": 0, "hp": 0, "add_items": {}, "consume": {}},
          "combat": "optional enemy id"
        }
      ]
    }
  ]
}
```

### Validation rules (`content.py`)

- JSON root must be an object; duplicate JSON keys are rejected via `object_pairs_hook`.
- Every error is collected and reported together (not fail-fast).
- Item kinds: `stock`, `consumable`, `weapon`, `treasure`; consumables must have `heal > 0`.
- Enemy `hp > 0`; numeric fields must be non-negative integers (booleans rejected).
- `starting_inventory`, requirements, `add_items`, `consume` may only reference known items.
- Event ids unique; `weight > 0`; `min_night <= max_night`; at least one choice per event.
- Every event must have at least one choice with **no requirements** (prevents soft-locks).
- Combat references must exist in `enemies`.
- Number of events must be at least `max_nights * events_per_night` (16 events for 14
  encounters in the bundled pack).

## Serialized state & saves

`GameState.to_dict()` stores:

```json
{
  "seed": 42,
  "night": 1,
  "encounter_index": 1,
  "phase": "event",
  "outcome": null,
  "player": {
    "hp": 32, "max_hp": 32, "gold": 50, "reputation": 2,
    "attack": 6, "defense": 1, "inventory": {"ale": 4}
  },
  "current_event_id": "thirsty_traveler",
  "combat": null,
  "used_events": ["traveling_bard", "thirsty_traveler"],
  "messages": ["..."]
}
```

`TavernGame.to_save_dict()` wraps this as `{"state": ..., "rng_state": [version, internal, gauss]}`
so a restored game reproduces identical future rolls and event draws.

### SQLite schema (`persistence.py`)

```sql
CREATE TABLE saves (
    slot TEXT PRIMARY KEY,
    schema_version INTEGER NOT NULL,
    updated_at TEXT NOT NULL,      -- UTC ISO-8601
    payload TEXT NOT NULL          -- JSON save payload
);
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
```

- Slot names are validated: 1–32 chars, letters/digits/underscore/hyphen, starting
  alphanumeric (prevents path tricks and whitespace issues).
- Opening a database written by a newer schema raises `SaveVersionError`; loading a slot
  with a mismatched version or newer app database is rejected with a clear message.
- Corrupted JSON or invalid state raises `SaveDataError`; `list_slots` still lists broken
  slots without crashing (summary fields become `None`).
- Writes use SQLite `ON CONFLICT(slot) DO UPDATE` so autosave overwrites atomically.

## CLI design

- `play` starts a new seeded game (or loads a slot with `--load`), immediately autosaves,
  then runs `run_play()` which accepts an injectable input function for tests.
- Rendering is split into small pure-ish helpers: `render_header`, `render_inventory`,
  `render_event`, `render_combat`, `render_outcome`, `render_status`.
- Dynamic text is escaped with `rich.markup.escape` so content cannot inject markup; help
  text escapes literal brackets (`save \[slot]`).
- Commands: `play`, `slots`, `inspect`, `validate-content`; content errors and persistence
  errors return exit code 1 with a readable message.

## Testing strategy

| File | Count | Focus |
|---|---:|---|
| `test_content.py` | 10 | loading, aggregated validation errors, duplicate keys, soft-lock prevention |
| `test_engine.py` | 20 | determinism, requirements, clamping, night flow, win/lose, combat math & actions, save-dict round-trip |
| `test_persistence.py` | 18 | round-trip, RNG continuation, slot lifecycle, versioning, corruption |
| `test_cli.py` | 9 | subprocess CLI flows for play, save/load, combat, slots, inspect, validation |

## Balance notes

With the bundled content (`debt=220`), a simple greedy policy that fights when needed and
heals below 12 HP wins 24 of 30 sampled seeds; seed 42 wins on Night 6 with 227 gold and
15 HP. The game stays deterministic per seed while allowing multiple viable strategies.
