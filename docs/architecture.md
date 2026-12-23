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
3. **After an encounter:** `stats.encounters_resolved` increments; if `gold >= debt` →
   victory with an ending chosen by `resolve_victory_outcome` (reputation ≥ 12 →
   `tavern_legend`, gold ≥ debt + 80 → `golden_taproom`, else `debt_paid`); otherwise
   increment `encounter_index`. When a night's encounters are complete: if
   `night >= max_nights` → defeat (`debt_unpaid`); else increment night, rest
   (`hp = min(max_hp, hp + rest_heal)`), reset encounter index and draw the next event.
4. **Combat turn:** player acts (attack/defend/use item/flee); if the enemy survives it
   counterattacks. Flee costs 1 reputation and ends the encounter without rewards/effects.
   Defeat sets phase `defeat` with outcome `defeated`.
5. **Achievements:** after each public action (`_finish_action`) conditions are evaluated
   once; newly unlocked ids are appended to `state.achievements` and logged.

## Combat formulas

```text
effective_attack  = max(0, player.attack + best_weapon_bonus + sum(status.attack_modifier))
effective_defense = max(0, player.defense + sum(status.defense_modifier))

player damage = max(1, effective_attack - enemy.defense + rng.randint(0, 1))
enemy damage  = max(0, enemy.attack - effective_defense + rng.randint(0, 1))
                if guarding: (damage + 1) // 2   # ceil half, applied once then cleared
```

- `best_weapon_bonus`: maximum `attack_bonus` among weapon items in inventory (not stacked).
- Using a consumable removes one from inventory, heals `min(max_hp, hp + item.heal)`, then
  the enemy counterattacks.
- Enemies: Rowdy Patron (14 HP, 4 ATK, 0 DEF, 18g), Cellar Goblin (16 HP, 5 ATK, 1 DEF,
  22g), Rival Enforcer (22 HP, 6 ATK, 1 DEF, 35g).

## Status effects

| Status | Kind | Duration | Modifiers | Bundled sources / removal |
|---|---|---:|---|---|
| `inspired` | buff | 2 encounters | +2 attack | Traveling Bard (quiet tune) |
| `steady` | buff | 2 encounters | +2 defense | Quiet Evening (polish the bar) |
| `tipsy` | mixed | 2 encounters | +1 attack, -1 defense | Festival Night (tap two kegs) |
| `bruised` | debuff | 2 encounters | -1 defense | Kitchen Fire (run for the bucket) |

Rules:

- Applying a status sets its remaining duration to the definition's `duration`; reapplying
  refreshes the duration.
- **Fresh statuses skip their first tick:** if an event applies `Inspired (2)`, the encounter
  that granted it ends without decrementing it. The next two resolved encounters use it,
  then it expires with an `Inspired fades.` message.
- Every other active status ticks down when an encounter ends — including after a brawl
  victory or fleeing — and is removed at 0.
- `remove_statuses` (e.g. the Wandering Healer's treatment) removes active statuses
  immediately and reports only statuses that were actually present.
- Active statuses are shown in the CLI header/status panel with remaining encounters;
  combat panels show effective attack and defense. Effective defense is clamped to 0, so
  stacking debuffs cannot make enemy damage absurdly high.

## Endings, run stats & achievements

### Endings (`content.endings`)

| Ending id | Phase | Condition |
|---|---|---|
| `tavern_legend` | victory | reputation ≥ `config.legend_reputation` (default 12; highest priority) |
| `golden_taproom` | victory | gold ≥ `config.debt + config.golden_margin` (default margin 80) |
| `debt_paid` | victory | fallback victory ending |
| `debt_unpaid` | defeat | final night completes below the debt |
| `defeated` | defeat | player HP reaches 0 |

Priority is enforced by `resolve_victory_outcome`; ending titles/texts are rendered
from content by the CLI. `content.py` requires `debt_paid`, `debt_unpaid` and `defeated` to
exist; optional endings are used when present. Thresholds are configurable per pack:
classic uses 12 / 80 (threshold 300 gold), Frost Fair uses 19 / 10 (threshold 150 gold).

### Run stats (`GameState.stats`)

`GameStats` counters: `combats_won`, `combats_fled`, `items_used` (successful consumable
uses in combat), `encounters_resolved`, `max_gold` (highest gold held; initialised to
starting gold and updated in `_apply_effects`). Stats are serialized with the save.

### Achievements (`content.achievements`)

Each achievement has `name`, `description` and a typed `condition`:

| Condition type | Required field | Meaning |
|---|---|---|
| `combats_won`, `combats_fled`, `items_used`, `reputation`, `max_gold`, `encounters_resolved` | `min` ≥ 1 | stat/current value ≥ min |
| `victory` | none | game is in `victory` phase (any victory ending) |
| `outcome` | `value` = ending id | game outcome equals that ending |

Validation rejects unknown types, non-positive `min`, unknown ending references and illegal
extra fields. Conditions are evaluated in content order; an achieved id is appended once
and emits `Achievement unlocked: <name>!`. Bundled achievements: Bouncer, Discretion Is
Valor, Field Medic, Crowd Favorite, Deep Pockets, Seasoned Keeper, Freeholder, Legend of
the Lane, Golden Age.

## Effects & clamping

| Effect | Behaviour |
|---|---|
| `gold` | Added; clamped to `>= 0` |
| `reputation` | Added; clamped to `>= 0` |
| `hp` | Added; clamped to `0..max_hp` |
| `add_items` | Adds counts to inventory |
| `consume` | Removes up to available count (requirements normally guarantee stock) |

Effect summaries show only actual deltas (e.g., paying 8 gold with 5 gold shows `Gold -5`).

## Bundled content packs

`content.py` exposes `BUNDLED_PACKS = {"classic": "data/content.json", "frostfair":
"data/packs/frostfair.json"}`, `bundled_pack_names()` and
`load_bundled_content(pack: str = "classic")`. Unknown pack names raise `ContentError`
listing the available packs. `pyproject.toml` ships `data/*.json` and `data/packs/*.json`
as package data.

| Pack | Title | Config | Content highlights |
|---|---|---|---|
| `classic` | Tavern Ledger | 7 nights × 2, debt 220, thresholds 12 / 80 | 16 events, 8 items, 3 enemies, 4 statuses, 9 achievements |
| `frostfair` | Tavern Ledger: The Frost Fair | 5 nights × 2, debt 140, thresholds 19 / 10 | 12 events, 7 items, 2 enemies, 3 statuses, 6 achievements |

- `tavern-ledger packs` prints a table of bundled packs using each pack's own config.
- `play`, `inspect`, `leaderboard` and `validate-content` accept `--pack` (default
  `classic`); `--content PATH` loads an external JSON file and overrides `--pack`.
- Saves do not embed the pack id, so load/inspect with the same `--pack`/`--content`; using
  a separate `--save-dir` per custom pack is recommended (see `docs/modding.md`).
- Adding a bundled pack needs only a JSON file under `data/packs/` and a registry entry in
  `BUNDLED_PACKS`; no engine changes are required as long as the five ending ids and
  condition types are used.

## Content schema

```json
{
  "meta": {"title": "Tavern Ledger", "version": 3},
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
    "legend_reputation": 12,
    "golden_margin": 80,
    "starting_inventory": {"ale": 4, "stew": 3, "mulled_wine": 1, "bandage": 2, "herbs": 1}
  },
  "items": {"<id>": {"name", "description", "kind", "value", "heal?", "attack_bonus?"}},
  "enemies": {"<id>": {"name", "description", "hp", "attack", "defense", "gold_reward?", "reputation_reward?"}},
  "statuses": {"<id>": {"name", "description", "kind", "duration", "attack_modifier", "defense_modifier"}},
  "endings": {"<id>": {"title", "text", "victory"}},
  "achievements": {"<id>": {"name", "description", "condition": {"type", "min?", "value?"}}},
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
          "effects": {
            "gold": 0, "reputation": 0, "hp": 0, "add_items": {}, "consume": {},
            "add_statuses": ["inspired"], "remove_statuses": ["bruised"]
          },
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
- Status kinds: `buff`, `debuff`, `mixed`; `duration >= 1`; at least one of
  `attack_modifier` / `defense_modifier` must be non-zero; modifiers may be negative.
- `add_statuses` / `remove_statuses` must be lists of known, non-duplicate status ids and
  cannot contain the same status in both lists for one effect. The `statuses` section is
  optional; content without it is valid as long as no effect references statuses.
- `endings` is required and must define `debt_paid`, `debt_unpaid` and `defeated` with
  boolean `victory` flags. Optional threshold keys `legend_reputation` (default 12) and
  `golden_margin` (default 80) tune victory ending conditions per pack.
- `achievements` is optional; each condition must use a known type and valid `min`/`value`
  combination (`outcome.value` must reference a defined ending).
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
  "statuses": {"inspired": 2},
  "stats": {
    "combats_won": 1, "combats_fled": 0, "items_used": 1,
    "encounters_resolved": 3, "max_gold": 65
  },
  "achievements": ["first_brawl"],
  "used_events": ["traveling_bard", "thirsty_traveler"],
  "messages": ["..."]
}
```

`TavernGame.to_save_dict()` wraps this as `{"state": ..., "rng_state": [version, internal, gauss]}`
so a restored game reproduces identical future rolls and event draws.

### SQLite schema & migrations (`persistence.py`)

```sql
CREATE TABLE saves (
    slot TEXT PRIMARY KEY,
    schema_version INTEGER NOT NULL,
    updated_at TEXT NOT NULL,      -- UTC ISO-8601
    payload TEXT NOT NULL          -- JSON save payload
);
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE scores (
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
);
```

- Current save schema version is **3**: v2 added `statuses`; v3 added `stats` and
  `achievements`.
- `MIGRATIONS = {1: _migrate_v1_to_v2, 2: _migrate_v2_to_v3}`; `load_payload` parses JSON,
  checks version, applies sequential migrations **in memory** until current, then returns
  the payload. v1/v2 saves get sensibly defaulted fields (v2→v3 seeds `max_gold` from the
  current gold). Legacy rows are left untouched; saving the loaded game writes v3.
- Opening an older database updates `meta.schema_version`; opening a database written by a
  newer version raises `SaveVersionError`. Slots with no migration path (e.g. version 0) are
  rejected with a clear message.
- `list_slots` summarizes both current and migratable old saves; newer/corrupt slots show
  no summary but never crash the list.
- Slot names are validated: 1–32 chars, letters/digits/underscore/hyphen, starting
  alphanumeric (prevents path tricks and whitespace issues).
- Corrupted JSON or invalid state raises `SaveDataError`.
- Writes use SQLite `ON CONFLICT(slot) DO UPDATE` so autosave overwrites atomically.

### Local leaderboard

- `record_game_score(slot, game)` accepts only finished games (`victory`/`defeat`) and
  computes the score:

```text
victory: 500 + 100 * (max_nights - night) + gold + 25 * reputation + 25 * combats_won
defeat : gold + 25 * reputation + 25 * combats_won
```

- Upsert on `(slot, seed)` keeps the **best** score (lower scores never overwrite higher
  ones); playing the same seed in another slot creates a separate entry.
- `leaderboard(seed=None, limit=10)` orders by `score DESC, nights ASC, played_at ASC,
  slot ASC`; the CLI maps ending ids to titles from bundled content and supports
  `--seed` and `--limit`.
- The CLI records the `autosave` session score automatically when a game ends; loading an
  already-finished save does not record it again.

## CLI design

- `play` starts a new seeded game (or loads a slot with `--load`), immediately autosaves,
  then runs `run_play()` which accepts an injectable input function for tests.
- Rendering is split into small pure-ish helpers: `render_header`, `render_inventory`,
  `render_event`, `render_combat`, `render_outcome`, `render_status`,
  `render_achievements`.
- Dynamic text is escaped with `rich.markup.escape` so content cannot inject markup; help
  text escapes literal brackets (`save \[slot]`).
- Commands: `play`, `slots`, `inspect`, `leaderboard`, `packs`, `validate-content`; in-game
  `status`, `inventory`, `achievements`, `save`, `load`, `help`, `quit`. `play`, `inspect`,
  `leaderboard` and `validate-content` accept `--pack`; `play`/`inspect`/`validate-content`
  also accept `--content PATH`. Content errors and persistence errors return exit code 1
  with a readable message.

## Testing strategy

| File | Count | Focus |
|---|---:|---|
| `test_content.py` | 20 | loading both bundled packs, pack registry, aggregated validation errors, statuses, endings, achievements, thresholds, duplicate keys, soft-lock prevention |
| `test_engine.py` | 39 | determinism, requirements, clamping, statuses, endings incl. custom thresholds, stats, achievements, scoring, night flow, win/lose, combat math & actions, save-dict round-trip |
| `test_persistence.py` | 24 | round-trip, RNG continuation, slot lifecycle, versioning, v1/v2→v3 migrations, leaderboard best-score/filtering, corruption |
| `test_cli.py` | 16 | subprocess CLI flows for play, save/load, combat, status display, achievements, endings + score recording, leaderboard, packs, Frost Fair save/load, slots, inspect, validation |

Total: **99 tests**.

## Balance notes

**Classic:** with `debt=220`, a status-aware greedy policy (fight when needed, heal below
12 HP) wins about 21 of 30 sampled seeds. Seed 42 wins on Night 6 with 227 gold, 17 HP,
15 reputation, one remaining `Steady` encounter, the **Legend of the Lane** ending,
6 achievements and a leaderboard score of 1302.

**Frost Fair:** with `debt=140`, `legend_reputation=19` and `golden_margin=10`, the same
policy wins 19 of 30 sampled seeds: 4 reach *Hero of the Frost Fair* (rep ≥ 19), 3 reach
*The Grand Ice Cellar* (gold ≥ 150 with rep < 19), 12 get *A Warm Winter*, and 11 lose to
*Out in the Cold*. The game stays deterministic per seed while allowing multiple strategies.
