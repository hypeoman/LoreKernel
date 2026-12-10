"""Tests for lore.llm transport/schema handling and related models.

No external network: the HTTP transport is exercised against a local
http.server bound to 127.0.0.1.
"""

import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch
from uuid import uuid4

from pydantic import BaseModel, Field, ValidationError

from lore import llm
from lore.api import ProbeReply
from lore.models import (
    ChatInput,
    Connection,
    ConnectionCheck,
    Game,
    Generation,
    InventoryEdit,
    NpcReaction,
    OffscreenOutcome,
    StructuredTurn,
    TurnEffects,
)

FORBIDDEN_SCHEMA_KEYS = {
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


def walk_schema(node):
    """Yield every schema dict node recursively (excluding properties/$defs name maps)."""
    if isinstance(node, dict):
        yield node
        for key, value in node.items():
            if key in ("properties", "$defs") and isinstance(value, dict):
                for sub in value.values():
                    yield from walk_schema(sub)
            else:
                yield from walk_schema(value)
    elif isinstance(node, list):
        for value in node:
            yield from walk_schema(value)


class StrictSchemaTests(unittest.TestCase):
    def assert_strict(self, model):
        schema = llm._strict_schema(model)
        for node in walk_schema(schema):
            self.assertFalse(
                FORBIDDEN_SCHEMA_KEYS & set(node),
                f"{model.__name__}: forbidden keys {FORBIDDEN_SCHEMA_KEYS & set(node)}",
            )
            if node.get("type") == "object":
                self.assertIs(node.get("additionalProperties"), False)
                properties = node.get("properties") or {}
                self.assertEqual(node.get("required"), list(properties))
        return schema

    def test_structured_turn_schema_is_strict(self):
        schema = self.assert_strict(StructuredTurn)
        self.assertIn("$defs", schema)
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
        defs = schema["$defs"]
        self.assertIn("Action", defs)
        for node in walk_schema(schema):
            ref = node.get("$ref")
            if isinstance(ref, str):
                self.assertTrue(ref.startswith("#/$defs/"))
                self.assertIn(ref.removeprefix("#/$defs/"), defs)

    def test_offscreen_outcome_schema_is_strict(self):
        schema = self.assert_strict(OffscreenOutcome)
        self.assertEqual(set(schema["required"]), {"outcome", "consequence"})

    def test_npc_reaction_schema_is_strict(self):
        schema = self.assert_strict(NpcReaction)
        self.assertEqual(set(schema["required"]), {"reaction"})

    def test_turn_effects_schema_is_strict(self):
        schema = self.assert_strict(TurnEffects)
        self.assertIn("$defs", schema)
        self.assertIn("Action", schema["$defs"])
        self.assertNotIn("narration", schema["properties"])

    def test_probe_reply_converts_const_to_enum(self):
        schema = self.assert_strict(ProbeReply)
        self.assertEqual(schema["properties"]["ok"]["enum"], ["ok"])
        self.assertNotIn("const", schema["properties"]["ok"])

    def test_field_names_matching_forbidden_keywords_are_preserved(self):
        class FieldNamesModel(BaseModel):
            default: str = Field(default="a", min_length=1)
            format: str = Field(max_length=10)
            pattern: str = Field(pattern="^[a-z]+$")
            minimum: int = Field(ge=0)

        schema = self.assert_strict(FieldNamesModel)
        self.assertEqual(
            set(schema["properties"]),
            {"default", "format", "pattern", "minimum"},
        )
        self.assertEqual(
            set(schema["required"]),
            {"default", "format", "pattern", "minimum"},
        )


class GenerationLimitsTests(unittest.TestCase):
    def test_default_raises_from_350_to_1100(self):
        self.assertEqual(Generation().max_tokens, 1100)

    def test_upper_bound(self):
        self.assertEqual(Generation(max_tokens=8192).max_tokens, 8192)
        with self.assertRaises(ValidationError):
            Generation(max_tokens=8193)
        with self.assertRaises(ValidationError):
            Generation(max_tokens=31)


class ChatReplyTests(unittest.TestCase):
    def test_truncated_answer_raises_explicit_token_error(self):
        generation = Generation(model="fixture", max_tokens=400)
        with patch.object(
            llm,
            "completion",
            return_value={
                "content": "обрезанный текст",
                "_total_tokens": 7,
                "_finish_reason": "length",
            },
        ):
            with self.assertRaises(ValueError) as ctx:
                llm.chat_reply([{"role": "user", "content": "Привет"}], generation, None)
        message = str(ctx.exception)
        self.assertIn("max_tokens=400", message)
        self.assertIn("8192", message)
        self.assertNotIn("некорректные данные", message)

    def test_normal_finish_returns_tuple(self):
        generation = Generation(model="fixture")
        with patch.object(
            llm,
            "completion",
            return_value={
                "content": "  Ответ модели.  ",
                "_total_tokens": 42,
                "_finish_reason": "stop",
            },
        ):
            reply, tokens, estimated = llm.chat_reply(
                [{"role": "user", "content": "Привет"}], generation, None
            )
        self.assertEqual(reply, "Ответ модели.")
        self.assertEqual(tokens, 42)
        self.assertFalse(estimated)

    def test_missing_usage_falls_back_to_estimate(self):
        generation = Generation(model="fixture")
        with patch.object(
            llm,
            "completion",
            return_value={"content": "Ответ.", "_total_tokens": None, "_finish_reason": "stop"},
        ):
            reply, tokens, estimated = llm.chat_reply(
                [{"role": "user", "content": "Привет"}], generation, None
            )
        self.assertEqual(reply, "Ответ.")
        self.assertIsInstance(tokens, int)
        self.assertTrue(estimated)


class _TransportHandler(BaseHTTPRequestHandler):
    responses: list = []
    calls: list = []

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        _TransportHandler.calls.append(
            {
                "path": self.path,
                "body": json.loads(body) if body else None,
                "authorization": self.headers.get("Authorization"),
            }
        )
        status, payload, headers = _TransportHandler.responses.pop(0)
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


class CompletionTransportTests(unittest.TestCase):
    SUCCESS = {
        "choices": [
            {"message": {"role": "assistant", "content": "Готово"}, "finish_reason": "stop"}
        ],
        "usage": {"total_tokens": 17},
    }

    def setUp(self):
        _TransportHandler.responses = []
        _TransportHandler.calls = []
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _TransportHandler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)
        host, port = self.server.server_address[:2]
        self.connection = Connection(
            base_url=f"http://{host}:{port}/v1", api_key="test-key"
        )
        # local http.server must not be routed through an OS proxy
        proxy = patch("urllib.request.getproxies", return_value={})
        proxy.start()
        self.addCleanup(proxy.stop)

    def _stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def queue(self, status, payload, headers=None):
        _TransportHandler.responses.append((status, payload, headers))

    def test_success_response_carries_finish_reason_and_usage(self):
        self.queue(200, self.SUCCESS)
        result = llm.completion({"model": "m", "messages": []}, self.connection)
        self.assertEqual(result["content"], "Готово")
        self.assertEqual(result["_finish_reason"], "stop")
        self.assertEqual(result["_total_tokens"], 17)
        call = _TransportHandler.calls[0]
        self.assertTrue(call["path"].endswith("/chat/completions"))
        self.assertEqual(call["authorization"], "Bearer test-key")
        self.assertEqual(call["body"]["model"], "m")

    def test_structured_reply_sends_strict_json_schema(self):
        self.queue(200, self.SUCCESS)
        generation = Generation(model="m", output="structured")
        llm.chat_reply(
            [{"role": "user", "content": "Привет"}],
            generation,
            self.connection,
            schema=StructuredTurn,
        )
        body = _TransportHandler.calls[0]["body"]
        response_format = body["response_format"]
        self.assertEqual(response_format["type"], "json_schema")
        self.assertEqual(response_format["json_schema"]["name"], "StructuredTurn")
        self.assertIs(response_format["json_schema"]["strict"], True)
        self.assertEqual(
            set(response_format["json_schema"]["schema"]["required"]),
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

    def test_http_error_mapping(self):
        cases = {
            400: "отклонил",
            401: "ключ",
            403: "ключ",
            404: "не нашёл",
            500: "провайдера",
            503: "провайдера",
        }
        for status, expected in cases.items():
            with self.subTest(status=status):
                self.queue(status, {"error": "boom"})
                with self.assertRaises(ValueError) as ctx:
                    llm.completion({"model": "m", "messages": []}, self.connection)
                self.assertIn(expected, str(ctx.exception))
                self.assertNotIn("test-key", str(ctx.exception))
                self.assertNotIn("boom", str(ctx.exception))

    def test_rate_limit_retries_once_then_succeeds(self):
        self.queue(429, {"error": "slow down"}, {"Retry-After": "0"})
        self.queue(200, self.SUCCESS)
        result = llm.completion({"model": "m", "messages": []}, self.connection)
        self.assertEqual(result["content"], "Готово")
        self.assertEqual(len(_TransportHandler.calls), 2)

    def test_rate_limit_twice_reports_final_message(self):
        self.queue(429, {"error": "slow down"}, {"Retry-After": "0"})
        self.queue(429, {"error": "slow down"}, {"Retry-After": "0"})
        with self.assertRaises(ValueError) as ctx:
            llm.completion({"model": "m", "messages": []}, self.connection)
        self.assertIn("429", str(ctx.exception))
        self.assertIn("повторной", str(ctx.exception))
        self.assertEqual(len(_TransportHandler.calls), 2)


class ConnectionValidationTests(unittest.TestCase):
    def test_rejects_link_local_metadata_address(self):
        with self.assertRaises(ValidationError) as ctx:
            Connection(base_url="http://169.254.169.254/latest/meta-data/")
        self.assertIn("169.254", str(ctx.exception))
        with self.assertRaises(ValidationError):
            Connection(base_url="http://[fe80::1]/v1")
        with self.assertRaises(ValidationError):
            Connection(base_url="http://[::ffff:169.254.169.254]/v1")

    def test_accepts_local_ollama(self):
        self.assertEqual(
            Connection(base_url="http://127.0.0.1:11434").base_url,
            "http://127.0.0.1:11434",
        )
        Connection(base_url="http://localhost:11434")
        Connection(base_url="http://192.168.1.10:11434")

    def test_rejects_invalid_urls(self):
        with self.assertRaises(ValidationError):
            Connection(base_url="ftp://example.com")
        with self.assertRaises(ValidationError):
            Connection(base_url="https://user:pass@example.com")


class ExtraForbidTests(unittest.TestCase):
    def test_game_rejects_unknown_fields(self):
        Game(name="Игра", world_id="default")
        with self.assertRaises(ValidationError):
            Game(name="Игра", greeting_inex=1)

    def test_chat_input_rejects_unknown_fields(self):
        ChatInput(id=uuid4(), version=0, message="Привет")
        with self.assertRaises(ValidationError):
            ChatInput(id=uuid4(), version=0, message="Привет", mesage="опечатка")

    def test_connection_check_rejects_unknown_fields(self):
        ConnectionCheck(generation=Generation())
        with self.assertRaises(ValidationError):
            ConnectionCheck(generation=Generation(), connecton=None)


class InventoryEditValidationTests(unittest.TestCase):
    def test_create_requires_name(self):
        self.assertEqual(
            InventoryEdit(kind="create", name="Фонарь", owner="player").name, "Фонарь"
        )
        with self.assertRaises(ValidationError) as ctx:
            InventoryEdit(kind="create", owner="player")
        self.assertIn("название", str(ctx.exception))

    def test_update_requires_item_and_name(self):
        InventoryEdit(kind="update", item="i-1", name="Новое", owner="player")
        with self.assertRaises(ValidationError) as ctx:
            InventoryEdit(kind="update", name="Новое")
        self.assertIn("item", str(ctx.exception))
        with self.assertRaises(ValidationError) as ctx:
            InventoryEdit(kind="update", item="i-1")
        self.assertIn("name", str(ctx.exception))

    def test_move_and_delete_require_item(self):
        InventoryEdit(kind="move", item="i-1", owner="inn")
        InventoryEdit(kind="delete", item="i-1")
        with self.assertRaises(ValidationError) as ctx:
            InventoryEdit(kind="move", owner="inn")
        self.assertIn("item", str(ctx.exception))
        with self.assertRaises(ValidationError) as ctx:
            InventoryEdit(kind="delete")
        self.assertIn("item", str(ctx.exception))

    def test_length_limits_remain(self):
        with self.assertRaises(ValidationError):
            InventoryEdit(kind="create", name="я" * 101, owner="player")
        with self.assertRaises(ValidationError):
            InventoryEdit(kind="delete", item="я" * 81)


if __name__ == "__main__":
    unittest.main()
