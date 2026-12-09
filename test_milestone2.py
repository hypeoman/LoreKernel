import base64
import json
import os
import struct
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi import HTTPException

from lore import api, db, engine, llm
from lore.cards import build_png_with_chunks, resolve_macros
from lore.models import (
    CardEdit,
    CastAddInput,
    ChatInput,
    CustomWorldInput,
    Game,
    Generation,
    InventoryEdit,
    KnowledgeCreate,
    ManualNpcInput,
    PlayerCardCreate,
    PlayerCardEdit,
    RelationshipEdit,
    SwitchPlayerCard,
)


def _minimal_png() -> bytes:
    """Create a valid 1x1 RGBA PNG image using stdlib only."""
    sig = b"\x89PNG\r\n\x1a\n"

    def chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0)
    idat = zlib.compress(b"\x00\x20\x40\x60\xff")
    return sig + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def _encode_b64_json(payload: dict) -> str:
    return base64.b64encode(json.dumps(payload, ensure_ascii=False).encode("utf-8")).decode("ascii")


def _mara_v2_card() -> dict:
    return {
        "spec": "chara_card_v2",
        "spec_version": "2.0",
        "data": {
            "name": "Мара",
            "description": "{{char}} держит старую таверну у гавани и присматривает за {{user}}.",
            "personality": "Спокойная, наблюдательная, скупа на лишние слова.",
            "scenario": "Вечер в гавани перед последним паромом; {{user}} и {{char}} у печи.",
            "first_mes": "*{{char}} откладывает счёты и смотрит на {{user}}.* «Успеете к отливу?»",
            "alternate_greetings": [
                "*{{char}} ставит перед {{user}} кружку горячего чая.* «Шторм задерживает паром.»"
            ],
            "mes_example": "<START>\n{{user}}: Где Лев?\n{{char}}: «На пристани, проверяет канаты.»",
            "system_prompt": "Всегда отыгрывай {{char}} сдержанно и внимательно к деталям для {{user}}.",
            "post_history_instructions": "Напоминай {{user}} о приливе, если разговор затянулся.",
            "creator_notes": "Тестовая V2 карточка Мары",
            "tags": ["harbor", "tavern"],
            "creator": "LoreKernel",
            "character_version": "2.0",
            "character_book": {
                "name": "Гавань",
                "scan_depth": 10,
                "entries": [
                    {
                        "id": 1,
                        "name": "Печать маяка",
                        "keys": ["маяк", "клеймо"],
                        "content": "{{char}} знает, что клеймо на клинке принадлежит смотрителю маяка и важно для {{user}}.",
                        "enabled": True,
                        "constant": False,
                        "insertion_order": 20,
                    },
                    {
                        "id": 2,
                        "name": "Прилив",
                        "keys": [],
                        "content": "Последний паром уходит с началом ночного прилива.",
                        "enabled": True,
                        "constant": True,
                        "insertion_order": 10,
                    },
                ],
            },
            "extensions": {"custom_flag": "keep_me_v2"},
        },
    }


def _mara_v3_card() -> dict:
    v3 = _mara_v2_card()
    v3["spec"] = "chara_card_v3"
    v3["spec_version"] = "3.0"
    v3["data"]["description"] = (
        "{{char}} (V3) держит таверну «У отлива» и оценивающе смотрит на {{user}}."
    )
    v3["data"]["alternate_greetings"].append(
        "*{{char}} протягивает {{user}} медную марку.* «Держите, пока Лев не снялся с якоря.»"
    )
    v3["data"]["extensions"] = {"custom_flag": "keep_me_v3", "v3_meta": True}
    return v3


class Milestone2WorldsCardsPersonas(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        url = os.getenv(
            "LORE_TEST_DATABASE_URL", f"sqlite:///{Path(directory.name) / 'test_m2.db'}"
        )
        self.db = db.create_db_engine(url)
        self.addCleanup(self.db.dispose)
        db.ensure_schema(self.db)
        self.enterContext(patch.object(db, "db", self.db))
        self.enterContext(patch.dict(os.environ, {"LLM_MODEL": ""}))

    def test_import_sillytavern_v2_and_v3_json_and_png_with_v3_priority(self):
        # 1. Import V2 JSON
        v2_payload = _mara_v2_card()
        v2_bytes = json.dumps(v2_payload, ensure_ascii=False).encode("utf-8")
        v2_card = engine.import_card(v2_bytes, filename="mara_v2.json")
        self.assertEqual(v2_card["spec"], "chara_card_v2")
        self.assertEqual(v2_card["name"], "Мара")
        self.assertFalse(v2_card["has_portrait"])
        self.assertIsNone(v2_card["portrait_url"])
        self.assertEqual(v2_card["raw_data"]["data"]["extensions"]["custom_flag"], "keep_me_v2")
        self.assertEqual(v2_card["lorebook_entries_count"], 2)
        self.assertEqual(len(v2_card["greetings"]), 2)

        # 2. Import V3 JSON
        v3_payload = _mara_v3_card()
        v3_bytes = json.dumps(v3_payload, ensure_ascii=False).encode("utf-8")
        v3_card = engine.import_card(v3_bytes, filename="mara_v3.json")
        self.assertEqual(v3_card["spec"], "chara_card_v3")
        self.assertEqual(len(v3_card["greetings"]), 3)
        self.assertEqual(v3_card["raw_data"]["data"]["extensions"]["v3_meta"], True)

        # 3. Import PNG containing BOTH chara (V2) and ccv3 (V3) -> must prefer V3 and preserve portrait!
        dual_png = build_png_with_chunks(
            _minimal_png(),
            {
                "chara": _encode_b64_json(v2_payload),
                "ccv3": _encode_b64_json(v3_payload),
            },
        )
        imported_png = engine.import_card(dual_png, filename="mara.png", content_type="image/png")
        self.assertEqual(imported_png["spec"], "chara_card_v3")
        self.assertIn("(V3)", imported_png["description"])
        self.assertTrue(imported_png["has_portrait"])
        self.assertEqual(imported_png["portrait_url"], f"/api/cards/{imported_png['id']}/portrait")
        self.assertEqual(engine.get_imported_card_portrait(imported_png["id"]), dual_png)
        fetched = api.get_card(imported_png["id"])
        self.assertEqual(fetched["raw_data"], v3_payload)

        # 4. Import V2-only PNG (chara chunk only)
        v2_png = build_png_with_chunks(_minimal_png(), {"chara": _encode_b64_json(v2_payload)})
        v2_png_card = engine.import_card(v2_png, filename="mara_v2.png")
        self.assertEqual(v2_png_card["spec"], "chara_card_v2")
        self.assertTrue(v2_png_card["has_portrait"])
        self.assertEqual(engine.get_imported_card_portrait(v2_png_card["id"]), v2_png)

        # 5. Listing and deleting imported cards
        self.assertEqual(len(api.list_cards()), 4)
        api.delete_card(v2_card["id"])
        self.assertEqual(len(api.list_cards()), 3)
        with self.assertRaises(HTTPException) as missing:
            api.get_card(v2_card["id"])
        self.assertEqual(missing.exception.status_code, 404)

    def test_corrupted_and_invalid_cards_return_clear_422_errors(self):
        bad_cases = [
            (b"", "empty.json", "пустой"),
            (b"{not valid json", "broken.json", "JSON"),
            (json.dumps({"spec": "chara_card_v1", "data": {"name": "A"}}).encode(), "v1.json", "V2"),
            (json.dumps({"spec": "chara_card_v2", "data": {}}).encode(), "noname.json", "имя"),
            (
                json.dumps(
                    {
                        "spec": "chara_card_v3",
                        "data": {"name": "Mara", "alternate_greetings": "wrong"},
                    }
                ).encode(),
                "badalt.json",
                "alternate_greetings",
            ),
            (
                json.dumps(
                    {
                        "spec": "chara_card_v2",
                        "data": {"name": "Mara", "character_book": {"entries": "wrong"}},
                    }
                ).encode(),
                "badbook.json",
                "character_book.entries",
            ),
            (_minimal_png(), "plain.png", "ccv3"),
            (_minimal_png()[:-4] + b"\x00\x00\x00\x00", "badcrc.png", "CRC"),
            (_minimal_png()[:15], "truncated.png", "PNG"),
            (
                build_png_with_chunks(_minimal_png(), {"ccv3": "!!!not-base64!!!"}),
                "badb64.png",
                "Base64",
            ),
        ]
        for raw, name, expected_fragment in bad_cases:
            with self.subTest(file=name):
                with self.assertRaises(HTTPException) as ctx:
                    engine.import_card(raw, filename=name)
                self.assertEqual(ctx.exception.status_code, 422)
                self.assertIn(expected_fragment, ctx.exception.detail)

    def test_card_world_greeting_picker_and_prompt_rules_and_lorebook(self):
        dual_png = build_png_with_chunks(
            _minimal_png(),
            {"ccv3": _encode_b64_json(_mara_v3_card())},
        )
        mara = engine.import_card(dual_png, filename="mara.png")
        persona = api.create_player_card(
            PlayerCardCreate(
                name="Капитан Арина",
                description="Бывший лоцман с потрёпанным компасом.",
                voice="Говорит кратко и по делу.",
            )
        )

        # Out-of-range greeting rejected cleanly
        with self.assertRaises(HTTPException) as bad_greeting:
            api.create(Game(card_id=mara["id"], greeting_index=5))
        self.assertEqual(bad_greeting.exception.status_code, 422)

        # Start world from Mara's 2nd greeting (index 1)
        gid = api.create(
            Game(
                name="Шторм у причала",
                card_id=mara["id"],
                greeting_index=1,
                place_name="Таверна «У отлива»",
                player_card_id=persona["id"],
            )
        )["id"]
        scene = api.view(gid)
        self.assertEqual(scene["world"], "Мара")
        self.assertEqual(scene["place"], "Таверна «У отлива»")
        self.assertEqual(scene["player_name"], "Капитан Арина")
        self.assertEqual(
            scene["intro"],
            "*Мара ставит перед Капитан Арина кружку горячего чая.* «Шторм задерживает паром.»",
        )
        self.assertIn("Капитан Арина", scene["scenario"])
        self.assertIn("Мара", scene["scenario"])

        mara_in_scene = next(c for c in scene["cards"] if c["id"] != "player")
        self.assertEqual(mara_in_scene["portrait_url"], mara["portrait_url"])
        self.assertIn("Мара (V3)", mara_in_scene["description"])
        self.assertIn("Капитан Арина", mara_in_scene["description"])
        self.assertEqual(mara_in_scene["lorebook_entries_count"], 2)

        # Check LLM prompt receives card fields, instructions (subordinated to engine rules),
        # scenario, and matched lorebook entries with macros resolved!
        reply = {
            "content": '*Мара кивает.* «Это старое клеймо.»\n<turn>{"minutes":2,"actions":[]}</turn>'
        }
        with patch.object(llm, "completion", return_value=reply) as complete:
            draft = api.draft(
                gid,
                ChatInput(
                    id=uuid4(),
                    version=0,
                    message="Показываю клеймо на клинке.",
                    generation=Generation(model="test-model"),
                ),
            )
            api.commit(gid, draft["id"])
            sys_prompt = complete.call_args.args[0]["messages"][0]["content"]
            intro_msg = complete.call_args.args[0]["messages"][1]["content"]
            self.assertEqual(intro_msg, scene["intro"])
            self.assertIn("строго в рамках правил движка", sys_prompt)
            context = json.loads(sys_prompt[sys_prompt.index('{"карточки"'):])
            npc_ctx = next(c for c in context["карточки"] if c["name"] == "Мара")
            self.assertIn("Капитан Арина", npc_ctx["description"])
            self.assertIn("Спокойная", npc_ctx["personality"])
            self.assertIn("Капитан Арина: Где Лев?", npc_ctx["dialogue_examples"])
            self.assertIn("Мара: «На пристани", npc_ctx["dialogue_examples"])
            self.assertIn("Мара", npc_ctx["card_instructions"])
            self.assertIn("Капитан Арина", npc_ctx["post_history_instructions"])
            self.assertIn("сценарий", context)
            # Both constant entry ("Прилив") and keyword-triggered ("клеймо") match!
            lore_texts = [entry["content"] for entry in context["лорбук"]]
            self.assertTrue(any("ночного прилива" in t for t in lore_texts))
            self.assertTrue(
                any("Мара знает, что клеймо" in t and "Капитан Арина" in t for t in lore_texts)
            )

        # Engine rules still block invalid actions even with card instructions present
        bad_effects = json.dumps(
            {
                "minutes": 1,
                "actions": [{"kind": "give", "target": mara_in_scene["id"], "item": "missing"}],
            }
        )
        with patch.object(
            llm,
            "completion",
            return_value={"content": f"Отдаю несуществующий ключ.\n<turn>{bad_effects}</turn>"},
        ):
            blocked = api.draft(
                gid,
                ChatInput(
                    id=uuid4(),
                    version=1,
                    message="Отдаю ключ.",
                    generation=Generation(model="test-model"),
                    review=True,
                ),
            )
            self.assertTrue(blocked["blocked"])

    def test_acceptance_import_mara_add_to_separate_world_and_switch_player_card(self):
        # Step 1: Import Mara (PNG with V3+V2)
        mara_png = build_png_with_chunks(
            _minimal_png(),
            {
                "chara": _encode_b64_json(_mara_v2_card()),
                "ccv3": _encode_b64_json(_mara_v3_card()),
            },
        )
        mara = engine.import_card(mara_png, filename="mara.png")

        # Step 2: Start a world from Mara's greeting #2 (alternate greeting)
        card_gid = api.create(
            Game(
                name="История Мары",
                card_id=mara["id"],
                greeting_index=2,
            )
        )["id"]
        card_scene = api.view(card_gid)
        self.assertIn("медную марку", card_scene["intro"])
        self.assertIn("Мара", card_scene["cast"])

        # Step 3: Build a separate world manually & add Mara through the cast editor
        manual_gid = api.create(
            Game(
                custom_world=CustomWorldInput(
                    world_name="Забытый маяк",
                    intro="Над скалами гудит туманный горн. {{user}} выходит на каменный двор.",
                    scenario="Отдалённый островной маяк, куда редко заходят суда.",
                    places=["Каменный двор", "Башня маяка"],
                    characters=[
                        ManualNpcInput(
                            name="Елена",
                            description="{{char}} чинит линзу маяка и ждёт {{user}}.",
                            voice="Бодрая и точная.",
                            location="start",
                        )
                    ],
                )
            )
        )["id"]

        # Create two editable player cards
        card_a = api.create_player_card(
            PlayerCardCreate(
                name="Путник Ролан",
                description="Опытный картограф с севера.",
                voice="Спокойный тон.",
            )
        )
        card_b = api.create_player_card(
            PlayerCardCreate(
                name="Капитан Арина",
                description="Командир торгового брига.",
                voice="Решительная речь.",
            )
        )
        # Edit card_b and verify optimistic concurrency
        edited_b = api.edit_player_card(
            card_b["id"],
            PlayerCardEdit(
                name="Капитан Арина",
                description="Командир торгового брига со старой картой бухты.",
                voice="Решительная речь.",
                revision=card_b["revision"],
            ),
        )
        self.assertEqual(edited_b["revision"], 2)
        with self.assertRaises(HTTPException) as stale:
            api.edit_player_card(
                card_b["id"],
                PlayerCardEdit(
                    name="Старая версия",
                    description="",
                    voice="",
                    revision=1,
                ),
            )
        self.assertEqual(stale.exception.status_code, 409)

        # Activate card_a in the separate manual world
        scene = api.switch_player_card(manual_gid, SwitchPlayerCard(player_card_id=card_a["id"]))
        self.assertEqual(scene["player_name"], "Путник Ролан")
        self.assertIn("Путник Ролан выходит на каменный двор", scene["intro"])

        # Add imported Mara into the separate manual world via cast editor
        scene = api.add_to_cast(
            manual_gid,
            CastAddInput(card_id=mara["id"], location="start"),
        )
        mara_npc = next(c for c in scene["cards"] if c["name"] == "Мара")
        elena_npc = next(c for c in scene["cards"] if c["name"] == "Елена")
        self.assertEqual(mara_npc["portrait_url"], mara["portrait_url"])

        # Verify {{char}} resolves to each NPC's own card & {{user}} to active player card!
        self.assertIn("Мара (V3)", mara_npc["description"])
        self.assertIn("Путник Ролан", mara_npc["description"])
        self.assertIn("Елена чинит линзу маяка и ждёт Путник Ролан", elena_npc["description"])

        # Build hero history, inventory, knowledge, and relationships under hero ID "player"
        scene = api.chat(
            manual_gid,
            ChatInput(
                id=uuid4(),
                version=scene["version"],
                message="Редактирование инвентаря",
                inventory_edit=InventoryEdit(kind="create", name="Медный фонарь", owner="player"),
            ),
        )
        scene = api.chat(
            manual_gid,
            ChatInput(
                id=uuid4(),
                version=scene["version"],
                message="Поговорить · Мара",
                scene_action=True,
            ),
        )
        api.add_knowledge(
            manual_gid,
            KnowledgeCreate(
                character="player",
                fact="В подвале башни спрятан запасной ключ от пристани.",
            ),
        )
        api.edit_relationship(
            manual_gid,
            RelationshipEdit(source="player", target=mara_npc["id"], label="Доверяет в бурю"),
        )
        api.edit_relationship(
            manual_gid,
            RelationshipEdit(source=mara_npc["id"], target="player", label="Помнит старый долг"),
        )

        before_switch = api.view(manual_gid)
        self.assertEqual(before_switch["player_name"], "Путник Ролан")
        self.assertEqual(len(before_switch["history"]), 2)
        self.assertEqual(before_switch["cast"]["Путник Ролан"], ["Медный фонарь"])
        self.assertEqual(len(before_switch["knowledge"]), 1)
        self.assertEqual(len(before_switch["relationships"]), 2)

        # Switch active player card from card_a to card_b!
        after_switch = api.switch_player_card(
            manual_gid,
            SwitchPlayerCard(player_card_id=card_b["id"]),
        )
        self.db.dispose()
        reloaded = api.view(manual_gid)
        self.assertEqual(reloaded, after_switch)

        # Verify hero identity switched while history, items, knowledge, and relationships persist!
        self.assertEqual(reloaded["player_name"], "Капитан Арина")
        self.assertEqual(reloaded["player_card_id"], card_b["id"])
        self.assertEqual(reloaded["history"], before_switch["history"])
        self.assertEqual(reloaded["cast"]["Капитан Арина"], ["Медный фонарь"])
        self.assertEqual(
            [item for item in reloaded["inventory"] if item["owner"] == "player"][0]["name"],
            "Медный фонарь",
        )
        self.assertEqual(reloaded["knowledge"], before_switch["knowledge"])
        self.assertEqual(reloaded["knowledge"][0]["character"], "player")
        self.assertEqual(reloaded["relationships"], before_switch["relationships"])

        # Verify {{user}} updated across intro, Mara's card, Elena's card, and LLM prompt!
        self.assertIn("Капитан Арина выходит на каменный двор", reloaded["intro"])
        mara_after = next(c for c in reloaded["cards"] if c["id"] == mara_npc["id"])
        elena_after = next(c for c in reloaded["cards"] if c["id"] == elena_npc["id"])
        self.assertIn("Капитан Арина", mara_after["description"])
        self.assertNotIn("Путник Ролан", mara_after["description"])
        self.assertIn("Елена чинит линзу маяка и ждёт Капитан Арина", elena_after["description"])

        reply = {"content": 'Огни маяка вспыхивают.\n<turn>{"minutes":1,"actions":[]}</turn>'}
        with patch.object(llm, "completion", return_value=reply) as complete:
            draft = api.draft(
                manual_gid,
                ChatInput(
                    id=uuid4(),
                    version=reloaded["version"],
                    message="Осматриваю клеймо и спрашиваю о ключе.",
                    generation=Generation(model="test-model"),
                ),
            )
            prompt = complete.call_args.args[0]["messages"][0]["content"]
            context = json.loads(prompt[prompt.index('{"карточки"'):])
            names = [c["name"] for c in context["карточки"]]
            self.assertEqual(names, ["Капитан Арина", "Елена", "Мара"])
            self.assertIn(
                "В подвале башни спрятан запасной ключ от пристани.",
                [item["fact"] for item in context["знания"]["player"]],
            )
            api.cancel(manual_gid, draft["id"])

    def test_branching_preserves_custom_world_added_cast_and_knowledge(self):
        mara_png = build_png_with_chunks(_minimal_png(), {"ccv3": _encode_b64_json(_mara_v3_card())})
        mara = engine.import_card(mara_png, filename="mara.png")
        gid = api.create(Game(name="Основное"))["id"]
        api.add_to_cast(gid, CastAddInput(card_id=mara["id"], location="inn"))
        api.add_knowledge(gid, KnowledgeCreate(character="player", fact="Код от замка — 42."))

        scene = api.view(gid)
        # Turn 1: talk to Mara (added)
        scene = api.chat(
            gid,
            ChatInput(
                id=uuid4(),
                version=scene["version"],
                message="Осмотреться",
                scene_action=True,
            ),
        )
        # Turn 2: hand sword to base Mara
        scene = api.chat(
            gid,
            ChatInput(
                id=uuid4(),
                version=scene["version"],
                message="Передать «Клинок смотрителя» · Мара",
                scene_action=True,
            ),
        )
        # Add knowledge AFTER turn 2 (must not leak into branch at turn 2!)
        api.add_knowledge(gid, KnowledgeCreate(character="player", fact="Поздний факт."))

        parent = api.view(gid)
        turn2 = parent["history"][1]
        alt = api.draft(
            gid,
            ChatInput(
                id=uuid4(),
                version=parent["version"],
                message=turn2["message"],
                replaces=turn2["id"],
                review=True,
            ),
        )
        branch_id = api.commit(gid, alt["id"])["branch"]
        branch = api.view(branch_id)
        facts = [item["fact"] for item in branch["knowledge"]]
        self.assertEqual(facts, ["Код от замка — 42."])
        self.assertEqual(len([c for c in branch["cards"] if c["is_custom"]]), 1)

    def test_macro_resolution_case_insensitivity_and_escaping(self):
        text = "{{USER}} встречает {{Char}}, а {{user}} отвечает {{CHAR}}."
        self.assertEqual(
            resolve_macros(text, user_name=r"Арина \1", char_name="Мара"),
            r"Арина \1 встречает Мара, а Арина \1 отвечает Мара.",
        )

    def test_card_edit_preserves_macros_and_allows_moving_npc(self):
        gid = api.create(
            Game(
                custom_world=CustomWorldInput(
                    world_name="Тест локаций",
                    intro="Старт.",
                    scenario="",
                    places=["Площадь", "Таверна"],
                    characters=[ManualNpcInput(name="Ганс", description="Привет, {{user}}!", voice="")],
                )
            )
        )["id"]
        scene = api.view(gid)
        hans = next(c for c in scene["cards"] if c["name"] == "Ганс")
        self.assertEqual(hans["description"], "Привет, Вы!")
        self.assertEqual(hans["raw_description"], "Привет, {{user}}!")

        # Move Hans to Таверна (place_1) and update description with {{char}}
        updated = api.edit_card(
            gid,
            hans["id"],
            CardEdit(
                description="{{char}} ждёт {{user}} в таверне.",
                voice="Громко",
                revision=hans["revision"],
                location="place_1",
            ),
        )
        self.assertEqual(updated["location"], "place_1")
        self.assertEqual(updated["description"], "Ганс ждёт Вы в таверне.")
        # Hans is no longer in "Площадь" ("start"), so not in current scene's cast
        scene_after = api.view(gid)
        self.assertNotIn("Ганс", scene_after["cast"])
        # Move player to Таверна -> Hans is there!
        moved = api.chat(
            gid,
            ChatInput(
                id=uuid4(),
                version=scene_after["version"],
                message="Идти · Таверна",
                scene_action=True,
            ),
        )
        self.assertIn("Ганс", moved["cast"])

    def test_png_itxt_and_ztxt_chunks_and_http_portrait_endpoint(self):
        base = _minimal_png()
        v3_b64 = _encode_b64_json(_mara_v3_card()).encode("utf-8")

        def inject_raw_chunk(png_bytes: bytes, ctype: bytes, payload: bytes) -> bytes:
            # Insert right before IEND (last 12 bytes of minimal PNG)
            crc = zlib.crc32(ctype + payload) & 0xFFFFFFFF
            chunk = struct.pack(">I", len(payload)) + ctype + payload + struct.pack(">I", crc)
            return png_bytes[:-12] + chunk + png_bytes[-12:]

        # Compressed iTXt ccv3 chunk
        itxt_payload = (
            b"ccv3\x00"
            + b"\x01\x00"  # compressed, deflate
            + b"\x00\x00"  # empty language tag & translated keyword
            + zlib.compress(v3_b64)
        )
        itxt_png = inject_raw_chunk(base, b"iTXt", itxt_payload)
        card_itxt = engine.import_card(itxt_png, filename="mara_itxt.png")
        self.assertEqual(card_itxt["spec"], "chara_card_v3")
        self.assertEqual(api.get_card_portrait(card_itxt["id"]).body, itxt_png)
        self.assertEqual(api.get_card_portrait(card_itxt["id"]).media_type, "image/png")

        # Compressed zTXt chara chunk
        ztxt_payload = b"chara\x00\x00" + zlib.compress(_encode_b64_json(_mara_v2_card()).encode("latin-1"))
        ztxt_png = inject_raw_chunk(base, b"zTXt", ztxt_payload)
        card_ztxt = engine.import_card(ztxt_png, filename="mara_ztxt.png")
        self.assertEqual(card_ztxt["spec"], "chara_card_v2")

    def test_ensure_schema_upgrades_legacy_tables_safely(self):
        from sqlalchemy import text

        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        legacy_engine = db.create_db_engine(
            f"sqlite:///{Path(directory.name) / 'legacy.db'}"
        )
        self.addCleanup(legacy_engine.dispose)
        with legacy_engine.begin() as conn:
            conn.execute(
                text(
                    "CREATE TABLE game (id VARCHAR PRIMARY KEY, name VARCHAR NOT NULL, "
                    "world_version INTEGER NOT NULL, revision INTEGER NOT NULL, state JSON NOT NULL)"
                )
            )
            conn.execute(
                text(
                    "CREATE TABLE character_card (game VARCHAR NOT NULL, character VARCHAR NOT NULL, "
                    "description VARCHAR NOT NULL, voice VARCHAR NOT NULL, revision INTEGER NOT NULL, "
                    "PRIMARY KEY (game, character))"
                )
            )
        # Running ensure_schema twice must be idempotent and add missing columns + new tables
        db.ensure_schema(legacy_engine)
        db.ensure_schema(legacy_engine)
        gid = engine.create_game(Game(name="После обновления"), engine=legacy_engine)["id"]
        scene = engine.view_game(gid, engine=legacy_engine)
        self.assertEqual(scene["world"], "Последний паром")

