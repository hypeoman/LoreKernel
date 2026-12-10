"""SillyTavern Character Card V2/V3 parser (PNG & JSON), macro resolver, and lorebook matcher."""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
import functools
import json
import re
import struct
from typing import Any
import zlib

import regex

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
MAX_CARD_BYTES = 10 * 1024 * 1024  # 10 MiB safety cap
MAX_DECOMPRESSED_BYTES = 8 * 1024 * 1024  # 8 MiB cap for any single inflated PNG text chunk

MAX_NAME_CHARS = 200
MAX_DESCRIPTION_CHARS = 32_000
MAX_PERSONALITY_CHARS = 16_000
MAX_SCENARIO_CHARS = 16_000
MAX_GREETING_CHARS = 16_000
MAX_ALTERNATE_GREETINGS = 50
MAX_MES_EXAMPLE_CHARS = 32_000
MAX_SYSTEM_PROMPT_CHARS = 16_000
MAX_POST_HISTORY_CHARS = 16_000
MAX_CREATOR_CHARS = 200
MAX_CREATOR_NOTES_CHARS = 32_000
MAX_CHARACTER_VERSION_CHARS = 200
MAX_TAGS = 100
MAX_TAG_CHARS = 100
MAX_LOREBOOK_ENTRIES = 500
MAX_LOREBOOK_CONTENT_CHARS = 8_000
MAX_LOREBOOK_KEYS = 50

REGEX_TIMEOUT_SECONDS = 0.1  # per-key budget for use_regex lorebook matching

_USER_MACRO = re.compile(r"\{\{user\}\}", re.IGNORECASE)
_CHAR_MACRO = re.compile(r"\{\{char\}\}", re.IGNORECASE)


class CardImportError(ValueError):
    """Raised when an imported SillyTavern card file is invalid or corrupted."""


@dataclass
class ParsedCard:
    spec: str
    spec_version: str
    name: str
    description: str = ""
    personality: str = ""
    scenario: str = ""
    first_mes: str = ""
    alternate_greetings: list[str] = field(default_factory=list)
    mes_example: str = ""
    system_prompt: str = ""
    post_history_instructions: str = ""
    character_book: dict[str, Any] | None = None
    tags: list[str] = field(default_factory=list)
    creator: str = ""
    creator_notes: str = ""
    character_version: str = ""
    raw_data: dict[str, Any] = field(default_factory=dict)
    portrait: bytes | None = None

    @property
    def greetings(self) -> list[str]:
        result: list[str] = []
        if self.first_mes.strip():
            result.append(self.first_mes)
        for greeting in self.alternate_greetings:
            if greeting.strip():
                result.append(greeting)
        return result


def resolve_macros(
    text: str,
    *,
    user_name: str,
    char_name: str | None = None,
) -> str:
    """Resolve {{user}} to active player persona and {{char}} to the card's NPC."""
    if not text:
        return text
    result = _USER_MACRO.sub(lambda _: user_name, text)
    if char_name is not None:
        result = _CHAR_MACRO.sub(lambda _: char_name, result)
    return result


def _decode_base64_json(encoded: str, chunk_name: str) -> dict[str, Any]:
    cleaned = "".join(encoded.split())
    if not cleaned:
        raise CardImportError(
            f"Повреждённая карточка PNG: пустой текстовый блок «{chunk_name}»."
        )
    remainder = len(cleaned) % 4
    if remainder == 1:
        raise CardImportError(
            f"Повреждённая карточка PNG: некорректные данные Base64 в блоке «{chunk_name}»."
        )
    if remainder:
        cleaned += "=" * (4 - remainder)
    try:
        raw_bytes = base64.b64decode(cleaned, validate=True)
    except Exception as error:
        raise CardImportError(
            f"Повреждённая карточка PNG: не удалось декодировать Base64 в блоке «{chunk_name}»."
        ) from error
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as error:
        raise CardImportError(
            f"Повреждённая карточка PNG: некорректная кодировка UTF-8 в блоке «{chunk_name}»."
        ) from error
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as error:
        raise CardImportError(
            f"Повреждённая карточка PNG: некорректный JSON в блоке «{chunk_name}»."
        ) from error
    if not isinstance(payload, dict):
        raise CardImportError(
            f"Повреждённая карточка PNG: блок «{chunk_name}» должен содержать JSON-объект."
        )
    return payload


def _bounded_decompress(data: bytes, *, keyword: str, chunk_name: str) -> bytes:
    """Inflate a PNG text chunk with a hard output cap (defends against zlib bombs)."""
    decompressor = zlib.decompressobj()
    try:
        inflated = decompressor.decompress(data, MAX_DECOMPRESSED_BYTES)
    except zlib.error as error:
        raise CardImportError(
            f"Повреждённая карточка PNG: ошибка распаковки блока «{chunk_name}» «{keyword}»."
        ) from error
    if decompressor.unconsumed_tail or not decompressor.eof:
        if decompressor.unconsumed_tail or len(inflated) >= MAX_DECOMPRESSED_BYTES:
            raise CardImportError(
                f"Повреждённая карточка PNG: блок «{chunk_name}» «{keyword}» "
                f"превышает лимит распаковки 8 МБ."
            )
        raise CardImportError(
            f"Повреждённая карточка PNG: ошибка распаковки блока «{chunk_name}» «{keyword}»."
        )
    return inflated


def _parse_text_chunk(chunk_type: bytes, chunk_data: bytes) -> tuple[str, str] | None:
    if chunk_type == b"tEXt":
        sep = chunk_data.find(b"\x00")
        if sep <= 0:
            return None
        keyword = chunk_data[:sep].decode("latin-1", errors="replace")
        text = chunk_data[sep + 1 :].decode("latin-1", errors="replace")
        return keyword, text

    if chunk_type == b"zTXt":
        sep = chunk_data.find(b"\x00")
        if sep <= 0 or sep + 2 > len(chunk_data):
            return None
        keyword = chunk_data[:sep].decode("latin-1", errors="replace")
        compression_method = chunk_data[sep + 1]
        if compression_method != 0:
            raise CardImportError(
                f"Повреждённая карточка PNG: неподдерживаемый метод сжатия в блоке «{keyword}»."
            )
        decompressed = _bounded_decompress(
            chunk_data[sep + 2 :], keyword=keyword, chunk_name="zTXt"
        )
        return keyword, decompressed.decode("latin-1", errors="replace")

    if chunk_type == b"iTXt":
        sep = chunk_data.find(b"\x00")
        if sep <= 0 or sep + 3 > len(chunk_data):
            return None
        keyword = chunk_data[:sep].decode("latin-1", errors="replace")
        comp_flag = chunk_data[sep + 1]
        comp_method = chunk_data[sep + 2]
        rest = chunk_data[sep + 3 :]
        lang_sep = rest.find(b"\x00")
        if lang_sep < 0:
            return None
        rest = rest[lang_sep + 1 :]
        trans_sep = rest.find(b"\x00")
        if trans_sep < 0:
            return None
        raw_text = rest[trans_sep + 1 :]
        if comp_flag == 1:
            if comp_method != 0:
                raise CardImportError(
                    f"Повреждённая карточка PNG: неподдерживаемый метод сжатия iTXt в блоке «{keyword}»."
                )
            raw_text = _bounded_decompress(raw_text, keyword=keyword, chunk_name="iTXt")
        return keyword, raw_text.decode("utf-8", errors="replace")

    return None


def extract_png_card_chunks(png_bytes: bytes) -> dict[str, str]:
    """Validate PNG structure and extract ccv3 / chara text chunks."""
    if not png_bytes.startswith(PNG_SIGNATURE):
        raise CardImportError("Файл не является корректным PNG-изображением.")

    pos = len(PNG_SIGNATURE)
    total = len(png_bytes)
    seen_ihdr = False
    seen_iend = False
    chunks: dict[str, str] = {}

    while pos < total:
        if pos + 12 > total:
            raise CardImportError(
                "Повреждённый PNG-файл: обрезанный заголовок чанка."
            )
        length = struct.unpack(">I", png_bytes[pos : pos + 4])[0]
        chunk_type = png_bytes[pos + 4 : pos + 8]
        data_start = pos + 8
        data_end = data_start + length
        crc_end = data_end + 4
        if crc_end > total:
            raise CardImportError(
                "Повреждённый PNG-файл: неожиданный конец данных."
            )
        chunk_data = png_bytes[data_start:data_end]
        expected_crc = struct.unpack(">I", png_bytes[data_end:crc_end])[0]
        actual_crc = zlib.crc32(png_bytes[pos + 4 : data_end]) & 0xFFFFFFFF
        if actual_crc != expected_crc:
            raise CardImportError(
                "Повреждённый PNG-файл: несовпадение контрольной суммы (CRC)."
            )

        if not seen_ihdr:
            if chunk_type != b"IHDR":
                raise CardImportError(
                    "Повреждённый PNG-файл: отсутствует заголовок IHDR."
                )
            seen_ihdr = True

        if chunk_type in (b"tEXt", b"zTXt", b"iTXt"):
            parsed = _parse_text_chunk(chunk_type, chunk_data)
            if parsed is not None:
                keyword, value = parsed
                lower_kw = keyword.lower()
                if lower_kw in ("ccv3", "chara"):
                    chunks[lower_kw] = value

        pos = crc_end
        if chunk_type == b"IEND":
            seen_iend = True
            break

    if not seen_ihdr or not seen_iend:
        raise CardImportError(
            "Повреждённый PNG-файл: структура изображения не завершена."
        )
    return chunks


def _expect_str(data: dict[str, Any], key: str, default: str = "") -> str:
    value = data.get(key)
    if value is None:
        return default
    if not isinstance(value, str):
        raise CardImportError(
            f"Некорректный формат карточки: поле «data.{key}» должно быть строкой."
        )
    return value


def _expect_str_list(data: dict[str, Any], key: str) -> list[str]:
    value = data.get(key)
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise CardImportError(
            f"Некорректный формат карточки: поле «data.{key}» должно быть списком строк."
        )
    return list(value)


def _check_length(value: str, *, field: str, limit: int) -> str:
    if len(value) > limit:
        raise CardImportError(
            f"Слишком длинное поле «{field}»: {len(value)} символов, "
            f"допустимый максимум — {limit}."
        )
    return value


def _validate_character_book(book: Any) -> dict[str, Any] | None:
    if book is None:
        return None
    if not isinstance(book, dict):
        raise CardImportError(
            "Некорректный формат карточки: поле «character_book» должно быть объектом."
        )
    entries = book.get("entries")
    if entries is not None:
        if not isinstance(entries, list) or not all(
            isinstance(entry, dict) for entry in entries
        ):
            raise CardImportError(
                "Некорректный формат карточки: «character_book.entries» должен быть списком объектов."
            )
        if len(entries) > MAX_LOREBOOK_ENTRIES:
            raise CardImportError(
                f"Слишком много записей лорбука: {len(entries)}, "
                f"допустимый максимум — {MAX_LOREBOOK_ENTRIES}."
            )
        for entry_idx, entry in enumerate(entries):
            content = entry.get("content")
            if isinstance(content, str) and len(content) > MAX_LOREBOOK_CONTENT_CHARS:
                raise CardImportError(
                    f"Слишком длинное содержимое записи лорбука №{entry_idx + 1}: "
                    f"{len(content)} символов, допустимый максимум — "
                    f"{MAX_LOREBOOK_CONTENT_CHARS}."
                )
            for keys_field in ("keys", "secondary_keys"):
                keys = entry.get(keys_field)
                if isinstance(keys, list) and len(keys) > MAX_LOREBOOK_KEYS:
                    raise CardImportError(
                        f"Слишком много ключей в записи лорбука №{entry_idx + 1} "
                        f"(поле «{keys_field}»): {len(keys)}, допустимый максимум — "
                        f"{MAX_LOREBOOK_KEYS}."
                    )
    return book


def parse_card_dict(
    payload: dict[str, Any],
    *,
    portrait: bytes | None = None,
) -> ParsedCard:
    """Validate and normalize a SillyTavern V2 or V3 card JSON dictionary."""
    if not isinstance(payload, dict):
        raise CardImportError("Карточка должна быть JSON-объектом.")

    spec = payload.get("spec")
    if spec not in ("chara_card_v2", "chara_card_v3"):
        raise CardImportError(
            "Неподдерживаемый формат карточки. Поддерживаются только SillyTavern V2 (chara_card_v2) и V3 (chara_card_v3)."
        )

    spec_version = payload.get("spec_version")
    if spec_version is None:
        spec_version = "3.0" if spec == "chara_card_v3" else "2.0"
    elif not isinstance(spec_version, str):
        raise CardImportError("Поле «spec_version» должно быть строкой.")

    data = payload.get("data")
    if not isinstance(data, dict):
        raise CardImportError(
            "Повреждённая карточка: отсутствует объект «data»."
        )

    name = _expect_str(data, "name").strip()
    if not name:
        raise CardImportError(
            "Повреждённая карточка: отсутствует имя персонажа (data.name)."
        )
    _check_length(name, field="data.name", limit=MAX_NAME_CHARS)

    description = _check_length(
        _expect_str(data, "description"),
        field="data.description",
        limit=MAX_DESCRIPTION_CHARS,
    )
    first_mes = _check_length(
        _expect_str(data, "first_mes"),
        field="data.first_mes",
        limit=MAX_GREETING_CHARS,
    )
    alternate_greetings = _expect_str_list(data, "alternate_greetings")
    if len(alternate_greetings) > MAX_ALTERNATE_GREETINGS:
        raise CardImportError(
            f"Слишком много приветствий в «data.alternate_greetings»: "
            f"{len(alternate_greetings)}, допустимый максимум — {MAX_ALTERNATE_GREETINGS}."
        )
    for index, greeting in enumerate(alternate_greetings):
        _check_length(
            greeting,
            field=f"data.alternate_greetings[{index}]",
            limit=MAX_GREETING_CHARS,
        )

    character_book = _validate_character_book(data.get("character_book"))

    personality = _check_length(
        _expect_str(data, "personality"),
        field="data.personality",
        limit=MAX_PERSONALITY_CHARS,
    )
    scenario = _check_length(
        _expect_str(data, "scenario"),
        field="data.scenario",
        limit=MAX_SCENARIO_CHARS,
    )
    mes_example = _check_length(
        _expect_str(data, "mes_example"),
        field="data.mes_example",
        limit=MAX_MES_EXAMPLE_CHARS,
    )
    system_prompt = _check_length(
        _expect_str(data, "system_prompt"),
        field="data.system_prompt",
        limit=MAX_SYSTEM_PROMPT_CHARS,
    )
    post_history_instructions = _check_length(
        _expect_str(data, "post_history_instructions"),
        field="data.post_history_instructions",
        limit=MAX_POST_HISTORY_CHARS,
    )
    tags = _expect_str_list(data, "tags")
    if len(tags) > MAX_TAGS:
        raise CardImportError(
            f"Слишком много тегов в «data.tags»: "
            f"{len(tags)}, допустимый максимум — {MAX_TAGS}."
        )
    for index, tag in enumerate(tags):
        _check_length(tag, field=f"data.tags[{index}]", limit=MAX_TAG_CHARS)
    creator = _check_length(
        _expect_str(data, "creator"),
        field="data.creator",
        limit=MAX_CREATOR_CHARS,
    )
    creator_notes = _check_length(
        _expect_str(data, "creator_notes"),
        field="data.creator_notes",
        limit=MAX_CREATOR_NOTES_CHARS,
    )
    character_version = _check_length(
        _expect_str(data, "character_version"),
        field="data.character_version",
        limit=MAX_CHARACTER_VERSION_CHARS,
    )

    return ParsedCard(
        spec=spec,
        spec_version=spec_version.strip() or ("3.0" if spec == "chara_card_v3" else "2.0"),
        name=name,
        description=description,
        personality=personality,
        scenario=scenario,
        first_mes=first_mes,
        alternate_greetings=alternate_greetings,
        mes_example=mes_example,
        system_prompt=system_prompt,
        post_history_instructions=post_history_instructions,
        character_book=character_book,
        tags=tags,
        creator=creator,
        creator_notes=creator_notes,
        character_version=character_version,
        raw_data=payload,
        portrait=portrait,
    )


def parse_card_bytes(
    raw: bytes,
    *,
    filename: str = "",
    content_type: str = "",
) -> ParsedCard:
    """Parse a SillyTavern V2 or V3 card from raw PNG or JSON bytes."""
    if not raw:
        raise CardImportError("Передан пустой файл карточки.")
    if len(raw) > MAX_CARD_BYTES:
        raise CardImportError(
            "Файл карточки слишком большой (максимум 10 МБ)."
        )

    lower_name = filename.lower()
    lower_ct = content_type.lower()
    is_png = (
        raw.startswith(PNG_SIGNATURE)
        or lower_name.endswith(".png")
        or "image/png" in lower_ct
    )

    if is_png:
        chunks = extract_png_card_chunks(raw)
        if "ccv3" in chunks:
            payload = _decode_base64_json(chunks["ccv3"], "ccv3")
            return parse_card_dict(payload, portrait=raw)
        if "chara" in chunks:
            payload = _decode_base64_json(chunks["chara"], "chara")
            return parse_card_dict(payload, portrait=raw)
        raise CardImportError(
            "В PNG-файле не найдены данные карточки SillyTavern (чанки ccv3 или chara)."
        )

    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise CardImportError(
            "Не удалось прочитать файл карточки: ожидается PNG или UTF-8 JSON."
        ) from error

    try:
        payload = json.loads(text)
    except json.JSONDecodeError as error:
        raise CardImportError(
            "Повреждённый JSON-файл карточки: не удалось разобрать структуру."
        ) from error

    return parse_card_dict(payload, portrait=None)


def build_png_with_chunks(
    base_png: bytes,
    text_chunks: dict[str, str],
) -> bytes:
    """Helper (used by tests/tools) to inject tEXt chunks into a valid PNG before IEND."""
    if not base_png.startswith(PNG_SIGNATURE):
        raise ValueError("base_png must start with PNG signature")
    pos = len(PNG_SIGNATURE)
    out = bytearray(PNG_SIGNATURE)
    injected = False
    while pos + 12 <= len(base_png):
        length = struct.unpack(">I", base_png[pos : pos + 4])[0]
        chunk_type = base_png[pos + 4 : pos + 8]
        chunk_end = pos + 12 + length
        if chunk_type == b"IEND" and not injected:
            for key, value in text_chunks.items():
                payload = key.encode("latin-1") + b"\x00" + value.encode("latin-1")
                crc = zlib.crc32(b"tEXt" + payload) & 0xFFFFFFFF
                out.extend(struct.pack(">I", len(payload)))
                out.extend(b"tEXt")
                out.extend(payload)
                out.extend(struct.pack(">I", crc))
            injected = True
        out.extend(base_png[pos:chunk_end])
        pos = chunk_end
    return bytes(out)


@functools.lru_cache(maxsize=256)
def _compile_bounded_pattern(pattern: str, case_sensitive: bool) -> Any:
    """Compile (and cache) a lorebook key via the `regex` module, bounded by a timeout at search time."""
    flags = 0 if case_sensitive else regex.IGNORECASE
    return regex.compile(pattern, flags)


def _match_key(text: str, key: str, *, case_sensitive: bool, use_regex: bool) -> bool:
    if not key:
        return False
    if use_regex:
        try:
            compiled = _compile_bounded_pattern(key, case_sensitive)
        except (regex.error, ValueError, OverflowError, RecursionError):
            return False
        try:
            return compiled.search(text, timeout=REGEX_TIMEOUT_SECONDS) is not None
        except (TimeoutError, regex.error, RecursionError):
            # Catastrophic backtracking or a broken pattern must not break the whole card/turn.
            return False
    if case_sensitive:
        return key in text
    return key.casefold() in text.casefold()


def select_lorebook_entries(
    lorebooks: list[tuple[str | None, dict[str, Any]]],
    scan_messages: list[str],
    *,
    user_name: str,
) -> list[dict[str, Any]]:
    """Select active/matching lorebook entries and resolve {{user}}/{{char}} macros."""
    matched: list[tuple[int, int, dict[str, Any]]] = []
    seen_contents: set[tuple[str | None, str]] = set()

    for order_idx, (char_name, book) in enumerate(lorebooks):
        if not isinstance(book, dict):
            continue
        entries = book.get("entries")
        if not isinstance(entries, list):
            continue
        scan_depth = book.get("scan_depth")
        if isinstance(scan_depth, int) and scan_depth > 0:
            haystack = "\n".join(scan_messages[-scan_depth:])
        else:
            haystack = "\n".join(scan_messages)

        for entry_idx, entry in enumerate(entries):
            if not isinstance(entry, dict):
                continue
            if entry.get("enabled", True) is False:
                continue
            raw_content = entry.get("content")
            if not isinstance(raw_content, str) or not raw_content.strip():
                continue

            is_constant = bool(entry.get("constant"))
            is_hit = is_constant
            if not is_hit:
                case_sensitive = bool(entry.get("case_sensitive"))
                use_regex = bool(entry.get("use_regex"))
                raw_keys = entry.get("keys")
                keys = [k for k in raw_keys if isinstance(k, str) and k.strip()] if isinstance(raw_keys, list) else []
                primary_match = any(
                    _match_key(
                        haystack,
                        resolve_macros(k, user_name=user_name, char_name=char_name),
                        case_sensitive=case_sensitive,
                        use_regex=use_regex,
                    )
                    for k in keys
                )
                if primary_match:
                    if entry.get("selective"):
                        raw_sec = entry.get("secondary_keys")
                        sec_keys = (
                            [k for k in raw_sec if isinstance(k, str) and k.strip()]
                            if isinstance(raw_sec, list)
                            else []
                        )
                        is_hit = not sec_keys or any(
                            _match_key(
                                haystack,
                                resolve_macros(k, user_name=user_name, char_name=char_name),
                                case_sensitive=case_sensitive,
                                use_regex=use_regex,
                            )
                            for k in sec_keys
                        )
                    else:
                        is_hit = True

            if not is_hit:
                continue

            resolved = resolve_macros(
                raw_content.strip(),
                user_name=user_name,
                char_name=char_name,
            )
            dedup_key = (char_name, resolved)
            if dedup_key in seen_contents:
                continue
            seen_contents.add(dedup_key)

            insertion_order = entry.get("insertion_order")
            sort_order = insertion_order if isinstance(insertion_order, int) else 100
            title = entry.get("name") or entry.get("comment") or ""
            item: dict[str, Any] = {"content": resolved}
            if isinstance(title, str) and title.strip():
                item["title"] = resolve_macros(
                    title.strip(),
                    user_name=user_name,
                    char_name=char_name,
                )
            if char_name:
                item["character"] = char_name
            matched.append((sort_order, order_idx * 1000 + entry_idx, item))

    matched.sort(key=lambda pair: (pair[0], pair[1]))
    return [item for _, _, item in matched]
