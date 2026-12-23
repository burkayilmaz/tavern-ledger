"""Deterministic Tavern Ledger game engine: event deck, effects, night loop and combat."""

from __future__ import annotations

import random
from typing import Any

from tavern_ledger.models import (
    Choice,
    Effects,
    Enemy,
    Event,
    GameConfig,
    GameContent,
    Requirements,
)
from tavern_ledger.state import CombatState, GameState, GameStats, PlayerState, StateError

MAX_STORED_MESSAGES = 40


class ActionError(RuntimeError):
    """Raised when the player attempts an action that is not allowed right now."""


def resolve_victory_outcome(content: GameContent, gold: int, reputation: int) -> str:
    """Pick the victory ending id from final gold and reputation."""
    config = content.config
    if (
        "tavern_legend" in content.endings
        and reputation >= config.legend_reputation
    ):
        return "tavern_legend"
    if "golden_taproom" in content.endings and gold >= config.debt + config.golden_margin:
        return "golden_taproom"
    return "debt_paid"


def calculate_score(state: GameState, config: GameConfig) -> int:
    """Deterministic run score used by the local leaderboard."""
    score = state.player.gold + 25 * state.player.reputation + 25 * state.stats.combats_won
    if state.phase == "victory":
        score += 500 + 100 * max(0, config.max_nights - state.night)
    return score


def compute_player_damage(
    player_attack: int,
    weapon_bonus: int,
    enemy_defense: int,
    roll: int,
) -> int:
    """Damage dealt by a player attack (roll is 0 or 1)."""
    return max(1, player_attack + weapon_bonus - enemy_defense + roll)


def compute_enemy_damage(
    enemy_attack: int,
    player_defense: int,
    guarding: bool,
    roll: int,
) -> int:
    """Damage dealt by an enemy; guarding halves it (rounded up)."""
    damage = max(0, enemy_attack - player_defense + roll)
    if guarding and damage > 0:
        damage = (damage + 1) // 2
    return damage


class TavernGame:
    """Mutable game session backed by immutable content and serializable state."""

    def __init__(self, content: GameContent, state: GameState, rng: random.Random) -> None:
        self.content = content
        self.state = state
        self._rng = rng

    # ------------------------------------------------------------------ constructors
    @classmethod
    def new(cls, content: GameContent, seed: int = 42) -> TavernGame:
        if isinstance(seed, bool) or not isinstance(seed, int):
            raise ValueError("seed must be an integer")
        config = content.config
        player = PlayerState(
            hp=config.starting_hp,
            max_hp=config.max_hp,
            gold=config.starting_gold,
            reputation=0,
            attack=config.player_attack,
            defense=config.player_defense,
            inventory=dict(config.starting_inventory),
        )
        state = GameState(
            seed=seed,
            night=1,
            encounter_index=0,
            phase="event",
            outcome=None,
            player=player,
            current_event_id=None,
            combat=None,
            statuses={},
            stats=GameStats(max_gold=config.starting_gold),
            achievements=[],
            used_events=[],
            messages=[],
        )
        game = cls(content, state, random.Random(seed))
        game._draw_event()
        game._log(
            f"{content.title}: you have {config.max_nights} nights to pay off "
            f"{config.debt} gold."
        )
        return game

    @classmethod
    def from_save_dict(cls, content: GameContent, payload: Any) -> TavernGame:
        if not isinstance(payload, dict):
            raise StateError("save payload must be an object")
        state = GameState.from_dict(payload.get("state"))
        rng_state = _decode_rng_state(payload.get("rng_state"))
        rng = random.Random()
        try:
            rng.setstate(rng_state)
        except (TypeError, ValueError) as exc:
            raise StateError(f"invalid rng_state: {exc}") from exc

        # Validate references against the current content pack.
        for event_id in state.used_events:
            if event_id not in {event.id for event in content.events}:
                raise StateError(f"used_events references unknown event '{event_id}'")
        if state.current_event_id is not None:
            if state.current_event_id not in {event.id for event in content.events}:
                raise StateError(
                    f"current_event_id references unknown event '{state.current_event_id}'"
                )
        if state.combat is not None:
            enemy_id = state.combat.enemy_id
            if enemy_id not in content.enemies:
                raise StateError(f"combat references unknown enemy '{enemy_id}'")
            if state.current_event_id is None:
                raise StateError("combat state requires current_event_id")
            event = content.event_by_id(state.current_event_id)
            if state.combat.choice_index >= len(event.choices):
                raise StateError("combat.choice_index out of range for current event")
        for item_id in state.player.inventory:
            if item_id not in content.items:
                raise StateError(f"inventory references unknown item '{item_id}'")
        for status_id in state.statuses:
            if status_id not in content.statuses:
                raise StateError(f"statuses reference unknown status '{status_id}'")
        for achievement_id in state.achievements:
            if achievement_id not in content.achievements:
                raise StateError(
                    f"achievements reference unknown achievement '{achievement_id}'"
                )
        if state.outcome is not None and state.outcome not in content.endings:
            raise StateError(f"outcome references unknown ending '{state.outcome}'")
        return cls(content, state, rng)

    def to_save_dict(self) -> dict[str, Any]:
        return {
            "state": self.state.to_dict(),
            "rng_state": _encode_rng_state(self._rng.getstate()),
        }

    # ------------------------------------------------------------------ helpers
    @property
    def config(self):
        return self.content.config

    @property
    def event(self) -> Event | None:
        if self.state.current_event_id is None:
            return None
        return self.content.event_by_id(self.state.current_event_id)

    @property
    def enemy(self) -> Enemy | None:
        if self.state.combat is None:
            return None
        return self.content.enemies[self.state.combat.enemy_id]

    def _log(self, message: str) -> None:
        self.state.messages.append(message)
        if len(self.state.messages) > MAX_STORED_MESSAGES:
            del self.state.messages[: -MAX_STORED_MESSAGES]

    def _emit(self, messages: list[str], text: str) -> None:
        messages.append(text)
        self._log(text)

    def _draw_event(self) -> None:
        eligible = [
            event
            for event in self.content.events
            if event.min_night <= self.state.night <= event.max_night
        ]
        unused = [event for event in eligible if event.id not in self.state.used_events]
        if not unused:
            self.state.used_events = []
            unused = eligible
        if not unused:
            raise ActionError(f"No events available for night {self.state.night}")
        chosen = self._rng.choices(unused, weights=[e.weight for e in unused], k=1)[0]
        self.state.current_event_id = chosen.id
        self.state.used_events.append(chosen.id)
        self.state.combat = None
        self.state.phase = "event"

    def _weapon_bonus(self) -> int:
        bonus = 0
        for item_id in self.state.player.inventory:
            item = self.content.items.get(item_id)
            if item is not None:
                bonus = max(bonus, item.attack_bonus)
        return bonus

    def active_statuses(self) -> list[tuple[str, int]]:
        """Return (status_id, remaining encounters) sorted by status id."""
        return sorted(self.state.statuses.items())

    def _status_modifiers(self) -> tuple[int, int]:
        attack_delta = 0
        defense_delta = 0
        for status_id in self.state.statuses:
            status = self.content.statuses.get(status_id)
            if status is not None:
                attack_delta += status.attack_modifier
                defense_delta += status.defense_modifier
        return attack_delta, defense_delta

    def effective_attack(self) -> int:
        attack_delta, _ = self._status_modifiers()
        return max(0, self.state.player.attack + self._weapon_bonus() + attack_delta)

    def effective_defense(self) -> int:
        _, defense_delta = self._status_modifiers()
        return max(0, self.state.player.defense + defense_delta)

    # ------------------------------------------------------------------ requirements / effects
    def check_requirements(self, requirements: Requirements) -> tuple[bool, str]:
        reasons: list[str] = []
        for item_id, needed in requirements.items.items():
            have = self.state.player.inventory.get(item_id, 0)
            if have < needed:
                name = self.content.items[item_id].name
                reasons.append(f"{needed}x {name} (you have {have})")
        if self.state.player.gold < requirements.gold_min:
            reasons.append(f"{requirements.gold_min} gold (you have {self.state.player.gold})")
        if self.state.player.reputation < requirements.reputation_min:
            reasons.append(
                f"{requirements.reputation_min} reputation "
                f"(you have {self.state.player.reputation})"
            )
        if reasons:
            return False, "Requires " + ", ".join(reasons)
        return True, ""

    def available_choices(self) -> list[tuple[Choice, bool, str]]:
        if self.state.phase != "event":
            raise ActionError("Choices are only available during an event")
        event = self.event
        if event is None:
            raise ActionError("No current event")
        result = []
        for choice in event.choices:
            ok, reason = self.check_requirements(choice.requirements)
            result.append((choice, ok, reason))
        return result

    def _apply_effects(self, effects: Effects, messages: list[str]) -> set[str]:
        """Apply effects and return status ids that were freshly applied this encounter."""
        player = self.state.player
        parts: list[str] = []
        fresh_statuses: set[str] = set()
        if effects.gold:
            before = player.gold
            player.gold = max(0, player.gold + effects.gold)
            delta = player.gold - before
            if delta:
                parts.append(f"Gold {'+' if delta >= 0 else ''}{delta}")
            self.state.stats.max_gold = max(self.state.stats.max_gold, player.gold)
        if effects.reputation:
            before = player.reputation
            player.reputation = max(0, player.reputation + effects.reputation)
            delta = player.reputation - before
            if delta:
                parts.append(f"Reputation {'+' if delta >= 0 else ''}{delta}")
        if effects.hp:
            before = player.hp
            player.hp = max(0, min(player.max_hp, player.hp + effects.hp))
            delta = player.hp - before
            if delta:
                parts.append(f"HP {'+' if delta >= 0 else ''}{delta}")
        for item_id, count in effects.add_items.items():
            player.inventory[item_id] = player.inventory.get(item_id, 0) + count
            parts.append(f"+{count} {self.content.items[item_id].name}")
        for item_id, count in effects.consume.items():
            have = player.inventory.get(item_id, 0)
            used = min(have, count)
            if used:
                remaining = have - used
                if remaining > 0:
                    player.inventory[item_id] = remaining
                else:
                    player.inventory.pop(item_id, None)
                parts.append(f"-{used} {self.content.items[item_id].name}")
        for status_id in effects.add_statuses:
            status = self.content.statuses[status_id]
            self.state.statuses[status_id] = status.duration
            fresh_statuses.add(status_id)
            parts.append(f"+{status.name} ({status.duration})")
        for status_id in effects.remove_statuses:
            if status_id in self.state.statuses:
                self.state.statuses.pop(status_id)
                status = self.content.statuses.get(status_id)
                if status is not None:
                    parts.append(f"-{status.name}")
        if parts:
            self._emit(messages, "Effects: " + ", ".join(parts))
        return fresh_statuses

    # ------------------------------------------------------------------ event actions
    def choose(self, choice_index: int) -> list[str]:
        if self.state.phase != "event":
            raise ActionError("You can only choose during an event")
        event = self.event
        if event is None:
            raise ActionError("No current event")
        if isinstance(choice_index, bool) or not isinstance(choice_index, int):
            raise ActionError("Choice index must be an integer")
        if not 0 <= choice_index < len(event.choices):
            raise ActionError(f"Choice must be between 1 and {len(event.choices)}")
        choice = event.choices[choice_index]
        ok, reason = self.check_requirements(choice.requirements)
        if not ok:
            raise ActionError(reason)

        messages: list[str] = []
        if choice.combat is not None:
            enemy = self.content.enemies[choice.combat]
            self.state.combat = CombatState(
                enemy_id=enemy.id,
                enemy_hp=enemy.hp,
                choice_index=choice_index,
                guarding=False,
                turn=1,
            )
            self.state.phase = "combat"
            self._emit(messages, f"{enemy.name} steps forward. Prepare for a fight!")
            return self._finish_action(messages)

        self._emit(messages, choice.result)
        fresh_statuses = self._apply_effects(choice.effects, messages)
        if self.state.player.hp <= 0:
            self._set_defeat(messages, "defeated")
        else:
            self._advance_encounter(messages, fresh_statuses)
        return self._finish_action(messages)

    def _tick_statuses(self, messages: list[str], fresh_statuses: set[str]) -> None:
        for status_id in sorted(self.state.statuses):
            if status_id in fresh_statuses:
                continue
            remaining = self.state.statuses[status_id] - 1
            if remaining <= 0:
                self.state.statuses.pop(status_id)
                status = self.content.statuses.get(status_id)
                if status is not None:
                    self._emit(messages, f"{status.name} fades.")
            else:
                self.state.statuses[status_id] = remaining

    def _advance_encounter(
        self, messages: list[str], fresh_statuses: set[str] | None = None
    ) -> None:
        if self.state.is_over():
            return
        cfg = self.config
        self.state.stats.encounters_resolved += 1
        if self.state.player.gold >= cfg.debt:
            self.state.phase = "victory"
            outcome = resolve_victory_outcome(
                self.content, self.state.player.gold, self.state.player.reputation
            )
            self.state.outcome = outcome
            ending = self.content.endings.get(outcome)
            ending_title = ending.title if ending is not None else "The Deed Is Yours"
            self.state.combat = None
            self.state.current_event_id = None
            self._emit(
                messages,
                f"You count out {cfg.debt} gold and pay off the deed. {ending_title}!",
            )
            return

        self._tick_statuses(messages, fresh_statuses or set())
        self.state.encounter_index += 1
        if self.state.encounter_index >= cfg.events_per_night:
            if self.state.night >= cfg.max_nights:
                self.state.phase = "defeat"
                self.state.outcome = "debt_unpaid"
                self.state.combat = None
                self.state.current_event_id = None
                shortfall = cfg.debt - self.state.player.gold
                self._emit(
                    messages,
                    f"Dawn breaks on Night {self.state.night}. You are {shortfall} gold "
                    "short, and the landlord takes the deed.",
                )
                return
            self.state.night += 1
            self.state.encounter_index = 0
            player = self.state.player
            before = player.hp
            player.hp = min(player.max_hp, player.hp + cfg.rest_heal)
            healed = player.hp - before
            text = f"Night {self.state.night} begins."
            if healed > 0:
                text += f" You rest and recover {healed} HP."
            self._emit(messages, text)
        self._draw_event()

    def _set_defeat(self, messages: list[str], outcome: str) -> None:
        self.state.phase = "defeat"
        self.state.outcome = outcome
        self.state.combat = None
        self.state.current_event_id = None
        self._emit(
            messages,
            "The room spins and everything goes dark. Your tavern story ends here.",
        )

    def _achievement_met(self, achievement_id: str) -> bool:
        achievement = self.content.achievements[achievement_id]
        condition = achievement.condition
        stats = self.state.stats
        if condition.type == "combats_won":
            return stats.combats_won >= (condition.min or 0)
        if condition.type == "combats_fled":
            return stats.combats_fled >= (condition.min or 0)
        if condition.type == "items_used":
            return stats.items_used >= (condition.min or 0)
        if condition.type == "reputation":
            return self.state.player.reputation >= (condition.min or 0)
        if condition.type == "max_gold":
            return stats.max_gold >= (condition.min or 0)
        if condition.type == "encounters_resolved":
            return stats.encounters_resolved >= (condition.min or 0)
        if condition.type == "victory":
            return self.state.phase == "victory"
        if condition.type == "outcome":
            return self.state.outcome == condition.value
        return False

    def _check_achievements(self, messages: list[str]) -> list[str]:
        unlocked = set(self.state.achievements)
        newly_unlocked: list[str] = []
        for achievement_id, achievement in self.content.achievements.items():
            if achievement_id in unlocked:
                continue
            if self._achievement_met(achievement_id):
                self.state.achievements.append(achievement_id)
                unlocked.add(achievement_id)
                newly_unlocked.append(achievement_id)
                self._emit(messages, f"Achievement unlocked: {achievement.name}!")
        return newly_unlocked

    def _finish_action(self, messages: list[str]) -> list[str]:
        self._check_achievements(messages)
        return messages

    # ------------------------------------------------------------------ combat actions
    def _require_combat(self) -> tuple[CombatState, Enemy]:
        if self.state.phase != "combat" or self.state.combat is None:
            raise ActionError("You are not in combat")
        combat = self.state.combat
        enemy = self.content.enemies[combat.enemy_id]
        return combat, enemy

    def attack(self) -> list[str]:
        combat, enemy = self._require_combat()
        messages: list[str] = []
        roll = self._rng.randint(0, 1)
        damage = compute_player_damage(
            self.effective_attack(), 0, enemy.defense, roll
        )
        combat.enemy_hp = max(0, combat.enemy_hp - damage)
        self._emit(messages, f"You strike {enemy.name} for {damage} damage.")
        if combat.enemy_hp <= 0:
            self._win_combat(messages)
        else:
            self._enemy_turn(messages, combat, enemy)
        return self._finish_action(messages)

    def defend(self) -> list[str]:
        combat, enemy = self._require_combat()
        messages: list[str] = []
        combat.guarding = True
        self._emit(messages, "You raise your guard behind the bar.")
        self._enemy_turn(messages, combat, enemy)
        return self._finish_action(messages)

    def use_item(self, item_id: str) -> list[str]:
        combat, enemy = self._require_combat()
        item = self.content.items.get(item_id)
        if item is None:
            raise ActionError(f"Unknown item '{item_id}'")
        if self.state.player.inventory.get(item_id, 0) <= 0:
            raise ActionError(f"You have no {item.name}")
        if item.heal <= 0:
            raise ActionError(f"{item.name} cannot be used in a fight")
        messages: list[str] = []
        before_count = self.state.player.inventory[item_id]
        if before_count <= 1:
            self.state.player.inventory.pop(item_id, None)
        else:
            self.state.player.inventory[item_id] = before_count - 1
        before_hp = self.state.player.hp
        self.state.player.hp = min(self.state.player.max_hp, self.state.player.hp + item.heal)
        healed = self.state.player.hp - before_hp
        self.state.stats.items_used += 1
        self._emit(messages, f"You use {item.name} and recover {healed} HP.")
        self._enemy_turn(messages, combat, enemy)
        return self._finish_action(messages)

    def flee(self) -> list[str]:
        combat, enemy = self._require_combat()
        messages: list[str] = []
        before = self.state.player.reputation
        self.state.player.reputation = max(0, self.state.player.reputation - 1)
        lost = before - self.state.player.reputation
        self.state.stats.combats_fled += 1
        suffix = f" Reputation -{lost}." if lost else " Reputation unchanged."
        self._emit(
            messages,
            f"You slip away from {enemy.name}. The regulars notice.{suffix}",
        )
        self.state.combat = None
        self.state.phase = "event"
        self._advance_encounter(messages, set())
        return self._finish_action(messages)

    def _enemy_turn(self, messages: list[str], combat: CombatState, enemy: Enemy) -> None:
        roll = self._rng.randint(0, 1)
        damage = compute_enemy_damage(
            enemy.attack, self.effective_defense(), combat.guarding, roll
        )
        combat.guarding = False
        self.state.player.hp = max(0, self.state.player.hp - damage)
        if damage > 0:
            self._emit(messages, f"{enemy.name} hits you for {damage} damage.")
        else:
            self._emit(messages, f"{enemy.name} swings and misses.")
        combat.turn += 1
        if self.state.player.hp <= 0:
            self._set_defeat(messages, "defeated")

    def _win_combat(self, messages: list[str]) -> None:
        combat = self.state.combat
        if combat is None:  # pragma: no cover - guarded by callers
            return
        enemy = self.content.enemies[combat.enemy_id]
        event = self.event
        if event is None:  # pragma: no cover - guarded by callers
            return
        choice = event.choices[combat.choice_index]
        self.state.combat = None
        self.state.phase = "event"
        self.state.stats.combats_won += 1
        self._emit(messages, f"{enemy.name} yields! You win the brawl.")
        self._emit(messages, choice.result)
        combined = Effects(
            gold=choice.effects.gold + enemy.gold_reward,
            reputation=choice.effects.reputation + enemy.reputation_reward,
            hp=choice.effects.hp,
            add_items=dict(choice.effects.add_items),
            consume=dict(choice.effects.consume),
            add_statuses=choice.effects.add_statuses,
            remove_statuses=choice.effects.remove_statuses,
        )
        fresh_statuses = self._apply_effects(combined, messages)
        if self.state.player.hp <= 0:
            self._set_defeat(messages, "defeated")
        else:
            self._advance_encounter(messages, fresh_statuses)


def _encode_rng_state(state: tuple[Any, ...]) -> list[Any]:
    version, internal, gauss = state
    return [version, list(internal), gauss]


def _decode_rng_state(raw: Any) -> tuple[Any, ...]:
    if not isinstance(raw, list) or len(raw) != 3:
        raise StateError("rng_state must be a list of [version, internal_state, gauss]")
    version, internal, gauss = raw
    if not isinstance(version, int) or not isinstance(internal, list):
        raise StateError("rng_state has an invalid shape")
    if not all(isinstance(value, int) for value in internal):
        raise StateError("rng_state internal values must be integers")
    if gauss is not None and not isinstance(gauss, (int, float)):
        raise StateError("rng_state gauss value must be numeric or null")
    return (version, tuple(internal), gauss)
