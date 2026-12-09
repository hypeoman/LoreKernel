import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select

from lore import api, db, llm
from lore.models import ChatInput, EditRequest, ForkRequest, Game, Generation, HistoryOptions, KnowledgeCreate


class HistoryEdits(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        url = os.getenv("LORE_TEST_DATABASE_URL", f"sqlite:///{Path(directory.name) / 'history.db'}")
        database = db.create_db_engine(url)
        self.addCleanup(database.dispose)
        db.ensure_schema(database)
        self.enterContext(patch.object(db, "db", database))
        self.gid = api.create(Game(name="Последний паром"))["id"]
        self.model = Generation(model="fixture", npc_mode="shared")
        self.options = HistoryOptions(generation=self.model)

    def act(self, prefix="Осмотреться", gid=None, **options):
        gid = gid or self.gid
        scene = api.view(gid)
        label = next(c for c in scene["choices"] if c.startswith(prefix))
        data = ChatInput(id=uuid4(), version=scene["version"], message=label, scene_action=True,
                         generation=self.model, **options)
        api.commit(gid, api.draft(gid, data)["id"])
        return api.view(gid)["history"][-1]

    def request(self, text):
        return ForkRequest(answer=text, version=api.view(self.gid)["version"], generation=self.model)

    def save(self, row, text):
        return api.edit_answer(self.gid, row["id"], EditRequest(version=api.view(self.gid)["version"], answer=text))

    def test_ten_saves_use_last_text_once_and_rebase_clock_and_events(self):
        row = self.act()
        self.act()
        old_draft = api.draft(self.gid, ChatInput(id=uuid4(), version=2, message="Осмотреться", scene_action=True))
        event = {"fact": "Мара узнала знак", "observations": [{"character": "mara", "place": "inn",
                 "kind": "seen", "fact": "На рукояти знак"}]}
        reply = json.dumps({"effects": {"minutes": 2, "actions": [], "events": [event]}, "conflict": ""})
        with patch.object(llm, "chat_reply", return_value=(reply, 20, False)) as model:
            for n in range(10):
                scene = self.save(row, f"Новый текст {n}.")
                self.assertEqual(api.view(self.gid)["history"][0]["answer"], f"Новый текст {n}.")
                self.assertTrue(scene["history"][0]["pending_edit"])
            model.assert_not_called()
            with self.assertRaises(HTTPException):
                api.commit(self.gid, old_draft["id"])
            self.act()
            self.act()
            model.assert_called_once()
            payload = json.loads(model.call_args.args[0][1]["content"])
            self.assertEqual((payload["original_reply"], payload["edited_reply"]), (row["answer"], "Новый текст 9."))
        scene = api.view(self.gid)
        self.assertEqual(scene["minutes"], 5)
        self.assertEqual([r["sequence"] for r in scene["history"]], [1, 2, 3, 4])
        self.assertFalse(scene["history"][0]["pending_edit"])
        with db.db.connect() as conn:
            state = conn.execute(select(db.games.c.state).where(db.games.c.id == self.gid)).scalar_one()
        self.assertEqual(state["story_events"][0]["fact"], event["fact"])
        self.assertEqual([e["minute"] for e in state["story_events"]], [2])

    def test_conflict_blocks_then_player_chooses_state_or_delegates(self):
        row = self.act("Передать")
        self.act("Идти")
        self.act("Передать")
        scene = self.save(row, "Мара отказалась от обмена.")
        conflict = json.dumps({"effects": {"minutes": 0, "actions": []}, "conflict": ""})
        with patch.object(llm, "chat_reply", return_value=(conflict, 20, False)):
            with self.assertRaises(HTTPException) as blocked:
                self.act()
        detail = blocked.exception.detail
        self.assertEqual((blocked.exception.status_code, detail["kind"], detail["turn_id"]),
                         (409, "edit_conflict", row["id"]))
        self.assertEqual(api.view(self.gid), scene)
        options = EditRequest(version=scene["version"], answer=scene["history"][0]["answer"])
        api.keep_state(self.gid, row["id"], options)
        self.act()
        self.save(row, "Лев подтверждает обмен.")
        with patch.object(llm, "chat_reply", return_value=('{"effects":null,"conflict":""}', 3, False)) as model:
            self.act(reconcile="model")
            self.assertIn("Resolve contradictions yourself", model.call_args.args[0][0]["content"])

    def test_branch_from_pre_turn_state_has_independent_time_knowledge_and_history(self):
        api.add_knowledge(self.gid, KnowledgeCreate(character="mara", fact="До первого хода"))
        row = self.act("Передать")
        api.add_knowledge(self.gid, KnowledgeCreate(character="lev", fact="Только в продолжении"))
        self.act("Идти")
        original = api.view(self.gid)
        response = '{"effects":{"minutes":7,"actions":[]},"conflict":""}'
        with patch.object(llm, "chat_reply", return_value=(response, 3, False)):
            fork = api.fork_answer(self.gid, row["id"], self.request("Мара не берёт клинок."))["branch"]
        branch = api.view(fork)
        self.assertEqual(branch["minutes"], 7)
        self.assertEqual(branch["place_id"], "inn")
        self.assertEqual([k["fact"] for k in branch["knowledge"]], ["До первого хода"])
        self.assertEqual([t["answer"] for t in branch["history"]], ["Мара не берёт клинок."])
        self.assertEqual({i["id"]: i["owner"] for i in branch["inventory"]}, {"token": "mara", "sword": "player"})
        self.act(gid=fork)
        self.assertEqual(api.view(self.gid), original)
        fork_scene = api.view(fork)
        self.act()
        self.assertEqual(api.view(fork), fork_scene)

    def test_confirmed_replay_regenerates_only_replies_and_publishes_atomically(self):
        row = self.act()
        for text in ["Открываю окно", "Смотрю вдаль"]:
            response = 'Исходный ответ<turn>{"minutes":2,"actions":[]}</turn>'
            with patch.object(llm, "chat_reply", return_value=(response, 5, False)):
                api.chat(self.gid, ChatInput(id=uuid4(), version=api.view(self.gid)["version"],
                                            message=text, generation=self.model))
        source = api.view(self.gid)
        games = api.listing()
        edit = self.request("Мара кладёт записку на стол.")
        for ending in ["cancel", "failure", "success"]:
            with self.subTest(ending=ending):
                calls = []
                def reply(messages, *_):
                    calls.append(messages)
                    self.assertEqual(api.listing(), games)
                    self.assertEqual(api.view(self.gid), source)
                    if len(calls) == 1:
                        return '{"effects":{"minutes":3,"actions":[]},"conflict":""}', 8, False
                    if len(calls) == 3:
                        if ending == "cancel":
                            api.cancel_replay(self.gid, quote["id"])
                        if ending == "failure":
                            return "Неполный ответ модели", 5, False
                        self.assertIn("Заново 2", str(messages))
                    return f'Заново {len(calls)}<turn>{{"minutes":1,"actions":[]}}</turn>', 7, False
                with patch.object(llm, "chat_reply", side_effect=reply):
                    quote = api.estimate_replay(self.gid, row["id"], edit)
                    self.assertEqual(calls, [])
                    self.assertEqual(quote["turns"], 2)
                    self.assertGreater(quote["input_tokens"], 0)
                    self.assertGreater(quote["output_tokens"], 0)
                    if ending == "success":
                        branch = api.confirm_replay(self.gid, quote["id"], self.options)["branch"]
                        result = api.view(branch)
                        self.assertEqual([t["message"] for t in result["history"]], [t["message"] for t in source["history"]])
                        self.assertEqual([t["answer"] for t in result["history"]], [edit.answer, "Заново 2", "Заново 3"])
                        self.assertEqual(result["minutes"], 5)
                    else:
                        with self.assertRaises(HTTPException):
                            api.confirm_replay(self.gid, quote["id"], self.options)
                        self.assertEqual(api.listing(), games)
                    self.assertEqual(len(calls), 3)
                    self.assertEqual(api.view(self.gid), source)

    def test_pending_prefix_is_reconciled_only_on_the_published_branch(self):
        earlier = self.act()
        target = self.act()
        self.act()
        original = self.save(earlier, "Мара ждёт четыре минуты.")
        request = self.request(target["answer"])
        with patch.object(llm, "chat_reply", return_value=('{"effects":{"minutes":4,"actions":[]},"conflict":""}', 3, False)) as model:
            quote = api.estimate_replay(self.gid, target["id"], request)
            self.assertGreater(quote["input_tokens"], 0)
            model.assert_not_called()
            result = api.confirm_replay(self.gid, quote["id"], self.options)
            self.assertEqual(api.confirm_replay(self.gid, quote["id"], self.options), result)
            model.assert_called_once()
        scene = api.view(result["branch"])
        self.assertEqual(scene["minutes"], 6)
        self.assertFalse(any(t["pending_edit"] for t in scene["history"]))
        self.assertEqual(api.view(self.gid), original)

    def test_legacy_turn_with_no_before_snapshot_uses_previous_committed_state(self):
        self.act("Идти")
        row = self.act()
        with db.db.begin() as conn:
            conn.execute(db.turns.update().where(db.turns.c.id == row["id"]).values(before=None))
        with patch.object(llm, "chat_reply", return_value=('{"effects":{"minutes":3,"actions":[]},"conflict":""}', 4, False)):
            branch = api.fork_answer(self.gid, row["id"], self.request("Три минуты на пристани."))["branch"]
        self.assertEqual((api.view(branch)["place_id"], api.view(branch)["minutes"]), ("pier", 8))

    def test_reconciled_item_keeps_id_used_by_later_inventory_edit(self):
        item = {"name": "Письмо", "owner": "player"}
        effects = {"minutes": 1, "actions": [], "items": [item]}
        raw = "На столе письмо.<turn>" + json.dumps(effects) + "</turn>"
        with patch.object(llm, "chat_reply", return_value=(raw, 5, False)):
            game = api.chat(self.gid, ChatInput(id=uuid4(), version=0, message="Беру письмо.", generation=self.model))
        row = game["history"][0]
        item_id = next(i["id"] for i in game["inventory"] if i["name"] == item["name"])
        api.chat(self.gid, ChatInput(id=uuid4(), version=1, message="Передаю письмо.",
                                    inventory_edit={"kind": "move", "item": item_id, "owner": "mara"}))
        self.save(row, "Три минуты уходит на поиски письма.")
        edit = json.dumps({"effects": effects | {"minutes": 3}, "conflict": ""})
        with patch.object(llm, "chat_reply", return_value=(edit, 5, False)):
            self.act()
        game = api.view(self.gid)
        self.assertIn({"id": item_id, "name": item["name"], "owner": "mara"}, game["inventory"])
        self.assertEqual(game["minutes"], 4)
