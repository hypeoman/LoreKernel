import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi import HTTPException

from lore import api, db, llm
from lore.models import (
    AuthorStateEdit,
    CardEdit,
    ChatInput,
    Game,
    Generation,
    KnowledgeCreate,
    NpcReaction,
)


class Milestone5AuthorAndStructuredOutput(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        url = os.getenv(
            "LORE_TEST_DATABASE_URL", f"sqlite:///{Path(directory.name) / 'm5.db'}"
        )
        database = db.create_db_engine(url)
        self.addCleanup(database.dispose)
        db.ensure_schema(database)
        self.enterContext(patch.object(db, "db", database))
        self.gid = api.create(Game(name="Последний паром"))["id"]

    def structured_turn(self, effects, narration="Лев проверяет марку."):
        payload = {"narration": narration, **effects}
        return {"content": json.dumps(payload, ensure_ascii=False), "_total_tokens": 90}

    def test_structured_output_uses_native_schema_and_parses_reply(self):
        generation = Generation(
            model="fixture", npc_mode="shared", output="structured"
        )
        response = self.structured_turn({"minutes": 4, "actions": []})
        with patch.object(llm, "completion", return_value=response) as complete:
            draft = api.draft(
                self.gid,
                ChatInput(
                    id=uuid4(),
                    version=0,
                    message="Осматриваю марку.",
                    review=True,
                    generation=generation,
                ),
            )
        request = complete.call_args.args[0]
        response_format = request["response_format"]
        self.assertEqual(response_format["type"], "json_schema")
        self.assertTrue(response_format["json_schema"]["strict"])
        self.assertEqual(response_format["json_schema"]["name"], "StructuredTurn")
        schema = response_format["json_schema"]["schema"]
        self.assertFalse(schema["additionalProperties"])
        self.assertEqual(
            set(schema["required"]),
            {
                "minutes",
                "actions",
                "items",
                "contradictions",
                "events",
                "decisions",
                "pending",
                "narration",
            },
        )
        action_schema = schema["$defs"]["Action"]
        self.assertFalse(action_schema["additionalProperties"])
        self.assertEqual(
            set(action_schema["required"]), {"kind", "target", "item"}
        )
        self.assertIn("narration", complete.call_args.args[0]["messages"][0]["content"])

        self.assertEqual(draft["answer"], "Лев проверяет марку.")
        self.assertEqual(draft["minutes"], 4)
        api.commit(self.gid, draft["id"])
        self.assertEqual(api.view(self.gid)["minutes"], 4)

    def test_structured_npc_call_uses_reaction_schema(self):
        world = api.engine.get_world()
        card = {
            "id": "lev",
            "name": "Лев",
            "description": "Паромщик",
            "voice": "",
            "goals": "",
            "principles": "",
        }
        state = world.initial_state()
        messages = llm.build_npc_messages(
            world, card, "pier", "Путник просит переправу.", state, [], structured=True
        )
        self.assertIn('"reaction"', messages[0]["content"])
        generation = Generation(model="fixture", output="structured")
        with patch.object(
            llm,
            "completion",
            return_value={"content": '{"reaction": "«Покажите марку»."}', "_total_tokens": 12},
        ) as complete:
            raw, tokens, estimated = llm.chat_reply(
                messages, generation, None, schema=NpcReaction
            )
        self.assertEqual(
            complete.call_args.args[0]["response_format"]["json_schema"]["name"],
            "NpcReaction",
        )
        self.assertEqual(llm.parse_npc_reaction(raw, structured=True), "«Покажите марку».")
        self.assertEqual((tokens, estimated), (12, False))

    def test_malformed_structured_json_keeps_state_and_allows_retry(self):
        generation = Generation(
            model="fixture", npc_mode="shared", output="structured"
        )
        with patch.object(
            llm, "completion", return_value={"content": "не json", "_total_tokens": 5}
        ):
            blocked = api.draft(
                self.gid,
                ChatInput(
                    id=uuid4(),
                    version=0,
                    message="Осматриваюсь.",
                    review=True,
                    generation=generation,
                ),
            )
        self.assertTrue(blocked["blocked"])
        self.assertTrue(blocked["warnings"])
        self.assertEqual(api.view(self.gid)["version"], 0)
        self.assertEqual(api.view(self.gid)["minutes"], 0)

        with patch.object(
            llm,
            "completion",
            return_value=self.structured_turn({"minutes": 2, "actions": []}),
        ):
            retry = api.draft(
                self.gid,
                ChatInput(
                    id=uuid4(),
                    version=0,
                    message="Осматриваюсь.",
                    review=True,
                    generation=generation,
                ),
            )
        api.commit(self.gid, retry["id"])
        self.assertEqual(api.view(self.gid)["minutes"], 2)

    def test_malformed_plain_turn_block_blocks_draft_without_state_change(self):
        generation = Generation(model="fixture", npc_mode="shared")
        with patch.object(
            llm,
            "completion",
            return_value={"content": "Текст<turn>{не json}</turn>", "_total_tokens": 5},
        ):
            draft = api.draft(
                self.gid,
                ChatInput(
                    id=uuid4(),
                    version=0,
                    message="Осматриваюсь.",
                    review=True,
                    generation=generation,
                ),
            )
        self.assertTrue(draft["blocked"])
        self.assertTrue(draft["warnings"])
        self.assertEqual(api.view(self.gid)["version"], 0)
        self.assertEqual(api.view(self.gid)["minutes"], 0)

    def test_author_view_exposes_hidden_state_and_edits_world(self):
        api.add_knowledge(
            self.gid, KnowledgeCreate(character="lev", fact="Тайный знак Льва")
        )
        lev = api.edit_card(
            self.gid,
            "lev",
            CardEdit(
                description="Паромщик",
                voice="",
                revision=0,
                goals="Беречь паром",
                principles="Проверять показания",
            ),
        )
        self.assertEqual(lev["raw_goals"], "Беречь паром")

        event = {
            "fact": "Мара назвала имя владельца.",
            "observations": [
                {
                    "character": "player",
                    "place": "inn",
                    "kind": "told",
                    "source": "mara",
                    "fact": "Мара сказала, что клинок принадлежал её отцу.",
                }
            ],
        }
        pending = {"place": "pier", "delay": 2, "premise": "Гонец вышел с письмом."}
        effects = {"minutes": 3, "actions": [], "events": [event], "pending": [pending]}
        # Knowledge edits above bump the game revision; draft against the current one.
        version = api.view(self.gid)["version"]
        with patch.object(
            llm,
            "completion",
            return_value=self.structured_turn(effects),
        ):
            draft = api.draft(
                self.gid,
                ChatInput(
                    id=uuid4(),
                    version=version,
                    message="Слушаю Мару.",
                    review=True,
                    generation=Generation(
                        model="fixture", npc_mode="shared", output="structured"
                    ),
                ),
            )
        api.commit(self.gid, draft["id"])

        author = api.author_view(self.gid)
        self.assertEqual(author["version"], version + 1)
        self.assertEqual(author["minutes"], 3)
        self.assertEqual(author["story_events"][0]["fact"], event["fact"])
        self.assertEqual(author["pending_events"][0]["premise"], pending["premise"])
        self.assertEqual(author["scheduled_events"][0]["key"], "beacon_watch")
        self.assertEqual(author["characters"]["lev"], "Лев")
        self.assertEqual(api.view(self.gid)["knowledge"][0]["character"], "lev")
        card = next(c for c in api.view(self.gid)["cards"] if c["id"] == "lev")
        self.assertEqual(card["goals"], "Беречь паром")

        with self.assertRaises(HTTPException) as stale:
            api.edit_author_state(
                self.gid, AuthorStateEdit(version=version, place="pier", minutes=9)
            )
        self.assertEqual(stale.exception.status_code, 409)
        with self.assertRaises(HTTPException) as invalid:
            api.edit_author_state(
                self.gid, AuthorStateEdit(version=version + 1, place="nowhere")
            )
        self.assertEqual(invalid.exception.status_code, 422)

        scene = api.edit_author_state(
            self.gid, AuthorStateEdit(version=version + 1, place="pier", minutes=42)
        )
        self.assertEqual((scene["version"], scene["place_id"], scene["minutes"]), (version + 2, "pier", 42))
        updated = api.author_view(self.gid)
        self.assertEqual((updated["version"], updated["place_id"], updated["minutes"]), (version + 2, "pier", 42))


if __name__ == "__main__":
    unittest.main()
