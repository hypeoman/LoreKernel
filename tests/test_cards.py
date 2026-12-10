"""Unit tests for lore/cards.py: import limits, bounded zlib decompression, regex key matching."""

from __future__ import annotations

import copy
import time
import unittest
import zlib

from lore.cards import (
    MAX_ALTERNATE_GREETINGS,
    MAX_DECOMPRESSED_BYTES,
    MAX_DESCRIPTION_CHARS,
    MAX_GREETING_CHARS,
    MAX_LOREBOOK_CONTENT_CHARS,
    MAX_LOREBOOK_ENTRIES,
    MAX_LOREBOOK_KEYS,
    MAX_NAME_CHARS,
    MAX_PERSONALITY_CHARS,
    MAX_SYSTEM_PROMPT_CHARS,
    MAX_TAG_CHARS,
    MAX_TAGS,
    CardImportError,
    _match_key,
    _parse_text_chunk,
    parse_card_dict,
)


def minimal_card() -> dict:
    return {
        "spec": "chara_card_v3",
        "spec_version": "3.0",
        "data": {
            "name": "Тестовый NPC",
            "description": "Короткое описание.",
            "first_mes": "Привет, {{user}}!",
            "alternate_greetings": ["Второе приветствие."],
            "character_book": {
                "entries": [
                    {
                        "keys": ["город", "таверна"],
                        "secondary_keys": [],
                        "content": "Город стоит на реке.",
                    }
                ]
            },
        },
    }


def card_with(**data_overrides) -> dict:
    payload = minimal_card()
    payload["data"].update(copy.deepcopy(data_overrides))
    return payload


class ParseCardDictTests(unittest.TestCase):
    def test_minimal_v3_card_parses(self) -> None:
        card = parse_card_dict(minimal_card())
        self.assertEqual(card.name, "Тестовый NPC")
        self.assertEqual(card.first_mes, "Привет, {{user}}!")
        self.assertEqual(card.alternate_greetings, ["Второе приветствие."])
        self.assertEqual(card.character_book["entries"][0]["content"], "Город стоит на реке.")

    def test_empty_name_still_rejected(self) -> None:
        with self.assertRaises(CardImportError) as ctx:
            parse_card_dict(card_with(name="   "))
        self.assertIn("name", str(ctx.exception))

    def test_oversized_name_rejected(self) -> None:
        with self.assertRaises(CardImportError) as ctx:
            parse_card_dict(card_with(name="и" * (MAX_NAME_CHARS + 1)))
        self.assertIn(str(MAX_NAME_CHARS), str(ctx.exception))

    def test_oversized_description_rejected(self) -> None:
        with self.assertRaises(CardImportError) as ctx:
            parse_card_dict(card_with(description="д" * (MAX_DESCRIPTION_CHARS + 1)))
        self.assertIn(str(MAX_DESCRIPTION_CHARS), str(ctx.exception))

    def test_oversized_first_mes_rejected(self) -> None:
        with self.assertRaises(CardImportError) as ctx:
            parse_card_dict(card_with(first_mes="п" * (MAX_GREETING_CHARS + 1)))
        self.assertIn(str(MAX_GREETING_CHARS), str(ctx.exception))

    def test_oversized_alternate_greeting_rejected(self) -> None:
        with self.assertRaises(CardImportError) as ctx:
            parse_card_dict(
                card_with(alternate_greetings=["ок", "г" * (MAX_GREETING_CHARS + 1)])
            )
        self.assertIn(str(MAX_GREETING_CHARS), str(ctx.exception))

    def test_too_many_alternate_greetings_rejected(self) -> None:
        with self.assertRaises(CardImportError) as ctx:
            parse_card_dict(
                card_with(alternate_greetings=["п"] * (MAX_ALTERNATE_GREETINGS + 1))
            )
        self.assertIn(str(MAX_ALTERNATE_GREETINGS), str(ctx.exception))

    def test_too_long_entry_content_rejected(self) -> None:
        book = {
            "entries": [{"keys": ["а"], "content": "с" * (MAX_LOREBOOK_CONTENT_CHARS + 1)}]
        }
        with self.assertRaises(CardImportError) as ctx:
            parse_card_dict(card_with(character_book=book))
        self.assertIn(str(MAX_LOREBOOK_CONTENT_CHARS), str(ctx.exception))

    def test_too_many_entries_rejected(self) -> None:
        book = {"entries": [{"keys": ["к"], "content": "ок"} for _ in range(MAX_LOREBOOK_ENTRIES + 1)]}
        with self.assertRaises(CardImportError) as ctx:
            parse_card_dict(card_with(character_book=book))
        self.assertIn(str(MAX_LOREBOOK_ENTRIES), str(ctx.exception))

    def test_too_many_keys_rejected(self) -> None:
        for field in ("keys", "secondary_keys"):
            book = {
                "entries": [
                    {
                        "keys": ["к"],
                        "secondary_keys": [],
                        "content": "ок",
                        field: ["к"] * (MAX_LOREBOOK_KEYS + 1),
                    }
                ]
            }
            with self.assertRaises(CardImportError, msg=field) as ctx:
                parse_card_dict(card_with(character_book=book))
            self.assertIn(str(MAX_LOREBOOK_KEYS), str(ctx.exception))

    def test_greetings_at_exact_limit_are_accepted(self) -> None:
        payload = card_with(
            description="д" * MAX_DESCRIPTION_CHARS,
            first_mes="п" * MAX_GREETING_CHARS,
            alternate_greetings=["г" * MAX_GREETING_CHARS],
        )
        card = parse_card_dict(payload)
        self.assertEqual(len(card.first_mes), MAX_GREETING_CHARS)

    def test_rejects_oversized_personality_and_system_prompt(self) -> None:
        with self.assertRaises(CardImportError) as ctx:
            parse_card_dict(card_with(personality="х" * (MAX_PERSONALITY_CHARS + 1)))
        self.assertIn("data.personality", str(ctx.exception))

        with self.assertRaises(CardImportError) as ctx:
            parse_card_dict(card_with(system_prompt="с" * (MAX_SYSTEM_PROMPT_CHARS + 1)))
        self.assertIn("data.system_prompt", str(ctx.exception))

    def test_rejects_too_many_or_oversized_tags(self) -> None:
        with self.assertRaises(CardImportError) as ctx:
            parse_card_dict(card_with(tags=["t"] * (MAX_TAGS + 1)))
        self.assertIn("data.tags", str(ctx.exception))

        with self.assertRaises(CardImportError) as ctx:
            parse_card_dict(card_with(tags=["т" * (MAX_TAG_CHARS + 1)]))
        self.assertIn("data.tags[0]", str(ctx.exception))


class ZlibBombTests(unittest.TestCase):
    @staticmethod
    def _ztxt_chunk(keyword: bytes, text: bytes) -> bytes:
        return keyword + b"\x00\x00" + zlib.compress(text)

    def test_small_ztxt_still_parses(self) -> None:
        parsed = _parse_text_chunk(b"zTXt", self._ztxt_chunk(b"ccv3", b'{"ok": 1}'))
        self.assertIsNotNone(parsed)
        keyword, value = parsed
        self.assertEqual(keyword, "ccv3")
        self.assertEqual(value, '{"ok": 1}')

    def test_ztxt_bomb_raises_instead_of_allocating(self) -> None:
        payload = b"A" * (MAX_DECOMPRESSED_BYTES + 64 * 1024)
        self.assertLess(len(zlib.compress(payload, 9)), 200_000)  # highly compressible
        with self.assertRaises(CardImportError) as ctx:
            _parse_text_chunk(b"zTXt", self._ztxt_chunk(b"ccv3", payload))
        message = str(ctx.exception).lower()
        self.assertIn("лимит", message)
        self.assertIn("распаковк", message)

    def test_itxt_bomb_raises(self) -> None:
        payload = b"B" * (MAX_DECOMPRESSED_BYTES + 64 * 1024)
        # keyword \0 comp_flag=1 comp_method=0 lang \0 translated \0 text
        chunk = b"chara\x00" + b"\x01\x00" + b"\x00" + b"\x00" + zlib.compress(payload, 9)
        with self.assertRaises(CardImportError) as ctx:
            _parse_text_chunk(b"iTXt", chunk)
        self.assertIn("лимит", str(ctx.exception).lower())

    def test_truncated_ztxt_stream_is_reported_as_corruption(self) -> None:
        truncated = zlib.compress(b"x" * 1000)[:-6]
        with self.assertRaises(CardImportError):
            _parse_text_chunk(b"zTXt", b"ccv3\x00\x00" + truncated)


class MatchKeyRegexTests(unittest.TestCase):
    def test_catastrophic_regex_times_out_quickly(self) -> None:
        text = "a" * 50_000 + "!"
        started = time.monotonic()
        matched = _match_key(text, "(a+)+$", case_sensitive=True, use_regex=True)
        elapsed = time.monotonic() - started
        self.assertFalse(matched)
        self.assertLess(elapsed, 1.0)

    def test_normal_regex_still_matches(self) -> None:
        self.assertTrue(
            _match_key("В городе шумно", "ГОРОД\\w*", case_sensitive=False, use_regex=True)
        )
        self.assertFalse(
            _match_key("В городе шумно", "ГОРОД\\w*", case_sensitive=True, use_regex=True)
        )
        self.assertTrue(
            _match_key("В городе шумно", "город\\w*", case_sensitive=True, use_regex=True)
        )

    def test_invalid_regex_returns_false(self) -> None:
        self.assertFalse(_match_key("текст", "([", case_sensitive=True, use_regex=True))

    def test_substring_path_unchanged(self) -> None:
        self.assertTrue(_match_key("Таверна", "тавер", case_sensitive=False, use_regex=False))
        self.assertFalse(_match_key("Таверна", "тавер", case_sensitive=True, use_regex=False))


if __name__ == "__main__":
    unittest.main()
