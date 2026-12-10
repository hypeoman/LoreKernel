"""HTTP-layer tests for lore.api (upload limits, logging headers, routes)."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.testclient import TestClient

from lore import api, db, engine, llm


class ApiTestCase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        url = os.getenv(
            "LORE_TEST_DATABASE_URL", f"sqlite:///{Path(directory.name) / 'api.db'}"
        )
        database = db.create_db_engine(url)
        self.addCleanup(database.dispose)
        db.ensure_schema(database)
        self.enterContext(patch.object(db, "db", database))
        self.client = TestClient(api.app)
        self.addCleanup(self.client.close)


class ImportUploadTests(ApiTestCase):
    def test_rejects_oversized_content_length(self):
        with (
            patch.object(api, "MAX_UPLOAD_BYTES", 1024),
            patch.object(engine, "import_card") as importer,
        ):
            response = self.client.post(
                "/api/cards/import",
                content=b"x" * 4096,
                headers={"content-type": "application/octet-stream"},
            )
        self.assertEqual(response.status_code, 413)
        self.assertIn("detail", response.json())
        importer.assert_not_called()

    def test_rejects_oversized_streamed_body(self):
        def chunks():
            for _ in range(4):
                yield b"x" * 512

        with (
            patch.object(api, "MAX_UPLOAD_BYTES", 1024),
            patch.object(engine, "import_card") as importer,
        ):
            response = self.client.post(
                "/api/cards/import",
                content=chunks(),
                headers={"content-type": "application/octet-stream"},
            )
        self.assertEqual(response.status_code, 413)
        importer.assert_not_called()

    def test_rejects_disallowed_content_type(self):
        with patch.object(engine, "import_card") as importer:
            response = self.client.post(
                "/api/cards/import",
                content=b"{}",
                headers={"content-type": "application/pdf"},
            )
        self.assertEqual(response.status_code, 415)
        self.assertIn("Недопустимый", response.json()["detail"])
        importer.assert_not_called()

    def test_rejects_cross_origin_request(self):
        with patch.object(engine, "import_card") as importer:
            response = self.client.post(
                "/api/cards/import",
                content=b"{}",
                headers={
                    "content-type": "application/json",
                    "origin": "https://evil.example",
                },
            )
        self.assertEqual(response.status_code, 403)
        importer.assert_not_called()

    def test_allows_same_origin_request(self):
        with patch.object(engine, "import_card", return_value={"id": "c1"}) as importer:
            response = self.client.post(
                "/api/cards/import",
                content=b"{}",
                headers={
                    "content-type": "application/json",
                    "origin": str(self.client.base_url).rstrip("/"),
                    "x-filename": "card%20one.json",
                },
            )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json(), {"id": "c1"})
        importer.assert_called_once()
        kwargs = importer.call_args.kwargs
        self.assertEqual(kwargs["filename"], "card one.json")
        self.assertEqual(kwargs["content_type"], "application/json")

    def test_allows_requests_without_origin(self):
        def parse(_raw, **kwargs):
            raise HTTPException(422, "Карточка повреждена.")

        with patch.object(engine, "import_card", side_effect=parse) as importer:
            response = self.client.post(
                "/api/cards/import",
                content=b"not a card",
                headers={"content-type": "text/plain"},
            )
        self.assertEqual(response.status_code, 422)
        importer.assert_called_once()
        self.assertEqual(importer.call_args.args[0], b"not a card")


class RequestIdTests(ApiTestCase):
    def test_response_carries_request_id(self):
        with patch.object(engine, "list_imported_cards", return_value=[]):
            first = self.client.get("/api/cards")
            second = self.client.get("/api/cards")
        first_id = first.headers.get("x-request-id")
        second_id = second.headers.get("x-request-id")
        self.assertIsNotNone(first_id)
        self.assertEqual(len(first_id), 12)
        self.assertNotEqual(first_id, second_id)

    def test_request_id_present_on_errors(self):
        with patch.object(engine, "import_card") as importer:
            response = self.client.post(
                "/api/cards/import",
                content=b"{}",
                headers={"content-type": "application/pdf"},
            )
        importer.assert_not_called()
        self.assertEqual(response.status_code, 415)
        self.assertIsNotNone(response.headers.get("x-request-id"))


class CheckConnectionTests(ApiTestCase):
    def test_structured_mode_sends_schema_probe(self):
        with patch.object(llm, "chat_reply", return_value=("ok", 1, False)) as reply:
            response = self.client.post(
                "/api/games/check-connection",
                json={"generation": {"output": "structured", "model": "fixture"}},
            )
        self.assertEqual(response.status_code, 200)
        schema = reply.call_args.kwargs.get("schema")
        self.assertIsNotNone(schema)
        self.assertIs(schema, api.ProbeReply)

    def test_plain_mode_sends_plain_probe(self):
        with patch.object(llm, "chat_reply", return_value=("ok", 1, False)) as reply:
            response = self.client.post(
                "/api/games/check-connection",
                json={"generation": {"output": "plain", "model": "fixture"}},
            )
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(reply.call_args.kwargs.get("schema"))


class ValidationMessageTests(ApiTestCase):
    def test_unknown_field_reports_russian_message(self):
        response = self.client.post(
            "/api/player-cards",
            json={"name": "Ира", "unknown_field": 1},
        )
        self.assertEqual(response.status_code, 422)
        item = response.json()["detail"][0]
        self.assertEqual(set(item), {"loc", "msg", "type"})
        self.assertEqual(item["type"], "extra_forbidden")
        self.assertIn("unknown_field", item["msg"])
        self.assertIn("неизвестное поле", item["msg"])

    def test_missing_field_reports_field_path(self):
        response = self.client.post("/api/player-cards", json={"description": "d"})
        self.assertEqual(response.status_code, 422)
        item = response.json()["detail"][0]
        self.assertEqual(item["type"], "missing")
        self.assertTrue(item["msg"].startswith("name:"))
        self.assertIn("обязательное поле", item["msg"])

    def test_too_long_value_reports_russian_message(self):
        response = self.client.post("/api/player-cards", json={"name": "я" * 200})
        self.assertEqual(response.status_code, 422)
        item = response.json()["detail"][0]
        self.assertEqual(item["type"], "string_too_long")
        self.assertIn("name:", item["msg"])
        self.assertIn("слишком длинное значение", item["msg"])


class DeleteGameTests(ApiTestCase):
    def test_delete_passes_branches_flag(self):
        result = {"id": "g1", "deleted": ["g1"]}
        with patch.object(
            engine, "delete_game", create=True, return_value=result
        ) as deletion:
            response = self.client.delete("/api/games/g1?branches=true")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"id": "g1", "deleted": ["g1"]})
        deletion.assert_called_once_with("g1", branches=True)

    def test_delete_defaults_to_no_branches(self):
        result = {"id": "g2", "deleted": ["g2"]}
        with patch.object(
            engine, "delete_game", create=True, return_value=result
        ) as deletion:
            response = self.client.delete("/api/games/g2")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"id": "g2", "deleted": ["g2"]})
        deletion.assert_called_once_with("g2", branches=False)


if __name__ == "__main__":
    unittest.main()
