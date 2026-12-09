"""Base abstraction for playable world templates."""

from abc import ABC, abstractmethod
from copy import copy
from typing import Any
from uuid import uuid4

from lore.cards import resolve_macros
from lore.models import Action, InventoryEdit, NewItem


class WorldTemplate(ABC):
    """Encapsulates world data, entities, inventory rules, and scene actions."""

    id: str
    name: str
    version: int
    intro: str
    scenario: str = ""
    intro_char_id: str | None = None
    scenario_char_id: str | None = None
    player_name: str = "Вы"
    places: dict[str, str]
    transitions: dict[str, list[str]]
    cast: dict[str, tuple[str, str]]
    default_cards: dict[str, tuple[str, str]]
    default_card_extras: dict[str, dict[str, Any]] = {}
    default_items: dict[str, str]
    default_relationships: list[dict[str, str]]
    offscreen_events: tuple[tuple[str, int, str], ...] = ()

    def resolve_offscreen(self, event: str, state: dict[str, Any]) -> tuple[str, str]:
        """Return the world outcome and its observable consequence."""
        raise ValueError(f"Неизвестное закадровое событие: {event}")

    def with_runtime(
        self,
        *,
        player_name: str | None = None,
        cast_updates: dict[str, tuple[str, str]] | None = None,
    ) -> "WorldTemplate":
        """Return a shallow copy with game-specific player persona and cast."""
        runtime = copy(self)
        if player_name:
            runtime.player_name = player_name
        if cast_updates:
            runtime.cast = {**self.cast, **cast_updates}
        return runtime

    def resolve_intro(self) -> str:
        char_name = (
            self.character_name(self.intro_char_id)
            if self.intro_char_id and self.intro_char_id in self.cast
            else None
        )
        return resolve_macros(
            self.intro,
            user_name=self.player_name,
            char_name=char_name,
        )

    def resolve_scenario(self) -> str:
        char_name = (
            self.character_name(self.scenario_char_id)
            if self.scenario_char_id and self.scenario_char_id in self.cast
            else None
        )
        return resolve_macros(
            self.scenario,
            user_name=self.player_name,
            char_name=char_name,
        )

    @property
    def holders(self) -> dict[str, str]:
        return {
            "player": self.player_name,
            **{key: name for key, (name, _) in self.cast.items()},
            **self.places,
        }

    def all_characters(self) -> dict[str, str]:
        return {
            "player": self.player_name,
            **{key: name for key, (name, _) in self.cast.items()},
        }

    def character_name(self, character_id: str) -> str:
        return self.player_name if character_id == "player" else self.cast[character_id][0]

    def present(self, place: str) -> dict[str, str]:
        return {
            "player": self.player_name,
            **{
                key: name
                for key, (name, location) in self.cast.items()
                if location == place
            },
        }

    def item_name(self, state: dict[str, Any], item: str) -> str:
        return state.get("item_names", {}).get(item) or self.default_items[item]

    def held_items(self, state: dict[str, Any], owner: str) -> list[str]:
        return [
            self.item_name(state, item)
            for item, holder in state["owners"].items()
            if holder == owner
        ]

    def inventory(self, state: dict[str, Any]) -> list[dict[str, str]]:
        return [
            {"id": item, "name": self.item_name(state, item), "owner": owner}
            for item, owner in state["owners"].items()
        ]

    def create_item(self, state: dict[str, Any], item: NewItem) -> str:
        if item.owner not in self.holders:
            raise ValueError("Выберите владельца или локацию.")
        item_id = uuid4().hex
        state.setdefault("item_names", {})[item_id] = item.name
        state["owners"][item_id] = item.owner
        return item_id

    def edit_inventory(self, state: dict[str, Any], edit: InventoryEdit) -> tuple[str, str]:
        holders = self.holders
        if edit.kind == "create":
            item = self.create_item(state, NewItem(name=edit.name, owner=edit.owner))
            return item, f"Добавлен предмет «{edit.name}». Куда: {holders[edit.owner]}."
        if edit.item not in state["owners"]:
            raise ValueError("Предмет не найден.")
        name = self.item_name(state, edit.item)
        if edit.kind == "delete":
            del state["owners"][edit.item]
            state.get("item_names", {}).pop(edit.item, None)
            return edit.item, f"Удалён предмет «{name}»."
        if edit.owner not in holders:
            raise ValueError("Выберите владельца или локацию.")
        if edit.kind == "update":
            item = NewItem(name=edit.name, owner=edit.owner)
            state.setdefault("item_names", {})[edit.item] = item.name
            state["owners"][edit.item] = item.owner
            return edit.item, f"Сохранён предмет «{item.name}». Куда: {holders[item.owner]}."
        state["owners"][edit.item] = edit.owner
        return edit.item, f"Предмет «{name}» перемещён. Куда: {holders[edit.owner]}."

    def choices(self, state: dict[str, Any]) -> dict[str, Action]:
        place = state["place"]
        result: dict[str, Action] = {}

        def add(label: str, kind: str, target: str = "", item: str = "") -> None:
            unique = label
            suffix = 2
            while unique in result:
                unique = f"{label} ({suffix})"
                suffix += 1
            result[unique] = Action(kind=kind, target=target, item=item)

        for who, (name, where) in self.cast.items():
            if where == place:
                add(f"Поговорить · {name}", "talk", who)
                for item, owner in state["owners"].items():
                    if owner == "player":
                        add(
                            f"Передать «{self.item_name(state, item)}» · {name}",
                            "give",
                            who,
                            item,
                        )
        for item, owner in state["owners"].items():
            if owner == "player":
                add(f"Положить «{self.item_name(state, item)}»", "drop", place, item)
            if owner == place:
                add(f"Подобрать «{self.item_name(state, item)}»", "take", place, item)
        for dest in self.transitions.get(place, []):
            add(f"Идти · {self.places[dest]}", "move", dest)
        add("Осмотреться", "look")
        return result

    def action_minutes(self, action: Action) -> int:
        return 5 if action.kind == "move" else 1

    @abstractmethod
    def initial_state(self) -> dict[str, Any]:
        """Return a fresh initial world state dictionary."""

    @abstractmethod
    def perform(self, state: dict[str, Any], action: Action) -> str:
        """Apply an action to state in place and return its narrative outcome."""
