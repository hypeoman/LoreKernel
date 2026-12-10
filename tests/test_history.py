"""History reconciliation, revision bumps, draft sweep, deletion and SQLite pragmas."""

import json
import os
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select, text

from lore import db, engine, history, llm
from lore.models import (
    CastAddInput,
    ChatInput,
    EditRequest,
    Game,
    Generation,
    KnowledgeCreate,
    PlayerCardCreate,
    RelationshipEdit,
    SwitchPlayerCard,
)


def turn_reply(answer="Лев кивает.", minutes=1, **effects):
    """Plain-mode model reply with a valid <turn> payload."""
    payload = {"minutes": minutes, "actions": [], **effects}
    return f"{answer}\n<turn>{json.dumps(payload, ensure_ascii=False)}</turn>"


def no_state_change():
    return '{"effects": null, "conflict": ""}'


class HistoryCase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        url = os.getenv(
            "LORE_TEST_DATABASE_URL",
            f"sqlite:///{Path(directory.name) / 'history.db'}",
        )
        self.database = db.create_db_engine(url)
        self.addCleanup(self.database.dispose)
        db.ensure_schema(self.database)
        self.enterContext(patch.object(db, "db", self.database))
        self.enterContext(patch.dict(os.environ, {"LLM_MODEL": ""}))
        self.generation = Generation(model="fixture", npc_mode="shared")
        self.gid = engine.create_game(Game(name="Последний паром"))["id"]

    def version(self, gid=None):
        return engine.view_game(gid or self.gid)["version"]

    def draft(self, message, version, gid=None, **options):
        data = ChatInput(
            id=uuid4(),
            version=version,
            message=message,
            generation=self.generation,
            **options,
        )
        return data, engine.generate_turn(gid or self.gid, data)

    def play(self, message="Жду у стойки.", gid=None):
        """Generate and commit one reviewed turn, return its saved history row."""
        gid = gid or self.gid
        with patch.object(llm, "chat_reply", return_value=(turn_reply(), 5, False)):
            _, draft = self.draft(message, self.version(gid), gid=gid, review=True)
        engine.commit_turn(gid, draft["id"])
        return engine.view_game(gid)["history"][-1]

    def turn_ids(self, gid):
        with self.database.connect() as conn:
            return conn.execute(
                select(db.turns.c.id).where(db.turns.c.game == gid)
            ).scalars().all()


class ReconcileRevisionTests(HistoryCase):
    def test_reconcile_advances_revision_and_caller_adopts_it(self):
        first = self.play("Я жду у стойки.")
        self.assertEqual(self.version(), 1)
        history.save_edit(
            self.gid, first["id"], EditRequest(version=1, answer="Я жду молча.")
        )
        # save_edit publishes the edit as pending and advances the revision itself.
        self.assertEqual(self.version(), 2)
        scene = engine.view_game(self.gid)
        self.assertTrue(scene["history"][0]["pending_edit"])

        with patch.object(
            llm,
            "chat_reply",
            side_effect=[(no_state_change(), 3, False), (turn_reply(), 5, False)],
        ):
            data, draft = self.draft("Осматриваюсь.", 2, review=True)

        # The pending edit is folded into the head and the revision moved to 3;
        # the caller must see that revision or the context guard would reject it.
        self.assertEqual(self.version(), 3)
        self.assertEqual(data.version, 3)
        self.assertFalse(engine.view_game(self.gid)["history"][0]["pending_edit"])
        with self.database.connect() as conn:
            base = conn.execute(
                select(db.turns.c.base).where(db.turns.c.id == draft["id"])
            ).scalar_one()
        self.assertEqual(base, 3)
        self.assertEqual(engine.commit_turn(self.gid, draft["id"]), {"version": 4})

    def test_multiple_pending_edits_track_the_new_revision_between_rounds(self):
        first = self.play("Первый ход.")
        second = self.play("Второй ход.")
        self.assertEqual(self.version(), 2)
        history.save_edit(
            self.gid, first["id"], EditRequest(version=2, answer="Первый ход, иначе.")
        )
        history.save_edit(
            self.gid, second["id"], EditRequest(version=3, answer="Второй ход, иначе.")
        )
        self.assertEqual(self.version(), 4)

        with patch.object(
            llm,
            "chat_reply",
            side_effect=[
                (no_state_change(), 3, False),
                (no_state_change(), 3, False),
                (turn_reply(), 5, False),
            ],
        ):
            data, draft = self.draft("Продолжаю.", 4, review=True)

        self.assertEqual(self.version(), 6)
        self.assertEqual(data.version, 6)
        scene = engine.view_game(self.gid)
        self.assertFalse(any(row["pending_edit"] for row in scene["history"]))
        self.assertEqual([row["answer"] for row in scene["history"]],
                         ["Первый ход, иначе.", "Второй ход, иначе."])
        engine.commit_turn(self.gid, draft["id"])

    def test_reconcile_returns_none_without_pending_edits(self):
        self.play()
        data = ChatInput(
            id=uuid4(),
            version=self.version(),
            message="Осматриваюсь.",
            generation=self.generation,
        )
        self.assertIsNone(history.reconcile_pending(self.database, self.gid, data))
        self.assertEqual(self.version(), 1)

    def test_reconcile_still_rejects_a_stale_client_version(self):
        row = self.play()
        history.save_edit(
            self.gid, row["id"], EditRequest(version=1, answer="Правка.")
        )
        with (
            patch.object(llm, "chat_reply", return_value=(no_state_change(), 3, False)),
            self.assertRaises(HTTPException) as stale,
        ):
            self.draft("Слишком поздно.", 1)
        self.assertEqual(stale.exception.status_code, 409)


class DraftSweepTests(HistoryCase):
    def test_successful_commit_removes_only_uncommittable_drafts(self):
        other = engine.create_game(Game(name="Другая история"))["id"]
        with patch.object(llm, "chat_reply", return_value=(turn_reply(), 5, False)):
            _, first = self.draft("Первый черновик.", 0, review=True)
            _, second = self.draft("Второй черновик.", 0, review=True)
            _, foreign = self.draft("Чужой черновик.", 0, gid=other, review=True)

        self.assertEqual(engine.commit_turn(self.gid, first["id"]), {"version": 1})
        saved = self.turn_ids(self.gid)
        self.assertIn(first["id"], saved)
        self.assertNotIn(second["id"], saved)
        self.assertEqual(self.turn_ids(other), [foreign["id"]])
        with self.database.connect() as conn:
            orphans = conn.execute(
                select(db.generation_settings.c.turn_id).where(
                    db.generation_settings.c.turn_id == second["id"]
                )
            ).scalars().all()
        self.assertEqual(orphans, [])

        # A draft created against the fresh head is still committable.
        with patch.object(llm, "chat_reply", return_value=(turn_reply(), 5, False)):
            _, fresh = self.draft("Свежий черновик.", 1, review=True)
        self.assertEqual(engine.commit_turn(self.gid, fresh["id"]), {"version": 2})
        self.assertIn(fresh["id"], self.turn_ids(self.gid))

    def test_committing_a_swept_draft_reports_a_stale_scene(self):
        with patch.object(llm, "chat_reply", return_value=(turn_reply(), 5, False)):
            _, stale = self.draft("Устаревший черновик.", 0, review=True)
        self.play()
        with self.assertRaises(HTTPException) as gone:
            engine.commit_turn(self.gid, stale["id"])
        self.assertEqual(gone.exception.status_code, 409)


class RevisionBumpTests(HistoryCase):
    def test_game_scoped_mutations_bump_revision_once_per_request(self):
        card = engine.create_player_card(PlayerCardCreate(name="Арина"))
        self.assertEqual(self.version(), 0)

        scene = engine.add_to_cast(self.gid, CastAddInput(name="Близнец"))
        self.assertEqual(self.version(), 1)
        npc = next(card_ for card_ in scene["cards"] if card_["name"] == "Близнец")

        engine.add_knowledge(self.gid, KnowledgeCreate(character="lev", fact="Факт."))
        self.assertEqual(self.version(), 2)

        engine.edit_relationship(
            self.gid, RelationshipEdit(source="player", target="lev", label="Друзья")
        )
        self.assertEqual(self.version(), 3)

        knowledge = engine.view_game(self.gid)["knowledge"]
        engine.delete_knowledge(self.gid, knowledge[0]["id"])
        self.assertEqual(self.version(), 4)

        engine.remove_from_cast(self.gid, npc["id"])
        self.assertEqual(self.version(), 5)

        engine.switch_player_card(
            self.gid, SwitchPlayerCard(player_card_id=card["id"])
        )
        self.assertEqual(self.version(), 6)

    def test_turn_against_a_pre_edit_version_is_rejected(self):
        with patch.object(llm, "chat_reply", return_value=(turn_reply(), 5, False)):
            _, draft = self.draft("Играю против устаревшей сцены.", 0, review=True)
        engine.add_knowledge(self.gid, KnowledgeCreate(character="lev", fact="Секрет."))
        with self.assertRaises(HTTPException) as stale:
            engine.commit_turn(self.gid, draft["id"])
        self.assertEqual(stale.exception.status_code, 409)


class DeleteGameTests(HistoryCase):
    def make_branch(self, parent, source_turn, sequence):
        branch = str(uuid4())
        turn_id = str(uuid4())
        with self.database.begin() as conn:
            parent_game = engine.game_row(conn, parent)
            state = parent_game["state"]
            snapshot = {"state": state, "cards": [], "relationships": []}
            conn.execute(
                db.games.insert().values(
                    id=branch,
                    name="Ветка",
                    world_id=parent_game["world_id"],
                    world_version=parent_game["world_version"],
                    world_config=parent_game["world_config"],
                    player_card_id=parent_game["player_card_id"],
                    revision=sequence,
                    state=state,
                )
            )
            conn.execute(
                db.branch_origins.insert().values(
                    game=branch, parent=parent, source_turn=source_turn
                )
            )
            conn.execute(
                db.turns.insert().values(
                    id=turn_id,
                    game=branch,
                    base=sequence - 1,
                    message="Ветка",
                    answer="Ответ ветки.",
                    action={"kind": "narrative"},
                    snapshot=snapshot,
                    created=datetime.now(UTC).isoformat(),
                    sequence=sequence,
                )
            )
            conn.execute(
                db.generation_settings.insert().values(
                    turn_id=turn_id, requested={}, model="fixture"
                )
            )
            conn.execute(
                db.replay_quotes.insert().values(
                    id=str(uuid4()),
                    game=branch,
                    turn_id=turn_id,
                    version=sequence,
                    answer="Ответ ветки.",
                    generation={},
                )
            )
            conn.execute(
                db.character_cards.insert().values(
                    game=branch,
                    character="npc_branch",
                    name="Гость",
                    description="Гость ветки",
                    voice="",
                    revision=1,
                    is_custom=1,
                )
            )
            conn.execute(
                db.relationships.insert().values(
                    game=branch, source="player", target="npc_branch", label="Знакомы"
                )
            )
            conn.execute(
                db.character_knowledge.insert().values(
                    id=str(uuid4()),
                    game=branch,
                    character="player",
                    fact="Факт ветки.",
                    source="player",
                    created=datetime.now(UTC).isoformat(),
                )
            )
        return branch, turn_id

    def test_delete_refuses_a_game_with_branches(self):
        row = self.play()
        self.make_branch(self.gid, row["id"], 1)
        with self.assertRaises(HTTPException) as conflict:
            engine.delete_game(self.gid)
        self.assertEqual(conflict.exception.status_code, 409)
        self.assertIn("ветк", conflict.exception.detail)
        self.assertTrue(self.turn_ids(self.gid))

    def test_delete_removes_the_whole_branch_subtree_in_safe_order(self):
        row = self.play()
        child, child_turn = self.make_branch(self.gid, row["id"], 1)
        grandchild, _ = self.make_branch(child, child_turn, 1)
        other = engine.create_game(Game(name="Не трогать"))["id"]
        other_row = self.play("Отдельный ход.", gid=other)

        result = engine.delete_game(self.gid, branches=True)
        self.assertEqual(
            result, {"id": self.gid, "deleted": sorted([self.gid, child, grandchild])}
        )
        ids = [self.gid, child, grandchild]
        with self.database.connect() as conn:
            remaining = {
                "game": conn.execute(
                    select(db.games.c.id).where(db.games.c.id.in_(ids))
                ).scalars().all(),
                "turn": conn.execute(
                    select(db.turns.c.id).where(db.turns.c.game.in_(ids))
                ).scalars().all(),
                "branch_origin": conn.execute(
                    select(db.branch_origins.c.game).where(
                        db.branch_origins.c.game.in_(ids)
                    )
                ).scalars().all(),
                "replay_quote": conn.execute(
                    select(db.replay_quotes.c.game).where(
                        db.replay_quotes.c.game.in_(ids)
                    )
                ).scalars().all(),
                "turn_generation": conn.execute(
                    select(db.generation_settings.c.turn_id).where(
                        db.generation_settings.c.turn_id == child_turn
                    )
                ).scalars().all(),
                "character_card": conn.execute(
                    select(db.character_cards.c.game).where(
                        db.character_cards.c.game.in_(ids)
                    )
                ).scalars().all(),
                "relationship": conn.execute(
                    select(db.relationships.c.game).where(
                        db.relationships.c.game.in_(ids)
                    )
                ).scalars().all(),
                "character_knowledge": conn.execute(
                    select(db.character_knowledge.c.game).where(
                        db.character_knowledge.c.game.in_(ids)
                    )
                ).scalars().all(),
            }
        self.assertEqual({name: rows for name, rows in remaining.items() if rows}, {})
        self.assertEqual(self.turn_ids(other), [other_row["id"]])
        self.assertEqual(engine.view_game(other)["history"][0]["id"], other_row["id"])
        self.assertNotIn(child, [game["id"] for game in engine.list_games()])
        with self.assertRaises(HTTPException) as gone:
            engine.view_game(child)
        self.assertEqual(gone.exception.status_code, 404)

    def test_delete_leaf_branch_without_the_branches_flag(self):
        row = self.play()
        child, _ = self.make_branch(self.gid, row["id"], 1)
        self.assertEqual(engine.delete_game(child)["deleted"], [child])
        self.assertTrue(self.turn_ids(self.gid))
        self.assertEqual(engine.view_game(self.gid)["version"], 1)


class ItemNoticeTests(HistoryCase):
    def test_skipped_inventory_item_surfaces_a_russian_notice(self):
        token = engine.get_world().default_items["token"]
        reply = turn_reply(items=[{"name": token, "owner": "player"}])
        with patch.object(llm, "chat_reply", return_value=(reply, 5, False)):
            draft = engine.generate_turn(
                self.gid,
                ChatInput(
                    id=uuid4(),
                    version=0,
                    message="Показываю марку.",
                    generation=self.generation,
                ),
            )
        self.assertFalse(draft["blocked"])
        self.assertEqual(len(draft["notices"]), 1)
        self.assertIn(f"«{token}»", draft["notices"][0])
        self.assertIn("не добавлен", draft["notices"][0])
        # A skipped item is informational only: it must not look like a
        # contradiction that would trigger the paid repair loop.
        self.assertEqual(draft["warnings"], [])

    def test_skipped_item_notice_never_becomes_a_contradiction(self):
        token = engine.get_world().default_items["token"]
        contradiction = "Герой говорит, что марка у него, но в сумке её нет."
        reply = turn_reply(
            contradictions=[contradiction],
            items=[{"name": token, "owner": "player"}],
        )
        with patch.object(llm, "chat_reply", return_value=(reply, 5, False)):
            draft = engine.generate_turn(
                self.gid,
                ChatInput(
                    id=uuid4(),
                    version=0,
                    message="Показываю марку.",
                    generation=self.generation,
                ),
            )
        self.assertFalse(draft["blocked"])
        self.assertEqual(draft["warnings"], [contradiction])
        self.assertEqual(len(draft["notices"]), 1)
        self.assertIn(f"«{token}»", draft["notices"][0])


class ReviewItemNoticeTests(HistoryCase):
    def test_review_draft_skips_owned_and_unknown_items_without_blocking(self):
        world = engine.get_world()
        token = world.default_items["token"]
        reply = turn_reply(
            items=[
                # Already held by Мара: the same name is already in the inventory.
                {"name": token, "owner": "player"},
                # Nobody in the scene answers to this owner.
                {"name": "Медный ключ", "owner": "npc_ghost"},
            ]
        )
        before = engine.view_game(self.gid)
        with patch.object(llm, "chat_reply", return_value=(reply, 5, False)):
            _, draft = self.draft("Показываю марку и ключ.", 0, review=True)

        # A skipped item is a notice, never a contradiction: review drafts must
        # not block or burn a paid repair call because of one.
        self.assertFalse(draft["blocked"])
        self.assertEqual(draft["warnings"], [])
        self.assertEqual(len(draft["notices"]), 2)
        for notice, name in zip(draft["notices"], (token, "Медный ключ")):
            self.assertIn(f"«{name}»", notice)
            self.assertIn("уже учтён или указан недоступный владелец", notice)
            self.assertIn("не добавлен", notice)

        # The draft is a normal reviewed turn: it commits and leaves the
        # inventory exactly as it was for the skipped items.
        self.assertEqual(engine.commit_turn(self.gid, draft["id"]), {"version": 1})
        after = engine.view_game(self.gid)
        self.assertEqual(after["inventory"], before["inventory"])
        self.assertEqual(after["minutes"], 1)
        self.assertEqual(after["history"][-1]["answer"], "Лев кивает.")

    def test_review_draft_still_blocks_a_genuine_state_conflict(self):
        # The player does not hold the token, so giving it away contradicts
        # the world state: review turns must keep blocking in that case.
        reply = turn_reply(
            actions=[{"kind": "give", "target": "lev", "item": "token"}],
            items=[{"name": "Медный ключ", "owner": "npc_ghost"}],
        )
        with patch.object(llm, "chat_reply", return_value=(reply, 5, False)):
            _, draft = self.draft("Протягиваю марку Льву.", 0, review=True)
        self.assertTrue(draft["blocked"])
        self.assertTrue(draft["warnings"])
        self.assertEqual(engine.view_game(self.gid)["version"], 0)
        with self.assertRaises(HTTPException):
            engine.commit_turn(self.gid, draft["id"])

    def test_review_draft_keeps_model_contradictions_in_warnings(self):
        token = engine.get_world().default_items["token"]
        contradiction = "Герой говорит, что марка у него, но в сумке её нет."
        reply = turn_reply(
            contradictions=[contradiction],
            items=[{"name": token, "owner": "player"}],
        )
        with patch.object(llm, "chat_reply", return_value=(reply, 5, False)):
            _, draft = self.draft("Показываю марку.", 0, review=True)
        # Real contradictions still reach the repair loop; the skipped item
        # only adds a notice next to them.
        self.assertEqual(draft["warnings"], [contradiction])
        self.assertEqual(len(draft["notices"]), 1)
        self.assertIn(f"«{token}»", draft["notices"][0])

    def test_apply_reply_without_a_skipped_list_does_not_raise(self):
        # history.py reconciles edits through apply_reply(review=True) without
        # passing ``skipped``; a duplicate/unreachable item must not crash it.
        world = engine.get_world()
        state = world.initial_state()
        token = world.default_items["token"]
        reply = turn_reply(
            items=[
                {"name": token, "owner": "player"},
                {"name": "Медный ключ", "owner": "npc_ghost"},
            ]
        )
        narrative, effects, created = engine.apply_reply(
            reply, state, world, review=True
        )
        self.assertEqual(narrative, "Лев кивает.")
        self.assertEqual(created, [])
        self.assertEqual(len(effects.items), 2)
        self.assertEqual(state["owners"], world.initial_state()["owners"])


class TurnLoggingTests(HistoryCase):
    def test_one_info_line_per_turn_without_message_text(self):
        message = "Секретное сообщение игрока."
        with (
            patch.object(llm, "chat_reply", return_value=(turn_reply(), 5, False)),
            self.assertLogs("lore.engine", level="INFO") as logs,
        ):
            draft = engine.generate_turn(
                self.gid,
                ChatInput(
                    id=uuid4(),
                    version=0,
                    message=message,
                    generation=self.generation,
                ),
            )
        lines = [
            record for record in logs.output if "lore.engine" in record and "turn " in record
        ]
        self.assertEqual(len(lines), 1)
        line = lines[0]
        self.assertIn(f"game={self.gid}", line)
        self.assertIn(f"draft={draft['id']}", line)
        self.assertIn("model=fixture", line)
        self.assertIn("tokens=5", line)
        self.assertIn("estimated=False", line)
        self.assertNotIn("Секретное", line)


class CastIdentityTests(HistoryCase):
    def test_cast_is_keyed_by_a_stable_character_id(self):
        engine.add_to_cast(self.gid, CastAddInput(name="Близнец"))
        scene = engine.add_to_cast(self.gid, CastAddInput(name="Близнец"))
        ids = [card["id"] for card in scene["cards"] if card["name"] == "Близнец"]
        self.assertEqual(len(ids), 2)
        self.assertEqual(len(set(ids)), 2)
        self.assertTrue(all(character.startswith("npc_") for character in ids))
        with self.database.connect() as conn:
            stored = conn.execute(
                select(db.character_cards.c.character).where(
                    db.character_cards.c.game == self.gid
                )
            ).scalars().all()
        self.assertEqual(sorted(stored), sorted(ids))


class SqlitePragmaTests(unittest.TestCase):
    def test_file_database_uses_wal_timeout_and_normal_sync(self):
        with tempfile.TemporaryDirectory() as directory:
            database = db.create_db_engine(
                f"sqlite:///{Path(directory) / 'pragmas.db'}"
            )
            try:
                with database.connect() as conn:
                    self.assertEqual(
                        conn.execute(text("PRAGMA foreign_keys")).scalar(), 1
                    )
                    self.assertEqual(
                        conn.execute(text("PRAGMA busy_timeout")).scalar(), 30000
                    )
                    self.assertEqual(
                        str(conn.execute(text("PRAGMA journal_mode")).scalar()).lower(),
                        "wal",
                    )
                    self.assertEqual(
                        conn.execute(text("PRAGMA synchronous")).scalar(), 1
                    )
            finally:
                database.dispose()

    def test_in_memory_database_keeps_its_journal_mode(self):
        database = db.create_db_engine("sqlite://")
        self.addCleanup(database.dispose)
        with database.connect() as conn:
            mode = str(conn.execute(text("PRAGMA journal_mode")).scalar()).lower()
            self.assertIn(mode, {"memory", "wal"})
            self.assertEqual(conn.execute(text("PRAGMA busy_timeout")).scalar(), 30000)


if __name__ == "__main__":
    unittest.main()
