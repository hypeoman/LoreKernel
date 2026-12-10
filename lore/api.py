"""FastAPI application and HTTP routes for LoreKernel."""

import logging
from contextlib import asynccontextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Literal
from urllib.parse import unquote, urlsplit
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from lore import db as database
from lore import engine, history, llm
from lore.models import (
    AuthorStateEdit,
    CardEdit,
    CastAddInput,
    ChatInput,
    ConnectionCheck,
    EditRequest,
    ForkRequest,
    Game,
    HistoryOptions,
    KnowledgeCreate,
    PlayerCardCreate,
    PlayerCardEdit,
    RelationshipEdit,
    SwitchPlayerCard,
)

#: Hard cap for uploaded card bodies (10 MB card + header/json overhead).
MAX_UPLOAD_BYTES = 12 * 1024 * 1024

#: Content types accepted by the import endpoint (parameters are stripped).
ALLOWED_IMPORT_CONTENT_TYPES = frozenset(
    {
        "image/png",
        "application/json",
        "application/octet-stream",
        "text/plain",
    }
)

_request_id: ContextVar[str] = ContextVar("request_id", default="-")


class RequestIdFilter(logging.Filter):
    """Inject the current request id into every log record."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = _request_id.get()
        return True


def _configure_logging() -> None:
    root = logging.getLogger()
    if root.handlers:
        return
    handler = logging.StreamHandler()
    handler.setFormatter(
        logging.Formatter(
            "%(asctime)s %(levelname)s [%(name)s] rid=%(request_id)s %(message)s"
        )
    )
    handler.addFilter(RequestIdFilter())
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    # Library chatter: keep warnings/errors only, no per-request noise.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


_configure_logging()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    database.ensure_schema(database.db)
    yield
    database.db.dispose()


app = FastAPI(title="LoreKernel", lifespan=lifespan)


@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    request_id = uuid4().hex[:12]
    token = _request_id.set(request_id)
    try:
        response = await call_next(request)
    finally:
        _request_id.reset(token)
    response.headers["X-Request-ID"] = request_id
    return response


# --- Human readable validation errors ---

_VALIDATION_TEXT: dict[str, str] = {
    "missing": "обязательное поле не заполнено",
    "extra_forbidden": "неизвестное поле",
    "string_too_long": "слишком длинное значение",
    "string_too_short": "слишком короткое значение",
    "string_type": "ожидается строка",
    "string_unicode": "ожидается строка",
    "int_parsing": "ожидается целое число",
    "int_type": "ожидается целое число",
    "int_from_float": "ожидается целое число",
    "float_parsing": "ожидается число",
    "float_type": "ожидается число",
    "bool_parsing": "ожидается true или false",
    "bool_type": "ожидается true или false",
    "list_type": "ожидается список",
    "dict_type": "ожидается объект",
    "literal_error": "недопустимое значение",
    "uuid_parsing": "некорректный идентификатор",
    "uuid_type": "некорректный идентификатор",
    "uuid_version": "некорректный идентификатор",
    "json_invalid": "некорректный JSON",
    "json_type": "некорректный JSON",
    "too_long": "слишком длинный список",
    "too_short": "слишком короткий список",
    "greater_than": "значение слишком маленькое",
    "greater_than_equal": "значение слишком маленькое",
    "less_than": "значение слишком большое",
    "less_than_equal": "значение слишком большое",
}


def _field_path(loc: tuple | list) -> str:
    parts = [
        str(part)
        for part in loc
        if part not in ("body", "query", "path", "header", "cookie")
    ]
    return ".".join(parts)


def _human_message(item: dict) -> str:
    message = (item.get("msg") or "").strip()
    for prefix in ("Value error, ", "Assertion failed, "):
        if message.startswith(prefix):
            message = message[len(prefix) :]
            break
    text = _VALIDATION_TEXT.get(item.get("type", ""))
    path = _field_path(item.get("loc") or ())
    if text is None:
        return f"{path}: {message}" if path and message else (message or text or "")
    return f"{path}: {text}" if path else text


@app.exception_handler(RequestValidationError)
async def validation_error(_request: Request, error: RequestValidationError):
    return JSONResponse(
        status_code=422,
        content={
            "detail": [
                {
                    "loc": item["loc"],
                    "msg": _human_message(item),
                    "type": item["type"],
                }
                for item in error.errors()
            ]
        },
    )


# --- Imported SillyTavern cards ---


@app.get("/api/cards")
def list_cards():
    return engine.list_imported_cards()


@app.post("/api/cards/import", status_code=201)
async def import_card_upload(request: Request):
    declared = request.headers.get("content-length")
    if declared:
        try:
            declared_bytes = int(declared)
        except ValueError:
            declared_bytes = None
        if declared_bytes is not None and declared_bytes > MAX_UPLOAD_BYTES:
            raise HTTPException(
                413, "Файл слишком большой: превышен допустимый размер."
            )

    content_type = request.headers.get("content-type", "")
    base_type = content_type.split(";", 1)[0].strip().lower()
    if base_type and base_type not in ALLOWED_IMPORT_CONTENT_TYPES:
        raise HTTPException(
            415,
            "Недопустимый тип файла: ожидается PNG-карточка, JSON или текст.",
        )

    origin = request.headers.get("origin")
    if origin and urlsplit(origin).netloc.lower() != request.url.netloc.lower():
        raise HTTPException(403, "Запрос отклонён: несовпадение Origin.")

    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > MAX_UPLOAD_BYTES:
            raise HTTPException(
                413, "Файл слишком большой: превышен допустимый размер."
            )
        chunks.append(chunk)

    raw = b"".join(chunks)
    filename = unquote(request.headers.get("x-filename", ""))
    return engine.import_card(raw, filename=filename, content_type=content_type)


@app.get("/api/cards/{card_id}")
def get_card(card_id: str):
    return engine.get_imported_card(card_id)


@app.get("/api/cards/{card_id}/portrait")
def get_card_portrait(card_id: str):
    data = engine.get_imported_card_portrait(card_id)
    return Response(
        content=data,
        media_type="image/png",
        headers={"Cache-Control": "public, max-age=3600"},
    )


@app.delete("/api/cards/{card_id}")
def delete_card(card_id: str):
    return engine.delete_imported_card(card_id)


# --- Player cards / personas ---


@app.get("/api/player-cards")
def list_player_cards():
    return engine.list_player_cards()


@app.post("/api/player-cards", status_code=201)
def create_player_card(data: PlayerCardCreate):
    return engine.create_player_card(data)


@app.post("/api/player-cards/{card_id}")
def edit_player_card(card_id: str, data: PlayerCardEdit):
    return engine.edit_player_card(card_id, data)


@app.delete("/api/player-cards/{card_id}")
def delete_player_card(card_id: str):
    return engine.delete_player_card(card_id)


# --- Games & turns ---


class ProbeReply(BaseModel):
    """Minimal schema used to verify structured-output support."""

    ok: Literal["ok"]


@app.post("/api/games/check-connection")
def check_connection(data: ConnectionCheck):
    try:
        if data.generation.output == "structured":
            llm.chat_reply(
                [{"role": "user", "content": 'Reply with {"ok": "ok"}.'}],
                data.generation,
                data.connection,
                schema=ProbeReply,
            )
        else:
            llm.chat_reply(
                [{"role": "user", "content": "Reply with OK."}],
                data.generation,
                data.connection,
            )
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    return {"ok": True}


@app.get("/api/games")
def listing():
    return engine.list_games()


@app.post("/api/games", status_code=201)
def create(data: Game):
    return engine.create_game(data)


@app.get("/api/games/{gid}")
def view(gid: str):
    return engine.view_game(gid)


@app.delete("/api/games/{gid}", response_model=None)
def delete_game(gid: str, branches: bool = False):
    return engine.delete_game(gid, branches=branches)


@app.get("/api/games/{gid}/author")
def author_view(gid: str):
    return engine.author_view(gid)


@app.post("/api/games/{gid}/author/state")
def edit_author_state(gid: str, data: AuthorStateEdit):
    return engine.edit_author_state(gid, data)


@app.post("/api/games/{gid}/player-card")
def switch_player_card(gid: str, data: SwitchPlayerCard):
    return engine.switch_player_card(gid, data)


@app.post("/api/games/{gid}/cast")
def add_to_cast(gid: str, data: CastAddInput):
    return engine.add_to_cast(gid, data)


@app.delete("/api/games/{gid}/cast/{character}")
def remove_from_cast(gid: str, character: str):
    return engine.remove_from_cast(gid, character)


@app.post("/api/games/{gid}/knowledge")
def add_knowledge(gid: str, data: KnowledgeCreate):
    return engine.add_knowledge(gid, data)


@app.delete("/api/games/{gid}/knowledge/{knowledge_id}")
def delete_knowledge(gid: str, knowledge_id: str):
    return engine.delete_knowledge(gid, knowledge_id)


@app.post("/api/games/{gid}/relationships")
def edit_relationship(gid: str, data: RelationshipEdit):
    return engine.edit_relationship(gid, data)


@app.post("/api/games/{gid}/characters/{character}")
def edit_card(gid: str, character: str, data: CardEdit):
    return engine.edit_card(gid, character, data)


@app.post("/api/games/{gid}/chat")
def chat(gid: str, data: ChatInput):
    engine.generate_turn(gid, data, immediate=True)
    return engine.view_game(gid)


@app.post("/api/games/{gid}/draft")
def draft(gid: str, data: ChatInput):
    return engine.generate_turn(gid, data)


@app.post("/api/games/{gid}/commit/{tid}")
def commit(gid: str, tid: str):
    return engine.commit_turn(gid, tid)


@app.post("/api/games/{gid}/cancel/{tid}")
def cancel(gid: str, tid: str):
    return engine.cancel_draft(gid, tid)


@app.post("/api/games/{gid}/history/{tid}/save")
def edit_answer(gid: str, tid: str, data: EditRequest):
    return history.save_edit(gid, tid, data)


@app.post("/api/games/{gid}/history/{tid}/keep-state")
def keep_state(gid: str, tid: str, data: EditRequest):
    return history.save_edit(gid, tid, data, keep_state=True)


@app.post("/api/games/{gid}/history/{tid}/branch")
def fork_answer(gid: str, tid: str, data: ForkRequest):
    return history.fork_edit(gid, tid, data)


@app.post("/api/games/{gid}/history/{tid}/estimate")
def estimate_replay(gid: str, tid: str, data: ForkRequest):
    return history.quote_replay(gid, tid, data)


@app.post("/api/games/{gid}/replay/{qid}/confirm")
def confirm_replay(gid: str, qid: str, data: HistoryOptions):
    return history.confirm_replay(gid, qid, data)


@app.post("/api/games/{gid}/replay/{qid}/cancel")
def cancel_replay(gid: str, qid: str):
    return history.cancel_replay(gid, qid)


if Path("dist").is_dir():
    app.mount("/", StaticFiles(directory="dist", html=True), name="client")
