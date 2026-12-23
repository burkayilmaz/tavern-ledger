"""Load and validate Tavern Ledger content from JSON."""

from __future__ import annotations

import json
from importlib import resources
from pathlib import Path
from typing import Any

from tavern_ledger.models import (
    ITEM_KINDS,
    STATUS_KINDS,
    Achievement,
    AchievementCondition,
    Choice,
    Effects,
    Ending,
    Enemy,
    Event,
    GameConfig,
    GameContent,
    Item,
    Requirements,
    StatusEffect,
)

EFFECT_KEYS = frozenset(
    {"gold", "reputation", "hp", "add_items", "consume", "add_statuses", "remove_statuses"}
)
REQUIRED_ENDING_IDS = ("debt_paid", "debt_unpaid", "defeated")
NUMERIC_ACHIEVEMENT_TYPES = frozenset(
    {
        "combats_won",
        "combats_fled",
        "items_used",
        "reputation",
        "max_gold",
        "encounters_resolved",
    }
)
ACHIEVEMENT_CONDITION_KEYS = frozenset({"type", "min", "value"})
REQUIREMENT_KEYS = frozenset({"items", "gold_min", "reputation_min"})
REQUIRED_CONFIG_KEYS = (
    "max_nights",
    "events_per_night",
    "starting_gold",
    "debt",
    "starting_hp",
    "max_hp",
    "player_attack",
    "player_defense",
    "rest_heal",
    "starting_inventory",
)
OPTIONAL_CONFIG_KEYS = ("legend_reputation", "golden_margin")


class ContentError(ValueError):
    """Raised when game content is missing, malformed or references unknown ids."""


class _DuplicateKeyError(ValueError):
    pass


def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise _DuplicateKeyError(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def _loads_strict(text: str) -> Any:
    try:
        return json.loads(text, object_pairs_hook=_no_duplicate_keys)
    except (json.JSONDecodeError, _DuplicateKeyError) as exc:
        raise ContentError(f"Invalid content JSON: {exc}") from exc


BUNDLED_PACKS: dict[str, str] = {
    "classic": "data/content.json",
    "frostfair": "data/packs/frostfair.json",
}


def bundled_pack_names() -> tuple[str, ...]:
    return tuple(BUNDLED_PACKS)


def load_bundled_content(pack: str = "classic") -> GameContent:
    """Load one of the content packs shipped inside the package."""
    if pack not in BUNDLED_PACKS:
        available = ", ".join(BUNDLED_PACKS)
        raise ContentError(f"Unknown bundled pack '{pack}'. Available packs: {available}")
    resource = resources.files("tavern_ledger").joinpath(*BUNDLED_PACKS[pack].split("/"))
    try:
        text = resource.read_text(encoding="utf-8")
    except OSError as exc:
        raise ContentError(f"Could not read bundled pack '{pack}': {exc}") from exc
    return parse_content(_loads_strict(text))


def load_content(path: str | Path) -> GameContent:
    """Load content from a custom JSON file."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise ContentError(f"Could not read content file {path}: {exc}") from exc
    return parse_content(_loads_strict(text))


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _non_empty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _parse_count_map(
    raw: Any, field_name: str, errors: list[str], item_ids: set[str]
) -> dict[str, int]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        errors.append(f"{field_name} must be an object")
        return {}
    parsed: dict[str, int] = {}
    for item_id, count in raw.items():
        if item_id not in item_ids:
            errors.append(f"{field_name} references unknown item '{item_id}'")
            continue
        if not _is_int(count) or count <= 0:
            errors.append(f"{field_name}.{item_id} must be a positive integer")
            continue
        parsed[item_id] = count
    return parsed


def _parse_status_list(
    raw: Any, field_name: str, errors: list[str], status_ids: set[str]
) -> tuple[str, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list):
        errors.append(f"{field_name} must be a list of status ids")
        return ()
    parsed: list[str] = []
    for value in raw:
        if not isinstance(value, str) or value not in status_ids:
            errors.append(f"{field_name} references unknown status '{value}'")
            continue
        if value in parsed:
            errors.append(f"{field_name} contains duplicate status '{value}'")
            continue
        parsed.append(value)
    return tuple(parsed)


def _parse_effects(
    raw: Any,
    prefix: str,
    errors: list[str],
    item_ids: set[str],
    status_ids: set[str],
) -> Effects:
    if raw is None:
        return Effects()
    if not isinstance(raw, dict):
        errors.append(f"{prefix} must be an object")
        return Effects()
    unknown = set(raw) - EFFECT_KEYS
    if unknown:
        errors.append(f"{prefix} has unknown effect keys: {sorted(unknown)}")
    for numeric in ("gold", "reputation", "hp"):
        value = raw.get(numeric, 0)
        if not _is_int(value):
            errors.append(f"{prefix}.{numeric} must be an integer")
    add_items = _parse_count_map(
        raw.get("add_items"), f"{prefix}.add_items", errors, item_ids
    )
    consume = _parse_count_map(
        raw.get("consume"), f"{prefix}.consume", errors, item_ids
    )
    add_statuses = _parse_status_list(
        raw.get("add_statuses"), f"{prefix}.add_statuses", errors, status_ids
    )
    remove_statuses = _parse_status_list(
        raw.get("remove_statuses"), f"{prefix}.remove_statuses", errors, status_ids
    )
    overlap = set(add_statuses) & set(remove_statuses)
    if overlap:
        errors.append(
            f"{prefix} cannot both add and remove statuses: {sorted(overlap)}"
        )
    return Effects(
        gold=raw.get("gold", 0) if _is_int(raw.get("gold", 0)) else 0,
        reputation=raw.get("reputation", 0)
        if _is_int(raw.get("reputation", 0))
        else 0,
        hp=raw.get("hp", 0) if _is_int(raw.get("hp", 0)) else 0,
        add_items=add_items,
        consume=consume,
        add_statuses=add_statuses,
        remove_statuses=remove_statuses,
    )


def _parse_requirements(
    raw: Any, prefix: str, errors: list[str], item_ids: set[str]
) -> Requirements:
    if raw is None:
        return Requirements()
    if not isinstance(raw, dict):
        errors.append(f"{prefix} must be an object")
        return Requirements()
    unknown = set(raw) - REQUIREMENT_KEYS
    if unknown:
        errors.append(f"{prefix} has unknown requirement keys: {sorted(unknown)}")
    items = _parse_count_map(raw.get("items"), f"{prefix}.items", errors, item_ids)
    gold_min = raw.get("gold_min", 0)
    reputation_min = raw.get("reputation_min", 0)
    if not _is_int(gold_min) or gold_min < 0:
        errors.append(f"{prefix}.gold_min must be a non-negative integer")
        gold_min = 0
    if not _is_int(reputation_min) or reputation_min < 0:
        errors.append(f"{prefix}.reputation_min must be a non-negative integer")
        reputation_min = 0
    return Requirements(items=items, gold_min=gold_min, reputation_min=reputation_min)


def _parse_items(raw: Any, errors: list[str]) -> dict[str, Item]:
    items: dict[str, Item] = {}
    if not isinstance(raw, dict) or not raw:
        errors.append("items must be a non-empty object")
        return items
    for item_id, data in raw.items():
        prefix = f"items.{item_id}"
        if not _non_empty_str(item_id) or not isinstance(data, dict):
            errors.append(f"{prefix} must be an object")
            continue
        for key in ("name", "description"):
            if not _non_empty_str(data.get(key)):
                errors.append(f"{prefix}.{key} must be a non-empty string")
        kind = data.get("kind")
        if kind not in ITEM_KINDS:
            errors.append(f"{prefix}.kind must be one of {sorted(ITEM_KINDS)}")
        value = data.get("value")
        if not _is_int(value) or value < 0:
            errors.append(f"{prefix}.value must be a non-negative integer")
            value = 0
        heal = data.get("heal", 0)
        if not _is_int(heal) or heal < 0:
            errors.append(f"{prefix}.heal must be a non-negative integer")
            heal = 0
        attack_bonus = data.get("attack_bonus", 0)
        if not _is_int(attack_bonus) or attack_bonus < 0:
            errors.append(f"{prefix}.attack_bonus must be a non-negative integer")
            attack_bonus = 0
        if kind == "consumable" and heal <= 0:
            errors.append(f"{prefix}.heal must be > 0 for consumable items")
        items[item_id] = Item(
            id=item_id,
            name=str(data.get("name", item_id)),
            description=str(data.get("description", "")),
            kind=str(kind or "stock"),
            value=value,
            heal=heal,
            attack_bonus=attack_bonus,
        )
    return items


def _parse_enemies(raw: Any, errors: list[str]) -> dict[str, Enemy]:
    enemies: dict[str, Enemy] = {}
    if not isinstance(raw, dict) or not raw:
        errors.append("enemies must be a non-empty object")
        return enemies
    for enemy_id, data in raw.items():
        prefix = f"enemies.{enemy_id}"
        if not _non_empty_str(enemy_id) or not isinstance(data, dict):
            errors.append(f"{prefix} must be an object")
            continue
        for key in ("name", "description"):
            if not _non_empty_str(data.get(key)):
                errors.append(f"{prefix}.{key} must be a non-empty string")
        hp = data.get("hp")
        attack = data.get("attack")
        defense = data.get("defense")
        gold_reward = data.get("gold_reward", 0)
        reputation_reward = data.get("reputation_reward", 0)
        if not _is_int(hp) or hp <= 0:
            errors.append(f"{prefix}.hp must be a positive integer")
            hp = 1
        if not _is_int(attack) or attack < 0:
            errors.append(f"{prefix}.attack must be a non-negative integer")
            attack = 0
        if not _is_int(defense) or defense < 0:
            errors.append(f"{prefix}.defense must be a non-negative integer")
            defense = 0
        if not _is_int(gold_reward) or gold_reward < 0:
            errors.append(f"{prefix}.gold_reward must be a non-negative integer")
            gold_reward = 0
        if not _is_int(reputation_reward) or reputation_reward < 0:
            errors.append(f"{prefix}.reputation_reward must be a non-negative integer")
            reputation_reward = 0
        enemies[enemy_id] = Enemy(
            id=enemy_id,
            name=str(data.get("name", enemy_id)),
            description=str(data.get("description", "")),
            hp=hp,
            attack=attack,
            defense=defense,
            gold_reward=gold_reward,
            reputation_reward=reputation_reward,
        )
    return enemies


def _parse_config(raw: Any, errors: list[str], item_ids: set[str]) -> GameConfig:
    defaults: dict[str, Any] = {
        "max_nights": 7,
        "events_per_night": 2,
        "starting_gold": 0,
        "debt": 1,
        "starting_hp": 10,
        "max_hp": 10,
        "player_attack": 1,
        "player_defense": 0,
        "rest_heal": 0,
        "starting_inventory": {},
        "legend_reputation": 12,
        "golden_margin": 80,
    }
    if not isinstance(raw, dict):
        errors.append("config must be an object")
        raw = {}
    missing = [key for key in REQUIRED_CONFIG_KEYS if key not in raw]
    if missing:
        errors.append(f"config missing keys: {missing}")
    values = {**defaults, **raw}
    counts = {}
    for key in (
        "max_nights",
        "events_per_night",
        "starting_gold",
        "debt",
        "starting_hp",
        "max_hp",
        "player_attack",
        "player_defense",
        "rest_heal",
        "legend_reputation",
        "golden_margin",
    ):
        value = values[key]
        if not _is_int(value) or value < 0:
            errors.append(f"config.{key} must be a non-negative integer")
            value = defaults[key]
        counts[key] = value
    if counts["max_nights"] < 1:
        errors.append("config.max_nights must be >= 1")
    if counts["events_per_night"] < 1:
        errors.append("config.events_per_night must be >= 1")
    if counts["debt"] < 1:
        errors.append("config.debt must be >= 1")
    if counts["max_hp"] < 1 or not (1 <= counts["starting_hp"] <= counts["max_hp"]):
        errors.append("config.starting_hp must be between 1 and config.max_hp")
    inventory = _parse_count_map(
        raw.get("starting_inventory", {}),
        "config.starting_inventory",
        errors,
        item_ids,
    )
    return GameConfig(
        max_nights=counts["max_nights"],
        events_per_night=counts["events_per_night"],
        starting_gold=counts["starting_gold"],
        debt=counts["debt"],
        starting_hp=counts["starting_hp"],
        max_hp=counts["max_hp"],
        player_attack=counts["player_attack"],
        player_defense=counts["player_defense"],
        rest_heal=counts["rest_heal"],
        starting_inventory=inventory,
        legend_reputation=counts["legend_reputation"],
        golden_margin=counts["golden_margin"],
    )


def _parse_statuses(raw: Any, errors: list[str]) -> dict[str, StatusEffect]:
    statuses: dict[str, StatusEffect] = {}
    if raw is None:
        return statuses
    if not isinstance(raw, dict):
        errors.append("statuses must be an object")
        return statuses
    for status_id, data in raw.items():
        prefix = f"statuses.{status_id}"
        if not _non_empty_str(status_id) or not isinstance(data, dict):
            errors.append(f"{prefix} must be an object")
            continue
        for key in ("name", "description"):
            if not _non_empty_str(data.get(key)):
                errors.append(f"{prefix}.{key} must be a non-empty string")
        kind = data.get("kind")
        if kind not in STATUS_KINDS:
            errors.append(f"{prefix}.kind must be one of {sorted(STATUS_KINDS)}")
        duration = data.get("duration")
        if not _is_int(duration) or duration < 1:
            errors.append(f"{prefix}.duration must be a positive integer")
            duration = 1
        attack_modifier = data.get("attack_modifier", 0)
        defense_modifier = data.get("defense_modifier", 0)
        if not _is_int(attack_modifier):
            errors.append(f"{prefix}.attack_modifier must be an integer")
            attack_modifier = 0
        if not _is_int(defense_modifier):
            errors.append(f"{prefix}.defense_modifier must be an integer")
            defense_modifier = 0
        if attack_modifier == 0 and defense_modifier == 0:
            errors.append(f"{prefix} must change attack_modifier or defense_modifier")
        statuses[status_id] = StatusEffect(
            id=status_id,
            name=str(data.get("name", status_id)),
            description=str(data.get("description", "")),
            kind=str(kind or "buff"),
            duration=duration,
            attack_modifier=attack_modifier,
            defense_modifier=defense_modifier,
        )
    return statuses


def _parse_endings(raw: Any, errors: list[str]) -> dict[str, Ending]:
    endings: dict[str, Ending] = {}
    if not isinstance(raw, dict) or not raw:
        errors.append("endings must be a non-empty object")
        return endings
    for ending_id, data in raw.items():
        prefix = f"endings.{ending_id}"
        if not _non_empty_str(ending_id) or not isinstance(data, dict):
            errors.append(f"{prefix} must be an object")
            continue
        for key in ("title", "text"):
            if not _non_empty_str(data.get(key)):
                errors.append(f"{prefix}.{key} must be a non-empty string")
        victory = data.get("victory")
        if not isinstance(victory, bool):
            errors.append(f"{prefix}.victory must be a boolean")
            victory = False
        endings[ending_id] = Ending(
            id=ending_id,
            title=str(data.get("title", ending_id)),
            text=str(data.get("text", "")),
            victory=victory,
        )
    for required_id in REQUIRED_ENDING_IDS:
        if required_id not in endings:
            errors.append(f"endings must define '{required_id}'")
    return endings


def _parse_achievements(
    raw: Any, errors: list[str], ending_ids: set[str]
) -> dict[str, Achievement]:
    achievements: dict[str, Achievement] = {}
    if raw is None:
        return achievements
    if not isinstance(raw, dict):
        errors.append("achievements must be an object")
        return achievements
    for achievement_id, data in raw.items():
        prefix = f"achievements.{achievement_id}"
        if not _non_empty_str(achievement_id) or not isinstance(data, dict):
            errors.append(f"{prefix} must be an object")
            continue
        for key in ("name", "description"):
            if not _non_empty_str(data.get(key)):
                errors.append(f"{prefix}.{key} must be a non-empty string")
        condition_raw = data.get("condition")
        if not isinstance(condition_raw, dict):
            errors.append(f"{prefix}.condition must be an object")
            continue
        unknown = set(condition_raw) - ACHIEVEMENT_CONDITION_KEYS
        if unknown:
            errors.append(f"{prefix}.condition has unknown keys: {sorted(unknown)}")
        condition_type = condition_raw.get("type")
        minimum: int | None = None
        value: str | None = None
        if condition_type in NUMERIC_ACHIEVEMENT_TYPES:
            min_raw = condition_raw.get("min")
            if not _is_int(min_raw) or min_raw < 1:
                errors.append(f"{prefix}.condition.min must be a positive integer")
            else:
                minimum = min_raw
            if "value" in condition_raw:
                errors.append(f"{prefix}.condition.value is not allowed for {condition_type}")
        elif condition_type == "victory":
            if "min" in condition_raw or "value" in condition_raw:
                errors.append(f"{prefix}.condition for victory takes no min or value")
        elif condition_type == "outcome":
            value_raw = condition_raw.get("value")
            if not isinstance(value_raw, str) or value_raw not in ending_ids:
                errors.append(
                    f"{prefix}.condition.value references unknown ending '{value_raw}'"
                )
            else:
                value = value_raw
            if "min" in condition_raw:
                errors.append(f"{prefix}.condition.min is not allowed for outcome")
        else:
            errors.append(f"{prefix}.condition.type is unknown: '{condition_type}'")
        achievements[achievement_id] = Achievement(
            id=achievement_id,
            name=str(data.get("name", achievement_id)),
            description=str(data.get("description", "")),
            condition=AchievementCondition(type=str(condition_type), min=minimum, value=value),
        )
    return achievements


def _parse_choices(
    raw: Any,
    prefix: str,
    errors: list[str],
    item_ids: set[str],
    enemy_ids: set[str],
    status_ids: set[str],
) -> tuple[Choice, ...]:
    if not isinstance(raw, list) or not raw:
        errors.append(f"{prefix}.choices must be a non-empty list")
        return ()
    choices: list[Choice] = []
    for index, data in enumerate(raw):
        choice_prefix = f"{prefix}.choices[{index}]"
        if not isinstance(data, dict):
            errors.append(f"{choice_prefix} must be an object")
            continue
        if not _non_empty_str(data.get("label")):
            errors.append(f"{choice_prefix}.label must be a non-empty string")
        if not _non_empty_str(data.get("result")):
            errors.append(f"{choice_prefix}.result must be a non-empty string")
        combat = data.get("combat")
        if combat is not None:
            if not isinstance(combat, str) or combat not in enemy_ids:
                errors.append(f"{choice_prefix}.combat references unknown enemy '{combat}'")
                combat = None
        effects = _parse_effects(
            data.get("effects"),
            f"{choice_prefix}.effects",
            errors,
            item_ids,
            status_ids,
        )
        requirements = _parse_requirements(
            data.get("requirements"), f"{choice_prefix}.requirements", errors, item_ids
        )
        choices.append(
            Choice(
                label=str(data.get("label", "")),
                result=str(data.get("result", "")),
                effects=effects,
                requirements=requirements,
                combat=combat,
            )
        )
    return tuple(choices)


def _parse_events(
    raw: Any,
    errors: list[str],
    item_ids: set[str],
    enemy_ids: set[str],
    status_ids: set[str],
    max_nights: int,
) -> tuple[Event, ...]:
    if not isinstance(raw, list) or not raw:
        errors.append("events must be a non-empty list")
        return ()
    events: list[Event] = []
    seen_ids: set[str] = set()
    for index, data in enumerate(raw):
        prefix = f"events[{index}]"
        if not isinstance(data, dict):
            errors.append(f"{prefix} must be an object")
            continue
        event_id = data.get("id")
        if not _non_empty_str(event_id):
            errors.append(f"{prefix}.id must be a non-empty string")
            event_id = f"event-{index}"
        elif event_id in seen_ids:
            errors.append(f"duplicate event id '{event_id}'")
        seen_ids.add(event_id)
        for key in ("title", "text"):
            if not _non_empty_str(data.get(key)):
                errors.append(f"{prefix}.{key} must be a non-empty string")
        weight = data.get("weight", 1)
        if not _is_int(weight) or weight <= 0:
            errors.append(f"{prefix}.weight must be a positive integer")
            weight = 1
        min_night = data.get("min_night", 1)
        max_night = data.get("max_night", max_nights)
        if not _is_int(min_night) or min_night < 1:
            errors.append(f"{prefix}.min_night must be a positive integer")
            min_night = 1
        if not _is_int(max_night) or max_night < 1:
            errors.append(f"{prefix}.max_night must be a positive integer")
            max_night = max_nights
        if min_night > max_night:
            errors.append(f"{prefix}.min_night must be <= max_night")
        choices = _parse_choices(
            data.get("choices"), prefix, errors, item_ids, enemy_ids, status_ids
        )
        if choices and not any(choice.requirements.is_empty() for choice in choices):
            errors.append(f"{prefix} must have at least one choice with no requirements")
        events.append(
            Event(
                id=event_id,
                title=str(data.get("title", "")),
                text=str(data.get("text", "")),
                weight=weight,
                min_night=min_night,
                max_night=max_night,
                choices=choices,
            )
        )
    return tuple(events)


def parse_content(payload: Any) -> GameContent:
    """Validate a raw JSON payload and return typed content, collecting all errors."""
    errors: list[str] = []
    if not isinstance(payload, dict):
        raise ContentError("content root must be an object")

    meta = payload.get("meta")
    if not isinstance(meta, dict):
        errors.append("meta must be an object")
        meta = {}
    title = meta.get("title")
    version = meta.get("version", 1)
    if not _non_empty_str(title):
        errors.append("meta.title must be a non-empty string")
        title = "Tavern Ledger"
    if not _is_int(version) or version < 1:
        errors.append("meta.version must be a positive integer")
        version = 1

    items = _parse_items(payload.get("items"), errors)
    enemies = _parse_enemies(payload.get("enemies"), errors)
    statuses = _parse_statuses(payload.get("statuses"), errors)
    endings = _parse_endings(payload.get("endings"), errors)
    achievements = _parse_achievements(payload.get("achievements"), errors, set(endings))
    item_ids = set(items)
    enemy_ids = set(enemies)
    status_ids = set(statuses)
    config = _parse_config(payload.get("config"), errors, item_ids)
    events = _parse_events(
        payload.get("events"), errors, item_ids, enemy_ids, status_ids, config.max_nights
    )

    required_encounters = config.max_nights * config.events_per_night
    if len(events) < required_encounters:
        errors.append(
            f"need at least {required_encounters} events for a {config.max_nights}-night "
            f"game ({len(events)} found)"
        )

    if errors:
        raise ContentError("\n".join(f"- {error}" for error in errors))
    return GameContent(
        title=str(title),
        version=version,
        config=config,
        items=items,
        enemies=enemies,
        events=events,
        statuses=statuses,
        endings=endings,
        achievements=achievements,
    )
