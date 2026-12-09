"""World template registry."""

from lore.worlds.base import WorldTemplate
from lore.worlds.custom import (
    CustomWorld,
    build_card_world_config,
    build_custom_world_config,
    card_greetings,
    make_character_id,
)
from lore.worlds.last_ferry import LAST_FERRY, LastFerryWorld

DEFAULT_WORLD_ID = LAST_FERRY.id

_WORLDS: dict[str, WorldTemplate] = {
    LAST_FERRY.id: LAST_FERRY,
}


def register_world(world: WorldTemplate) -> None:
    _WORLDS[world.id] = world


def get_world(world_id: str = DEFAULT_WORLD_ID) -> WorldTemplate:
    try:
        return _WORLDS[world_id]
    except KeyError as error:
        raise KeyError(f"Unknown world template: {world_id}") from error


def list_worlds() -> list[WorldTemplate]:
    return list(_WORLDS.values())


__all__ = [
    "CustomWorld",
    "DEFAULT_WORLD_ID",
    "LAST_FERRY",
    "LastFerryWorld",
    "WorldTemplate",
    "build_card_world_config",
    "build_custom_world_config",
    "card_greetings",
    "get_world",
    "list_worlds",
    "make_character_id",
    "register_world",
]
