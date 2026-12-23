# Modding Guide — Content Packs

Tavern Ledger is fully data-driven: items, enemies, statuses, endings, achievements and
events live in JSON. This guide explains how to create and validate your own content pack.

## Bundled packs

| Pack | Title | Nights | Events | Debt | Notes |
|---|---|---:|---:|---:|---|
| `classic` | Tavern Ledger | 7 | 16 | 220 | The original campaign |
| `frostfair` | Tavern Ledger: The Frost Fair | 5 | 12 | 140 | Winter market chapter with new items, enemies, statuses and achievements |

```bash
tavern-ledger packs                               # list bundled packs
tavern-ledger validate-content --pack frostfair   # validate a bundled pack
tavern-ledger play --pack frostfair --seed 7      # play a specific pack
tavern-ledger inspect autosave --pack frostfair   # inspect a save made with that pack
```

## Create a custom pack

1. Copy the classic content file as a starting point:
   `src/tavern_ledger/data/content.json`.
2. Edit it (or start smaller) and save it anywhere, e.g. `my_pack.json`.
3. Validate it — the validator collects **all** errors with paths:
   ```bash
   tavern-ledger validate-content --content my_pack.json
   ```
4. Play it:
   ```bash
   tavern-ledger play --content my_pack.json --seed 42 --save-dir ./my-saves
   tavern-ledger inspect autosave --content my_pack.json --save-dir ./my-saves
   ```
5. Optional: record/inspect leaderboard entries with the same `--save-dir`; use
   `--pack`/`--content` only when you want matching ending titles in the table.

> **Saves don't store the pack id.** Load a save with the same `--content`/`--pack` that
> created it (mismatches fail with a clear "unknown event/item" state error). Keeping a
> separate `--save-dir` per custom pack avoids slot and leaderboard collisions.

## Pack structure

```json
{
  "meta": {"title": "My Pack", "version": 3},
  "config": { "...": "..." },
  "items": {"<id>": {"name": "", "description": "", "kind": "stock|consumable|weapon|treasure", "value": 0, "heal": 0, "attack_bonus": 0}},
  "enemies": {"<id>": {"name": "", "description": "", "hp": 10, "attack": 3, "defense": 0, "gold_reward": 0, "reputation_reward": 0}},
  "statuses": {"<id>": {"name": "", "description": "", "kind": "buff|debuff|mixed", "duration": 2, "attack_modifier": 0, "defense_modifier": 0}},
  "endings": {"<id>": {"title": "", "text": "", "victory": true}},
  "achievements": {"<id>": {"name": "", "description": "", "condition": {"type": "...", "min": 1, "value": "..."}}},
  "events": [{"...": "..."}]
}
```

### `config`

Required keys: `max_nights`, `events_per_night`, `starting_gold`, `debt`, `starting_hp`,
`max_hp`, `player_attack`, `player_defense`, `rest_heal`, `starting_inventory`.

Optional keys:

| Key | Default | Meaning |
|---|---:|---|
| `legend_reputation` | 12 | Reputation needed for the `tavern_legend` ending |
| `golden_margin` | 80 | Gold above `debt` needed for the `golden_taproom` ending (threshold = debt + margin) |

All numeric config values must be non-negative integers; `max_nights` and
`events_per_night` at least 1, `debt` at least 1, and `1 <= starting_hp <= max_hp`.

### `items`

Kinds: `stock`, `consumable`, `weapon`, `treasure`. Consumables must have `heal > 0` and
can be used in combat. Weapons grant their `attack_bonus` in brawls (only the highest bonus
in inventory applies). `value` is used by the balance logic and is the notional worth of an
item; it does not affect scoring directly.

### `enemies`

`hp > 0`, `attack >= 0`, `defense >= 0`, `gold_reward >= 0`, `reputation_reward >= 0`.

### `statuses`

Use `"kind": "buff" | "mixed" | "debuff"`, `duration >= 1`, and at least one non-zero
modifier among `attack_modifier` and `defense_modifier` (negatives allowed). Statuses show
in the header and modify effective `attack`/`defense` in combat. Freshly applied statuses
skip the tick at the end of the current encounter; other statuses tick down after every
resolved encounter (including fleeing).

### `endings`

Required: `debt_paid`, `debt_unpaid`, `defeated`. Optional victory endings recognised by the
engine: `tavern_legend` (reputation ≥ `legend_reputation`, highest priority) and
`golden_taproom` (gold ≥ `debt` + `golden_margin`); otherwise `debt_paid` is used. Every
ending needs non-empty `title`/`text` and a boolean `victory`.

> The engine recognises exactly those five ending ids in this priority order. You can
> rename titles/texts and tune thresholds via `config`, but a new ending id needs an engine
> change (that is the only hard-coded part of the ending system).

### `achievements`

Optional object; conditions are evaluated after every action, in content order, and unlock
once per run.

| `condition.type` | Required | Meaning |
|---|---|---|
| `combats_won`, `combats_fled`, `items_used`, `reputation`, `max_gold`, `encounters_resolved` | `min` (positive int) | corresponding stat/current value ≥ min |
| `victory` | — | game is in victory phase (any victory ending) |
| `outcome` | `value` = ending id | game ends with that exact ending id |

### `events`, `choices`, `effects` and `requirements`

- Need at least `max_nights * events_per_night` events in total.
- Each event requires `id`, `title`, `text`, non-empty `choices`; optional `weight`
  (positive int, default 1), `min_night` (default 1), `max_night` (default `max_nights`),
  with `min_night <= max_night`.
- Every event must have **at least one choice with no requirements** so the player can never
  be soft-locked.
- Events are drawn as a weighted deck without repeats until eligible events run out.
- Each choice has `label`, `result`, optional `requirements`, `effects` and `combat` (enemy
  id). A combat choice starts a fight; on victory the enemy reward plus the choice's effects
  apply; fleeing costs 1 reputation and gives no rewards.
- `requirements`: `items` (`{item_id: count}`), `gold_min`, `reputation_min`.
- `effects`: `gold`, `reputation`, `hp` (integers, may be negative), `add_items`/`consume`
  (`{item_id: positive count}`), `add_statuses`/`remove_statuses` (lists of known status ids;
  duplicates and adding+removing the same status in one effect are rejected).
- Slots not at the end of the night are ordinary events; when a night's encounters finish
  and the debt is still unpaid, the next night starts (rest heals `rest_heal`, capped at
  `max_hp`).

## Validation rules that catch common mistakes

- Duplicate JSON keys are rejected (strict JSON loader).
- Unknown item, enemy, status or ending references are errors with full paths such as
  `events[3].choices[1].effects.add_items references unknown item 'foo'`.
- Non-integer/boolean numeric values, negative counts, empty labels/results, unknown effect
  or requirement keys, overlapping add/remove status lists, and too few events are errors.
- `tavern-ledger validate-content --content my_pack.json` exits non-zero and prints every
  problem at once.

## Balancing tips

- Keep the debt reachable by a sensible strategy; test with a few seeds:
  `tavern-ledger play --content my_pack.json --seed 1` etc., and use different
  `--save-dir` folders per experiment.
- Remember starting gold counts toward the debt; give the player a way to earn roughly
  `(debt - starting_gold) / total_encounters` gold per encounter on good lines.
- The bundled Frost Fair pack uses shorter length (5 nights), a lower debt (140) and custom
  thresholds (`legend_reputation: 19`, `golden_margin: 10`).

## Adding a bundled pack to the package

1. Put the JSON under `src/tavern_ledger/data/packs/<name>.json` (package-data already
   includes `data/packs/*.json`).
2. Register it in `BUNDLED_PACKS` in `src/tavern_ledger/content.py`:
   ```python
   BUNDLED_PACKS = {
       "classic": "data/content.json",
       "frostfair": "data/packs/frostfair.json",
       "my_pack": "data/packs/my_pack.json",
   }
   ```
3. Add content tests that load and validate the pack, then run:
   ```bash
   tavern-ledger validate-content --pack my_pack
   tavern-ledger play --pack my_pack --seed 42
   ```

## Limitations

- Save files do not embed the pack id; pass the same `--pack`/`--content` on load/inspect.
- Leaderboard rows are keyed by `(slot, seed)`; use separate `--save-dir` directories for
  different packs, and pass `--pack` to the `leaderboard` command for matching ending
  titles.
- Ending ids are fixed to the five documented ids; titles, texts and thresholds are
  data-driven.
