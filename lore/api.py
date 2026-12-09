"""FastAPI application and HTTP routes for LoreKernel."""

from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import unquote

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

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
    HistoryOptions,
    Game,
    KnowledgeCreate,
    PlayerCardCreate,
    PlayerCardEdit,
    RelationshipEdit,
    SwitchPlayerCard,
)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    database.ensure_schema(database.db)
    yield
    database.db.dispose()


app = FastAPI(title="LoreKernel", lifespan=lifespan)


@app.exception_handler(RequestValidationError)
async def validation_error(_request: Request, error: RequestValidationError):
    return JSONResponse(
        status_code=422,
        content={
            "detail": [
                {"loc": item["loc"], "msg": item["msg"], "type": item["type"]}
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
    raw = await request.body()
    filename = unquote(request.headers.get("x-filename", ""))
    content_type = request.headers.get("content-type", "")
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


@app.post("/api/games/check-connection")
def check_connection(data: ConnectionCheck):
    try:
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
