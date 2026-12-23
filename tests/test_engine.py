from __future__ import annotations

import json

import pytest

from tavern_ledger.content import load_bundled_content
from tavern_ledger.engine import (
    ActionError,
    TavernGame,
    calculate_score,
    compute_enemy_damage,
    compute_player_damage,
    resolve_victory_outcome,
)
from tavern_ledger.state import GameStats, StateError

CONTENT = load_bundled_content()


def force_event(game: TavernGame, event_id: str) -> None:
    assert event_id in {event.id for event in CONTENT.events}
    game.state.current_event_id = event_id
    game.state.phase = "event"
    game.state.combat = None


def new_game(seed: int = 42) -> TavernGame:
    return TavernGame.new(CONTENT, seed=seed)


def test_new_game_initial_state() -> None:
    game = new_game(seed=42)

    assert game.state.night == 1
    assert game.state.encounter_index == 0
    assert game.state.phase == "event"
    assert game.state.outcome is None
    assert game.state.combat is None
    assert game.state.player.hp == 32
    assert game.state.player.max_hp == 32
    assert game.state.player.gold == 40
    assert game.state.player.reputation == 0
    assert game.state.player.attack == 6
    assert game.state.player.defense == 1
    assert game.state.player.inventory == {
        "ale": 4,
        "stew": 3,
        "mulled_wine": 1,
        "bandage": 2,
        "herbs": 1,
    }
    assert game.state.statuses == {}
    assert game.state.achievements == []
    assert game.state.stats == GameStats(max_gold=40)
    assert game.event is not None
    assert game.state.current_event_id in {event.id for event in CONTENT.events}
    assert game.state.current_event_id in game.state.used_events
    assert any("pay off 220 gold" in message for message in game.state.messages)


def test_new_game_rejects_non_integer_seed() -> None:
    with pytest.raises(ValueError, match="seed"):
        TavernGame.new(CONTENT, seed=True)  # type: ignore[arg-type]


def test_same_seed_is_deterministic() -> None:
    first = new_game(seed=42)
    second = new_game(seed=42)

    assert first.state.to_dict() == second.state.to_dict()
    assert first.to_save_dict() == second.to_save_dict()

    first_messages = first.choose(2)
    second_messages = second.choose(2)
    assert first_messages == second_messages
    assert first.state.to_dict() == second.state.to_dict()


def test_choice_requirements_are_enforced() -> None:
    game = new_game()
    force_event(game, "thirsty_traveler")
    game.state.player.inventory = {}

    statuses = game.available_choices()
    assert [available for _, available, _ in statuses] == [False, False, True]
    assert "House Ale" in statuses[0][2]
    assert "Hearth Stew" in statuses[1][2]
    assert statuses[2][2] == ""

    with pytest.raises(ActionError, match="Requires"):
        game.choose(0)
    assert game.state.encounter_index == 0

    game.state.player.inventory = {"ale": 1}
    statuses = game.available_choices()
    assert statuses[0][1] is True and statuses[0][2] == ""

    messages = game.choose(0)
    assert game.state.player.gold == 52
    assert game.state.player.reputation == 1
    assert "ale" not in game.state.player.inventory
    assert game.state.encounter_index == 1
    assert any("House Ale" in message for message in messages)
    assert game.state.current_event_id is not None


def test_negative_effects_clamp_gold_reputation_and_hp() -> None:
    game = new_game()
    force_event(game, "rowdy_mercenary")
    game.state.player.gold = 5
    game.state.player.reputation = 0
    game.state.player.inventory = {}

    messages = game.choose(2)  # ignore him: -8 gold, -1 reputation

    assert game.state.player.gold == 0
    assert game.state.player.reputation == 0
    assert any("Gold -5" in message for message in messages)
    assert all("Reputation +0" not in message for message in messages)


def test_hp_effects_clamp_to_bounds_and_items_are_added_and_consumed() -> None:
    game = new_game()
    force_event(game, "wandering_healer")
    game.state.player.hp = 25
    game.state.player.gold = 20
    messages = game.choose(0)  # pay 10 gold, heal 12 HP
    assert game.state.player.gold == 10
    assert game.state.player.hp == 32
    assert any("HP +7" in message for message in messages)

    force_event(game, "old_regular")
    game.state.player.inventory = {"ale": 1}
    game.choose(0)
    assert game.state.player.inventory.get("bandage") == 1
    assert "ale" not in game.state.player.inventory


def test_using_item_heals_but_does_not_exceed_max_hp() -> None:
    game = new_game()
    force_event(game, "wandering_healer")
    game.state.player.gold = 100
    game.state.player.hp = 30
    game.choose(0)
    assert game.state.player.hp == 32
    assert game.state.player.gold == 90


def test_night_progression_rests_and_caps_at_max_hp() -> None:
    game = new_game(seed=7)
    force_event(game, "quiet_evening")
    game.state.player.gold = 0
    game.state.player.hp = 20
    game.choose(2)  # count coins: +3 gold, resolves first encounter
    assert game.state.night == 1
    assert game.state.encounter_index == 1

    force_event(game, "quiet_evening")
    messages = game.choose(2)
    assert game.state.night == 2
    assert game.state.encounter_index == 0
    assert game.state.player.hp == 23
    assert any("Night 2 begins" in message for message in messages)
    assert any("recover 3 HP" in message for message in messages)

    # Rest heal never exceeds max_hp
    force_event(game, "quiet_evening")
    game.state.encounter_index = 1
    game.state.player.hp = 31
    messages = game.choose(2)
    assert game.state.night == 3
    assert game.state.player.hp == 32
    assert any("recover 1 HP" in message for message in messages)


def test_early_victory_when_debt_can_be_paid() -> None:
    game = new_game()
    game.state.player.gold = CONTENT.config.debt - 5
    game.state.player.inventory = {"ale": 1}
    force_event(game, "old_regular")

    messages = game.choose(0)  # +6 gold -> reaches debt

    assert game.state.phase == "victory"
    assert game.state.outcome == "debt_paid"
    assert game.state.is_over()
    assert game.state.combat is None
    assert game.state.current_event_id is None
    assert any("pay off the deed" in message for message in messages)


def test_defeat_on_final_night_when_debt_is_unpaid() -> None:
    game = new_game()
    game.state.night = CONTENT.config.max_nights
    game.state.encounter_index = CONTENT.config.events_per_night - 1
    game.state.player.gold = 0
    force_event(game, "quiet_evening")

    messages = game.choose(2)  # +3 gold, not enough for debt

    assert game.state.phase == "defeat"
    assert game.state.outcome == "debt_unpaid"
    assert game.state.is_over()
    assert game.state.current_event_id is None
    assert any("landlord takes the deed" in message for message in messages)
    assert any("217 gold short" in message for message in messages)


def test_damage_formulas() -> None:
    assert compute_player_damage(6, 0, 0, 0) == 6
    assert compute_player_damage(6, 1, 1, 1) == 7
    assert compute_player_damage(6, 0, 10, 0) == 1  # minimum damage is 1

    assert compute_enemy_damage(6, 1, False, 0) == 5
    assert compute_enemy_damage(6, 1, True, 0) == 3  # (5+1)//2
    assert compute_enemy_damage(4, 1, True, 1) == 2  # ceil(4/2)
    assert compute_enemy_damage(1, 5, False, 1) == 0  # cannot go negative


def test_combat_trigger_attack_victory_and_rewards() -> None:
    game = new_game(seed=5)
    force_event(game, "rowdy_mercenary")
    start_gold = game.state.player.gold
    game.state.player.reputation = 0

    messages = game.choose(0)
    assert game.state.phase == "combat"
    assert game.state.combat is not None
    assert game.state.combat.enemy_id == "rowdy_patron"
    assert game.state.combat.enemy_hp == 14
    assert any("Prepare for a fight" in message for message in messages)

    seen_messages: list[str] = []
    for _ in range(20):
        if game.state.phase != "combat":
            break
        seen_messages.extend(game.attack())

    assert game.state.phase == "event"
    assert game.state.combat is None
    assert game.state.player.gold == start_gold + 18
    assert game.state.player.reputation == 2  # +1 enemy reward, +1 choice effect
    assert game.state.encounter_index == 1
    assert any("yields" in message for message in seen_messages)
    assert any("strike" in message for message in seen_messages)


def test_defend_halves_damage_and_resets_guard() -> None:
    game = new_game(seed=11)
    force_event(game, "rowdy_mercenary")
    game.choose(0)
    start_hp = game.state.player.hp

    messages = game.defend()

    # Rowdy Patron: attack 4, player defense 1 => raw 3-4; guarded ceil half => 2
    assert game.state.player.hp == start_hp - 2
    assert game.state.combat is not None
    assert game.state.combat.guarding is False
    assert any("raise your guard" in message for message in messages)


def test_use_item_in_combat_heals_consumes_and_triggers_enemy_turn() -> None:
    game = new_game(seed=3)
    force_event(game, "rowdy_mercenary")
    game.choose(0)
    game.state.player.hp = 10
    game.state.player.inventory = {"bandage": 1, "ale": 1}

    messages = game.use_item("bandage")

    # Heals 8 -> 18, then enemy hits for 3-4 -> 14-15
    assert 14 <= game.state.player.hp <= 15
    assert "bandage" not in game.state.player.inventory  # last one consumed
    assert any("recover 8 HP" in message for message in messages)

    with pytest.raises(ActionError, match="cannot be used in a fight"):
        game.use_item("ale")
    with pytest.raises(ActionError, match="You have no"):
        game.use_item("bandage")
    with pytest.raises(ActionError, match="Unknown item"):
        game.use_item("mystery_meat")


def test_flee_costs_reputation_and_advances_encounter() -> None:
    game = new_game()
    force_event(game, "rowdy_mercenary")
    game.choose(0)
    game.state.player.reputation = 2

    messages = game.flee()

    assert game.state.phase == "event"
    assert game.state.combat is None
    assert game.state.player.reputation == 1
    assert game.state.encounter_index == 1
    assert any("slip away" in message for message in messages)

    # Fleeing at zero reputation reports unchanged, not -0
    force_event(game, "rowdy_mercenary")
    game.state.player.reputation = 0
    game.choose(0)
    messages = game.flee()
    assert any("Reputation unchanged" in message for message in messages)


def test_combat_defeat_ends_the_game() -> None:
    game = new_game(seed=5)
    force_event(game, "rowdy_mercenary")
    game.choose(0)
    game.state.player.hp = 1

    messages = game.attack()

    assert game.state.phase == "defeat"
    assert game.state.outcome == "defeated"
    assert game.state.combat is None
    assert game.state.current_event_id is None
    assert any("goes dark" in message for message in messages)


def test_weapon_bonus_increases_damage() -> None:
    game = new_game(seed=5)
    force_event(game, "rowdy_mercenary")
    game.choose(0)
    game.state.player.inventory = {"oak_cudgel": 1}
    assert game._weapon_bonus() == 2
    plunder = game.state.player.inventory
    plunder["iron_skillet"] = 1
    assert game._weapon_bonus() == 2  # best weapon, not stacked


def test_action_errors_for_wrong_phase_and_bad_index() -> None:
    game = new_game()
    with pytest.raises(ActionError, match="between 1 and"):
        game.choose(99)
    with pytest.raises(ActionError, match="not in combat"):
        game.attack()
    with pytest.raises(ActionError, match="not in combat"):
        game.defend()
    with pytest.raises(ActionError, match="not in combat"):
        game.flee()
    with pytest.raises(ActionError, match="not in combat"):
        game.use_item("bandage")

    force_event(game, "rowdy_mercenary")
    game.choose(0)
    with pytest.raises(ActionError, match="Choices are only available"):
        game.available_choices()
    with pytest.raises(ActionError, match="only choose during an event"):
        game.choose(0)


def test_save_dict_roundtrip_restores_rng_and_combat() -> None:
    game = new_game(seed=9)
    force_event(game, "rowdy_mercenary")
    game.choose(0)
    game.attack()  # consume some RNG before saving

    payload = json.loads(json.dumps(game.to_save_dict()))
    restored = TavernGame.from_save_dict(CONTENT, payload)

    assert restored.state.to_dict() == game.state.to_dict()

    original_messages = game.attack()
    restored_messages = restored.attack()
    assert original_messages == restored_messages
    assert restored.state.to_dict() == game.state.to_dict()


def test_status_applied_by_event_lasts_two_encounters() -> None:
    game = new_game()
    force_event(game, "traveling_bard")

    messages = game.choose(2)  # quiet tune grants Inspired (2)
    assert game.state.statuses == {"inspired": 2}
    assert any("+Inspired (2)" in message for message in messages)

    force_event(game, "quiet_evening")
    messages = game.choose(2)  # resolve next encounter -> Inspired ticks to 1
    assert game.state.statuses == {"inspired": 1}
    assert all("fades" not in message for message in messages)

    force_event(game, "quiet_evening")
    messages = game.choose(2)  # third encounter -> expires
    assert game.state.statuses == {}
    assert any("Inspired fades." in message for message in messages)


def test_reapplying_status_refreshes_duration_and_skips_first_tick() -> None:
    game = new_game()
    game.state.statuses = {"inspired": 1}
    force_event(game, "traveling_bard")

    game.choose(2)

    assert game.state.statuses == {"inspired": 2}


def test_status_modifiers_affect_effective_attack_and_defense() -> None:
    game = new_game()
    assert (game.effective_attack(), game.effective_defense()) == (6, 1)

    game.state.statuses = {"inspired": 2, "steady": 2}
    assert (game.effective_attack(), game.effective_defense()) == (8, 3)

    game.state.statuses = {"tipsy": 1, "bruised": 1}
    assert (game.effective_attack(), game.effective_defense()) == (7, 0)

    game.state.statuses = {"inspired": 2}
    game.state.player.inventory["oak_cudgel"] = 1
    assert (game.effective_attack(), game.effective_defense()) == (10, 1)


def test_inspired_status_boosts_combat_damage_deterministically() -> None:
    normal = new_game(seed=5)
    inspired = new_game(seed=5)
    for game in (normal, inspired):
        force_event(game, "rowdy_mercenary")
        game.choose(0)
    inspired.state.statuses["inspired"] = 2

    inspired.attack()
    normal.attack()

    assert inspired.state.combat is not None and normal.state.combat is not None
    assert inspired.state.combat.enemy_hp == normal.state.combat.enemy_hp - 2


def test_combat_uses_effective_defense_from_statuses() -> None:
    game = new_game(seed=11)
    force_event(game, "rowdy_mercenary")
    game.choose(0)
    game.state.statuses["steady"] = 2
    start_hp = game.state.player.hp

    messages = game.defend()

    # Rowdy Patron ATK 4 vs effective DEF 3 (1 base + 2 steady) -> raw 1-2,
    # guarded ceil-half -> 1 damage either way.
    assert game.state.player.hp == start_hp - 1
    assert any("hits you for 1 damage" in message for message in messages)


def test_remove_statuses_via_healer_and_remaining_status_ticks() -> None:
    game = new_game()
    force_event(game, "wandering_healer")
    game.state.player.gold = 50
    game.state.statuses = {"bruised": 2, "tipsy": 2, "steady": 2}

    messages = game.choose(0)  # pay 10 gold: removes bruised & tipsy, steady ticks

    assert game.state.statuses == {"steady": 1}
    assert any("-Bruised" in message for message in messages)
    assert any("-Tipsy" in message for message in messages)
    assert game.state.player.gold == 40


def test_fleeing_ticks_active_statuses() -> None:
    game = new_game()
    force_event(game, "rowdy_mercenary")
    game.choose(0)
    game.state.statuses = {"steady": 1}

    messages = game.flee()

    assert game.state.statuses == {}
    assert any("Steady fades." in message for message in messages)


def test_statuses_roundtrip_and_unknown_status_is_rejected() -> None:
    game = new_game(seed=9)
    game.state.statuses = {"inspired": 2, "tipsy": 1}
    payload = json.loads(json.dumps(game.to_save_dict()))

    restored = TavernGame.from_save_dict(CONTENT, payload)
    assert restored.state.statuses == {"inspired": 2, "tipsy": 1}
    assert restored.state.to_dict() == game.state.to_dict()

    payload["state"]["statuses"] = {"cursed": 2}
    with pytest.raises(StateError, match="unknown status 'cursed'"):
        TavernGame.from_save_dict(CONTENT, payload)


def test_legacy_payload_without_statuses_defaults_to_empty() -> None:
    game = new_game(seed=1)
    payload = game.to_save_dict()
    payload["state"].pop("statuses")

    restored = TavernGame.from_save_dict(CONTENT, payload)

    assert restored.state.statuses == {}
    assert restored.state.to_dict() == game.state.to_dict()


def test_victory_endings_depend_on_reputation_and_gold() -> None:
    assert resolve_victory_outcome(CONTENT, gold=220, reputation=0) == "debt_paid"
    assert resolve_victory_outcome(CONTENT, gold=220, reputation=12) == "tavern_legend"
    assert resolve_victory_outcome(CONTENT, gold=300, reputation=0) == "golden_taproom"
    # High reputation takes priority when both endings qualify
    assert resolve_victory_outcome(CONTENT, gold=500, reputation=12) == "tavern_legend"


def test_frostfair_pack_uses_its_own_ending_thresholds() -> None:
    frostfair = load_bundled_content("frostfair")
    # Frost Fair: debt 140, legend_reputation 19, golden_margin 10 (threshold 150)
    assert resolve_victory_outcome(frostfair, gold=141, reputation=10) == "debt_paid"
    assert resolve_victory_outcome(frostfair, gold=150, reputation=18) == "golden_taproom"
    assert resolve_victory_outcome(frostfair, gold=150, reputation=19) == "tavern_legend"
    assert resolve_victory_outcome(frostfair, gold=140, reputation=19) == "tavern_legend"


def test_legend_ending_unlocks_achievements() -> None:
    game = new_game()
    game.state.player.gold = CONTENT.config.debt - 5
    game.state.player.reputation = 12
    game.state.player.inventory = {"ale": 1}
    force_event(game, "old_regular")

    messages = game.choose(0)  # +6 gold, +2 reputation -> 221 gold, 14 rep

    assert game.state.phase == "victory"
    assert game.state.outcome == "tavern_legend"
    assert any("Legend of the Lane" in message for message in messages)
    assert set(game.state.achievements) >= {
        "crowd_favorite",
        "deep_pockets",
        "freeholder",
        "legend_of_the_lane",
    }
    assert any("Achievement unlocked: Legend of the Lane!" in m for m in messages)


def test_golden_taproom_ending_unlocks_golden_age() -> None:
    game = new_game()
    game.state.player.gold = CONTENT.config.debt + 74  # +6 -> debt + 80
    game.state.player.reputation = 0
    game.state.player.inventory = {"ale": 1}
    force_event(game, "old_regular")

    messages = game.choose(0)

    assert game.state.phase == "victory"
    assert game.state.outcome == "golden_taproom"
    assert any("The Golden Taproom" in message for message in messages)
    assert "golden_age" in game.state.achievements
    assert "freeholder" in game.state.achievements
    assert "legend_of_the_lane" not in game.state.achievements


def test_stats_track_encounters_gold_and_achievements() -> None:
    game = new_game()
    force_event(game, "old_regular")
    game.state.player.inventory = {"ale": 1}
    game.choose(0)  # +6 gold, +2 reputation

    assert game.state.stats.encounters_resolved == 1
    assert game.state.stats.max_gold == 46
    assert "deep_pockets" not in game.state.achievements

    game.state.player.reputation = 9
    force_event(game, "thirsty_traveler")
    messages = game.choose(2)  # +1 reputation -> 10, unlocks Crowd Favorite
    assert "crowd_favorite" in game.state.achievements
    assert any("Achievement unlocked: Crowd Favorite!" in m for m in messages)

    game.state.stats.encounters_resolved = 4
    force_event(game, "quiet_evening")
    messages = game.choose(2)  # 5th resolved encounter
    assert game.state.stats.encounters_resolved == 5
    assert "seasoned_keeper" in game.state.achievements


def test_combat_achievements_unlock_only_once() -> None:
    game = new_game(seed=5)
    force_event(game, "rowdy_mercenary")
    game.choose(0)
    first_battle_messages: list[str] = []
    for _ in range(20):
        if game.state.phase != "combat":
            break
        first_battle_messages.extend(game.attack())

    assert game.state.stats.combats_won == 1
    assert "first_brawl" in game.state.achievements
    assert sum(
        "Achievement unlocked: Bouncer!" in message for message in first_battle_messages
    ) == 1

    force_event(game, "rowdy_mercenary")
    game.choose(0)
    second_battle_messages: list[str] = []
    for _ in range(20):
        if game.state.phase != "combat":
            break
        second_battle_messages.extend(game.attack())

    assert game.state.stats.combats_won == 2
    assert game.state.achievements.count("first_brawl") == 1
    assert all(
        "Achievement unlocked: Bouncer!" not in message
        for message in second_battle_messages
    )


def test_flee_and_item_achievements() -> None:
    game = new_game(seed=3)
    force_event(game, "rowdy_mercenary")
    game.choose(0)
    messages = game.flee()
    assert game.state.stats.combats_fled == 1
    assert "discretion" in game.state.achievements
    assert any("Achievement unlocked: Discretion Is Valor!" in m for m in messages)

    game = new_game(seed=3)
    force_event(game, "rowdy_mercenary")
    game.choose(0)
    game.state.player.hp = 5
    game.state.player.inventory = {"bandage": 3}
    for _ in range(3):
        messages = game.use_item("bandage")
    assert game.state.stats.items_used == 3
    assert "bandage" not in game.state.player.inventory
    assert "field_medic" in game.state.achievements
    assert any("Achievement unlocked: Field Medic!" in m for m in messages)


def test_calculate_score_victory_and_defeat() -> None:
    game = new_game()
    game.state.stats = GameStats(
        combats_won=1, combats_fled=0, items_used=0, encounters_resolved=10, max_gold=300
    )
    game.state.phase = "victory"
    game.state.outcome = "debt_paid"
    game.state.night = 6
    game.state.player.gold = CONTENT.config.debt + 1
    game.state.player.reputation = 2
    # 221 + 25*2 + 25*1 + 500 + 100*(7-6)
    assert calculate_score(game.state, CONTENT.config) == 896

    game.state.phase = "defeat"
    game.state.outcome = "debt_unpaid"
    game.state.player.gold = 100
    game.state.player.reputation = 4
    game.state.stats.combats_won = 2
    # 100 + 25*4 + 25*2
    assert calculate_score(game.state, CONTENT.config) == 250


def test_stats_and_achievements_roundtrip_and_defaults() -> None:
    game = new_game(seed=9)
    game.state.stats = GameStats(
        combats_won=2,
        combats_fled=1,
        items_used=3,
        encounters_resolved=6,
        max_gold=180,
    )
    game.state.achievements = ["first_brawl", "field_medic"]
    payload = json.loads(json.dumps(game.to_save_dict()))

    restored = TavernGame.from_save_dict(CONTENT, payload)
    assert restored.state.stats == game.state.stats
    assert restored.state.achievements == ["first_brawl", "field_medic"]
    assert restored.state.to_dict() == game.state.to_dict()

    legacy = game.to_save_dict()
    legacy["state"].pop("stats")
    legacy["state"].pop("achievements")
    restored_legacy = TavernGame.from_save_dict(CONTENT, legacy)
    assert restored_legacy.state.stats == GameStats()
    assert restored_legacy.state.achievements == []


def test_from_save_dict_rejects_unknown_achievement_and_ending() -> None:
    payload = new_game(seed=1).to_save_dict()
    payload["state"]["achievements"] = ["not_a_real_achievement"]
    with pytest.raises(StateError, match="unknown achievement"):
        TavernGame.from_save_dict(CONTENT, payload)

    payload = new_game(seed=1).to_save_dict()
    payload["state"]["phase"] = "victory"
    payload["state"]["outcome"] = "mystery_ending"
    payload["state"]["combat"] = None
    with pytest.raises(StateError, match="unknown ending 'mystery_ending'"):
        TavernGame.from_save_dict(CONTENT, payload)

    payload = new_game(seed=1).to_save_dict()
    payload["state"]["achievements"] = ["first_brawl", "first_brawl"]
    with pytest.raises(StateError, match="must not contain duplicates"):
        TavernGame.from_save_dict(CONTENT, payload)


def test_from_save_dict_rejects_corrupt_payloads() -> None:
    with pytest.raises(StateError, match="save payload"):
        TavernGame.from_save_dict(CONTENT, [])

    payload = new_game(seed=1).to_save_dict()
    payload["state"]["current_event_id"] = "missing_event"
    with pytest.raises(StateError, match="unknown event"):
        TavernGame.from_save_dict(CONTENT, payload)

    payload = new_game(seed=1).to_save_dict()
    payload["rng_state"] = ["bad"]
    with pytest.raises(StateError, match="rng_state"):
        TavernGame.from_save_dict(CONTENT, payload)

    payload = new_game(seed=1).to_save_dict()
    payload["state"]["player"]["inventory"] = {"mystery_meat": 1}
    with pytest.raises(StateError, match="unknown item"):
        TavernGame.from_save_dict(CONTENT, payload)

    payload = new_game(seed=1).to_save_dict()
    payload["state"]["phase"] = "combat"
    payload["state"]["combat"] = None
    with pytest.raises(StateError, match="combat phase requires"):
        TavernGame.from_save_dict(CONTENT, payload)

    payload = new_game(seed=1).to_save_dict()
    payload["state"]["combat"] = {
        "enemy_id": "rowdy_patron",
        "enemy_hp": 10,
        "choice_index": 0,
        "guarding": False,
        "turn": 1,
    }
    with pytest.raises(StateError, match="only valid during combat"):
        TavernGame.from_save_dict(CONTENT, payload)

    payload = new_game(seed=1).to_save_dict()
    payload["state"]["phase"] = "victory"
    payload["state"]["outcome"] = None
    with pytest.raises(StateError, match="requires an outcome"):
        TavernGame.from_save_dict(CONTENT, payload)
