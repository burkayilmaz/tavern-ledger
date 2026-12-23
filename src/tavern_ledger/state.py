"""Serializable game state dataclasses."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

PHASES = frozenset({"event", "combat", "victory", "defeat"})


class StateError(ValueError):
    """Raised when a saved game payload is malformed or inconsistent."""


def _as_int(value: Any, name: str, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise StateError(f"{name} must be an integer")
    if value < minimum:
        raise StateError(f"{name} must be >= {minimum}")
    return value


def _as_str(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value:
        raise StateError(f"{name} must be a non-empty string")
    return value


@dataclass
class PlayerState:
    hp: int
    max_hp: int
    gold: int
    reputation: int
    attack: int
    defense: int
    inventory: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "hp": self.hp,
            "max_hp": self.max_hp,
            "gold": self.gold,
            "reputation": self.reputation,
            "attack": self.attack,
            "defense": self.defense,
            "inventory": dict(self.inventory),
        }

    @classmethod
    def from_dict(cls, data: Any) -> PlayerState:
        if not isinstance(data, dict):
            raise StateError("player must be an object")
        max_hp = _as_int(data.get("max_hp"), "player.max_hp", 1)
        hp = _as_int(data.get("hp"), "player.hp", 0)
        if hp > max_hp:
            raise StateError("player.hp cannot exceed player.max_hp")
        raw_inventory = data.get("inventory")
        if not isinstance(raw_inventory, dict):
            raise StateError("player.inventory must be an object")
        inventory: dict[str, int] = {}
        for item_id, count in raw_inventory.items():
            if not isinstance(item_id, str) or not item_id:
                raise StateError("player.inventory keys must be non-empty strings")
            amount = _as_int(count, f"player.inventory.{item_id}", 0)
            if amount > 0:
                inventory[item_id] = amount
        return cls(
            hp=hp,
            max_hp=max_hp,
            gold=_as_int(data.get("gold"), "player.gold", 0),
            reputation=_as_int(data.get("reputation"), "player.reputation", 0),
            attack=_as_int(data.get("attack"), "player.attack", 0),
            defense=_as_int(data.get("defense"), "player.defense", 0),
            inventory=inventory,
        )


@dataclass
class CombatState:
    enemy_id: str
    enemy_hp: int
    choice_index: int
    guarding: bool = False
    turn: int = 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "enemy_id": self.enemy_id,
            "enemy_hp": self.enemy_hp,
            "choice_index": self.choice_index,
            "guarding": self.guarding,
            "turn": self.turn,
        }

    @classmethod
    def from_dict(cls, data: Any) -> CombatState:
        if not isinstance(data, dict):
            raise StateError("combat must be an object")
        guarding = data.get("guarding")
        if not isinstance(guarding, bool):
            raise StateError("combat.guarding must be a boolean")
        return cls(
            enemy_id=_as_str(data.get("enemy_id"), "combat.enemy_id"),
            enemy_hp=_as_int(data.get("enemy_hp"), "combat.enemy_hp", 0),
            choice_index=_as_int(data.get("choice_index"), "combat.choice_index", 0),
            guarding=guarding,
            turn=_as_int(data.get("turn"), "combat.turn", 1),
        )


@dataclass
class GameStats:
    combats_won: int = 0
    combats_fled: int = 0
    items_used: int = 0
    encounters_resolved: int = 0
    max_gold: int = 0

    def to_dict(self) -> dict[str, int]:
        return {
            "combats_won": self.combats_won,
            "combats_fled": self.combats_fled,
            "items_used": self.items_used,
            "encounters_resolved": self.encounters_resolved,
            "max_gold": self.max_gold,
        }

    @classmethod
    def from_dict(cls, data: Any) -> GameStats:
        if data is None:
            return cls()
        if not isinstance(data, dict):
            raise StateError("stats must be an object")
        return cls(
            combats_won=_as_int(data.get("combats_won", 0), "stats.combats_won", 0),
            combats_fled=_as_int(data.get("combats_fled", 0), "stats.combats_fled", 0),
            items_used=_as_int(data.get("items_used", 0), "stats.items_used", 0),
            encounters_resolved=_as_int(
                data.get("encounters_resolved", 0), "stats.encounters_resolved", 0
            ),
            max_gold=_as_int(data.get("max_gold", 0), "stats.max_gold", 0),
        )


@dataclass
class GameState:
    seed: int
    night: int
    encounter_index: int
    phase: str
    outcome: str | None
    player: PlayerState
    current_event_id: str | None
    combat: CombatState | None
    statuses: dict[str, int] = field(default_factory=dict)
    stats: GameStats = field(default_factory=GameStats)
    achievements: list[str] = field(default_factory=list)
    used_events: list[str] = field(default_factory=list)
    messages: list[str] = field(default_factory=list)

    def is_over(self) -> bool:
        return self.phase in ("victory", "defeat")

    def to_dict(self) -> dict[str, Any]:
        return {
            "seed": self.seed,
            "night": self.night,
            "encounter_index": self.encounter_index,
            "phase": self.phase,
            "outcome": self.outcome,
            "player": self.player.to_dict(),
            "current_event_id": self.current_event_id,
            "combat": self.combat.to_dict() if self.combat else None,
            "statuses": dict(self.statuses),
            "stats": self.stats.to_dict(),
            "achievements": list(self.achievements),
            "used_events": list(self.used_events),
            "messages": list(self.messages),
        }

    @classmethod
    def from_dict(cls, data: Any) -> GameState:
        if not isinstance(data, dict):
            raise StateError("state must be an object")
        phase = data.get("phase")
        if phase not in PHASES:
            raise StateError(f"phase must be one of {sorted(PHASES)}")
        seed = data.get("seed")
        if isinstance(seed, bool) or not isinstance(seed, int):
            raise StateError("seed must be an integer")
        outcome = data.get("outcome")
        if outcome is not None and not isinstance(outcome, str):
            raise StateError("outcome must be a string or null")
        current_event_id = data.get("current_event_id")
        if current_event_id is not None and (
            not isinstance(current_event_id, str) or not current_event_id
        ):
            raise StateError("current_event_id must be a non-empty string or null")
        used_events = data.get("used_events")
        if not isinstance(used_events, list) or not all(
            isinstance(event_id, str) and event_id for event_id in used_events
        ):
            raise StateError("used_events must be a list of strings")
        messages = data.get("messages")
        if not isinstance(messages, list) or not all(isinstance(m, str) for m in messages):
            raise StateError("messages must be a list of strings")
        raw_statuses = data.get("statuses", {})
        if not isinstance(raw_statuses, dict):
            raise StateError("statuses must be an object")
        statuses: dict[str, int] = {}
        for status_id, remaining in raw_statuses.items():
            if not isinstance(status_id, str) or not status_id:
                raise StateError("statuses keys must be non-empty strings")
            statuses[status_id] = _as_int(remaining, f"statuses.{status_id}", 1)
        raw_achievements = data.get("achievements", [])
        if not isinstance(raw_achievements, list) or not all(
            isinstance(achievement, str) and achievement for achievement in raw_achievements
        ):
            raise StateError("achievements must be a list of strings")
        if len(set(raw_achievements)) != len(raw_achievements):
            raise StateError("achievements must not contain duplicates")
        combat_data = data.get("combat")
        combat = CombatState.from_dict(combat_data) if combat_data is not None else None
        if phase == "combat" and combat is None:
            raise StateError("combat phase requires combat state")
        if phase != "combat" and combat is not None:
            raise StateError("combat state is only valid during combat")
        if phase == "event" and current_event_id is None:
            raise StateError("event phase requires current_event_id")
        if phase in ("victory", "defeat") and outcome is None:
            raise StateError(f"{phase} phase requires an outcome")
        return cls(
            seed=seed,
            night=_as_int(data.get("night"), "night", 1),
            encounter_index=_as_int(data.get("encounter_index"), "encounter_index", 0),
            phase=phase,
            outcome=outcome,
            player=PlayerState.from_dict(data.get("player")),
            current_event_id=current_event_id,
            combat=combat,
            statuses=statuses,
            stats=GameStats.from_dict(data.get("stats")),
            achievements=list(raw_achievements),
            used_events=used_events,
            messages=messages,
        )
