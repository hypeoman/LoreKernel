"""Dynamic world template for card-created and manually built worlds."""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from typing import Any
from uuid import uuid4

from lore.models import Action, CustomWorldInput
from lore.worlds.base import WorldTemplate


def make_character_id(existing: set[str], prefix: str = "npc") -> str:
    """Create a collision-free character ID within a game."""
    while True:
        candidate = f"{prefix}_{uuid4().hex[:8]}"
        if candidate not in existing:
            return candidate


def card_greetings(card: Mapping[str, Any]) -> list[str]:
    """Return ordered list of greetings from an imported card row."""
    result: list[str] = []
    first = (card.get("first_mes") or "").strip()
    if first:
        result.append(card["first_mes"])
    for alt in card.get("alternate_greetings") or []:
        if isinstance(alt, str) and alt.strip():
            result.append(alt)
    return result


def build_card_world_config(
    card: Mapping[str, Any],
    *,
    greeting_index: int = 0,
    place_name: str | None = None,
) -> dict[str, Any]:
    """Build a serializable world_config dictionary from an imported SillyTavern card."""
    greetings = card_greetings(card)
    if greetings:
        if greeting_index < 0 or greeting_index >= len(greetings):
            raise ValueError(
                f"Вступление #{greeting_index + 1} не найдено в карточке (доступно: {len(greetings)})."
            )
        intro = greetings[greeting_index]
    else:
        if greeting_index > 0:
            raise ValueError("В карточке нет дополнительных вступлений.")
        intro = f"*{card['name']} находится в сцене и смотрит на {{{{user}}}}.*"

    start_place = "start"
    resolved_place_name = (place_name or "").strip() or "Начальная сцена"
    char_id = make_character_id({"player", start_place})

    return {
        "world_id": "card",
        "name": card["name"],
        "version": 1,
        "intro": intro,
        "intro_char_id": char_id,
        "scenario": card.get("scenario") or "",
        "scenario_char_id": char_id,
        "start_place": start_place,
        "places": {start_place: resolved_place_name},
        "transitions": {start_place: []},
        "cast": {
            char_id: {
                "name": card["name"],
                "location": start_place,
            }
        },
        "default_cards": {
            "player": {"description": "", "voice": ""},
            char_id: {
                "description": card.get("description") or "",
                "voice": card.get("personality") or "",
                "personality": card.get("personality") or "",
                "mes_example": card.get("mes_example") or "",
                "system_prompt": card.get("system_prompt") or "",
                "post_history_instructions": card.get("post_history_instructions") or "",
                "character_book": deepcopy(card.get("character_book")),
                "source_card_id": card["id"],
            },
        },
        "default_items": {},
        "default_relationships": [],
    }


def build_custom_world_config(
    spec: CustomWorldInput,
    imported_cards_map: dict[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build a serializable world_config dictionary from manual world builder input."""
    places: dict[str, str] = {}
    place_ids: list[str] = []
    for index, raw_place in enumerate(spec.places):
        place_id = "start" if index == 0 else f"place_{index}"
        places[place_id] = raw_place.strip()
        place_ids.append(place_id)

    transitions: dict[str, list[str]] = {pid: [] for pid in place_ids}
    if len(place_ids) > 1:
        for pid in place_ids:
            transitions[pid] = [other for other in place_ids if other != pid]

    start_place = place_ids[0]
    reserved = {"player", *place_ids}
    cast: dict[str, dict[str, str]] = {}
    default_cards: dict[str, dict[str, Any]] = {
        "player": {"description": "", "voice": ""},
    }

    for npc in spec.characters:
        char_id = make_character_id(reserved)
        reserved.add(char_id)
        loc = npc.location if npc.location in places else start_place
        cast[char_id] = {"name": npc.name, "location": loc}
        default_cards[char_id] = {
            "description": npc.description,
            "voice": npc.voice or npc.personality,
            "personality": npc.personality,
            "mes_example": "",
            "system_prompt": "",
            "post_history_instructions": "",
            "character_book": None,
            "source_card_id": None,
        }

    if imported_cards_map:
        for card_id in spec.imported_card_ids:
            card = imported_cards_map.get(card_id)
            if not card:
                continue
            char_id = make_character_id(reserved)
            reserved.add(char_id)
            cast[char_id] = {"name": card["name"], "location": start_place}
            default_cards[char_id] = {
                "description": card.get("description") or "",
                "voice": card.get("personality") or "",
                "personality": card.get("personality") or "",
                "mes_example": card.get("mes_example") or "",
                "system_prompt": card.get("system_prompt") or "",
                "post_history_instructions": card.get("post_history_instructions") or "",
                "character_book": deepcopy(card.get("character_book")),
                "source_card_id": card["id"],
            }

    return {
        "world_id": "custom",
        "name": spec.world_name,
        "version": 1,
        "intro": spec.intro,
        "intro_char_id": None,
        "scenario": spec.scenario,
        "scenario_char_id": None,
        "start_place": start_place,
        "places": places,
        "transitions": transitions,
        "cast": cast,
        "default_cards": default_cards,
        "default_items": {},
        "default_relationships": [],
    }


class CustomWorld(WorldTemplate):
    """Runtime WorldTemplate backed by a game's JSON world_config."""

    def __init__(self, config: dict[str, Any]):
        self.id = config.get("world_id", "custom")
        self.name = config["name"]
        self.version = int(config.get("version", 1))
        self.intro = config["intro"]
        self.intro_char_id = config.get("intro_char_id")
        self.scenario = config.get("scenario", "")
        self.scenario_char_id = config.get("scenario_char_id")
        self.start_place = config.get("start_place") or next(iter(config["places"]))
        self.places = dict(config["places"])
        self.transitions = {
            key: list(value) for key, value in config.get("transitions", {}).items()
        }
        self.cast = {
            key: (entry["name"], entry["location"])
            for key, entry in config.get("cast", {}).items()
        }
        raw_cards = config.get("default_cards", {})
        self.default_cards = {
            key: (entry.get("description", ""), entry.get("voice", ""))
            for key, entry in raw_cards.items()
        }
        if "player" not in self.default_cards:
            self.default_cards["player"] = ("", "")
        self.default_card_extras = {
            key: {
                "personality": entry.get("personality", ""),
                "mes_example": entry.get("mes_example", ""),
                "system_prompt": entry.get("system_prompt", ""),
                "post_history_instructions": entry.get("post_history_instructions", ""),
                "character_book": deepcopy(entry.get("character_book")),
                "source_card_id": entry.get("source_card_id"),
            }
            for key, entry in raw_cards.items()
        }
        self.default_items = dict(config.get("default_items", {}))
        self.default_relationships = [
            dict(rel) for rel in config.get("default_relationships", [])
        ]

    def initial_state(self) -> dict[str, Any]:
        return {
            "place": self.start_place,
            "owners": {},
            "minutes": 0,
        }

    def perform(self, state: dict[str, Any], action: Action) -> str:
        if action == Action(kind="narrative", target="", item=""):
            return "Свободная сцена. Положение персонажей и предметов сохраняется."
        if action not in self.choices(state).values():
            raise ValueError("Это действие недоступно в текущей сцене.")
        if action.kind == "move":
            state["place"] = action.target
            return f"*{self.player_name} переходит в локацию «{self.places[action.target]}».*"
        if action.kind == "give":
            state["owners"][action.item] = action.target
            return (
                f"*{self.cast[action.target][0]} принимает предмет "
                f"«{self.item_name(state, action.item)}».*"
            )
        if action.kind == "drop":
            state["owners"][action.item] = state["place"]
            return (
                f"*{self.player_name} кладёт предмет "
                f"«{self.item_name(state, action.item)}».*"
            )
        if action.kind == "take":
            state["owners"][action.item] = "player"
            return (
                f"*{self.player_name} подбирает предмет "
                f"«{self.item_name(state, action.item)}».*"
            )
        if action.kind == "talk":
            return f"*{self.cast[action.target][0]} внимательно слушает.*"
        place_name = self.places[state["place"]]
        others = [
            name
            for key, (name, loc) in self.cast.items()
            if loc == state["place"]
        ]
        if others:
            return f"Локация «{place_name}». Рядом: {', '.join(others)}."
        return f"Локация «{place_name}». Вокруг тихо."
