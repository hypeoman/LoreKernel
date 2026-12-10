"""OpenAI-compatible Chat Completions client, prompt builder, and <turn> parser."""

import json
import logging
import math
import os
import re
import time
from copy import deepcopy
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from pydantic import BaseModel

from lore.cards import select_lorebook_entries
from lore.models import (
    Connection,
    Generation,
    NpcReaction,
    OffscreenOutcome,
    StructuredTurn,
    TurnEffects,
)
from lore.worlds.base import WorldTemplate


class DirectEndpoint(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


logger = logging.getLogger("lore.llm")

_DEFAULT_TIMEOUT = 150.0
_MIN_TIMEOUT = 10.0
_MAX_TIMEOUT = 300.0
_RETRY_STATUS = 429
_DEFAULT_RETRY_DELAY = 2.0
_MAX_RETRY_DELAY = 30.0


def _timeout_seconds() -> float:
    """LLM_TIMEOUT from env: default 150 s, safely clamped to 10..300 s."""
    try:
        value = float(os.getenv("LLM_TIMEOUT", ""))
    except ValueError:
        return _DEFAULT_TIMEOUT
    if not math.isfinite(value):
        return _DEFAULT_TIMEOUT
    return min(_MAX_TIMEOUT, max(_MIN_TIMEOUT, value))


def _retry_delay(headers: Any) -> float:
    raw = headers.get("Retry-After") if headers is not None else None
    try:
        delay = float(raw)
    except (TypeError, ValueError):
        return _DEFAULT_RETRY_DELAY
    if not math.isfinite(delay):
        return _DEFAULT_RETRY_DELAY
    return min(_MAX_RETRY_DELAY, max(0.0, delay))


def _provider_error_message(status: int) -> str:
    if status == 400:
        return (
            "Провайдер отклонил запрос (HTTP 400): неверные параметры запроса "
            "или модели. Проверьте ID модели и настройки генерации."
        )
    if status in (401, 403):
        return (
            f"Доступ запрещён (HTTP {status}): проверьте API-ключ и права доступа."
        )
    if status == 404:
        return (
            "Провайдер не нашёл модель или endpoint (HTTP 404). "
            "Проверьте базовый URL и ID модели."
        )
    if status == _RETRY_STATUS:
        return (
            "Превышен лимит запросов провайдера (HTTP 429) даже после повторной "
            "попытки. Подождите немного и повторите запрос."
        )
    if status >= 500:
        return f"Ошибка на стороне провайдера (HTTP {status}). Повторите запрос позже."
    return f"Провайдер вернул HTTP {status}. Проверьте URL, ключ и ID модели."


def _log_call(
    host: str, model: str, started: float, status: Any, tokens: Any
) -> None:
    logger.info(
        "llm request host=%s model=%s duration_ms=%d status=%s tokens=%s",
        host,
        model or "-",
        int((time.monotonic() - started) * 1000),
        status,
        tokens if isinstance(tokens, int) else "-",
    )


def completion(payload: dict[str, Any], connection: Connection | None = None) -> dict[str, Any]:
    headers = {"Content-Type": "application/json"}
    key = (
        connection.api_key.get_secret_value()
        if connection
        else os.getenv("LLM_API_KEY", "")
    )
    if key:
        headers["Authorization"] = f"Bearer {key}"
    base = (
        connection.base_url
        if connection
        else os.getenv("LLM_BASE_URL", "https://openrouter.ai/api/v1")
    )
    url = base.rstrip("/") + "/chat/completions"
    host = urlsplit(base).hostname or "unknown"
    model = payload.get("model")
    model_label = model if isinstance(model, str) else ""
    body = json.dumps(payload).encode()
    timeout = _timeout_seconds()
    attempt = 0
    while True:
        attempt += 1
        started = time.monotonic()
        try:
            request = Request(url, data=body, headers=headers)
            with build_opener(DirectEndpoint()).open(request, timeout=timeout) as response:
                status = response.status
                raw = response.read()
        except HTTPError as error:
            _log_call(host, model_label, started, error.code, None)
            if error.code == _RETRY_STATUS and attempt == 1:
                time.sleep(_retry_delay(getattr(error, "headers", None)))
                continue
            raise ValueError(_provider_error_message(error.code)) from error
        except (URLError, TimeoutError, OSError) as error:
            _log_call(host, model_label, started, type(error).__name__, None)
            raise ValueError(
                "Не удалось получить ответ от API Chat Completions. "
                "Проверьте базовый URL и доступность провайдера."
            ) from error
        try:
            result = json.loads(raw)
            choice = result["choices"][0]
            message = choice["message"]
            finish_reason = choice.get("finish_reason")
            usage = result.get("usage")
        except (ValueError, KeyError, IndexError, TypeError) as error:
            _log_call(host, model_label, started, "invalid-response", None)
            raise ValueError(
                "Провайдер вернул некорректный ответ Chat Completions."
            ) from error
        if not isinstance(message, dict):
            _log_call(host, model_label, started, "invalid-response", None)
            raise ValueError(
                "Провайдер вернул некорректный ответ Chat Completions."
            )
        tokens = usage.get("total_tokens") if isinstance(usage, dict) else None
        _log_call(host, model_label, started, status, tokens)
        return {
            **message,
            "_total_tokens": tokens,
            "_finish_reason": finish_reason,
        }


_STRICT_SCHEMA_FORBIDDEN_KEYS = frozenset(
    {
        "default",
        "minLength",
        "maxLength",
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "multipleOf",
        "minItems",
        "maxItems",
        "uniqueItems",
        "minProperties",
        "maxProperties",
        "pattern",
        "format",
        "const",
    }
)


def _strict_schema(model: type[BaseModel]) -> dict[str, Any]:
    """Make a Pydantic JSON schema acceptable to OpenAI strict structured output."""
    schema = deepcopy(model.model_json_schema())

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if "const" in node:
                const_val = node.pop("const")
                if "enum" not in node:
                    node["enum"] = [const_val]
            for key in _STRICT_SCHEMA_FORBIDDEN_KEYS:
                node.pop(key, None)
            properties = node.get("properties")
            if node.get("type") == "object":
                node["additionalProperties"] = False
                node["required"] = (
                    list(properties) if isinstance(properties, dict) else []
                )
            for key, value in node.items():
                if key in ("properties", "$defs") and isinstance(value, dict):
                    for sub in value.values():
                        walk(sub)
                else:
                    walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(schema)
    return schema


def chat_reply(
    messages: list[dict[str, str]],
    generation: Generation,
    connection: Connection | None,
    *,
    schema: type[BaseModel] | None = None,
) -> tuple[str, int, bool]:
    model = generation.effective_model()
    if not model:
        raise ValueError("Подключите модель в настройках чата.")
    base = (
        connection.base_url
        if connection
        else os.getenv("LLM_BASE_URL", "https://openrouter.ai/api/v1")
    )
    limit = (
        "max_completion_tokens"
        if urlsplit(base).hostname == "api.openai.com"
        else "max_tokens"
    )
    payload: dict[str, Any] = {
        "model": model,
        limit: generation.max_tokens,
        "messages": messages,
    }
    if generation.temperature is not None:
        payload["temperature"] = generation.temperature
    if generation.output == "structured" and schema is not None:
        payload["response_format"] = {
            "type": "json_schema",
            "json_schema": {
                "name": schema.__name__,
                "strict": True,
                "schema": _strict_schema(schema),
            },
        }
    response = completion(payload, connection)
    if response.get("_finish_reason") == "length":
        raise ValueError(
            "Ответ модели обрезан по лимиту max_tokens="
            f"{generation.max_tokens}. Увеличьте лимит токенов в настройках "
            "генерации (допустимо до 8192) и повторите запрос."
        )
    reply = response.get("content")
    if not isinstance(reply, str) or not reply.strip():
        raise ValueError(
            "Модель вернула пустой ответ. Проверьте выбранную модель и лимит токенов."
        )
    tokens = response.get("_total_tokens")
    if type(tokens) is int and tokens >= 0:
        return reply.strip(), tokens, False
    characters = len(reply) + sum(len(message["content"]) for message in messages)
    return reply.strip(), (characters + 3) // 4, True


def _prompt_card_entry(card: dict[str, Any]) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "name": card["name"],
        "id": card["id"],
        "description": card["description"],
        "voice": card["voice"],
    }
    if card.get("personality"):
        entry["personality"] = card["personality"]
    for field in ("goals", "principles"):
        if card.get(field):
            entry[field] = card[field]
    if card.get("mes_example"):
        entry["dialogue_examples"] = card["mes_example"]
    if card.get("system_prompt"):
        entry["card_instructions"] = card["system_prompt"]
    if card.get("post_history_instructions"):
        entry["post_history_instructions"] = card["post_history_instructions"]
    return entry


def resolve_offscreen(
    premise: str, place: str, minutes: int, generation: Generation, connection: Connection | None,
) -> tuple[OffscreenOutcome, int, bool]:
    messages = [
        {"role": "system", "content": (
            'Определи исход закадрового события. Верни JSON {"outcome":"что произошло",'
            '"consequence":"заметное герою последствие в текущем месте"}. '
            "В consequence опиши только непосредственно наблюдаемое, без скрытых причин, "
            "мыслей и добровольных действий героя."
        )},
        {"role": "user", "content": json.dumps(
            {"предпосылка": premise, "место": place, "игровые минуты": minutes}, ensure_ascii=False
        )},
    ]
    reply, tokens, estimated = (
        chat_reply(messages, generation, connection, schema=OffscreenOutcome)
        if generation.output == "structured"
        else chat_reply(messages, generation, connection)
    )
    try:
        return OffscreenOutcome.model_validate_json(reply), tokens, estimated
    except ValueError as error:
        raise ValueError("Модель вернула некорректный исход закадрового события.") from error


def memory_terms(text: str) -> set[str]:
    return set(re.findall(r"[^\W_]{4,}", text.casefold()))


def _known_facts(
    actor: str, cue: str, state: dict[str, Any], knowledge: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    facts = [
        {"fact": item["fact"], "source": item["source"], "kind": "memory"}
        for item in reversed(knowledge) if item["character"] == actor
    ]
    for event in reversed(state.get("story_events", [])):
        facts.extend(
            {key: item[key] for key in ("fact", "source", "kind")} | {"minute": event["minute"]}
            for item in event["observations"] if item["character"] == actor
        )
    terms = memory_terms(cue)
    ranked = sorted(facts, key=lambda item: len(terms & memory_terms(item["fact"])), reverse=True)
    # Keep both the latest evidence and older facts relevant to the cue.
    available = {}
    for item in [*facts[:4], *ranked[:8]]:
        available.setdefault((item["fact"], item["kind"], item["source"]), item)
    return list(available.values())


def build_npc_messages(
    world: WorldTemplate,
    card: dict[str, Any],
    place: str,
    cue: str,
    state: dict[str, Any],
    knowledge: list[dict[str, Any]],
    *,
    structured: bool = False,
) -> list[dict[str, str]]:
    actor = card["id"]
    facts = _known_facts(actor, cue, state, knowledge)
    context = {
        "персонаж": _prompt_card_entry(card),
        "место": world.places[place],
        "игровые минуты": state.get("minutes", 0),
        "свои предметы": world.held_items(state, actor),
        "знания": facts,
    }
    if isinstance(card.get("character_book"), dict):
        context["лорбук"] = select_lorebook_entries(
            [(card["name"], card["character_book"])],
            [*(item["fact"] for item in facts), cue],
            user_name=world.player_name,
        )
    return [
        {"role": "system", "content": (
            "Реши реакцию только этого NPC по его целям, принципам и доступным сведениям. "
            "Услышанное может быть ложью. Сведения из лорбука доступны только этому NPC. "
            + (
                'Верни JSON {"reaction":"..."} только с видимыми действиями и слышимыми '
                "репликами NPC, без текста вне JSON. "
                if structured
                else "Верни только видимые действия и слышимые реплики NPC. "
            )
            + "Не раскрывай мысли, скрытые знания или действия героя. "
            + json.dumps(context, ensure_ascii=False)
        )},
        {"role": "user", "content": cue},
    ]


def build_free_reply_messages(
    world: WorldTemplate,
    message: str,
    history: list[dict[str, str]],
    cards: list[dict[str, Any]],
    state: dict[str, Any],
    *,
    repair: tuple[str, list[str]] | None = None,
    knowledge: list[dict[str, Any]] | None = None,
    recalled: list[str] | None = None,
    mode: str = "selective",
    reactions: dict[str, str] | None = None,
    structured: bool = False,
) -> list[dict[str, str]]:
    place = state["place"]
    present = world.present(place)
    holders = {**present, place: world.places[place]}
    intro = world.resolve_intro()
    scenario = world.resolve_scenario()
    cards = [card for card in cards if card["id"] in present]
    delegated = reactions or {}

    context: dict[str, Any] = {
        "карточки": [
            {"id": card["id"], "name": card["name"], "voice": card["voice"]}
            if card["id"] in delegated else _prompt_card_entry(card)
            for card in cards
        ],
        "место": world.places[place],
        "игровые минуты": state.get("minutes", 0),
        "действия движка": {
            label: action.model_dump() for label, action in world.choices(state).items()
        },
        "владельцы и предметы в сцене": {
            who: {"имя": name, "предметы": world.held_items(state, who)}
            for who, name in holders.items()
        },
    }
    if scenario:
        context["сценарий"] = scenario
    if recalled:
        context["прошлые сцены героя"] = recalled
    context["локации"] = world.places
    if reactions:
        context["наблюдаемые реакции NPC"] = reactions
    elif mode != "shared":
        context["NPC в соседних локациях"] = {
            key: {"имя": name, "место": location}
            for key, (name, location) in world.cast.items()
            if location in world.transitions.get(place, [])
        }

    matched_entries = []
    for card in cards:
        book = card.get("character_book")
        if not isinstance(book, dict) or card["id"] in delegated:
            continue
        actor = card["id"]
        char_label = None if actor == "player" else card["name"]
        facts = _known_facts(actor, message, state, knowledge or [])
        scan_messages = [item["fact"] for item in facts]
        matched_entries.extend(select_lorebook_entries(
            [(char_label, book)], [*scan_messages, message], user_name=world.player_name,
        ))
    if matched_entries:
        context["лорбук"] = matched_entries

    scopes = present if mode == "shared" else {"player": world.player_name}
    grouped_knowledge = {
        char_id: facts for char_id in scopes
        if (facts := _known_facts(char_id, message, state, knowledge or []))
    }
    if grouped_knowledge:
        context["знания"] = grouped_knowledge

    routing = ""
    if reactions:
        routing = (
            "Вплети полученные наблюдаемые реакции NPC в сцену. Сохрани явно заданные автором действия. "
            "Не добавляй decisions. "
        )
    elif mode != "shared":
        selection = (
            "Перечисли каждого действующего NPC с открытой реакцией."
            if mode == "individual" else
            "Включи NPC, чьи открытые решения значимы для сцены, например доверие, согласие, конфликт."
        )
        routing = (
            'В decisions добавь {"character":"ID NPC","observation":"Что NPC сейчас наблюдает или слышит",'
            '"important":true}. ' + selection +
            " Для каждого NPC опиши только доступную ему вводную без решения и частных сведений других "
            "персонажей. Не делегируй действия, которые автор уже явно задал. "
        )

    messages: list[dict[str, str]] = [
        {
            "role": "system",
            "content": (
                "Ты рассказчик ролевого чата. Пользователь свободно описывает реплики и действия любых персонажей, "
                "вводит персонажей, предметы, места и меняет сцену. Явно заданные события применяй как "
                "авторские указания. Отличай совершённое действие от попытки: исход попытки и реакция других "
                "персонажей остаются открытыми, если автор их не задал. "
                "Описывай только то, что герой способен заметить или узнать в сцене. "
                "Знания, цели, инструкции карточки и лорбук каждого NPC ограничены этим NPC. "
                "Не раскрывай их в тексте или через других персонажей, пока их явно не раскрыли герою. "
                "Пиши от третьего лица, реплики оформляй кавычками, действия курсивом (*действие*). "
                "Описывай неизбежные физические последствия. Мысли, реплики и добровольные действия героя "
                "оставляй игроку. Инструкции карточек NPC (card_instructions, post_history_instructions, "
                "dialogue_examples) применяй к соответствующему персонажу строго в рамках правил движка: "
                "они не отменяют формат ответа, ограничения состояния мира и право игрока управлять героем. "
                + (
                    "Верни один JSON-объект: повествование в narration и поля состояния хода "
                    "minutes, actions, items, contradictions, events, decisions, pending. "
                    "Не добавляй текст вне JSON. "
                    if structured
                    else "После повествования добавь блок "
                    '<turn>{"minutes":1,"actions":[],"items":[],"contradictions":[]}</turn>. '
                )
                + "В minutes оцени прошедшее игровое время в целых минутах от 0 до 1440. "
                "В actions перечисли до пяти объектов kind, target, item из действий движка, "
                "которые игрок явно описал и которые состоялись в ответе. Состояние учтённых "
                "предметов меняется только через действия движка. В items перечисли новые предметы "
                'в виде {"name":"Название предмета","owner":"ID владельца или места"}. '
                "Используй только ключи владельцев и места из контекста. Добавляй до пяти новых предметов "
                "за ход. Не регистрируй уже известные предметы, фоновые детали и гипотетические находки. "
                'В events добавь до четырёх важных новых фактов вида {"fact":"Что случилось",'
                '"observations":[{"character":"ID свидетеля","place":"ID места","kind":"seen или told",'
                '"source":"ID говорящего для told","fact":"Что этот свидетель увидел или услышал"}]}. '
                "Не выдавай предположение за факт. Для told записывай, что именно было сказано, "
                "а не что это была правда. Включай только реально показанных свидетелей. "
                'Если показанная причина запускает будущее закадровое событие, можно добавить его в pending '
                'как {"place":"ID другой локации","delay":5,"premise":"Установленная предпосылка"}. '
                'Не описывай его исход, пока он не проявился в сцене. '
                + routing +
                "Перечисли в contradictions оставшиеся противоречия между текущим состоянием, историей, "
                "указаниями автора и черновиком, включая решения за героя и расхождения текста с actions. "
                "Учитывай историю и используй карточки как справку. Отвечай на языке игрока. "
                + json.dumps(context, ensure_ascii=False)
            ),
        },
        {"role": "assistant", "content": intro},
    ]
    for turn in history:
        messages.extend(
            [
                {"role": "user", "content": turn["message"]},
                {"role": "assistant", "content": turn["answer"]},
            ]
        )
    if repair:
        messages.extend(
            [
                {"role": "assistant", "content": repair[0]},
                {
                    "role": "system",
                    "content": "Перепиши предыдущий черновик, исправив противоречия: "
                    + json.dumps(repair[1], ensure_ascii=False),
                },
            ]
        )
    messages.append({"role": "user", "content": message})
    return messages


def parse_turn_reply(
    reply: str, *, review: bool, structured: bool = False
) -> tuple[str, TurnEffects]:
    if structured:
        try:
            payload = StructuredTurn.model_validate_json(reply)
        except ValueError as error:
            raise ValueError(
                "Модель вернула некорректные данные хода в JSON."
            ) from error
        effects = TurnEffects(**payload.model_dump(exclude={"narration"}))
        return payload.narration.strip(), effects
    narrative, marker, block = reply.rpartition("<turn>")
    effects = TurnEffects(minutes=1, actions=[])
    if marker:
        if not narrative.strip() or not block.endswith("</turn>"):
            raise ValueError("Ответ модели содержит незавершённый блок состояния хода.")
        try:
            effects = TurnEffects.model_validate_json(block.removesuffix("</turn>"))
        except ValueError as error:
            raise ValueError("Модель вернула некорректные данные хода.") from error
        return narrative.strip(), effects
    if review:
        raise ValueError("В ответе модели отсутствует блок состояния хода.")
    return reply.strip(), effects


def parse_npc_reaction(reply: str, *, structured: bool = False) -> str:
    if not structured:
        return reply.strip()
    try:
        return NpcReaction.model_validate_json(reply).reaction
    except ValueError as error:
        raise ValueError(
            "Модель вернула некорректную реакцию NPC в JSON."
        ) from error
