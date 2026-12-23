"""Typed content models for Tavern Ledger (loaded from JSON)."""

from __future__ import annotations

from dataclasses import dataclass, field

ITEM_KINDS = frozenset({"stock", "consumable", "weapon", "treasure"})
STATUS_KINDS = frozenset({"buff", "debuff", "mixed"})


@dataclass(frozen=True)
class Item:
    id: str
    name: str
    description: str
    kind: str
    value: int
    heal: int = 0
    attack_bonus: int = 0


@dataclass(frozen=True)
class Enemy:
    id: str
    name: str
    description: str
    hp: int
    attack: int
    defense: int
    gold_reward: int = 0
    reputation_reward: int = 0


@dataclass(frozen=True)
class StatusEffect:
    id: str
    name: str
    description: str
    kind: str
    duration: int
    attack_modifier: int = 0
    defense_modifier: int = 0


@dataclass(frozen=True)
class Ending:
    id: str
    title: str
    text: str
    victory: bool


@dataclass(frozen=True)
class AchievementCondition:
    type: str
    min: int | None = None
    value: str | None = None


@dataclass(frozen=True)
class Achievement:
    id: str
    name: str
    description: str
    condition: AchievementCondition


@dataclass(frozen=True)
class Effects:
    gold: int = 0
    reputation: int = 0
    hp: int = 0
    add_items: dict[str, int] = field(default_factory=dict)
    consume: dict[str, int] = field(default_factory=dict)
    add_statuses: tuple[str, ...] = ()
    remove_statuses: tuple[str, ...] = ()

    def is_empty(self) -> bool:
        return not (
            self.gold
            or self.reputation
            or self.hp
            or self.add_items
            or self.consume
            or self.add_statuses
            or self.remove_statuses
        )


@dataclass(frozen=True)
class Requirements:
    items: dict[str, int] = field(default_factory=dict)
    gold_min: int = 0
    reputation_min: int = 0

    def is_empty(self) -> bool:
        return not (self.items or self.gold_min or self.reputation_min)


@dataclass(frozen=True)
class Choice:
    label: str
    result: str
    effects: Effects = field(default_factory=Effects)
    requirements: Requirements = field(default_factory=Requirements)
    combat: str | None = None


@dataclass(frozen=True)
class Event:
    id: str
    title: str
    text: str
    weight: int
    min_night: int
    max_night: int
    choices: tuple[Choice, ...]


@dataclass(frozen=True)
class GameConfig:
    max_nights: int
    events_per_night: int
    starting_gold: int
    debt: int
    starting_hp: int
    max_hp: int
    player_attack: int
    player_defense: int
    rest_heal: int
    starting_inventory: dict[str, int]
    legend_reputation: int = 12
    golden_margin: int = 80


@dataclass(frozen=True)
class GameContent:
    title: str
    version: int
    config: GameConfig
    items: dict[str, Item]
    enemies: dict[str, Enemy]
    events: tuple[Event, ...]
    statuses: dict[str, StatusEffect] = field(default_factory=dict)
    endings: dict[str, Ending] = field(default_factory=dict)
    achievements: dict[str, Achievement] = field(default_factory=dict)

    def event_by_id(self, event_id: str) -> Event:
        for event in self.events:
            if event.id == event_id:
                return event
        raise KeyError(event_id)
