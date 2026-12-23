from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

import pytest

from tavern_ledger.content import (
    ContentError,
    bundled_pack_names,
    load_bundled_content,
    load_content,
    parse_content,
)


def bundled_raw() -> dict:
    return json.loads(
        Path("src/tavern_ledger/data/content.json").read_text(encoding="utf-8")
    )


def test_bundled_content_loads_and_is_well_formed() -> None:
    content = load_bundled_content()

    assert content.title == "Tavern Ledger"
    assert content.version == 3
    assert content.config.max_nights == 7
    assert content.config.events_per_night == 2
    assert len(content.events) == 16
    assert len(content.items) == 8
    assert len(content.enemies) == 3
    assert len(content.statuses) == 4
    assert len(content.endings) == 5
    assert len(content.achievements) == 9
    assert {e.id for e in content.events} >= {
        "rowdy_mercenary",
        "cellar_noises",
        "rival_trouble",
    }
    assert content.event_by_id("rowdy_mercenary").choices[0].combat == "rowdy_patron"
    assert content.items["bandage"].heal == 8
    assert content.enemies["rival_enforcer"].gold_reward == 35


def test_frostfair_pack_loads_and_validates() -> None:
    assert bundled_pack_names() == ("classic", "frostfair")

    content = load_bundled_content("frostfair")

    assert content.title == "Tavern Ledger: The Frost Fair"
    assert content.version == 3
    assert content.config.max_nights == 5
    assert content.config.events_per_night == 2
    assert content.config.debt == 140
    assert content.config.legend_reputation == 19
    assert content.config.golden_margin == 10
    assert len(content.events) == 12
    assert len(content.items) == 7
    assert len(content.enemies) == 2
    assert len(content.statuses) == 3
    assert len(content.endings) == 5
    assert len(content.achievements) == 6
    assert content.endings["tavern_legend"].title == "Hero of the Frost Fair"
    assert "snow_goblin" in content.enemies
    assert "ice_thug" in content.enemies
    assert "cocoa" in content.items
    assert "lantern_keeper" in content.achievements
    assert content.config.starting_inventory == {
        "mulled_wine": 2,
        "stew": 2,
        "cocoa": 2,
        "firewood": 2,
        "bandage": 1,
    }


def test_unknown_bundled_pack_is_rejected() -> None:
    with pytest.raises(
        ContentError, match="Unknown bundled pack 'mystery'. Available packs: classic, frostfair"
    ):
        load_bundled_content("mystery")


def test_config_threshold_overrides_are_validated() -> None:
    raw = bundled_raw()
    raw["config"]["legend_reputation"] = 20
    raw["config"]["golden_margin"] = 45
    content = parse_content(raw)
    assert content.config.legend_reputation == 20
    assert content.config.golden_margin == 45

    raw = bundled_raw()
    raw["config"]["legend_reputation"] = -1
    raw["config"]["golden_margin"] = "gold"
    with pytest.raises(ContentError) as exc_info:
        parse_content(raw)
    message = str(exc_info.value)
    assert "config.legend_reputation must be a non-negative integer" in message
    assert "config.golden_margin must be a non-negative integer" in message


def test_status_effects_load_from_bundled_content() -> None:
    content = load_bundled_content()

    assert set(content.statuses) == {"inspired", "steady", "tipsy", "bruised"}
    tipsy = content.statuses["tipsy"]
    assert (tipsy.kind, tipsy.duration) == ("mixed", 2)
    assert (tipsy.attack_modifier, tipsy.defense_modifier) == (1, -1)
    assert content.statuses["inspired"].attack_modifier == 2
    assert content.statuses["steady"].defense_modifier == 2
    assert content.statuses["bruised"].defense_modifier == -1

    bard = content.event_by_id("traveling_bard")
    assert bard.choices[2].effects.add_statuses == ("inspired",)
    festival = content.event_by_id("festival_night")
    assert festival.choices[1].effects.add_statuses == ("tipsy",)
    healer = content.event_by_id("wandering_healer")
    assert healer.choices[0].effects.remove_statuses == ("bruised", "tipsy")


def test_endings_and_achievements_load_from_bundled_content() -> None:
    content = load_bundled_content()

    assert set(content.endings) == {
        "debt_paid",
        "tavern_legend",
        "golden_taproom",
        "debt_unpaid",
        "defeated",
    }
    assert content.endings["tavern_legend"].victory is True
    assert content.endings["tavern_legend"].title == "Legend of the Lane"
    assert content.endings["defeated"].victory is False
    assert content.endings["debt_unpaid"].victory is False

    assert set(content.achievements) == {
        "first_brawl",
        "discretion",
        "field_medic",
        "crowd_favorite",
        "deep_pockets",
        "seasoned_keeper",
        "freeholder",
        "legend_of_the_lane",
        "golden_age",
    }
    assert content.achievements["crowd_favorite"].condition.type == "reputation"
    assert content.achievements["crowd_favorite"].condition.min == 10
    assert content.achievements["golden_age"].condition.value == "golden_taproom"
    assert content.achievements["freeholder"].condition.min is None


def test_parse_content_validates_endings_and_achievements() -> None:
    raw = bundled_raw()
    raw["endings"]["tavern_legend"]["title"] = ""
    raw["endings"]["golden_taproom"]["victory"] = "yes"
    del raw["endings"]["defeated"]
    raw["achievements"]["first_brawl"]["condition"] = {"type": "wins", "min": 1}
    raw["achievements"]["discretion"]["condition"] = {"type": "combats_fled", "min": 0}
    raw["achievements"]["field_medic"]["condition"] = {
        "type": "items_used",
        "min": 3,
        "value": "nope",
    }
    raw["achievements"]["legend_of_the_lane"]["condition"] = {
        "type": "outcome",
        "value": "missing_ending",
    }
    raw["achievements"]["freeholder"]["condition"] = {"type": "victory", "min": 1}

    with pytest.raises(ContentError) as exc_info:
        parse_content(raw)

    message = str(exc_info.value)
    assert "endings.tavern_legend.title must be a non-empty string" in message
    assert "endings.golden_taproom.victory must be a boolean" in message
    assert "endings must define 'defeated'" in message
    assert "achievements.first_brawl.condition.type is unknown: 'wins'" in message
    assert "achievements.discretion.condition.min must be a positive integer" in message
    assert "achievements.field_medic.condition.value is not allowed" in message
    assert "references unknown ending 'missing_ending'" in message
    assert "condition for victory takes no min or value" in message


def test_achievements_section_is_optional() -> None:
    raw = bundled_raw()
    raw.pop("achievements")

    content = parse_content(raw)

    assert content.achievements == {}


def test_parse_content_validates_status_definitions_and_references() -> None:
    raw = bundled_raw()
    raw["statuses"]["inspired"]["duration"] = 0
    raw["statuses"]["steady"]["kind"] = "mystical"
    raw["statuses"]["tipsy"]["attack_modifier"] = 0
    raw["statuses"]["tipsy"]["defense_modifier"] = 0
    raw["events"][0]["choices"][2]["effects"]["add_statuses"] = ["unknown_status"]

    with pytest.raises(ContentError) as exc_info:
        parse_content(raw)

    message = str(exc_info.value)
    assert "statuses.inspired.duration must be a positive integer" in message
    assert "statuses.steady.kind must be one of" in message
    assert "statuses.tipsy must change attack_modifier or defense_modifier" in message
    assert "references unknown status 'unknown_status'" in message


def test_parse_content_rejects_duplicate_or_conflicting_status_effects() -> None:
    raw = bundled_raw()
    effects = raw["events"][0]["choices"][2]["effects"]
    effects["add_statuses"] = ["inspired", "inspired"]
    with pytest.raises(ContentError, match="duplicate status 'inspired'"):
        parse_content(raw)

    raw = bundled_raw()
    effects = raw["events"][0]["choices"][2]["effects"]
    effects["add_statuses"] = ["inspired"]
    effects["remove_statuses"] = ["inspired"]
    with pytest.raises(ContentError, match="cannot both add and remove statuses"):
        parse_content(raw)


def test_content_without_statuses_still_parses_if_effects_do_not_use_them() -> None:
    raw = bundled_raw()
    raw.pop("statuses")
    for event in raw["events"]:
        for choice in event["choices"]:
            effects = choice.get("effects", {})
            effects.pop("add_statuses", None)
            effects.pop("remove_statuses", None)

    content = parse_content(raw)

    assert content.statuses == {}
    assert all(
        not choice.effects.add_statuses and not choice.effects.remove_statuses
        for event in content.events
        for choice in event.choices
    )


def test_parse_content_reports_all_errors_for_invalid_content() -> None:
    raw = bundled_raw()
    raw["items"]["mulled_wine"]["heal"] = 0
    raw["events"][0]["choices"][0]["requirements"]["items"]["unknown_item"] = 1
    raw["events"][0]["choices"][1]["effects"]["unknown_effect"] = 5
    raw["events"][0]["choices"][2]["combat"] = "missing_enemy"
    raw["events"][1]["id"] = raw["events"][0]["id"]

    with pytest.raises(ContentError) as exc_info:
        parse_content(raw)

    message = str(exc_info.value)
    assert "mulled_wine.heal must be > 0" in message
    assert "references unknown item 'unknown_item'" in message
    assert "unknown effect keys" in message
    assert "references unknown enemy 'missing_enemy'" in message
    assert "duplicate event id" in message


def test_parse_content_rejects_unknown_item_in_starting_inventory_and_effects() -> None:
    raw = bundled_raw()
    raw["config"]["starting_inventory"]["mystery_meat"] = 2
    raw["events"][0]["choices"][0]["effects"].setdefault("add_items", {})[
        "mystery_meat"
    ] = 1

    with pytest.raises(ContentError) as exc_info:
        parse_content(raw)

    message = str(exc_info.value)
    assert "config.starting_inventory references unknown item 'mystery_meat'" in message
    assert "effects.add_items references unknown item 'mystery_meat'" in message


def test_parse_content_requires_enough_events_for_the_game_length() -> None:
    raw = bundled_raw()
    raw["events"] = raw["events"][:5]

    with pytest.raises(ContentError, match="need at least 14 events"):
        parse_content(raw)


def test_parse_content_requires_an_unconditional_choice_per_event() -> None:
    raw = bundled_raw()
    event = next(item for item in raw["events"] if item["id"] == "thirsty_traveler")
    for choice in event["choices"]:
        choice["requirements"] = {"gold_min": 1}

    with pytest.raises(ContentError, match="at least one choice with no requirements"):
        parse_content(raw)


def test_parse_content_validates_config_and_event_fields() -> None:
    raw = bundled_raw()
    raw["config"]["starting_hp"] = 999
    raw["events"][0]["weight"] = 0
    raw["events"][0]["min_night"] = 5
    raw["events"][0]["max_night"] = 2
    raw["events"][0]["choices"] = []

    with pytest.raises(ContentError) as exc_info:
        parse_content(raw)

    message = str(exc_info.value)
    assert "starting_hp must be between 1 and" in message
    assert "weight must be a positive integer" in message
    assert "min_night must be <= max_night" in message
    assert "choices must be a non-empty list" in message


def test_parse_content_accepts_defaults_and_optional_fields() -> None:
    raw = bundled_raw()
    # max_night defaults to max_nights; min_night defaults to 1; effects/requirements optional
    for event in raw["events"]:
        event.pop("max_night", None)
        event.pop("min_night", None)
    raw["events"][0]["choices"][2].pop("effects", None)
    raw["events"][0]["choices"][2].pop("requirements", None)

    content = parse_content(raw)

    event = content.event_by_id("thirsty_traveler")
    assert event.min_night == 1
    assert event.max_night == 7
    assert event.choices[2].effects.is_empty()
    assert event.choices[2].requirements.is_empty()


def test_load_content_handles_duplicate_keys_and_missing_files(tmp_path: Path) -> None:
    duplicate = tmp_path / "duplicate.json"
    duplicate.write_text('{"meta": {"title": "A", "title": "B"}}', encoding="utf-8")
    with pytest.raises(ContentError, match="Duplicate JSON key: title"):
        load_content(duplicate)

    with pytest.raises(ContentError, match="Could not read content file"):
        load_content(tmp_path / "missing.json")

    malformed = tmp_path / "malformed.json"
    malformed.write_text("{not json", encoding="utf-8")
    with pytest.raises(ContentError, match="Invalid content JSON"):
        load_content(malformed)


def test_parse_content_rejects_non_object_root() -> None:
    with pytest.raises(ContentError, match="root must be an object"):
        parse_content(["not", "an", "object"])


def test_content_is_not_mutated_by_loading_raw_copy() -> None:
    raw = bundled_raw()
    snapshot = deepcopy(raw)
    parse_content(raw)
    assert raw == snapshot
