"""SQLAlchemy schema and database engine helpers for LoreKernel."""

import os

from sqlalchemy import (
    JSON,
    Column,
    Engine,
    ForeignKey,
    Integer,
    LargeBinary,
    MetaData,
    String,
    Table,
    UniqueConstraint,
    create_engine,
    event,
    inspect,
    text,
)


def create_db_engine(url: str | None = None) -> Engine:
    resolved_url = url or os.getenv("DATABASE_URL", "sqlite:///lorekernel.db")
    engine = create_engine(resolved_url)
    if engine.dialect.name == "sqlite":

        @event.listens_for(engine, "connect")
        def configure_sqlite(connection, _):
            # Enforce declared cascades, wait out short writer bursts, and keep
            # readers unblocked by the single writer (WAL + NORMAL is durable
            # across process crashes, only a power loss can lose the last commit).
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA busy_timeout=30000")
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("PRAGMA synchronous=NORMAL")

    return engine


db = create_db_engine()

metadata = MetaData()

imported_cards = Table(
    "imported_card",
    metadata,
    Column("id", String, primary_key=True),
    Column("spec", String, nullable=False),
    Column("spec_version", String, nullable=False),
    Column("name", String, nullable=False),
    Column("description", String, nullable=False),
    Column("personality", String, nullable=False),
    Column("scenario", String, nullable=False),
    Column("first_mes", String, nullable=False),
    Column("alternate_greetings", JSON, nullable=False),
    Column("mes_example", String, nullable=False),
    Column("system_prompt", String, nullable=False),
    Column("post_history_instructions", String, nullable=False),
    Column("character_book", JSON, nullable=True),
    Column("tags", JSON, nullable=False),
    Column("creator", String, nullable=False),
    Column("creator_notes", String, nullable=False),
    Column("character_version", String, nullable=False),
    Column("raw_data", JSON, nullable=False),
    Column("portrait", LargeBinary, nullable=True),
    Column("created", String, nullable=False),
)

player_cards = Table(
    "player_card",
    metadata,
    Column("id", String, primary_key=True),
    Column("name", String, nullable=False),
    Column("description", String, nullable=False),
    Column("voice", String, nullable=False),
    Column("revision", Integer, nullable=False),
    Column("created", String, nullable=False),
)

games = Table(
    "game",
    metadata,
    Column("id", String, primary_key=True),
    Column("name", String, nullable=False),
    Column("world_id", String, nullable=False, server_default="last_ferry"),
    Column("world_version", Integer, nullable=False),
    Column("world_config", JSON, nullable=True),
    Column(
        "player_card_id",
        String,
        ForeignKey("player_card.id", ondelete="SET NULL"),
        nullable=True,
    ),
    Column("revision", Integer, nullable=False),
    Column("state", JSON, nullable=False),
)

turns = Table(
    "turn",
    metadata,
    Column("id", String, primary_key=True),
    Column("game", String, nullable=False),
    Column("base", Integer, nullable=False),
    Column("message", String, nullable=False),
    Column("answer", String, nullable=False),
    Column("previous_answer", String),
    Column("before", JSON),
    Column("action", JSON, nullable=False),
    Column("snapshot", JSON, nullable=False),
    Column("created", String, nullable=False),
    Column("sequence", Integer),
    UniqueConstraint("game", "sequence"),
)

generation_settings = Table(
    "turn_generation",
    metadata,
    Column(
        "turn_id", String, ForeignKey("turn.id", ondelete="CASCADE"), primary_key=True
    ),
    Column("requested", JSON, nullable=False),
    Column("model", String, nullable=False),
)

character_cards = Table(
    "character_card",
    metadata,
    Column("game", String, ForeignKey("game.id", ondelete="CASCADE"), primary_key=True),
    Column("character", String, primary_key=True),
    Column("description", String, nullable=False),
    Column("voice", String, nullable=False),
    Column("revision", Integer, nullable=False),
    Column("name", String, nullable=True),
    Column("location", String, nullable=True),
    Column("personality", String, nullable=False, server_default=""),
    Column("mes_example", String, nullable=False, server_default=""),
    Column("system_prompt", String, nullable=False, server_default=""),
    Column("post_history_instructions", String, nullable=False, server_default=""),
    Column("character_book", JSON, nullable=True),
    Column(
        "source_card_id",
        String,
        ForeignKey("imported_card.id", ondelete="SET NULL"),
        nullable=True,
    ),
    Column("is_custom", Integer, nullable=False, server_default="0"),
    Column("goals", String, nullable=True),
    Column("principles", String, nullable=True),
)

relationships = Table(
    "relationship",
    metadata,
    Column("game", String, ForeignKey("game.id", ondelete="CASCADE"), primary_key=True),
    Column("source", String, primary_key=True),
    Column("target", String, primary_key=True),
    Column("label", String, nullable=False),
)

character_knowledge = Table(
    "character_knowledge",
    metadata,
    Column("id", String, primary_key=True),
    Column("game", String, ForeignKey("game.id", ondelete="CASCADE"), nullable=False),
    Column("character", String, nullable=False),
    Column("fact", String, nullable=False),
    Column("source", String, nullable=False),
    Column("created", String, nullable=False),
)

branch_origins = Table(
    "branch_origin",
    metadata,
    Column("game", String, ForeignKey("game.id", ondelete="CASCADE"), primary_key=True),
    Column("parent", String, ForeignKey("game.id"), nullable=False),
    Column("source_turn", String, ForeignKey("turn.id"), nullable=False),
)


replay_quotes = Table(
    "replay_quote", metadata,
    Column("id", String, primary_key=True),
    Column("game", String, ForeignKey("game.id", ondelete="CASCADE"), nullable=False),
    Column("turn_id", String, ForeignKey("turn.id"), nullable=False),
    Column("running", Integer, nullable=False, server_default="0"),
    Column("version", Integer, nullable=False),
    Column("answer", String, nullable=False),
    Column("generation", JSON, nullable=False),
)


_ADDITIVE_COLUMNS: dict[str, list[tuple[str, str]]] = {
    "replay_quote": [("running", "INTEGER NOT NULL DEFAULT 0")],
    "turn": [("previous_answer", "VARCHAR"), ("before", "JSON")],
    "game": [
        ("world_id", "VARCHAR NOT NULL DEFAULT 'last_ferry'"),
        ("world_config", "JSON"),
        ("player_card_id", "VARCHAR"),
    ],
    "character_card": [
        ("name", "VARCHAR"),
        ("location", "VARCHAR"),
        ("personality", "VARCHAR NOT NULL DEFAULT ''"),
        ("mes_example", "VARCHAR NOT NULL DEFAULT ''"),
        ("system_prompt", "VARCHAR NOT NULL DEFAULT ''"),
        ("post_history_instructions", "VARCHAR NOT NULL DEFAULT ''"),
        ("character_book", "JSON"),
        ("source_card_id", "VARCHAR"),
        ("is_custom", "INTEGER NOT NULL DEFAULT 0"),
        ("goals", "VARCHAR"),
        ("principles", "VARCHAR"),
    ],
}


def ensure_schema(engine: Engine) -> None:
    """Create missing tables and add any missing additive columns on existing tables."""
    metadata.create_all(engine)
    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())
    with engine.begin() as conn:
        for table_name, columns in _ADDITIVE_COLUMNS.items():
            if table_name not in existing_tables:
                continue
            existing_cols = {col["name"] for col in inspector.get_columns(table_name)}
            for col_name, col_ddl in columns:
                if col_name not in existing_cols:
                    conn.execute(
                        text(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_ddl}")
                    )
