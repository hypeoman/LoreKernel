import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import select

import app as asgi_app
from lore import api, db, llm
from lore.models import (
    Action,
    CardEdit,
    ChatInput,
    Connection,
    Game,
    Generation,
    InventoryEdit,
    KnowledgeCreate,
    RelationshipEdit,
)
from lore.worlds import (
    DEFAULT_WORLD_ID,
    LastFerryWorld,
    WorldTemplate,
    get_world,
    list_worlds,
)


class Gameplay(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        url = os.getenv(
            "LORE_TEST_DATABASE_URL", f"sqlite:///{Path(directory.name) / 'test.db'}"
        )
        self.db = db.create_db_engine(url)
        self.addCleanup(self.db.dispose)
        db.metadata.create_all(self.db)
        self.enterContext(patch.object(db, "db", self.db))
        self.enterContext(patch.dict(os.environ, {"LLM_MODEL": ""}))
        self.world = get_world()
        self.gid = api.create(Game(name="Тест"))["id"]

    def prepare(self, prefix: str, gid: str | None = None) -> str:
        target_gid = gid or self.gid
        scene = api.view(target_gid)
        command = next(c for c in scene["choices"] if c.startswith(prefix))
        data = ChatInput(
            id=uuid4(),
            version=scene["version"],
            message=command,
            scene_action=True,
        )
        draft = api.draft(target_gid, data)
        self.assertEqual(draft, api.draft(target_gid, data))
        return draft["id"]

    def test_npc_decisions_scope_and_usage_in_three_modes(self):
        api.commit(self.gid, self.prepare("Идти"))
        lev = api.edit_card(self.gid, "lev", CardEdit(
            description="Паромщик", voice="", revision=0,
            goals="Беречь паром", principles="Проверять показания",
        ))
        self.assertEqual(lev["raw_goals"], "Беречь паром")
        api.edit_card(self.gid, "mara", CardEdit(
            description="Хозяйка таверны", voice="", revision=0, location="pier",
        ))
        for actor, fact in [
            ("lev", "Тайный знак Льва"),
            ("mara", "Личный пароль Мары"),
            ("player", "Секрет героя"),
        ]:
            api.add_knowledge(self.gid, KnowledgeCreate(character=actor, fact=fact))

        message = "Говорю Льву, что Мара меня прислала. Мысленно повторяю секрет героя."
        requests = [
            {"character": "lev", "observation": "Путник говорит, что его прислала Мара.", "important": True},
            {"character": "mara", "observation": "Путник назвал Мару.", "important": False},
            {"character": "unknown", "observation": "Ничего.", "important": True},
        ]
        def narrative(decisions):
            effects = {"minutes": 2, "actions": [], "decisions": decisions}
            return {"content": "Лев просит показать марку.\n<turn>" + json.dumps(effects) + "</turn>",
                    "_total_tokens": 100}

        # Knowledge edits above bump the game revision; always send the current one.
        version = api.view(self.gid)["version"]
        for mode, count, tokens in [("shared", 1, 100), ("selective", 3, 225), ("individual", 4, 250)]:
            with self.subTest(mode=mode):
                responses = [narrative(requests)]
                if mode != "shared":
                    responses += [{"content": "Лев просит показать марку.", "_total_tokens": 25}]
                    if mode == "individual":
                        responses += [{"content": "Мара кивает.", "_total_tokens": 25}]
                    responses += [narrative([])]
                data = ChatInput(id=uuid4(), version=version, message=message, review=True,
                                 generation=Generation(model="local", npc_mode=mode))
                with patch.object(llm, "completion", side_effect=responses) as complete:
                    draft = api.draft(self.gid, data)
                    self.assertEqual(api.draft(self.gid, data), draft)
                self.assertEqual((complete.call_count, draft["calls"], draft["tokens"]), (count, count, tokens))
                self.assertFalse(draft["estimated_tokens"])
                self.assertIn("марку", draft["answer"])
                prompts = [call.args[0]["messages"] for call in complete.call_args_list]
                if mode == "shared":
                    self.assertIn("Тайный знак Льва", str(prompts[0]))
                else:
                    self.assertIn("Тайный знак Льва", str(prompts[1]))
                    self.assertIn("Проверять показания", str(prompts[1]))
                    self.assertIn("Путник говорит, что его прислала Мара.", str(prompts[1]))
                    self.assertNotIn("Личный пароль Мары", str(prompts[1]))
                    self.assertNotIn("Секрет героя", str(prompts[1]))
                    self.assertNotIn(message, str(prompts[1]))
                    self.assertNotIn("Тайный знак Льва", str(prompts[-1]))
                    if mode == "individual":
                        self.assertIn("Личный пароль Мары", str(prompts[2]))
                        self.assertNotIn("Тайный знак Льва", str(prompts[2]))
                api.cancel(self.gid, draft["id"])

    def test_observations_and_delayed_event_follow_accepted_branch(self):
        message = "Осматриваю клинок и остаюсь ждать."
        def draft(text, version, effects, **kwargs):
            payload = {"content": text + "\n<turn>" + json.dumps(effects) + "</turn>"}
            with patch.object(llm, "completion", return_value=payload):
                return api.draft(self.gid, ChatInput(
                    id=uuid4(), version=version, message=message, review=True,
                    generation=Generation(model="local"), **kwargs,
                ))

        event = {"fact": "Мара назвала имя владельца.", "observations": [{
            "character": "player", "place": "inn", "kind": "told",
            "source": "mara", "fact": "Мара сказала, что клинок принадлежал её отцу.",
        }]}
        bad_event = {"fact": event["fact"], "observations": [event["observations"][0] | {"character": "lev"}]}
        bad = draft("Мара говорит.", 0, {"minutes": 31, "actions": [], "events": [bad_event]})
        self.assertTrue(bad["blocked"])
        self.assertEqual(api.view(self.gid)["minutes"], 0)
        first = draft("Мара говорит.", 0, {"minutes": 31, "actions": [], "events": [event]})
        api.commit(self.gid, first["id"])

        def world_state(gid):
            with self.db.connect() as conn:
                return conn.execute(select(db.games.c.state).where(db.games.c.id == gid)).scalar_one()

        waiting = world_state(self.gid)
        self.assertNotIn("resolved_events", waiting)
        self.assertEqual(waiting["story_events"][0]["observations"][0]["kind"], "told")
        self.assertEqual(waiting["story_events"][0]["sequence"], 1)
        crossing = self.prepare("Идти")
        self.assertNotIn("resolved_events", world_state(self.gid))
        api.cancel(self.gid, crossing)
        api.commit(self.gid, self.prepare("Идти"))
        original = api.view(self.gid)
        self.assertIn("слабый огонёк", original["history"][-1]["answer"])
        self.assertNotIn("после долгого ремонта", original["history"][-1]["answer"])
        self.assertIn("ремонта", world_state(self.gid)["resolved_events"]["beacon_watch"])
        api.commit(self.gid, self.prepare("Осмотреть"))
        self.assertNotIn("слабый огонёк", api.view(self.gid)["history"][-1]["answer"])

        alternative = draft("Мара поправляет ножны.", 3, {"minutes": 1, "actions": []},
                            replaces=UUID(first["id"]))
        branch_gid = api.commit(self.gid, alternative["id"])["branch"]
        self.assertNotIn("story_events", world_state(branch_gid))
        api.commit(branch_gid, self.prepare("Идти", branch_gid))
        self.assertIn("дважды вспыхивает", api.view(branch_gid)["history"][-1]["answer"])
        self.assertIn("ремонта", world_state(self.gid)["resolved_events"]["beacon_watch"])

    def test_past_scene_recall_only_reads_accepted_branch_history(self):
        data = ChatInput(id=uuid4(), version=0, message="Смотрю на двери.",
                         generation=Generation(model="local"))
        with patch.object(llm, "completion", return_value={"content": "ЯНТАРЬ спрятан под дверью."}):
            api.chat(self.gid, data)
        for _ in range(24):
            api.commit(self.gid, self.prepare("Осмотреть"))
        with patch.object(llm, "completion", return_value={"content": "Пыль у порога."}) as complete:
            api.draft(self.gid, ChatInput(id=uuid4(), version=25, message="Где янтарь?",
                                         generation=Generation(model="local")))
        system = complete.call_args.args[0]["messages"][0]["content"]
        context = json.loads(system[system.index('{"карточки"'):])
        self.assertEqual(context["прошлые сцены героя"], ["ЯНТАРЬ спрятан под дверью."])

    def test_model_offscreen_event_resolves_only_in_relevant_scene(self):
        def narrative(text, minutes, **effects):
            return {"content": text + "\n<turn>" + json.dumps(
                {"minutes": minutes, "actions": [], **effects}
            ) + "</turn>", "_total_tokens": 70}

        def accept(*responses, message="Осматриваюсь."):
            version = api.view(self.gid)["version"]
            data = ChatInput(id=uuid4(), version=version, message=message, review=True,
                             generation=Generation(model="local"))
            with patch.object(llm, "completion", side_effect=responses) as complete:
                draft = api.draft(self.gid, data)
            self.assertEqual(draft["calls"], complete.call_count)
            api.commit(self.gid, draft["id"])
            return draft

        pending = {"place": "pier", "delay": 2, "premise": "Гонец вышел с письмом."}
        accept(narrative("Дверь за гонцом захлопывается.", 1, pending=[pending]))
        accept(narrative("Огонь в камине потрескивает.", 10))
        api.commit(self.gid, self.prepare("Идти"))
        raw = narrative("Путник осматривает пристань.", 1)
        with patch.object(llm, "completion", side_effect=[raw, {"content": "Некорректный JSON"}]):
            with self.assertRaises(HTTPException):
                api.draft(self.gid, ChatInput(id=uuid4(), version=3, message="Осматриваюсь.",
                                             generation=Generation(model="local")))
        self.assertEqual(api.view(self.gid)["version"], 3)
        resolution = {"content": json.dumps({"outcome": "Гонец спрятал письмо от стражи.",
                                              "consequence": "Из-под доски торчит угол конверта."}),
                      "_total_tokens": 40}
        result = accept(raw, resolution)
        self.assertIn("угол конверта", result["answer"])
        self.assertNotIn("спрятал письмо от стражи", result["answer"])
        self.assertEqual((result["calls"], result["tokens"]), (2, 110))
        self.assertEqual(accept(raw)["calls"], 1)

    def test_world_template_registry_supplies_last_ferry(self):
        default_world = get_world()
        explicit_world = get_world("last_ferry")
        self.assertIs(default_world, explicit_world)
        self.assertIsInstance(default_world, WorldTemplate)
        self.assertIsInstance(default_world, LastFerryWorld)
        self.assertEqual(DEFAULT_WORLD_ID, "last_ferry")
        self.assertEqual(default_world.id, "last_ferry")
        self.assertEqual(default_world.name, "Последний паром")
        self.assertIn(default_world, list_worlds())
        self.assertEqual(set(default_world.places), {"inn", "pier", "island"})
        self.assertEqual(default_world.transitions["pier"], ["inn", "island"])
        self.assertEqual(default_world.present("inn"), {"player": "Вы", "mara": "Мара"})
        self.assertEqual(default_world.present("pier"), {"player": "Вы", "lev": "Лев"})
        self.assertIn("sword", default_world.default_items)
        self.assertIn("token", default_world.default_items)
        self.assertEqual(len(default_world.default_relationships), 2)
        self.assertEqual(
            default_world.action_minutes(Action(kind="move", target="pier", item="")), 5
        )
        self.assertEqual(
            default_world.action_minutes(Action(kind="look", target="", item="")), 1
        )
        initial = default_world.initial_state()
        self.assertEqual(initial["place"], "inn")
        self.assertIn("Осмотреться", default_world.choices(initial))
        with self.assertRaises(KeyError):
            get_world("unknown_world")
        self.assertIs(asgi_app.app, api.app)

    def test_journey(self):
        other = api.create(Game(name="Отдельная история"))["id"]
        discarded = self.prepare("Передать")
        api.cancel(self.gid, discarded)
        with self.assertRaises(HTTPException):
            api.commit(self.gid, discarded)
        self.assertEqual(api.view(self.gid)["version"], 0)
        stale = self.prepare("Осмотреться")
        for version, label in enumerate(
            ["Передать", "Идти · Старая", "Передать", "Идти · Остров"], 1
        ):
            tid = self.prepare(label)
            for _ in range(2):
                self.assertEqual(api.commit(self.gid, tid)["version"], version)
        with self.assertRaises(HTTPException) as conflict:
            api.commit(self.gid, stale)
        self.assertEqual(conflict.exception.status_code, 409)
        self.db.dispose()
        self.assertEqual(api.view(self.gid)["place"], "Остров маяка")
        self.assertEqual(len(api.view(self.gid)["history"]), 4)
        self.assertEqual(api.view(other)["cast"]["Вы"], ["Клинок смотрителя"])

    def test_forbidden_crossing(self):
        api.commit(self.gid, self.prepare("Идти · Старая"))
        with self.assertRaisesRegex(HTTPException, "марку"):
            self.prepare("Идти · Остров")
        self.assertEqual(api.view(self.gid)["version"], 1)

    def test_model_cannot_transfer_an_absent_item(self):
        effects = json.dumps(
            {
                "minutes": 1,
                "actions": [{"kind": "give", "target": "mara", "item": "token"}],
            }
        )
        reply = {"content": f"Вы протягиваете чужую марку.\n<turn>{effects}</turn>"}
        with (
            patch.dict(os.environ, {"LLM_MODEL": "test"}),
            patch.object(llm, "completion", return_value=reply),
        ):
            with self.assertRaises(HTTPException) as unreviewed:
                api.draft(
                    self.gid,
                    ChatInput(id=uuid4(), version=0, message="Отдать чужую марку"),
                )
            self.assertEqual(unreviewed.exception.status_code, 422)

            blocked = api.draft(
                self.gid,
                ChatInput(
                    id=uuid4(),
                    version=0,
                    message="Отдать чужую марку",
                    review=True,
                ),
            )
            self.assertTrue(blocked["blocked"])
            with self.assertRaises(HTTPException) as commit_blocked:
                api.commit(self.gid, blocked["id"])
            self.assertEqual(commit_blocked.exception.status_code, 422)
        self.assertEqual(api.view(self.gid)["history"], [])

    def test_generation_settings_apply_to_draft_and_replay(self):
        generation = Generation(
            model="local/second", temperature=0.4, max_tokens=500
        )
        data = ChatInput(
            id=uuid4(), version=0, message="Осмотреться", generation=generation
        )
        reply = {
            "content": 'На воде туман.\n<turn>{"minutes":2,"actions":[]}</turn>'
        }
        with patch.object(llm, "completion", return_value=reply) as complete:
            draft = api.draft(self.gid, data)
            self.assertEqual(api.draft(self.gid, data), draft)
            complete.assert_called_once()
            payload = complete.call_args.args[0]
            self.assertEqual(
                (payload["model"], payload["temperature"], payload["max_tokens"]),
                ("local/second", 0.4, 500),
            )
            with self.assertRaises(HTTPException) as conflict:
                api.draft(
                    self.gid, data.model_copy(update={"generation": Generation()})
                )
            self.assertEqual(conflict.exception.status_code, 409)
        api.commit(self.gid, draft["id"])
        self.assertEqual(api.view(self.gid)["history"][0]["model"], "local/second")

    def test_demo_preference_overrides_server_model(self):
        with (
            patch.dict(os.environ, {"LLM_MODEL": "configured"}),
            patch.object(llm, "completion") as complete,
        ):
            draft = api.draft(
                self.gid,
                ChatInput(
                    id=uuid4(),
                    version=0,
                    message="Осмотреться",
                    scene_action=True,
                    generation=Generation(model=""),
                ),
            )
            self.assertTrue(draft["answer"])
            complete.assert_not_called()

            with self.assertRaises(HTTPException) as missing_model:
                api.draft(
                    self.gid,
                    ChatInput(
                        id=uuid4(),
                        version=0,
                        message="Свободный ход без модели",
                        generation=Generation(model=""),
                    ),
                )
            self.assertEqual(missing_model.exception.status_code, 422)
            complete.assert_not_called()

    def test_cards_are_local_and_only_present_characters_reach_narrator(self):
        other = api.create(Game(name="Отдельное прохождение"))["id"]
        edit = CardEdit(description="Узор на манжете", voice="Шёпот", revision=0)
        api.edit_card(self.gid, "mara", edit)
        with self.assertRaises(HTTPException) as stale:
            api.edit_card(self.gid, "mara", edit)
        self.assertEqual(stale.exception.status_code, 409)
        self.db.dispose()
        self.assertEqual(
            api.view(self.gid)["cards"][1]["description"], edit.description
        )
        self.assertNotEqual(
            api.view(other)["cards"][1]["description"], edit.description
        )
        reply = {"content": 'Ответ\n<turn>{"minutes":1,"actions":[]}</turn>'}
        with (
            patch.dict(os.environ, {"LLM_MODEL": "test"}),
            patch.object(llm, "completion", return_value=reply) as complete,
        ):
            inn_draft = api.draft(
                self.gid,
                ChatInput(
                    id=uuid4(),
                    version=api.view(self.gid)["version"],
                    message="Осматриваюсь в таверне.",
                ),
            )
            api.commit(self.gid, inn_draft["id"])
            inn_prompt = complete.call_args.args[0]["messages"][0]["content"]
            inn_context = json.loads(inn_prompt[inn_prompt.index('{"карточки"'):])
            inn_cards = inn_context["карточки"]
            self.assertEqual([card["name"] for card in inn_cards], ["Вы", "Мара"])
            self.assertEqual(inn_cards[-1]["voice"], edit.voice)

            api.commit(self.gid, self.prepare("Идти · Старая"))
            pier_draft = api.draft(
                self.gid,
                ChatInput(
                    id=uuid4(),
                    version=api.view(self.gid)["version"],
                    message="Осматриваюсь на пристани.",
                ),
            )
            api.commit(self.gid, pier_draft["id"])
            pier_prompt = complete.call_args.args[0]["messages"][0]["content"]
            pier_context = json.loads(pier_prompt[pier_prompt.index('{"карточки"'):])
            pier_cards = pier_context["карточки"]
            self.assertEqual([card["name"] for card in pier_cards], ["Вы", "Лев"])
            self.assertNotIn(edit.description, pier_prompt)
        with self.assertRaises(HTTPException) as absent:
            api.edit_card(self.gid, "unknown", edit)
        self.assertEqual(absent.exception.status_code, 404)

    def test_chat_inventory_actions_persist_and_validate_ownership(self):
        blade, token = self.world.default_items.values()
        other = api.create(Game(name="Отдельный инвентарь"))["id"]
        scene = api.view(self.gid)

        def action(label: str) -> ChatInput:
            return ChatInput(
                id=uuid4(), version=scene["version"], message=label, scene_action=True
            )

        self.assertEqual(scene["cast"]["Вы"], [blade])
        with patch.object(llm, "completion") as complete:
            drop = action(f"Положить «{blade}»")
            scene = api.chat(self.gid, drop)
            self.assertEqual(api.chat(self.gid, drop), scene)
            self.assertEqual((scene["cast"]["Вы"], scene["ground"]), ([], [blade]))
            with self.assertRaises(HTTPException) as unavailable:
                api.chat(self.gid, action(f"Передать «{blade}» · Мара"))
            self.assertEqual(unavailable.exception.status_code, 422)
            self.assertEqual(api.view(self.gid), scene)
            scene = api.chat(self.gid, action(f"Подобрать «{blade}»"))
            scene = api.chat(self.gid, action(f"Передать «{blade}» · Мара"))
            self.assertEqual(scene["cast"], {"Вы": [token], "Мара": [blade]})
            self.assertEqual(scene["ground"], [])
            scene = api.chat(self.gid, action("Идти · Старая пристань"))
            scene = api.chat(self.gid, action(f"Передать «{token}» · Лев"))
            self.assertEqual(scene["cast"], {"Вы": [], "Лев": [token]})
            complete.assert_not_called()
        self.db.dispose()
        self.assertEqual(api.view(self.gid), scene)
        self.assertEqual(api.view(other)["cast"]["Вы"], [blade])

    def test_free_chat_records_custom_actions_and_keeps_secret_out_of_history(self):
        message = "Мара поднимает таверну в воздух, я отдаю меч ворону."
        connection = Connection(
            base_url="http://localhost:11434/v1", api_key="private"
        )
        data = ChatInput(
            id=uuid4(),
            version=0,
            message=message,
            generation=Generation(model="local"),
            connection=connection,
        )
        with patch.object(
            llm,
            "completion",
            return_value={"content": "Тень таверны проходит по пристани."},
        ) as complete:
            scene = api.chat(self.gid, data)
            self.assertEqual(scene, api.chat(self.gid, data))
            complete.assert_called_once()
            payload, used_connection = complete.call_args.args
            self.assertEqual(used_connection, connection)
            self.assertNotIn("tools", payload)
            self.assertEqual(
                payload["messages"][-1], {"role": "user", "content": message}
            )
        self.assertEqual(scene["history"][0]["message"], message)
        with self.db.connect() as conn:
            saved = (
                conn.execute(
                    select(db.generation_settings).where(
                        db.generation_settings.c.turn_id == str(data.id)
                    )
                )
                .mappings()
                .one()
            )
            self.assertNotIn("private", str(saved))

    def test_inventory_editor_creates_moves_and_deletes_items(self):
        other = api.create(Game(name="Другое прохождение"))["id"]

        def edit(version: int, **changes) -> ChatInput:
            return ChatInput(
                id=uuid4(),
                version=version,
                message="Редактирование инвентаря",
                inventory_edit=InventoryEdit(**changes),
            )

        create_req = edit(0, kind="create", name="Карта", owner="lev")
        scene = api.chat(self.gid, create_req)
        self.assertEqual(api.chat(self.gid, create_req), scene)
        item = next(item for item in scene["inventory"] if item["name"] == "Карта")
        self.assertEqual(item["owner"], "lev")
        with self.assertRaises(HTTPException) as stale:
            api.chat(self.gid, edit(0, kind="delete", item=item["id"]))
        self.assertEqual(stale.exception.status_code, 409)
        with self.assertRaises(HTTPException) as unknown:
            api.chat(self.gid, edit(1, kind="move", item=item["id"], owner="unknown"))
        self.assertEqual(unknown.exception.status_code, 422)
        scene = api.chat(
            self.gid,
            edit(1, kind="update", item=item["id"], owner="inn", name="Карта бухты"),
        )
        self.assertEqual(scene["ground"], ["Карта бухты"])
        scene = api.chat(self.gid, edit(2, kind="delete", item=item["id"]))
        self.assertEqual(scene["ground"], [])
        api.chat(self.gid, edit(3, kind="delete", item="token"))
        self.db.dispose()
        self.assertEqual(api.view(self.gid)["cast"]["Мара"], [])
        self.assertEqual(api.view(other)["cast"]["Мара"], ["Паромная марка"])

    def test_relationships_are_directed_and_local_to_the_game(self):
        other = api.create(Game(name="Отдельный граф"))["id"]
        edit = RelationshipEdit(source="player", target="mara", label="Доверяет")
        reverse = {
            "source": "mara",
            "target": "player",
            "label": "Хочет вернуть клинок отца",
        }
        self.assertIn(edit.model_dump(), api.edit_relationship(self.gid, edit))
        revised = edit.model_copy(update={"label": "Сомневается"})
        self.assertIn(revised.model_dump(), api.edit_relationship(self.gid, revised))
        self.db.dispose()
        self.assertIn(revised.model_dump(), api.view(self.gid)["relationships"])
        self.assertNotIn(revised.model_dump(), api.view(other)["relationships"])
        result = api.edit_relationship(
            self.gid, edit.model_copy(update={"label": None})
        )
        self.assertNotIn(revised.model_dump(), result)
        self.assertIn(reverse, result)
        with self.assertRaises(HTTPException) as invalid:
            api.edit_relationship(
                self.gid, edit.model_copy(update={"target": "player"})
            )
        self.assertEqual(invalid.exception.status_code, 422)

    def test_narrator_adds_only_new_items_in_the_scene(self):
        data = ChatInput(
            id=uuid4(),
            version=0,
            message="Мара кладёт письмо на стол.",
            generation=Generation(model="local"),
        )
        effects = {
            "minutes": 1,
            "actions": [],
            "items": [
                {"name": "Письмо", "owner": "inn"},
                {"name": "письмо", "owner": "player"},
                {"name": "Сундук", "owner": "lev"},
                {"name": "Паромная марка", "owner": "player"},
            ],
        }
        reply = f"На столе лежит письмо.\n<turn>{json.dumps(effects)}</turn>"
        with patch.object(llm, "completion", return_value={"content": reply}) as complete:
            scene = api.chat(self.gid, data)
            self.assertEqual(api.chat(self.gid, data), scene)
            complete.assert_called_once()
        self.assertEqual(scene["ground"], ["Письмо"])
        self.assertEqual(scene["history"][0]["answer"], "На столе лежит письмо.")
        self.assertIn("Подобрать «Письмо»", scene["choices"])
        item = next(item for item in scene["inventory"] if item["name"] == "Письмо")
        self.assertEqual(scene["history"][0]["action"]["created_items"], [item["id"]])

        # Legacy <inventory> fallback is removed: review rejects missing <turn>.
        legacy = 'На столе ключ.\n<inventory>[{"name":"Ключ","owner":"inn"}]</inventory>'
        with patch.object(llm, "completion", return_value={"content": legacy}):
            blocked = api.draft(
                self.gid,
                ChatInput(
                    id=uuid4(),
                    version=scene["version"],
                    message="На столе ключ.",
                    generation=Generation(model="local"),
                    review=True,
                ),
            )
            self.assertTrue(blocked["blocked"])
            self.assertNotIn("Ключ", api.view(self.gid)["ground"])

    def test_select_ferry_variant_without_applying_other_drafts(self):
        api.commit(self.gid, self.prepare("Передать"))
        api.commit(self.gid, self.prepare("Идти · Старая"))
        before = api.view(self.gid)
        data = ChatInput(
            id=uuid4(),
            version=before["version"],
            message="Протягиваю марку Льву.",
            generation=Generation(model="local"),
        )
        handoff = {"kind": "give", "target": "lev", "item": "token"}

        def reply(answer, minutes, actions):
            effects = json.dumps({"minutes": minutes, "actions": actions})
            return {"content": f"{answer}\n<turn>{effects}</turn>"}

        with patch.object(llm, "completion") as complete:
            complete.return_value = reply("Лев принимает марку.", 2, [handoff])
            original = api.draft(self.gid, data)
            self.assertEqual(api.draft(self.gid, data), original)
            complete.assert_called_once()

            retry = data.model_copy(update={"id": uuid4()})
            complete.return_value = reply("Лев принимает марку.", 2, [handoff, handoff])
            with self.assertRaises(HTTPException) as failed:
                api.draft(self.gid, retry)
            self.assertEqual(failed.exception.status_code, 422)
            self.assertEqual(api.view(self.gid), before)

            complete.return_value = reply("Лев отходит к сходням.", 7, [])
            alternative = api.draft(self.gid, retry)
            self.assertEqual(alternative["minutes"], before["minutes"] + 7)
            self.assertEqual(api.view(self.gid), before)
            api.commit(self.gid, alternative["id"])
            api.commit(self.gid, alternative["id"])
            with self.assertRaises(HTTPException) as stale:
                api.commit(self.gid, original["id"])
            self.assertEqual(stale.exception.status_code, 409)

            after = api.view(self.gid)
            self.assertEqual(after["cast"]["Вы"], ["Паромная марка"])
            self.assertEqual(after["cast"]["Лев"], [])
            self.assertEqual(after["minutes"], alternative["minutes"])
            self.assertEqual(len(after["history"]), len(before["history"]) + 1)

            follow_up = data.model_copy(
                update={"id": uuid4(), "version": after["version"]}
            )
            pending = api.draft(self.gid, follow_up)
            prompt = complete.call_args.args[0]["messages"][0]["content"]
            self.assertIn(f'"игровые минуты": {after["minutes"]}', prompt)
            self.assertIn(
                alternative["answer"], str(complete.call_args.args[0]["messages"])
            )
            api.cancel(self.gid, pending["id"])
            with self.assertRaises(HTTPException):
                api.commit(self.gid, pending["id"])
            self.assertEqual(api.view(self.gid), after)

    def test_regenerate_accepted_handoff_and_continue_in_a_branch(self):
        token = self.world.default_items["token"]
        for label in ["Передать", "Идти · Старая", "Передать", "Идти · Остров"]:
            api.commit(self.gid, self.prepare(label))
        original = api.view(self.gid)
        handoff = original["history"][2]
        request = ChatInput(
            id=uuid4(),
            version=original["version"],
            message=handoff["message"],
            replaces=handoff["id"],
            review=True,
        )
        self.assertEqual(original["cast"]["Вы"], [])
        self.assertEqual(original["place"], self.world.places["island"])

        discarded = api.draft(self.gid, request)
        api.cancel(self.gid, discarded["id"])
        self.assertEqual(api.view(self.gid), original)
        request = request.model_copy(update={"id": uuid4()})
        alternate = api.draft(self.gid, request)
        accepted = api.commit(self.gid, alternate["id"])
        self.assertEqual(api.commit(self.gid, alternate["id"]), accepted)
        self.assertEqual(api.view(self.gid), original)
        branch = api.view(accepted["branch"])
        self.assertEqual(branch["parent"], self.gid)
        self.assertEqual(branch["cast"], {"Вы": [token], "Лев": []})
        self.assertEqual(branch["place"], self.world.places["pier"])
        self.assertEqual(branch["minutes"], 8)
        self.assertEqual(len(branch["history"]), 3)
        self.assertEqual(
            [turn["answer"] for turn in branch["history"][:2]],
            [turn["answer"] for turn in original["history"][:2]],
        )
        next_turn = ChatInput(
            id=uuid4(),
            version=branch["version"],
            message=f"Передать «{token}» · Лев",
            scene_action=True,
        )
        updated = api.chat(branch["id"], next_turn)
        self.assertEqual(updated["minutes"], 9)
        self.assertEqual(updated["cast"], {"Вы": [], "Лев": [token]})
        self.assertEqual(api.view(self.gid), original)
        with self.assertRaises(HTTPException):
            api.draft(
                branch["id"],
                request.model_copy(
                    update={"id": uuid4(), "version": updated["version"]}
                ),
            )

    def test_branch_isolates_future_card_and_relationship_edits(self):
        # Turn 1: hand sword to Mara (inn)
        api.commit(self.gid, self.prepare("Передать"))
        # Edit Mara's card and add a relationship BEFORE turn 2
        early_mara = CardEdit(description="Мара после хода 1", voice="Тихо", revision=0)
        api.edit_card(self.gid, "mara", early_mara)
        early_rel = RelationshipEdit(source="player", target="mara", label="Доверяет")
        api.edit_relationship(self.gid, early_rel)

        # Turn 2: move to pier (snapshot captures early_mara + early_rel)
        api.commit(self.gid, self.prepare("Идти · Старая"))
        # Turn 3: hand token to Lev
        api.commit(self.gid, self.prepare("Передать"))
        # Turn 4: move to island
        api.commit(self.gid, self.prepare("Идти · Остров"))

        # Make future edits AFTER turn 4 in parent game
        late_mara = CardEdit(description="Поздняя правка Мары", voice="Громко", revision=1)
        api.edit_card(self.gid, "mara", late_mara)
        late_lev = CardEdit(description="Поздняя правка Льва", voice="Резко", revision=0)
        api.edit_card(self.gid, "lev", late_lev)
        late_rel = RelationshipEdit(source="lev", target="player", label="Враг")
        api.edit_relationship(self.gid, late_rel)
        api.edit_relationship(
            self.gid, RelationshipEdit(source="lev", target="mara", label=None)
        )

        parent = api.view(self.gid)
        turn3 = parent["history"][2]
        turn1 = parent["history"][0]

        # Branch at turn 3 (cutoff = 3 -> initialized from turn 2 snapshot)
        alt3 = api.draft(
            self.gid,
            ChatInput(
                id=uuid4(),
                version=parent["version"],
                message=turn3["message"],
                replaces=turn3["id"],
                review=True,
            ),
        )
        branch3_id = api.commit(self.gid, alt3["id"])["branch"]
        branch3 = api.view(branch3_id)
        branch3_cards = {card["id"]: card for card in branch3["cards"]}
        self.assertEqual(branch3_cards["mara"]["description"], early_mara.description)
        self.assertEqual(branch3_cards["mara"]["voice"], early_mara.voice)
        self.assertEqual(branch3_cards["mara"]["revision"], 1)
        self.assertEqual(
            branch3_cards["lev"]["description"], self.world.default_cards["lev"][0]
        )
        self.assertEqual(branch3_cards["lev"]["revision"], 0)
        self.assertIn(early_rel.model_dump(), branch3["relationships"])
        self.assertNotIn(late_rel.model_dump(), branch3["relationships"])
        self.assertIn(
            {"source": "lev", "target": "mara", "label": "Оставляет марки для пассажиров"},
            branch3["relationships"],
        )

        # Editing a card in branch3 must not affect parent
        api.edit_card(
            branch3_id,
            "mara",
            CardEdit(description="Правка в ветке", voice="Спокойно", revision=1),
        )
        parent_cards = {card["id"]: card for card in api.view(self.gid)["cards"]}
        self.assertEqual(parent_cards["mara"]["description"], late_mara.description)

        # Branch at turn 1 (cutoff = 1 -> initialized from world defaults)
        alt1 = api.draft(
            self.gid,
            ChatInput(
                id=uuid4(),
                version=parent["version"],
                message=turn1["message"],
                replaces=turn1["id"],
                review=True,
            ),
        )
        branch1_id = api.commit(self.gid, alt1["id"])["branch"]
        branch1 = api.view(branch1_id)
        branch1_cards = {card["id"]: card for card in branch1["cards"]}
        self.assertEqual(
            branch1_cards["mara"]["description"], self.world.default_cards["mara"][0]
        )
        self.assertEqual(branch1_cards["mara"]["revision"], 0)
        self.assertEqual(
            branch1_cards["lev"]["description"], self.world.default_cards["lev"][0]
        )
        self.assertEqual(branch1_cards["lev"]["revision"], 0)
        expected_defaults = sorted(
            self.world.default_relationships, key=lambda r: (r["source"], r["target"])
        )
        self.assertEqual(branch1["relationships"], expected_defaults)

        # LLM prompt when drafting replacement for turn 3 sees cutoff-1 cards, not future edits
        reply = {"content": 'Лев ждёт у сходней.\n<turn>{"minutes":1,"actions":[]}</turn>'}
        with patch.object(llm, "completion", return_value=reply) as complete:
            draft_check = api.draft(
                self.gid,
                ChatInput(
                    id=uuid4(),
                    version=parent["version"],
                    message=turn3["message"],
                    replaces=turn3["id"],
                    generation=Generation(model="local"),
                    review=True,
                ),
            )
            prompt = complete.call_args.args[0]["messages"][0]["content"]
            self.assertNotIn(late_lev.description, prompt)
            self.assertIn(self.world.default_cards["lev"][0], prompt)
            api.cancel(self.gid, draft_check["id"])

    def test_review_blocks_invalid_effects_and_retry_uses_the_same_state(self):
        data = ChatInput(
            id=uuid4(),
            version=0,
            message="Путник кладёт клинок на стол.",
            generation=Generation(model="local"),
            review=True,
        )
        drop = {"kind": "drop", "target": "inn", "item": "sword"}
        invalid = {"minutes": 2, "actions": [drop, drop]}
        valid = {"minutes": 3, "actions": [drop]}
        replies = [
            {
                "content": "*Клинок ложится на стол.*<turn>"
                + json.dumps(effects)
                + "</turn>",
                "_total_tokens": tokens,
            }
            for effects, tokens in [(invalid, 24), (valid, 32)]
        ]
        before = api.view(self.gid)
        with patch.object(llm, "completion", side_effect=replies) as complete:
            blocked = api.draft(self.gid, data)
            self.assertTrue(blocked["blocked"])
            self.assertTrue(blocked["warnings"])
            self.assertEqual(blocked["tokens"], 24)
            self.assertFalse(blocked["estimated_tokens"])
            with self.assertRaises(HTTPException):
                api.commit(self.gid, blocked["id"])
            self.assertEqual(api.view(self.gid), before)
            retry = data.model_copy(
                update={"id": uuid4(), "repair": UUID(blocked["id"])}
            )
            with patch.object(
                llm, "completion", side_effect=ValueError("Провайдер недоступен.")
            ):
                with self.assertRaises(HTTPException):
                    api.draft(self.gid, retry)
                self.assertEqual(api.view(self.gid), before)
            repaired = api.draft(self.gid, retry)
            self.assertEqual(repaired, api.draft(self.gid, retry))
            self.assertIn(
                "Перепиши предыдущий черновик", str(complete.call_args.args[0])
            )
        self.assertEqual(repaired["warnings"], [])
        self.assertEqual(repaired["tokens"], 32)
        api.commit(self.gid, repaired["id"])
        self.assertEqual(api.view(self.gid)["ground"], ["Клинок смотрителя"])
        self.assertEqual(api.view(self.gid)["minutes"], 3)
