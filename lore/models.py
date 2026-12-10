"""Pydantic schemas and domain models for LoreKernel."""

from dataclasses import dataclass
import ipaddress
import os
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator


class ManualNpcInput(BaseModel, extra="forbid", str_strip_whitespace=True):
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=16000)
    voice: str = Field(default="", max_length=2000)
    personality: str = Field(default="", max_length=3000)
    location: str | None = Field(default=None, max_length=80)


class CustomWorldInput(BaseModel, extra="forbid", str_strip_whitespace=True):
    world_name: str = Field(min_length=1, max_length=80)
    intro: str = Field(min_length=1, max_length=8000)
    scenario: str = Field(default="", max_length=8000)
    places: list[Annotated[str, Field(min_length=1, max_length=80)]] = Field(
        default_factory=lambda: ["Начальная сцена"],
        min_length=1,
        max_length=20,
    )
    characters: list[ManualNpcInput] = Field(default_factory=list, max_length=20)
    imported_card_ids: list[str] = Field(default_factory=list, max_length=20)


class Game(BaseModel, extra="forbid"):
    name: str | None = Field(default=None, max_length=80)
    world_id: str | None = Field(default=None, max_length=80)
    card_id: str | None = Field(default=None, max_length=80)
    greeting_index: int = Field(default=0, ge=0, le=500)
    place_name: str | None = Field(default=None, max_length=80)
    player_card_id: str | None = Field(default=None, max_length=80)
    custom_world: CustomWorldInput | None = None

    @model_validator(mode="after")
    def validate_source_and_name(self) -> "Game":
        if self.card_id is not None and self.custom_world is not None:
            raise ValueError("Выберите один способ создания мира: карточка или ручная сборка.")
        if self.name is not None:
            stripped = self.name.strip()
            if not stripped:
                raise ValueError("Название прохождения не может быть пустым.")
            self.name = stripped
        if self.name is None and self.card_id is None and self.custom_world is None:
            raise ValueError("Укажите название прохождения.")
        return self


class PlayerCardCreate(BaseModel, extra="forbid", str_strip_whitespace=True):
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=4000)
    voice: str = Field(default="", max_length=1000)


class PlayerCardEdit(BaseModel, extra="forbid", str_strip_whitespace=True):
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=4000)
    voice: str = Field(default="", max_length=1000)
    revision: int = Field(ge=0)


class SwitchPlayerCard(BaseModel, extra="forbid"):
    player_card_id: str | None = Field(default=None, max_length=80)


class AuthorStateEdit(BaseModel, extra="forbid"):
    version: int = Field(ge=0)
    place: str | None = Field(default=None, max_length=80)
    minutes: int | None = Field(default=None, ge=0, le=10_000_000)


class CastAddInput(BaseModel, extra="forbid", str_strip_whitespace=True):
    card_id: str | None = Field(default=None, max_length=80)
    name: str | None = Field(default=None, min_length=1, max_length=80)
    description: str = Field(default="", max_length=16000)
    voice: str = Field(default="", max_length=2000)
    personality: str = Field(default="", max_length=3000)
    location: str | None = Field(default=None, max_length=80)

    @model_validator(mode="after")
    def validate_card_or_manual(self) -> "CastAddInput":
        if not self.card_id and not self.name:
            raise ValueError("Выберите импортированную карточку или укажите имя персонажа.")
        return self


class KnowledgeCreate(BaseModel, extra="forbid", str_strip_whitespace=True):
    character: str = Field(default="player", min_length=1, max_length=80)
    fact: str = Field(min_length=1, max_length=1000)
    source: str = Field(default="player", min_length=1, max_length=80)


class Generation(BaseModel, extra="forbid"):
    model: str | None = Field(default=None, max_length=200)
    temperature: float | None = Field(default=None, ge=0, le=2)
    max_tokens: int = Field(default=1100, ge=32, le=8192)
    npc_mode: Literal["shared", "selective", "individual"] = "selective"
    output: Literal["plain", "structured"] = "plain"

    def effective_model(self) -> str:
        return (
            os.getenv("LLM_MODEL", "").strip()
            if self.model is None
            else self.model.strip()
        )


class Connection(BaseModel, extra="forbid"):
    base_url: str = Field(max_length=1000)
    api_key: SecretStr = SecretStr("")

    @field_validator("base_url")
    @classmethod
    def validate_base(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        url = urlsplit(value)
        if (
            url.scheme not in ("http", "https")
            or not url.hostname
            or url.username is not None
            or url.query
            or url.fragment
        ):
            raise ValueError("Укажите базовый HTTP(S) URL API без ключа и параметров.")
        try:
            address = ipaddress.ip_address(url.hostname)
        except ValueError:
            address = None
        is_link_local = bool(
            address is not None
            and (
                address.is_link_local
                or (
                    isinstance(address, ipaddress.IPv6Address)
                    and address.ipv4_mapped is not None
                    and address.ipv4_mapped.is_link_local
                )
            )
        )
        if is_link_local:
            raise ValueError(
                "Адрес из link-local диапазона (169.254.0.0/16, fe80::/10) запрещён. "
                "Укажите адрес локальной модели или провайдера API."
            )
        return value


class NewItem(BaseModel, extra="forbid", str_strip_whitespace=True):
    name: str = Field(min_length=1, max_length=100)
    owner: str = Field(max_length=80)


class InventoryEdit(BaseModel, extra="forbid", str_strip_whitespace=True):
    kind: Literal["create", "update", "move", "delete"]
    item: str = Field(default="", max_length=80)
    name: str = Field(default="", max_length=100)
    owner: str = Field(default="", max_length=80)

    @model_validator(mode="after")
    def validate_required_fields(self) -> "InventoryEdit":
        if self.kind == "create" and not self.name:
            raise ValueError("Для создания предмета укажите название (поле name).")
        if self.kind == "update" and (not self.item or not self.name):
            raise ValueError(
                "Для изменения предмета укажите сам предмет (item) и новое название (name)."
            )
        if self.kind in ("move", "delete") and not self.item:
            raise ValueError("Для перемещения или удаления предмета укажите предмет (item).")
        return self


class Action(BaseModel, extra="forbid"):
    kind: Literal["talk", "give", "take", "drop", "move", "look", "narrative"]
    target: str = Field(max_length=80)
    item: str = Field(max_length=80)


class Observation(BaseModel, extra="forbid", str_strip_whitespace=True):
    character: str = Field(min_length=1, max_length=80)
    place: str = Field(min_length=1, max_length=80)
    kind: Literal["seen", "told"]
    source: str = Field(default="", max_length=80)
    fact: str = Field(min_length=1, max_length=500)


class StoryEvent(BaseModel, extra="forbid", str_strip_whitespace=True):
    fact: str = Field(min_length=1, max_length=500)
    observations: list[Observation] = Field(default_factory=list, max_length=12)


class NpcDecision(BaseModel, extra="forbid", str_strip_whitespace=True):
    character: str = Field(min_length=1, max_length=80)
    observation: str = Field(min_length=1, max_length=500)
    important: bool = False


class PendingEvent(BaseModel, extra="forbid", str_strip_whitespace=True):
    place: str = Field(min_length=1, max_length=80)
    delay: int = Field(strict=True, ge=1, le=1440)
    premise: str = Field(min_length=1, max_length=500)


class OffscreenOutcome(BaseModel, extra="forbid", str_strip_whitespace=True):
    outcome: str = Field(min_length=1, max_length=500)
    consequence: str = Field(min_length=1, max_length=500)


class NpcReaction(BaseModel, extra="forbid", str_strip_whitespace=True):
    reaction: str = Field(min_length=1, max_length=1200)


class TurnEffects(BaseModel, extra="forbid"):
    minutes: int = Field(strict=True, ge=0, le=1440)
    actions: list[Action] = Field(max_length=5)
    items: list[NewItem] = Field(default_factory=list, max_length=5)
    contradictions: list[Annotated[str, Field(min_length=1, max_length=350)]] = Field(
        default_factory=list, max_length=5
    )
    events: list[StoryEvent] = Field(default_factory=list, max_length=4)
    decisions: list[NpcDecision] = Field(default_factory=list, max_length=20)
    pending: list[PendingEvent] = Field(default_factory=list, max_length=2)


class StructuredTurn(TurnEffects):
    """Native structured-output payload: narration plus turn state effects."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    narration: str = Field(min_length=1, max_length=32000)


@dataclass
class Reply:
    answer: str
    effects: TurnEffects
    created: list[str]
    tokens: int
    estimated_tokens: bool
    blocked: bool = False


class CardEdit(BaseModel, extra="forbid"):
    description: str = Field(max_length=16000)
    voice: str = Field(max_length=2000)
    revision: int = Field(ge=0)
    name: str | None = Field(default=None, min_length=1, max_length=80)
    personality: str | None = Field(default=None, max_length=3000)
    goals: str | None = Field(default=None, max_length=2000)
    principles: str | None = Field(default=None, max_length=2000)
    mes_example: str | None = Field(default=None, max_length=8000)
    system_prompt: str | None = Field(default=None, max_length=4000)
    post_history_instructions: str | None = Field(default=None, max_length=4000)
    location: str | None = Field(default=None, max_length=80)


class RelationshipEdit(BaseModel, extra="forbid", str_strip_whitespace=True):
    source: str = Field(max_length=80)
    target: str = Field(max_length=80)
    label: str | None = Field(default=None, min_length=1, max_length=120)


class EditRequest(BaseModel, extra="forbid", str_strip_whitespace=True):
    version: int = Field(ge=0)
    answer: str = Field(min_length=1, max_length=32000)


class HistoryOptions(BaseModel, extra="forbid"):
    generation: Generation = Field(default_factory=Generation)
    connection: Connection | None = None
    reconcile: Literal["ask", "model"] = "ask"


class ForkRequest(EditRequest, HistoryOptions):
    pass


class ChatInput(BaseModel, extra="forbid"):
    generation: Generation = Field(default_factory=Generation)
    id: UUID
    version: int = Field(ge=0)
    message: str = Field(min_length=1, max_length=2000, pattern=r"\S")
    connection: Connection | None = None
    scene_action: bool = False
    inventory_edit: InventoryEdit | None = None
    review: bool = False
    repair: UUID | None = None
    replaces: UUID | None = None
    reconcile: Literal["ask", "model"] = "ask"


class ConnectionCheck(BaseModel, extra="forbid"):
    connection: Connection | None = None
    generation: Generation
