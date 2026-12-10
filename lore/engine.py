"""Game state, turn lifecycle, branching, cards, personas, and persistence engine."""

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime
from heapq import nlargest
import logging
import os
from typing import Any
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import Engine, delete, insert, select, update
from sqlalchemy.exc import IntegrityError

from lore import db as database
from lore import history as history_edits, llm
from lore.cards import CardImportError, parse_card_bytes, resolve_macros
from lore.db import (
    branch_origins,
    character_cards,
    character_knowledge,
    games,
    generation_settings,
    imported_cards,
    player_cards,
    relationships,
    replay_quotes,
    turns,
)
from lore.models import (
    Action,
    AuthorStateEdit,
    CardEdit,
    CastAddInput,
    ChatInput,
    Game,
    Generation,
    InventoryEdit,
    KnowledgeCreate,
    NpcReaction,
    Observation,
    PlayerCardCreate,
    PlayerCardEdit,
    RelationshipEdit,
    Reply,
    StructuredTurn,
    SwitchPlayerCard,
    StoryEvent,
    TurnEffects,
)
from lore.worlds import (
    DEFAULT_WORLD_ID,
    CustomWorld,
    WorldTemplate,
    build_card_world_config,
    build_custom_world_config,
    card_greetings,
    get_world,
    make_character_id,
)


@dataclass
class _TurnContext:
    world: WorldTemplate
    state: dict[str, Any]
    base_cards: list[dict[str, Any]] | None
    base_relationships: list[dict[str, str]] | None
    base_knowledge: list[dict[str, Any]] | None
    before: dict[str, Any]
    sequence: int
    original: Mapping[str, Any] | None
    repair: tuple[str, list[str]] | None
    recent: list[dict[str, str]]
    recalled: list[str]
    cards: list[dict[str, Any]]
    knowledge: list[dict[str, Any]]


@dataclass
class _TurnOutcome:
    answer: str
    action: dict[str, Any]
    elapsed: int
    model: str
    effects: TurnEffects | None = None


def _resolve_engine(engine: Engine | None) -> Engine:
    return engine if engine is not None else database.db


_log = logging.getLogger("lore.engine")


def _bump(conn, gid: str) -> None:
    """Advance the game revision atomically, once per mutating request.

    Game-scoped edits (cast, knowledge, relationships, persona) change state the
    player is looking at, so any version held by a client becomes stale and the
    next commit is forced to reload the scene instead of playing unseen state.
    """
    conn.execute(
        update(games)
        .where(games.c.id == gid)
        .values(revision=games.c.revision + 1)
    )


def pack_snapshot(
    world_state: dict[str, Any],
    cards: list[dict[str, Any]],
    links: list[dict[str, str]],
    knowledge: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Bundle world state with character card, relationship, and knowledge snapshots."""
    snap: dict[str, Any] = {
        "state": world_state,
        "cards": cards,
        "relationships": links,
    }
    if knowledge is not None:
        snap["knowledge"] = knowledge
    return snap


def unpack_snapshot(
    snapshot: dict[str, Any],
) -> tuple[
    dict[str, Any],
    list[dict[str, Any]] | None,
    list[dict[str, str]] | None,
    list[dict[str, Any]] | None,
]:
    """Extract (world_state, cards, relationships, knowledge) from a turn snapshot."""
    if isinstance(snapshot, dict) and "state" in snapshot and isinstance(snapshot["state"], dict):
        return (
            snapshot["state"],
            snapshot.get("cards"),
            snapshot.get("relationships"),
            snapshot.get("knowledge"),
        )
    return snapshot, None, None, None


def _imported_card_summary(
    row: Mapping[str, Any],
    *,
    has_portrait: bool,
    include_raw: bool = False,
) -> dict[str, Any]:
    greetings = card_greetings(row)
    book = row.get("character_book")
    entries = book.get("entries") if isinstance(book, dict) else None
    result: dict[str, Any] = {
        "id": row["id"],
        "spec": row["spec"],
        "spec_version": row["spec_version"],
        "name": row["name"],
        "description": row["description"],
        "personality": row["personality"],
        "scenario": row["scenario"],
        "first_mes": row["first_mes"],
        "alternate_greetings": list(row["alternate_greetings"] or []),
        "greetings": greetings,
        "mes_example": row["mes_example"],
        "system_prompt": row["system_prompt"],
        "post_history_instructions": row["post_history_instructions"],
        "character_book": book,
        "lorebook_entries_count": len(entries) if isinstance(entries, list) else 0,
        "tags": list(row["tags"] or []),
        "creator": row["creator"],
        "creator_notes": row["creator_notes"],
        "character_version": row["character_version"],
        "has_portrait": has_portrait,
        "portrait_url": f"/api/cards/{row['id']}/portrait" if has_portrait else None,
        "created": row["created"],
    }
    if include_raw:
        result["raw_data"] = row["raw_data"]
    return result


def import_card(
    raw: bytes,
    *,
    filename: str = "",
    content_type: str = "",
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Parse and persist an imported SillyTavern V2/V3 card (PNG or JSON)."""
    try:
        parsed = parse_card_bytes(raw, filename=filename, content_type=content_type)
    except CardImportError as error:
        raise HTTPException(422, str(error)) from error

    card_id = str(uuid4())
    created = datetime.now(UTC).isoformat()
    values = {
        "id": card_id,
        "spec": parsed.spec,
        "spec_version": parsed.spec_version,
        "name": parsed.name,
        "description": parsed.description,
        "personality": parsed.personality,
        "scenario": parsed.scenario,
        "first_mes": parsed.first_mes,
        "alternate_greetings": parsed.alternate_greetings,
        "mes_example": parsed.mes_example,
        "system_prompt": parsed.system_prompt,
        "post_history_instructions": parsed.post_history_instructions,
        "character_book": parsed.character_book,
        "tags": parsed.tags,
        "creator": parsed.creator,
        "creator_notes": parsed.creator_notes,
        "character_version": parsed.character_version,
        "raw_data": parsed.raw_data,
        "portrait": parsed.portrait,
        "created": created,
    }
    db_engine = _resolve_engine(engine)
    with db_engine.begin() as conn:
        conn.execute(insert(imported_cards).values(**values))
    return _imported_card_summary(
        values,
        has_portrait=parsed.portrait is not None,
        include_raw=True,
    )


def list_imported_cards(engine: Engine | None = None) -> list[dict[str, Any]]:
    db_engine = _resolve_engine(engine)
    with db_engine.connect() as conn:
        rows = (
            conn.execute(
                select(
                    imported_cards.c.id,
                    imported_cards.c.spec,
                    imported_cards.c.spec_version,
                    imported_cards.c.name,
                    imported_cards.c.description,
                    imported_cards.c.personality,
                    imported_cards.c.scenario,
                    imported_cards.c.first_mes,
                    imported_cards.c.alternate_greetings,
                    imported_cards.c.mes_example,
                    imported_cards.c.system_prompt,
                    imported_cards.c.post_history_instructions,
                    imported_cards.c.character_book,
                    imported_cards.c.tags,
                    imported_cards.c.creator,
                    imported_cards.c.creator_notes,
                    imported_cards.c.character_version,
                    imported_cards.c.created,
                    imported_cards.c.portrait.is_not(None).label("has_portrait"),
                ).order_by(imported_cards.c.created.desc())
            )
            .mappings()
            .all()
        )
    return [
        _imported_card_summary(row, has_portrait=bool(row["has_portrait"]))
        for row in rows
    ]


def get_imported_card(
    card_id: str,
    *,
    include_raw: bool = True,
    engine: Engine | None = None,
) -> dict[str, Any]:
    db_engine = _resolve_engine(engine)
    with db_engine.connect() as conn:
        row = (
            conn.execute(
                select(
                    imported_cards.c.id,
                    imported_cards.c.spec,
                    imported_cards.c.spec_version,
                    imported_cards.c.name,
                    imported_cards.c.description,
                    imported_cards.c.personality,
                    imported_cards.c.scenario,
                    imported_cards.c.first_mes,
                    imported_cards.c.alternate_greetings,
                    imported_cards.c.mes_example,
                    imported_cards.c.system_prompt,
                    imported_cards.c.post_history_instructions,
                    imported_cards.c.character_book,
                    imported_cards.c.tags,
                    imported_cards.c.creator,
                    imported_cards.c.creator_notes,
                    imported_cards.c.character_version,
                    imported_cards.c.raw_data,
                    imported_cards.c.created,
                    imported_cards.c.portrait.is_not(None).label("has_portrait"),
                ).where(imported_cards.c.id == card_id)
            )
            .mappings()
            .first()
        )
    if not row:
        raise HTTPException(404, "Импортированная карточка не найдена.")
    return _imported_card_summary(
        row,
        has_portrait=bool(row["has_portrait"]),
        include_raw=include_raw,
    )


def get_imported_card_portrait(
    card_id: str,
    engine: Engine | None = None,
) -> bytes:
    db_engine = _resolve_engine(engine)
    with db_engine.connect() as conn:
        row = (
            conn.execute(
                select(imported_cards.c.portrait).where(imported_cards.c.id == card_id)
            )
            .mappings()
            .first()
        )
    if not row or row["portrait"] is None:
        raise HTTPException(404, "Портрет карточки не найден.")
    return bytes(row["portrait"])


def delete_imported_card(
    card_id: str,
    engine: Engine | None = None,
) -> dict[str, str]:
    db_engine = _resolve_engine(engine)
    with db_engine.begin() as conn:
        deleted = conn.execute(
            delete(imported_cards).where(imported_cards.c.id == card_id)
        )
        if not deleted.rowcount:
            raise HTTPException(404, "Импортированная карточка не найдена.")
    return {"id": card_id}


def list_player_cards(engine: Engine | None = None) -> list[dict[str, Any]]:
    db_engine = _resolve_engine(engine)
    with db_engine.connect() as conn:
        rows = (
            conn.execute(select(player_cards).order_by(player_cards.c.created.asc()))
            .mappings()
            .all()
        )
    return [dict(row) for row in rows]


def create_player_card(
    data: PlayerCardCreate,
    engine: Engine | None = None,
) -> dict[str, Any]:
    card_id = str(uuid4())
    values = {
        "id": card_id,
        "name": data.name,
        "description": data.description,
        "voice": data.voice,
        "revision": 1,
        "created": datetime.now(UTC).isoformat(),
    }
    db_engine = _resolve_engine(engine)
    with db_engine.begin() as conn:
        conn.execute(insert(player_cards).values(**values))
    return values


def edit_player_card(
    card_id: str,
    data: PlayerCardEdit,
    engine: Engine | None = None,
) -> dict[str, Any]:
    db_engine = _resolve_engine(engine)
    with db_engine.begin() as conn:
        existing = (
            conn.execute(select(player_cards).where(player_cards.c.id == card_id))
            .mappings()
            .first()
        )
        if not existing:
            raise HTTPException(404, "Карточка игрока не найдена.")
        next_revision = data.revision + 1
        changed = conn.execute(
            update(player_cards)
            .where(
                player_cards.c.id == card_id,
                player_cards.c.revision == data.revision,
            )
            .values(
                name=data.name,
                description=data.description,
                voice=data.voice,
                revision=next_revision,
            )
        )
        if not changed.rowcount:
            raise HTTPException(
                409, "Карточка игрока изменилась в другом окне. Откройте её заново."
            )
        return {
            "id": card_id,
            "name": data.name,
            "description": data.description,
            "voice": data.voice,
            "revision": next_revision,
            "created": existing["created"],
        }


def delete_player_card(
    card_id: str,
    engine: Engine | None = None,
) -> dict[str, str]:
    db_engine = _resolve_engine(engine)
    with db_engine.begin() as conn:
        conn.execute(
            update(games)
            .where(games.c.player_card_id == card_id)
            .values(player_card_id=None)
        )
        deleted = conn.execute(
            delete(player_cards).where(player_cards.c.id == card_id)
        )
        if not deleted.rowcount:
            raise HTTPException(404, "Карточка игрока не найдена.")
    return {"id": card_id}


def game_row(conn, gid: str) -> Mapping[str, Any]:
    row = conn.execute(select(games).where(games.c.id == gid)).mappings().first()
    if not row:
        raise HTTPException(404, "Прохождение не найдено.")
    return row


def turn_row(conn, gid: str, tid: str) -> Mapping[str, Any] | None:
    return (
        conn.execute(select(turns).where(turns.c.id == tid, turns.c.game == gid))
        .mappings()
        .first()
    )


def _player_card_row(conn, card_id: str | None) -> Mapping[str, Any] | None:
    if not card_id:
        return None
    return (
        conn.execute(select(player_cards).where(player_cards.c.id == card_id))
        .mappings()
        .first()
    )


def _stored_cards(conn, gid: str) -> list[dict[str, Any]]:
    rows = (
        conn.execute(
            select(
                character_cards.c.character,
                character_cards.c.description,
                character_cards.c.voice,
                character_cards.c.revision,
                character_cards.c.name,
                character_cards.c.location,
                character_cards.c.personality,
                character_cards.c.mes_example,
                character_cards.c.system_prompt,
                character_cards.c.post_history_instructions,
                character_cards.c.character_book,
                character_cards.c.source_card_id,
                character_cards.c.is_custom,
                character_cards.c.goals,
                character_cards.c.principles,
            )
            .where(character_cards.c.game == gid)
            .order_by(character_cards.c.character)
        )
        .mappings()
        .all()
    )
    return [dict(row) for row in rows]


def _portrait_card_ids(conn, source_ids: set[str]) -> set[str]:
    cleaned = {cid for cid in source_ids if cid}
    if not cleaned:
        return set()
    rows = conn.execute(
        select(imported_cards.c.id).where(
            imported_cards.c.id.in_(cleaned),
            imported_cards.c.portrait.is_not(None),
        )
    ).scalars()
    return set(rows)


def game_relationships(conn, gid: str) -> list[dict[str, str]]:
    return [
        dict(row)
        for row in conn.execute(
            select(relationships.c.source, relationships.c.target, relationships.c.label)
            .where(relationships.c.game == gid)
            .order_by(relationships.c.source, relationships.c.target)
        ).mappings()
    ]


def game_knowledge(conn, gid: str) -> list[dict[str, Any]]:
    return [
        dict(row)
        for row in conn.execute(
            select(
                character_knowledge.c.id,
                character_knowledge.c.character,
                character_knowledge.c.fact,
                character_knowledge.c.source,
                character_knowledge.c.created,
            )
            .where(character_knowledge.c.game == gid)
            .order_by(character_knowledge.c.created.asc(), character_knowledge.c.id.asc())
        ).mappings()
    ]


def _base_world_for_game(
    game: Mapping[str, Any],
    world_id_override: str | None = None,
) -> WorldTemplate:
    config = game.get("world_config")
    if isinstance(config, dict) and config:
        return CustomWorld(config)
    wid = world_id_override or game.get("world_id") or DEFAULT_WORLD_ID
    return get_world(wid)


def _resolve_game_world(
    game: Mapping[str, Any],
    card_rows: list[dict[str, Any]],
    player_card: Mapping[str, Any] | None = None,
    world_id_override: str | None = None,
) -> WorldTemplate:
    base = _base_world_for_game(game, world_id_override)
    default_place = next(iter(base.places))
    cast_updates: dict[str, tuple[str, str]] = {}

    for row in card_rows:
        char_id = row["character"]
        if char_id == "player":
            continue
        if char_id in base.cast:
            base_name, base_loc = base.cast[char_id]
            new_name = row.get("name") or base_name
            new_loc = row.get("location") if row.get("location") in base.places else base_loc
            if new_name != base_name or new_loc != base_loc:
                cast_updates[char_id] = (new_name, new_loc)
        elif row.get("is_custom"):
            loc = row.get("location") if row.get("location") in base.places else default_place
            cast_updates[char_id] = (row.get("name") or char_id, loc)

    player_name = player_card["name"] if player_card else None
    return base.with_runtime(player_name=player_name, cast_updates=cast_updates)


def _cards_from_rows(
    world: WorldTemplate,
    card_rows: list[dict[str, Any]],
    place: str | None = None,
    *,
    player_card: Mapping[str, Any] | None = None,
    portrait_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    people = world.present(place) if place else world.all_characters()
    saved = {row["character"]: row for row in card_rows}
    portraits = portrait_ids or set()
    user_name = world.player_name
    cards: list[dict[str, Any]] = []

    for key, name in people.items():
        row = saved.get(key)
        if key == "player":
            default_desc, default_voice = world.default_cards.get("player", ("", ""))
            if player_card is not None:
                raw_desc = player_card["description"]
                raw_voice = player_card["voice"]
                revision = player_card["revision"]
            else:
                raw_desc = row["description"] if row else default_desc
                raw_voice = row["voice"] if row else default_voice
                revision = row["revision"] if row else 0
            cards.append(
                {
                    "id": "player",
                    "name": name,
                    "description": resolve_macros(raw_desc, user_name=user_name),
                    "voice": resolve_macros(raw_voice, user_name=user_name),
                    "raw_description": raw_desc,
                    "raw_voice": raw_voice,
                    "personality": "",
                    "raw_personality": "",
                    "mes_example": "",
                    "raw_mes_example": "",
                    "system_prompt": "",
                    "raw_system_prompt": "",
                    "post_history_instructions": "",
                    "raw_post_history_instructions": "",
                    "character_book": None,
                    "lorebook_entries_count": 0,
                    "location": None,
                    "source_card_id": None,
                    "portrait_url": None,
                    "is_custom": False,
                    "is_player": True,
                    "revision": revision,
                }
            )
            continue

        default_desc, default_voice = world.default_cards.get(key, ("", ""))
        extras = world.default_card_extras.get(key, {})
        raw_desc = row["description"] if row else default_desc
        raw_voice = row["voice"] if row else default_voice
        raw_personality = (
            row.get("personality", "")
            if row and row.get("personality") is not None
            else extras.get("personality", "")
        )
        raw_mes_example = (
            row.get("mes_example", "")
            if row and row.get("mes_example") is not None
            else extras.get("mes_example", "")
        )
        raw_system_prompt = (
            row.get("system_prompt", "")
            if row and row.get("system_prompt") is not None
            else extras.get("system_prompt", "")
        )
        raw_post_history = (
            row.get("post_history_instructions", "")
            if row and row.get("post_history_instructions") is not None
            else extras.get("post_history_instructions", "")
        )
        book = (
            row.get("character_book")
            if row and row.get("character_book") is not None
            else extras.get("character_book")
        )
        source_card_id = (
            row.get("source_card_id")
            if row and row.get("source_card_id") is not None
            else extras.get("source_card_id")
        )
        entries = book.get("entries") if isinstance(book, dict) else None
        location = world.cast[key][1] if key in world.cast else None
        motivations = {}
        for field in ("goals", "principles"):
            saved_value = (row or {}).get(field)
            raw = saved_value if saved_value is not None else extras.get(field, "")
            motivations[field] = resolve_macros(raw, user_name=user_name, char_name=name)
            motivations[f"raw_{field}"] = raw

        cards.append(
            {
                "id": key,
                "name": name,
                "description": resolve_macros(raw_desc, user_name=user_name, char_name=name),
                "voice": resolve_macros(raw_voice, user_name=user_name, char_name=name),
                "raw_description": raw_desc,
                "raw_voice": raw_voice,
                "personality": resolve_macros(
                    raw_personality, user_name=user_name, char_name=name
                ),
                "raw_personality": raw_personality,
                "mes_example": resolve_macros(
                    raw_mes_example, user_name=user_name, char_name=name
                ),
                "raw_mes_example": raw_mes_example,
                "system_prompt": resolve_macros(
                    raw_system_prompt, user_name=user_name, char_name=name
                ),
                "raw_system_prompt": raw_system_prompt,
                "post_history_instructions": resolve_macros(
                    raw_post_history, user_name=user_name, char_name=name
                ),
                "raw_post_history_instructions": raw_post_history,
                "character_book": book,
                "lorebook_entries_count": len(entries) if isinstance(entries, list) else 0,
                "location": location,
                **motivations,
                "source_card_id": source_card_id,
                "portrait_url": (
                    f"/api/cards/{source_card_id}/portrait"
                    if source_card_id and source_card_id in portraits
                    else None
                ),
                "is_custom": bool(row.get("is_custom")) if row else False,
                "is_player": False,
                "revision": row["revision"] if row else 0,
            }
        )
    return cards


def _collect_source_card_ids(
    world: WorldTemplate,
    card_rows: list[dict[str, Any]],
) -> set[str]:
    ids: set[str] = set()
    for row in card_rows:
        if row.get("source_card_id"):
            ids.add(row["source_card_id"])
    for extras in world.default_card_extras.values():
        if extras.get("source_card_id"):
            ids.add(extras["source_card_id"])
    return ids


def scene_cards(
    conn,
    gid: str,
    world: WorldTemplate,
    place: str | None = None,
    *,
    stored_rows: list[dict[str, Any]] | None = None,
    player_card: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    rows = stored_rows if stored_rows is not None else _stored_cards(conn, gid)
    source_ids = _collect_source_card_ids(world, rows)
    portraits = _portrait_card_ids(conn, source_ids)
    return _cards_from_rows(
        world,
        rows,
        place,
        player_card=player_card,
        portrait_ids=portraits,
    )


def list_games(engine: Engine | None = None) -> list[dict[str, Any]]:
    db_engine = _resolve_engine(engine)
    with db_engine.connect() as conn:
        return [
            dict(row)
            for row in conn.execute(select(games.c.id, games.c.name)).mappings()
        ]


def create_game(
    data: Game,
    world_id: str | None = None,
    engine: Engine | None = None,
) -> dict[str, str]:
    db_engine = _resolve_engine(engine)
    gid = str(uuid4())

    with db_engine.begin() as conn:
        if data.player_card_id is not None:
            if not _player_card_row(conn, data.player_card_id):
                raise HTTPException(404, "Карточка игрока не найдена.")

        world_config: dict[str, Any] | None = None
        if data.card_id is not None:
            card_row = (
                conn.execute(
                    select(imported_cards).where(imported_cards.c.id == data.card_id)
                )
                .mappings()
                .first()
            )
            if not card_row:
                raise HTTPException(404, "Импортированная карточка не найдена.")
            try:
                world_config = build_card_world_config(
                    card_row,
                    greeting_index=data.greeting_index,
                    place_name=data.place_name,
                )
            except ValueError as error:
                raise HTTPException(422, str(error)) from error
            resolved_world_id = "card"
            world: WorldTemplate = CustomWorld(world_config)
            game_name = data.name or card_row["name"][:80]
        elif data.custom_world is not None:
            imported_map: dict[str, Mapping[str, Any]] = {}
            if data.custom_world.imported_card_ids:
                card_rows = (
                    conn.execute(
                        select(imported_cards).where(
                            imported_cards.c.id.in_(data.custom_world.imported_card_ids)
                        )
                    )
                    .mappings()
                    .all()
                )
                imported_map = {row["id"]: row for row in card_rows}
                missing = [
                    cid
                    for cid in data.custom_world.imported_card_ids
                    if cid not in imported_map
                ]
                if missing:
                    raise HTTPException(404, "Импортированная карточка не найдена.")
            world_config = build_custom_world_config(data.custom_world, imported_map)
            resolved_world_id = "custom"
            world = CustomWorld(world_config)
            game_name = data.name or data.custom_world.world_name[:80]
        else:
            resolved_world_id = world_id or data.world_id or DEFAULT_WORLD_ID
            try:
                world = get_world(resolved_world_id)
            except KeyError as error:
                raise HTTPException(404, "Шаблон мира не найден.") from error
            game_name = (data.name or world.name).strip()

        conn.execute(
            insert(games).values(
                id=gid,
                name=game_name,
                world_id=resolved_world_id,
                world_version=world.version,
                world_config=world_config,
                player_card_id=data.player_card_id,
                revision=0,
                state=world.initial_state(),
            )
        )
        if world.default_relationships:
            conn.execute(
                insert(relationships),
                [{"game": gid, **rel} for rel in world.default_relationships],
            )
    return {"id": gid}


def view_game(
    gid: str,
    world_id: str | None = None,
    engine: Engine | None = None,
) -> dict[str, Any]:
    db_engine = _resolve_engine(engine)
    with db_engine.connect() as conn:
        game = game_row(conn, gid)
        stored = _stored_cards(conn, gid)
        pcard = _player_card_row(conn, game.get("player_card_id"))
        world = _resolve_game_world(game, stored, pcard, world_id)
        origin = conn.execute(
            select(branch_origins.c.parent).where(branch_origins.c.game == gid)
        ).scalar_one_or_none()
        cards = scene_cards(conn, gid, world, stored_rows=stored, player_card=pcard)
        links = game_relationships(conn, gid)
        knowledge = game_knowledge(conn, gid)
        history = (
            conn.execute(
                select(
                    turns.c.id,
                    turns.c.sequence,
                    turns.c.previous_answer.is_not(None).label("pending_edit"),
                    turns.c.message,
                    turns.c.answer,
                    turns.c.action,
                    generation_settings.c.model,
                )
                .select_from(turns.outerjoin(generation_settings))
                .where(turns.c.game == gid, turns.c.sequence <= game["revision"])
                .order_by(turns.c.sequence)
            )
            .mappings()
            .all()
        )
    state = game["state"]
    people = world.present(state["place"])
    return {
        "id": gid,
        "parent": origin,
        "name": game["name"],
        "version": game["revision"],
        "minutes": state.get("minutes", 0),
        "world": world.name,
        "world_id": game.get("world_id") or world.id,
        "scenario": world.resolve_scenario(),
        "place": world.places[state["place"]],
        "place_id": state["place"],
        "places": dict(world.places),
        "intro": world.resolve_intro(),
        "player_id": "player",
        "player_name": world.player_name,
        "player_card_id": game.get("player_card_id"),
        "history": list(map(dict, history)),
        "cards": cards,
        "relationships": links,
        "knowledge": knowledge,
        "cast": {
            name: world.held_items(state, who)
            for who, name in people.items()
        },
        "ground": world.held_items(state, state["place"]),
        "inventory": world.inventory(state),
        "holders": world.holders,
        "choices": list(world.choices(state)),
        "model": os.getenv("LLM_MODEL") or "Деморежим",
    }


def author_view(
    gid: str,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Expose hidden world state for the author mode."""
    db_engine = _resolve_engine(engine)
    with db_engine.connect() as conn:
        game = game_row(conn, gid)
        stored = _stored_cards(conn, gid)
        pcard = _player_card_row(conn, game.get("player_card_id"))
        world = _resolve_game_world(game, stored, pcard)
    state = game["state"]
    return {
        "id": gid,
        "version": game["revision"],
        "minutes": state.get("minutes", 0),
        "place_id": state["place"],
        "place": world.places[state["place"]],
        "places": dict(world.places),
        "characters": world.all_characters(),
        "story_events": state.get("story_events", []),
        "pending_events": state.get("pending_events", []),
        "resolved_events": state.get("resolved_events", {}),
        "scheduled_events": [
            {
                "key": key,
                "due": due,
                "place": place,
                "place_name": world.places.get(place, place),
            }
            for key, due, place in world.offscreen_events
        ],
    }


def edit_author_state(
    gid: str,
    data: AuthorStateEdit,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Change the current place or game clock from the author mode."""
    db_engine = _resolve_engine(engine)
    with db_engine.begin() as conn:
        game = game_row(conn, gid)
        if game["revision"] != data.version:
            raise HTTPException(409, "Прохождение изменилось. Обновите сцену.")
        stored = _stored_cards(conn, gid)
        pcard = _player_card_row(conn, game.get("player_card_id"))
        world = _resolve_game_world(game, stored, pcard)
        state = deepcopy(game["state"])
        if data.place is not None:
            if data.place not in world.places:
                raise HTTPException(422, "Выберите существующую локацию мира.")
            state["place"] = data.place
        if data.minutes is not None:
            state["minutes"] = data.minutes
        changed = conn.execute(
            update(games)
            .where(games.c.id == gid, games.c.revision == data.version)
            .values(state=state, revision=data.version + 1)
        )
        if not changed.rowcount:
            raise HTTPException(409, "Прохождение изменилось. Обновите сцену.")
    return view_game(gid, engine=engine)


def switch_player_card(
    gid: str,
    data: SwitchPlayerCard,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Switch the active player persona without affecting hero history, items, knowledge, or relationships."""
    db_engine = _resolve_engine(engine)
    with db_engine.begin() as conn:
        game_row(conn, gid)
        if data.player_card_id is not None:
            if not _player_card_row(conn, data.player_card_id):
                raise HTTPException(404, "Карточка игрока не найдена.")
        conn.execute(
            update(games)
            .where(games.c.id == gid)
            .values(player_card_id=data.player_card_id)
        )
        _bump(conn, gid)
    return view_game(gid, engine=engine)


def add_to_cast(
    gid: str,
    data: CastAddInput,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Add an imported SillyTavern NPC or manual NPC to an existing game's cast."""
    db_engine = _resolve_engine(engine)
    with db_engine.begin() as conn:
        game = game_row(conn, gid)
        stored = _stored_cards(conn, gid)
        pcard = _player_card_row(conn, game.get("player_card_id"))
        world = _resolve_game_world(game, stored, pcard)

        location = data.location or game["state"]["place"]
        if location not in world.places:
            raise HTTPException(422, "Выберите существующую локацию мира.")

        reserved = {"player", *world.places, *world.cast}
        char_id = make_character_id(reserved)

        if data.card_id:
            card_row = (
                conn.execute(
                    select(imported_cards).where(imported_cards.c.id == data.card_id)
                )
                .mappings()
                .first()
            )
            if not card_row:
                raise HTTPException(404, "Импортированная карточка не найдена.")
            values = {
                "game": gid,
                "character": char_id,
                "name": (data.name or card_row["name"]).strip(),
                "location": location,
                "description": card_row["description"],
                "voice": card_row["personality"] or "",
                "personality": card_row["personality"] or "",
                "mes_example": card_row["mes_example"] or "",
                "system_prompt": card_row["system_prompt"] or "",
                "post_history_instructions": card_row["post_history_instructions"] or "",
                "character_book": deepcopy(card_row["character_book"]),
                "source_card_id": card_row["id"],
                "is_custom": 1,
                "revision": 1,
            }
        else:
            values = {
                "game": gid,
                "character": char_id,
                "name": (data.name or "").strip(),
                "location": location,
                "description": data.description,
                "voice": data.voice or data.personality,
                "personality": data.personality,
                "mes_example": "",
                "system_prompt": "",
                "post_history_instructions": "",
                "character_book": None,
                "source_card_id": None,
                "is_custom": 1,
                "revision": 1,
            }

        conn.execute(insert(character_cards).values(**values))
        _bump(conn, gid)
    return view_game(gid, engine=engine)


def remove_from_cast(
    gid: str,
    character: str,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Remove a custom/imported NPC added via the cast editor."""
    if character == "player":
        raise HTTPException(422, "Нельзя удалить героя игрока из состава.")
    db_engine = _resolve_engine(engine)
    with db_engine.begin() as conn:
        game = game_row(conn, gid)
        row = (
            conn.execute(
                select(character_cards).where(
                    character_cards.c.game == gid,
                    character_cards.c.character == character,
                )
            )
            .mappings()
            .first()
        )
        if not row or not row.get("is_custom"):
            raise HTTPException(
                404, "Добавленный персонаж не найден или входит в базовый состав мира."
            )
        state = deepcopy(game["state"])
        drop_place = row.get("location") or state["place"]
        owners = state.get("owners", {})
        moved = False
        for item_id, owner in list(owners.items()):
            if owner == character:
                owners[item_id] = drop_place
                moved = True
        if moved:
            conn.execute(update(games).where(games.c.id == gid).values(state=state))
        conn.execute(
            delete(relationships).where(
                relationships.c.game == gid,
                (relationships.c.source == character) | (relationships.c.target == character),
            )
        )
        conn.execute(
            delete(character_knowledge).where(
                character_knowledge.c.game == gid,
                character_knowledge.c.character == character,
            )
        )
        conn.execute(
            delete(character_cards).where(
                character_cards.c.game == gid,
                character_cards.c.character == character,
            )
        )
        _bump(conn, gid)
    return view_game(gid, engine=engine)


def add_knowledge(
    gid: str,
    data: KnowledgeCreate,
    engine: Engine | None = None,
) -> list[dict[str, Any]]:
    """Record a knowledge fact under a character's stable ID (e.g. 'player')."""
    db_engine = _resolve_engine(engine)
    with db_engine.begin() as conn:
        game = game_row(conn, gid)
        stored = _stored_cards(conn, gid)
        pcard = _player_card_row(conn, game.get("player_card_id"))
        world = _resolve_game_world(game, stored, pcard)
        if data.character not in world.all_characters():
            raise HTTPException(422, "Персонаж не найден в прохождении.")
        conn.execute(
            insert(character_knowledge).values(
                id=str(uuid4()),
                game=gid,
                character=data.character,
                fact=data.fact,
                source=data.source,
                created=datetime.now(UTC).isoformat(),
            )
        )
        _bump(conn, gid)
        return game_knowledge(conn, gid)


def delete_knowledge(
    gid: str,
    knowledge_id: str,
    engine: Engine | None = None,
) -> list[dict[str, Any]]:
    db_engine = _resolve_engine(engine)
    with db_engine.begin() as conn:
        game_row(conn, gid)
        conn.execute(
            delete(character_knowledge).where(
                character_knowledge.c.game == gid,
                character_knowledge.c.id == knowledge_id,
            )
        )
        _bump(conn, gid)
        return game_knowledge(conn, gid)


def edit_inventory(
    state: dict[str, Any],
    edit: InventoryEdit,
    world: WorldTemplate | None = None,
) -> tuple[str, str]:
    active_world = world if world is not None else get_world()
    return active_world.edit_inventory(state, edit)


def edit_relationship(
    gid: str,
    data: RelationshipEdit,
    world_id: str | None = None,
    engine: Engine | None = None,
) -> list[dict[str, str]]:
    db_engine = _resolve_engine(engine)
    pair = (
        relationships.c.game == gid,
        relationships.c.source == data.source,
        relationships.c.target == data.target,
    )
    try:
        with db_engine.begin() as conn:
            game = game_row(conn, gid)
            stored = _stored_cards(conn, gid)
            pcard = _player_card_row(conn, game.get("player_card_id"))
            world = _resolve_game_world(game, stored, pcard, world_id)
            valid_chars = set(world.all_characters().keys())
            if data.source == data.target or {data.source, data.target} - valid_chars:
                raise HTTPException(422, "Выберите двух разных персонажей.")
            if data.label is None:
                conn.execute(delete(relationships).where(*pair))
            elif not conn.execute(
                update(relationships).where(*pair).values(label=data.label)
            ).rowcount:
                conn.execute(insert(relationships).values(game=gid, **data.model_dump()))
            _bump(conn, gid)
            return game_relationships(conn, gid)
    except IntegrityError as error:
        raise HTTPException(409, "Связь уже изменена. Обновите прохождение.") from error


def edit_card(
    gid: str,
    character: str,
    data: CardEdit,
    world_id: str | None = None,
    engine: Engine | None = None,
) -> dict[str, Any]:
    db_engine = _resolve_engine(engine)
    with db_engine.begin() as conn:
        game = game_row(conn, gid)
        stored = _stored_cards(conn, gid)
        pcard = _player_card_row(conn, game.get("player_card_id"))
        world = _resolve_game_world(game, stored, pcard, world_id)
        if character not in world.all_characters():
            raise HTTPException(404, "Карточка персонажа не найдена.")

        if character == "player" and pcard is not None:
            next_name = (data.name or pcard["name"]).strip()
            next_revision = data.revision + 1
            changed = conn.execute(
                update(player_cards)
                .where(
                    player_cards.c.id == pcard["id"],
                    player_cards.c.revision == data.revision,
                )
                .values(
                    name=next_name,
                    description=data.description.strip(),
                    voice=data.voice.strip(),
                    revision=next_revision,
                )
            )
            if not changed.rowcount:
                raise HTTPException(
                    409, "Карточка изменилась в другом окне. Откройте её заново."
                )
            _bump(conn, gid)
            updated_pcard = {
                **dict(pcard),
                "name": next_name,
                "description": data.description.strip(),
                "voice": data.voice.strip(),
                "revision": next_revision,
            }
            updated_world = _resolve_game_world(game, stored, updated_pcard, world_id)
            cards = scene_cards(
                conn, gid, updated_world, stored_rows=stored, player_card=updated_pcard
            )
            return next(card for card in cards if card["id"] == "player")

        if data.location is not None and character != "player":
            if data.location not in world.places:
                raise HTTPException(422, "Выберите существующую локацию мира.")

        existing = next((row for row in stored if row["character"] == character), None)
        extras = world.default_card_extras.get(character, {})
        values: dict[str, Any] = {
            "description": data.description.strip(),
            "voice": data.voice.strip(),
            "revision": data.revision + 1,
            "name": (
                data.name.strip()
                if data.name is not None
                else (existing.get("name") if existing else None)
            ),
            "location": (
                data.location
                if data.location is not None
                else (existing.get("location") if existing else None)
            ),
            "personality": (
                data.personality.strip()
                if data.personality is not None
                else (
                    existing.get("personality", "")
                    if existing
                    else extras.get("personality", "")
                )
            ),
            "mes_example": (
                data.mes_example.strip()
                if data.mes_example is not None
                else (
                    existing.get("mes_example", "")
                    if existing
                    else extras.get("mes_example", "")
                )
            ),
            "system_prompt": (
                data.system_prompt.strip()
                if data.system_prompt is not None
                else (
                    existing.get("system_prompt", "")
                    if existing
                    else extras.get("system_prompt", "")
                )
            ),
            "post_history_instructions": (
                data.post_history_instructions.strip()
                if data.post_history_instructions is not None
                else (
                    existing.get("post_history_instructions", "")
                    if existing
                    else extras.get("post_history_instructions", "")
                )
            ),
            "character_book": (
                existing.get("character_book")
                if existing
                else extras.get("character_book")
            ),
            "source_card_id": (
                existing.get("source_card_id")
                if existing
                else extras.get("source_card_id")
            ),
            "is_custom": existing.get("is_custom", 0) if existing else 0,
        }
        for field in ("goals", "principles"):
            value = getattr(data, field) if character != "player" else None
            values[field] = value.strip() if value is not None else (existing or {}).get(field)

        if data.revision == 0:
            try:
                conn.execute(
                    insert(character_cards).values(
                        game=gid, character=character, **values
                    )
                )
            except IntegrityError as error:
                raise HTTPException(
                    409, "Карточка изменилась в другом окне. Откройте её заново."
                ) from error
        else:
            changed = conn.execute(
                update(character_cards)
                .where(
                    character_cards.c.game == gid,
                    character_cards.c.character == character,
                    character_cards.c.revision == data.revision,
                )
                .values(**values)
            )
            if not changed.rowcount:
                raise HTTPException(
                    409, "Карточка изменилась в другом окне. Откройте её заново."
                )

        _bump(conn, gid)
        updated_stored = _stored_cards(conn, gid)
        updated_world = _resolve_game_world(game, updated_stored, pcard, world_id)
        cards = scene_cards(
            conn, gid, updated_world, stored_rows=updated_stored, player_card=pcard
        )
        return next(card for card in cards if card["id"] == character)


def draft_result(
    tid: str,
    answer: str,
    state: dict[str, Any],
    action: dict[str, Any],
) -> dict[str, Any]:
    result = {
        "id": tid,
        "answer": answer,
        "minutes": state.get("minutes", 0),
        "warnings": action.get("warnings", []),
        "blocked": action.get("blocked", False),
        "tokens": action.get("tokens", 0),
        "estimated_tokens": action.get("estimated_tokens", False),
        "calls": action.get("calls", 0),
    }
    # Notices are informational only (e.g. skipped items); they must never be
    # mistaken for contradictions that drive the paid repair loop.
    if action.get("notices"):
        result["notices"] = list(action["notices"])
    return result


def replay(
    conn,
    row: Mapping[str, Any],
    gid: str,
    data: ChatInput,
    requested_settings: dict[str, Any],
) -> dict[str, Any]:
    requested = conn.execute(
        select(generation_settings.c.requested).where(
            generation_settings.c.turn_id == row["id"]
        )
    ).scalar_one_or_none()
    if (
        ({"npc_mode": "selective"} | (requested or Generation().model_dump())) != requested_settings
        or row["game"] != gid
        or row["base"] != data.version
        or row["message"] != data.message
    ):
        raise HTTPException(409, "Идентификатор уже использован для другого хода.")
    world_state, _, _, _ = unpack_snapshot(row["snapshot"])
    return draft_result(row["id"], row["answer"], world_state, row["action"])


def apply_reply(
    reply: str,
    state: dict[str, Any],
    world: WorldTemplate,
    *,
    review: bool,
    structured: bool = False,
    skipped: list[str] | None = None,
) -> tuple[str, TurnEffects, list[str]]:
    narrative, effects = llm.parse_turn_reply(
        reply, review=review, structured=structured
    )
    for action in effects.actions:
        world.perform(state, action)
    place = state["place"]
    holders = {*world.present(place), place}
    created: list[str] = []
    # Skipped items are informational in every mode: a duplicate or an
    # unreachable owner is never a contradiction, so review turns must not
    # block (and trigger the paid repair loop) because of one. The state is
    # simply left untouched for that item.
    dropped = skipped if skipped is not None else []
    names = {item["name"].casefold() for item in world.inventory(state)}
    for item in effects.items[:5]:
        if item.owner in holders and item.name.casefold() not in names:
            created.append(world.create_item(state, item))
            names.add(item.name.casefold())
        else:
            dropped.append(item.name)
    return narrative, effects, created


def _validate_turn_input(data: ChatInput, *, immediate: bool) -> dict[str, Any]:
    replaces = str(data.replaces) if data.replaces else None
    repair_id = str(data.repair) if data.repair else None
    if (replaces or repair_id or data.review) and (immediate or data.inventory_edit):
        raise HTTPException(422, "Эти параметры доступны для черновика игрового хода.")
    if data.inventory_edit and data.scene_action:
        raise HTTPException(422, "Выберите одно действие.")
    requested_settings = data.generation.model_dump()
    requested_settings["chat"] = immediate
    requested_settings["base_url"] = (
        data.connection.base_url if data.connection else None
    )
    if data.scene_action:
        requested_settings["scene_action"] = True
    if data.inventory_edit:
        requested_settings["inventory_edit"] = data.inventory_edit.model_dump()
    if data.review:
        requested_settings["review"] = True
    if replaces:
        requested_settings["replaces"] = replaces
    if repair_id:
        requested_settings["repair"] = repair_id
    return requested_settings


def _load_turn_context(
    conn,
    gid: str,
    data: ChatInput,
    world_id_override: str | None = None,
    *, editing: bool = False,
) -> _TurnContext:
    game = game_row(conn, gid)
    if game["revision"] != data.version:
        raise HTTPException(409, "Прохождение изменилось. Обновите сцену.")

    pcard = _player_card_row(conn, game.get("player_card_id"))
    stored_cards = _stored_cards(conn, gid)

    replaces = str(data.replaces) if data.replaces else None
    repair_id = str(data.repair) if data.repair else None
    state = deepcopy(game["state"])
    base_cards: list[dict[str, Any]] | None = None
    base_relationships: list[dict[str, str]] | None = None
    base_knowledge: list[dict[str, Any]] | None = None
    end = data.version
    original: Mapping[str, Any] | None = None

    if replaces:
        original = turn_row(conn, gid, replaces)
        if not original or original["sequence"] is None:
            raise HTTPException(404, "Сохранённый ход не найден.")
        if original["message"] != data.message or (original["action"]["kind"] == "inventory" and not editing):
            raise HTTPException(422, "Выберите игровой ход с исходным сообщением.")
        end = original["sequence"] - 1
        prev_snapshot = original.get("before") or conn.execute(
            select(turns.c.snapshot)
            .where(turns.c.game == gid, turns.c.sequence <= end)
            .order_by(turns.c.sequence.desc())
            .limit(1)
        ).scalar_one_or_none()
        base_template = _base_world_for_game(game, world_id_override)
        if prev_snapshot is None:
            state = base_template.initial_state()
            base_cards = []
            base_relationships = deepcopy(base_template.default_relationships)
            base_knowledge = []
        else:
            prev_world, prev_cards, prev_rels, prev_know = unpack_snapshot(prev_snapshot)
            state = deepcopy(prev_world)
            base_cards = deepcopy(prev_cards) if prev_cards is not None else []
            base_relationships = (
                deepcopy(prev_rels)
                if prev_rels is not None
                else deepcopy(base_template.default_relationships)
            )
            base_knowledge = deepcopy(prev_know) if prev_know is not None else []
        world = _resolve_game_world(game, base_cards, pcard, world_id_override)
        knowledge = base_knowledge
    else:
        world = _resolve_game_world(game, stored_cards, pcard, world_id_override)
        knowledge = game_knowledge(conn, gid)

    repair: tuple[str, list[str]] | None = None
    if repair_id:
        previous = turn_row(conn, gid, repair_id)
        if (
            not previous
            or previous["base"] != data.version
            or previous["message"] != data.message
            or previous["action"].get("replaces") != replaces
            # Only real contradictions (``warnings``) justify a repair pass;
            # informational ``notices`` must not qualify.
            or not previous["action"].get("warnings")
        ):
            raise HTTPException(422, "Черновик для исправления не найден.")
        repair = (previous["answer"], previous["action"]["warnings"])

    history = (
        conn.execute(
            select(turns.c.message, turns.c.answer, turns.c.sequence)
            .where(turns.c.game == gid, turns.c.sequence <= end)
            .order_by(turns.c.sequence.desc())
            .limit(24)
        )
        .mappings()
        .all()
    )
    recent = [{"message": row["message"], "answer": row["answer"]} for row in reversed(history)]
    recalled: list[str] = []
    terms = llm.memory_terms(data.message)
    if len(history) == 24 and terms and not (data.scene_action or data.inventory_edit):
        older = conn.execute(
            select(turns.c.sequence, turns.c.answer)
            .where(
                turns.c.game == gid,
                turns.c.sequence < history[-1]["sequence"],
            )
            .execution_options(yield_per=100)
        )
        matches = (
            (score, row.sequence, row.answer)
            for row in older
            if (score := len(terms & llm.memory_terms(row.answer)))
        )
        recalled = [answer for _, _, answer in sorted(nlargest(4, matches), key=lambda row: row[1])]

    if data.scene_action or data.inventory_edit:
        cards: list[dict[str, Any]] = []
    elif replaces and base_cards is not None:
        source_ids = _collect_source_card_ids(world, base_cards)
        portraits = _portrait_card_ids(conn, source_ids)
        cards = _cards_from_rows(
            world,
            base_cards,
            player_card=pcard,
            portrait_ids=portraits,
        )
    else:
        cards = scene_cards(
            conn,
            gid,
            world,
            stored_rows=stored_cards,
            player_card=pcard,
        )

    return _TurnContext(
        world=world,
        state=state,
        base_cards=base_cards,
        base_relationships=base_relationships,
        base_knowledge=base_knowledge,
        before=pack_snapshot(deepcopy(state), base_cards if replaces else stored_cards,
                             base_relationships if replaces else game_relationships(conn, gid), knowledge),
        sequence=original["sequence"] if original else (history[0]["sequence"] + 1 if history else 1),
        original=original,
        repair=repair,
        recent=recent,
        recalled=[text[:800] for text in recalled],
        cards=cards,
        knowledge=knowledge,
    )


def _execute_inventory_edit(
    state: dict[str, Any],
    edit: InventoryEdit,
    world: WorldTemplate,
) -> _TurnOutcome:
    item, answer = edit_inventory(state, edit, world)
    return _TurnOutcome(
        answer=answer,
        action={"kind": "inventory", "edit": edit.kind, "item": item},
        elapsed=0,
        model="Движок",
    )


def _execute_scene_action(
    state: dict[str, Any],
    message: str,
    world: WorldTemplate,
) -> _TurnOutcome:
    proposal = world.choices(state).get(message)
    if proposal is None:
        raise ValueError("Это действие недоступно в текущей сцене.")
    answer = world.perform(state, proposal)
    return _TurnOutcome(
        answer=answer,
        action=proposal.model_dump(),
        elapsed=world.action_minutes(proposal),
        model="Движок",
    )


def _execute_demo_handoff_replay(
    state: dict[str, Any],
    original: Mapping[str, Any],
    world: WorldTemplate,
) -> _TurnOutcome:
    proposal = Action.model_validate(
        {key: original["action"][key] for key in ("kind", "target", "item")}
    )
    action = proposal.model_dump()
    if original["action"].get("declined"):
        answer = world.perform(state, proposal)
        elapsed = world.action_minutes(proposal)
    else:
        recipient = world.character_name(proposal.target)
        answer = f"*{recipient} отстраняется.* «Пока оставь это у себя»."
        elapsed = 2
        action["declined"] = True
    return _TurnOutcome(answer=answer, action=action, elapsed=elapsed, model="Движок")


def _execute_free_reply(
    state: dict[str, Any],
    data: ChatInput,
    ctx: _TurnContext,
    world: WorldTemplate,
) -> _TurnOutcome:
    structured = data.generation.output == "structured"
    reply_schema = StructuredTurn if structured else None

    def ask(messages, schema=None):
        if schema is not None:
            return llm.chat_reply(
                messages, data.generation, data.connection, schema=schema
            )
        return llm.chat_reply(messages, data.generation, data.connection)

    messages = llm.build_free_reply_messages(
        world,
        data.message,
        ctx.recent,
        ctx.cards,
        state,
        repair=ctx.repair,
        knowledge=ctx.knowledge,
        recalled=ctx.recalled,
        mode=data.generation.npc_mode,
        structured=structured,
    )
    raw_reply, tokens, estimated = ask(messages, reply_schema)
    calls = 1
    working = deepcopy(state)
    skipped: list[str] = []
    try:
        narrative, effects, created = apply_reply(
            raw_reply, working, world, review=data.review, structured=structured,
            skipped=skipped,
        )
        decisions = {}
        if data.generation.npc_mode != "shared" and not effects.contradictions:
            for decision in effects.decisions:
                # Only NPCs present during this turn can receive a cue.
                if (
                    decision.character in world.cast
                    and world.cast[decision.character][1] in _visited_places(state["place"], effects)
                    and (data.generation.npc_mode == "individual" or decision.important)
                ):
                    decisions.setdefault(decision.character, decision)
        if decisions:
            resolved = {}
            for actor, decision in decisions.items():
                place = world.cast[actor][1]
                card = next(card for card in ctx.cards if card["id"] == actor)
                cue = llm.build_npc_messages(
                    world, card, place, decision.observation, working, ctx.knowledge,
                    structured=structured,
                )
                reaction, used, estimate = ask(
                    cue, NpcReaction if structured else None
                )
                calls += 1
                tokens += used
                estimated |= estimate
                resolved[actor] = llm.parse_npc_reaction(
                    reaction, structured=structured
                )[:1200]
            messages = llm.build_free_reply_messages(
                world, data.message, ctx.recent, ctx.cards, state,
                repair=ctx.repair, knowledge=ctx.knowledge, recalled=ctx.recalled,
                mode=data.generation.npc_mode, reactions=resolved,
                structured=structured,
            )
            raw_reply, used, estimate = ask(messages, reply_schema)
            calls += 1
            tokens += used
            estimated |= estimate
            working = deepcopy(state)
            skipped = []
            narrative, effects, created = apply_reply(
                raw_reply, working, world, review=data.review, structured=structured,
                skipped=skipped,
            )
        _validate_observations(world, state["place"], effects)
        reply = Reply(narrative, effects, created, tokens, estimated)
    except ValueError as error:
        if not data.review:
            raise
        narrative = (
            "Модель вернула некорректный структурированный ответ."
            if structured
            else (
                raw_reply.partition("<turn>")[0].strip()
                or "Модель не вернула повествование."
            )
        )
        effects = TurnEffects(minutes=0, actions=[], contradictions=[str(error)])
        reply = Reply(narrative, effects, [], tokens, estimated, blocked=True)
    else:
        state.clear()
        state.update(working)

    action: dict[str, Any] = {"kind": "narrative"}
    if reply.created:
        action["created_items"] = reply.created
    if reply.effects.actions:
        action["applied"] = [
            proposal.model_dump() for proposal in reply.effects.actions
        ]
    # ``warnings`` stays reserved for contradictions / state problems that must
    # trigger the repair loop. Skipped items are purely informational, so they
    # travel under ``notices`` and never cause another paid LLM call.
    action.update(
        warnings=[*reply.effects.contradictions],
        blocked=reply.blocked,
        tokens=reply.tokens,
        estimated_tokens=reply.estimated_tokens,
        calls=calls,
    )
    if skipped:
        action["notices"] = [
            f"Предмет «{name}» не добавлен: он уже учтён или указан недоступный владелец."
            for name in skipped
        ]
    return _TurnOutcome(
        answer=reply.answer,
        action=action,
        elapsed=reply.effects.minutes,
        model=data.generation.effective_model(),
        effects=reply.effects,
    )


def _visited_places(start: str, effects: TurnEffects) -> set[str]:
    return {start, *(action.target for action in effects.actions if action.kind == "move")}


def _validate_observations(world: WorldTemplate, start: str, effects: TurnEffects) -> None:
    visited = _visited_places(start, effects)
    if any(item.place not in world.places or item.place in visited for item in effects.pending):
        raise ValueError("Закадровое событие должно происходить вне текущей сцены.")
    for event in effects.events:
        for item in event.observations:
            if (
                item.place not in visited
                or item.character not in world.present(item.place)
                or (item.kind == "told" and (
                    not item.source or item.source == item.character
                    or item.source not in world.present(item.place)
                ))
            ):
                raise ValueError("В записи события указан недоступный свидетель или источник.")


def _record_events(
    ctx: _TurnContext, outcome: _TurnOutcome, data: ChatInput,
) -> None:
    state, world = ctx.state, ctx.world
    if outcome.action["kind"] == "inventory":
        return
    events = list(outcome.effects.events) if outcome.effects else []
    if outcome.action["kind"] in {"move", "talk", "give", "drop", "take"}:
        place = state["place"]
        target = outcome.action.get("target")
        observers = ["player"]
        if target in world.cast and target in world.present(place):
            observers.append(target)
        events.append(StoryEvent(fact=outcome.answer, observations=[
            Observation(character=actor, kind="seen", fact=outcome.answer, place=place)
            for actor in observers
        ]))

    def show_consequence(result: str, consequence: str) -> None:
        outcome.answer = f"{outcome.answer}\n\n{consequence}"
        events.append(StoryEvent(fact=result, observations=[
            Observation(character=actor, kind="seen", fact=consequence, place=state["place"])
            for actor in world.present(state["place"])
        ]))

    for key, due, place in world.offscreen_events:
        if state["place"] == place and state["minutes"] >= due and key not in state.get("resolved_events", {}):
            result, consequence = world.resolve_offscreen(key, state)
            state.setdefault("resolved_events", {})[key] = result
            show_consequence(result, consequence)

    if outcome.effects:
        pending = state.get("pending_events", [])
        due = [
            item for item in pending
            if "outcome" not in item and item["place"] == state["place"] and item["due"] <= state["minutes"]
        ]
        # shortcut: resolve up to two model events per turn, batch them if denser scenes need it.
        for item in sorted(due, key=lambda event: event["due"])[:2]:
            result, used, estimate = llm.resolve_offscreen(
                item["premise"], world.places[item["place"]], state["minutes"],
                data.generation, data.connection,
            )
            item["outcome"] = result.outcome
            show_consequence(result.outcome, result.consequence)
            outcome.action["calls"] += 1
            outcome.action["tokens"] += used
            outcome.action["estimated_tokens"] |= estimate
        scheduled = {(item["place"], item["premise"].casefold()) for item in pending}
        for item in outcome.effects.pending:
            key = (item.place, item.premise.casefold())
            if key not in scheduled and sum("outcome" not in event for event in pending) < 12:
                pending.append({"place": item.place, "due": state["minutes"] + item.delay, "premise": item.premise})
                scheduled.add(key)
        if pending:
            state["pending_events"] = pending
    if events:
        sequence = ctx.sequence
        # shortcut: event logs travel with snapshots, move to indexed storage for long campaigns.
        state.setdefault("story_events", []).extend(
            event.model_dump() | {"sequence": sequence, "minute": state["minutes"]} for event in events
        )


def _execute_turn(
    data: ChatInput,
    ctx: _TurnContext,
    world: WorldTemplate,
) -> _TurnOutcome:
    if data.inventory_edit:
        return _execute_inventory_edit(ctx.state, data.inventory_edit, world)
    if data.scene_action:
        return _execute_scene_action(ctx.state, data.message, world)
    model = data.generation.effective_model()
    if (
        data.replaces
        and ctx.original is not None
        and not model
        and ctx.original["action"]["kind"] == "give"
    ):
        return _execute_demo_handoff_replay(ctx.state, ctx.original, world)
    return _execute_free_reply(ctx.state, data, ctx, world)


def _persist_turn(
    db_engine: Engine,
    gid: str,
    tid: str,
    data: ChatInput,
    requested_settings: dict[str, Any],
    outcome: _TurnOutcome,
    ctx: _TurnContext,
    *,
    immediate: bool,
) -> dict[str, Any]:
    try:
        with db_engine.begin() as conn:
            if immediate:
                changed = conn.execute(
                    update(games)
                    .where(games.c.id == gid, games.c.revision == data.version)
                    .values(revision=data.version + 1, state=ctx.state)
                )
                if not changed.rowcount:
                    old = (
                        conn.execute(select(turns).where(turns.c.id == tid))
                        .mappings()
                        .first()
                    )
                    if old:
                        return replay(conn, old, gid, data, requested_settings)
                    raise HTTPException(
                        409, "Чат обновился в другом окне. Обновите переписку."
                    )
            if (
                data.replaces
                and ctx.base_cards is not None
                and ctx.base_relationships is not None
            ):
                snap_cards = ctx.base_cards
                snap_rels = ctx.base_relationships
                snap_know = ctx.base_knowledge or []
            else:
                snap_cards = _stored_cards(conn, gid)
                snap_rels = game_relationships(conn, gid)
                snap_know = game_knowledge(conn, gid)
            conn.execute(
                insert(turns).values(
                    id=tid,
                    game=gid,
                    base=data.version,
                    message=data.message,
                    answer=outcome.answer,
                    action=outcome.action,
                    before=ctx.before,
                    sequence=ctx.sequence if immediate else None,
                    snapshot=pack_snapshot(ctx.state, snap_cards, snap_rels, snap_know),
                    created=datetime.now(UTC).isoformat(),
                )
            )
            conn.execute(
                insert(generation_settings).values(
                    turn_id=tid,
                    requested=requested_settings,
                    model=outcome.model,
                )
            )
    except IntegrityError:
        with db_engine.connect() as conn:
            return replay(
                conn,
                conn.execute(select(turns).where(turns.c.id == tid)).mappings().one(),
                gid,
                data,
                requested_settings,
            )
    return draft_result(tid, outcome.answer, ctx.state, outcome.action)


def _sweep_stale_drafts(conn, gid: str, revision: int) -> int:
    """Delete drafts whose base is already behind, they can never be committed.

    A draft commits only while ``games.revision == turn.base``; once the head
    moved past its base the row is dead weight (the UI does not show it either).
    """
    stale = select(turns.c.id).where(
        turns.c.game == gid,
        turns.c.sequence.is_(None),
        turns.c.base < revision,
    )
    conn.execute(
        delete(generation_settings).where(generation_settings.c.turn_id.in_(stale))
    )
    return conn.execute(
        delete(turns).where(
            turns.c.game == gid,
            turns.c.sequence.is_(None),
            turns.c.base < revision,
        )
    ).rowcount


def _log_turn(gid: str, model: str, result: Mapping[str, Any]) -> None:
    """One INFO line per generated turn: ids and counters only, never text or keys."""
    _log.info(
        "turn game=%s draft=%s model=%s tokens=%s estimated=%s blocked=%s",
        gid,
        result.get("id"),
        model or "движок",
        result.get("tokens", 0),
        bool(result.get("estimated_tokens")),
        bool(result.get("blocked")),
    )


def generate_turn(
    gid: str,
    data: ChatInput,
    *,
    immediate: bool = False,
    world_id: str | None = None,
    engine: Engine | None = None,
) -> dict[str, Any]:
    db_engine = _resolve_engine(engine)
    requested_settings = _validate_turn_input(data, immediate=immediate)
    tid = str(data.id)

    with db_engine.connect() as conn:
        old = conn.execute(select(turns).where(turns.c.id == tid)).mappings().first()
        if old:
            result = replay(conn, old, gid, data, requested_settings)
            _log_turn(gid, data.generation.effective_model(), result)
            return result
    # Reconciliation publishes a new head revision the client has never seen,
    # so adopt it before the context guard compares versions.
    reconciled = history_edits.reconcile_pending(db_engine, gid, data)
    if reconciled is not None:
        data.version = reconciled
    with db_engine.begin() as conn:
        # Loading a game is the cheap moment to drop drafts orphaned by the head.
        # view_game stays read-only on purpose: it is the per-render hot path.
        _sweep_stale_drafts(conn, gid, game_row(conn, gid)["revision"])
    with db_engine.connect() as conn:
        ctx = _load_turn_context(conn, gid, data, world_id)

    # LLM and state transition execution strictly outside any DB transaction.
    try:
        outcome = _execute_turn(data, ctx, ctx.world)
        ctx.state["minutes"] = ctx.state.get("minutes", 0) + outcome.elapsed
        if not outcome.action.get("blocked"):
            _record_events(ctx, outcome, data)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error

    if data.replaces:
        outcome.action["replaces"] = str(data.replaces)

    result = _persist_turn(
        db_engine,
        gid,
        tid,
        data,
        requested_settings,
        outcome,
        ctx,
        immediate=immediate,
    )
    _log_turn(gid, outcome.model, result)
    return result


def commit_turn(
    gid: str,
    tid: str,
    world_id: str | None = None,
    engine: Engine | None = None,
) -> dict[str, Any]:
    db_engine = _resolve_engine(engine)
    with db_engine.begin() as conn:
        row = turn_row(conn, gid, tid)
        if not row:
            branch_version = conn.execute(
                select(turns.c.sequence)
                .join(branch_origins, branch_origins.c.source_turn == turns.c.id)
                .where(branch_origins.c.game == tid, branch_origins.c.parent == gid)
            ).scalar_one_or_none()
            if branch_version is not None:
                return {"branch": tid, "version": branch_version}
            # The draft may have been swept after the head moved past its base,
            # which is the same situation as a lost commit race.
            raise HTTPException(409, "Черновик не найден. Обновите сцену.")
        if row["action"].get("blocked"):
            raise HTTPException(
                422, "Исправьте изменения состояния перед принятием хода."
            )
        if row["action"].get("replaces") and row["sequence"] is None:
            game = game_row(conn, gid)
            world = _base_world_for_game(game, world_id)
            return commit_branch(conn, gid, row, world)
        next_version = row["base"] + 1
        if row["sequence"] is None:
            world_state, _, _, _ = unpack_snapshot(row["snapshot"])
            changed = conn.execute(
                update(games)
                .where(games.c.id == gid, games.c.revision == row["base"])
                .values(revision=next_version, state=world_state)
            )
            if changed.rowcount:
                snap_cards = _stored_cards(conn, gid)
                snap_rels = game_relationships(conn, gid)
                snap_know = game_knowledge(conn, gid)
                last_sequence = conn.execute(
                    select(turns.c.sequence).where(turns.c.game == gid, turns.c.sequence.is_not(None))
                    .order_by(turns.c.sequence.desc()).limit(1)
                ).scalar() or 0
                saved = conn.execute(
                    update(turns)
                    .where(turns.c.id == tid)
                    .values(
                        sequence=last_sequence + 1,
                        snapshot=pack_snapshot(
                            world_state, snap_cards, snap_rels, snap_know
                        ),
                    )
                )
                if not saved.rowcount:
                    raise HTTPException(409, "Ход отменён.")
                # Every other draft of this game targets a base below the new
                # head, so it is uncommittable by construction; drop it here
                # instead of leaving dead rows behind (the committed turn now
                # has a sequence and is never matched).
                _sweep_stale_drafts(conn, gid, next_version)
            elif (
                conn.execute(select(turns.c.sequence).where(turns.c.id == tid)).scalar()
                is None
            ):
                raise HTTPException(409, "Другой ход уже сохранён. Обновите сцену.")
    return {"version": next_version}


def _normalize_card_row_for_insert(row: dict[str, Any], gid: str) -> dict[str, Any]:
    return {
        "game": gid,
        "character": row["character"],
        "description": row["description"],
        "voice": row["voice"],
        "revision": row["revision"],
        "name": row.get("name"),
        "location": row.get("location"),
        "personality": row.get("personality", ""),
        "mes_example": row.get("mes_example", ""),
        "system_prompt": row.get("system_prompt", ""),
        "post_history_instructions": row.get("post_history_instructions", ""),
        "character_book": row.get("character_book"),
        "source_card_id": row.get("source_card_id"),
        "is_custom": row.get("is_custom", 0),
        "goals": row.get("goals"),
        "principles": row.get("principles"),
    }


def commit_branch(
    conn,
    gid: str,
    variant: Mapping[str, Any],
    world: WorldTemplate,
    *, prefix=None,
) -> dict[str, Any]:
    tid = variant["id"]
    source = turn_row(conn, gid, variant["action"]["replaces"])
    if not source or source["sequence"] is None:
        raise HTTPException(404, "Сохранённый ход не найден.")
    game = game_row(conn, gid)
    # Serialize branch publication with turns committed to the source.
    locked = conn.execute(
        update(games)
        .where(games.c.id == gid, games.c.revision == variant["base"])
        .values(revision=games.c.revision)
    )
    existing = conn.execute(
        select(branch_origins.c.game).where(branch_origins.c.game == tid)
    ).scalar_one_or_none()
    result = {"branch": tid, "version": source["sequence"]}
    if existing:
        return result
    if not locked.rowcount:
        raise HTTPException(409, "Прохождение изменилось. Обновите сцену.")
    if not conn.execute(
        update(turns).where(turns.c.id == tid).values(base=turns.c.base)
    ).rowcount:
        raise HTTPException(409, "Ход отменён.")

    cutoff = source["sequence"]
    variant_world_state, _, _, _ = unpack_snapshot(variant["snapshot"])

    conn.execute(
        insert(games).values(
            id=tid,
            name=f'{game["name"][:65]} · ветка {tid[:6]}',
            world_id=game.get("world_id") or world.id,
            world_version=game["world_version"],
            world_config=deepcopy(game.get("world_config")),
            player_card_id=game.get("player_card_id"),
            revision=cutoff,
            state=variant_world_state,
        )
    )
    conn.execute(
        insert(branch_origins).values(game=tid, parent=gid, source_turn=source["id"])
    )

    if prefix is None:
        prefix = (
            conn.execute(
                select(turns)
                .where(turns.c.game == gid, turns.c.sequence < cutoff)
                .order_by(turns.c.sequence)
            ).mappings().all()
        )

    _, branch_cards, branch_rels, branch_know = unpack_snapshot(variant["snapshot"])
    branch_cards = branch_cards or []
    branch_rels = world.default_relationships if branch_rels is None else branch_rels
    branch_know = branch_know or []

    if branch_cards:
        conn.execute(
            insert(character_cards),
            [_normalize_card_row_for_insert(row, tid) for row in branch_cards],
        )
    if branch_rels:
        conn.execute(
            insert(relationships),
            [dict(row) | {"game": tid} for row in branch_rels],
        )
    if branch_know:
        conn.execute(
            insert(character_knowledge),
            [
                {
                    "id": str(uuid4()),
                    "game": tid,
                    "character": row["character"],
                    "fact": row["fact"],
                    "source": row.get("source", "player"),
                    "created": row.get("created", datetime.now(UTC).isoformat()),
                }
                for row in branch_know
            ],
        )

    for turn in [*prefix, variant]:
        turn_id = str(uuid4())
        action = {
            key: value for key, value in turn["action"].items() if key != "replaces"
        }
        snapshot = (
            pack_snapshot(variant_world_state, branch_cards, branch_rels, branch_know)
            if turn is variant
            else turn["snapshot"]
        )
        sequence = turn["sequence"] or cutoff
        conn.execute(
            insert(turns).values(
                dict(turn)
                | {
                    "id": turn_id,
                    "game": tid,
                    "action": action,
                    "snapshot": snapshot,
                    "sequence": sequence,
                    "base": sequence - 1,
                }
            )
        )
        settings = (
            conn.execute(
                select(generation_settings).where(
                    generation_settings.c.turn_id == turn["id"]
                )
            )
            .mappings()
            .first()
        )
        if settings:
            conn.execute(
                insert(generation_settings).values(dict(settings) | {"turn_id": turn_id})
            )
    return result


def cancel_draft(
    gid: str,
    tid: str,
    engine: Engine | None = None,
) -> dict[str, str]:
    db_engine = _resolve_engine(engine)
    with db_engine.begin() as conn:
        conn.execute(
            delete(turns).where(
                turns.c.id == tid,
                turns.c.game == gid,
                turns.c.sequence.is_(None),
                ~select(branch_origins.c.game)
                .where(branch_origins.c.game == tid)
                .exists(),
            )
        )
    return {"id": tid}


def _game_subtree(conn, gid: str) -> list[str]:
    """Collect a game and every branch published from it, descendants included."""
    ids = {gid}
    pending = [gid]
    while pending:
        current = pending.pop()
        children = conn.execute(
            select(branch_origins.c.game).where(branch_origins.c.parent == current)
        ).scalars()
        for child in children:
            if child not in ids:
                ids.add(child)
                pending.append(child)
    return sorted(ids)


def delete_game(
    gid: str,
    *,
    branches: bool = False,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Delete a game with all of its turns and records.

    ``branches=False`` refuses to delete a game that has child branches;
    ``branches=True`` deletes the whole descendant subtree. Order matters:
    ``branch_origin`` and ``replay_quote`` reference turns and games, and
    ``turn.game`` has no foreign key, so turns are always removed explicitly.
    """
    db_engine = _resolve_engine(engine)
    with db_engine.begin() as conn:
        game_row(conn, gid)
        children = conn.execute(
            select(branch_origins.c.game).where(branch_origins.c.parent == gid)
        ).scalars().all()
        if children and not branches:
            raise HTTPException(
                409,
                "У прохождения есть ветки. Подтвердите удаление вместе с ветками.",
            )
        ids = _game_subtree(conn, gid)
        turn_ids = select(turns.c.id).where(turns.c.game.in_(ids))
        conn.execute(
            delete(branch_origins).where(
                branch_origins.c.game.in_(ids) | branch_origins.c.parent.in_(ids)
            )
        )
        conn.execute(delete(replay_quotes).where(replay_quotes.c.game.in_(ids)))
        conn.execute(
            delete(generation_settings).where(
                generation_settings.c.turn_id.in_(turn_ids)
            )
        )
        conn.execute(delete(turns).where(turns.c.game.in_(ids)))
        conn.execute(delete(character_cards).where(character_cards.c.game.in_(ids)))
        conn.execute(delete(relationships).where(relationships.c.game.in_(ids)))
        conn.execute(
            delete(character_knowledge).where(character_knowledge.c.game.in_(ids))
        )
        conn.execute(delete(games).where(games.c.id.in_(ids)))
    return {"id": gid, "deleted": ids}
