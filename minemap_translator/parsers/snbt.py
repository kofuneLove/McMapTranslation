from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Callable

from ..models import TextSlot
from .placeholders import is_translatable_natural_text
from .text_component import collect_json_component_slots


@dataclass
class SpanEdit:
    start: int
    end: int
    render: Callable[[], str]


_COMPONENT_OBJECT_KEYS = frozenset({
    "custom_name",
    "minecraft:custom_name",
    "item_name",
    "minecraft:item_name",
    "CustomName",
    "Name",
    "title",
    "front_text",
    "back_text",
    "display",
    "text",
    "DisplayName",
    "MemberNamePrefix",
    "MemberNameSuffix",
    "fallback",
})

_COMPONENT_LIST_KEYS = frozenset({
    "lore",
    "minecraft:lore",
    "Lore",
    "pages",
    "filtered_pages",
    "messages",
    "filtered_messages",
    "extra",
    "with",
})

_DIRECT_TEXT_KEYS = frozenset({
    "text",
    "fallback",
    "CustomName",
    "Name",
    "Text1",
    "Text2",
    "Text3",
    "Text4",
    "title",
    "raw",
    "filtered",
})

_ITEM_CONTAINER_KEYS = frozenset({
    "tag",
    "components",
    "display",
    "written_book_content",
    "minecraft:written_book_content",
    "writable_book_content",
    "minecraft:writable_book_content",
    "BlockEntityTag",
    "minecraft:block_entity_data",
    "minecraft:entity_data",
    "Items",
    "ArmorItems",
    "HandItems",
    "Item",
    "Inventory",
    "container",
    "minecraft:container",
    "bundle_contents",
    "minecraft:bundle_contents",
    "item",
    "Book",
    "equipment",
    "Passengers",
    "Riding",
})


class _SNBTReader:
    def __init__(self, text: str, pos: int = 0):
        self.text = text
        self.pos = pos
        self.length = len(text)

    def skip_ws(self) -> None:
        while self.pos < self.length and self.text[self.pos].isspace():
            self.pos += 1

    def peek(self) -> str:
        self.skip_ws()
        return self.text[self.pos] if self.pos < self.length else ""

    def read_quoted_string(self) -> tuple[int, int, str, str]:
        start = self.pos
        quote = self.text[start]
        idx = start + 1
        out: list[str] = []
        while idx < self.length:
            ch = self.text[idx]
            if ch == "\\":
                if idx + 1 < self.length:
                    nxt = self.text[idx + 1]
                    if nxt == "n":
                        out.append("\n")
                    elif nxt == "t":
                        out.append("\t")
                    elif nxt == "r":
                        out.append("\r")
                    else:
                        out.append(nxt)
                    idx += 2
                    continue
                out.append("\\")
                idx += 1
                continue
            if ch == quote:
                self.pos = idx + 1
                return start, idx + 1, quote, "".join(out)
            out.append(ch)
            idx += 1
        raise ValueError("unterminated quoted string")

    def read_unquoted_token(self, allow_colon: bool = False) -> tuple[int, int, str]:
        start = self.pos
        allowed = "_.-+:" if allow_colon else "_.-+"
        while self.pos < self.length:
            ch = self.text[self.pos]
            if ch.isalnum() or ch in allowed:
                self.pos += 1
            else:
                break
        return start, self.pos, self.text[start : self.pos]

    def read_value(self) -> object:
        self.skip_ws()
        if self.pos >= self.length:
            raise ValueError("unexpected end of SNBT")
        ch = self.text[self.pos]
        if ch == "{":
            return self.read_compound()
        if ch == "[":
            return self.read_list()
        if ch in ('"', "'"):
            start, end, quote, val = self.read_quoted_string()
            return ("str", start, end, quote, val)
        start, end, raw = self.read_unquoted_token()
        if start == end:
            raise ValueError(f"unexpected character {ch!r}")
        return ("raw", start, end, raw)

    def read_compound(self) -> tuple[str, list[tuple[str, object]]]:
        assert self.text[self.pos] == "{"
        self.pos += 1
        entries: list[tuple[str, object]] = []
        while True:
            nxt = self.peek()
            if not nxt:
                raise ValueError("unterminated compound")
            if nxt == "}":
                self.pos += 1
                return ("compound", entries)
            if nxt in ('"', "'"):
                _, _, _, key = self.read_quoted_string()
            else:
                _, _, key = self.read_unquoted_token(allow_colon=False)
                if not key:
                    raise ValueError("empty compound key")
            if self.peek() != ":":
                raise ValueError("expected ':' in compound")
            self.pos += 1
            val = self.read_value()
            entries.append((key, val))
            sep = self.peek()
            if sep == ",":
                self.pos += 1
            elif sep == "}":
                self.pos += 1
                return ("compound", entries)
            else:
                raise ValueError(f"expected ',' or '}}' in compound, got {sep!r}")

    def read_list(self) -> tuple[str, list[object]]:
        assert self.text[self.pos] == "["
        self.pos += 1
        items: list[object] = []
        nxt = self.peek()
        if nxt in ("B", "I", "L") and self.pos + 1 < self.length and self.text[self.pos + 1] == ";":
            self.pos += 2
        while True:
            nxt = self.peek()
            if not nxt:
                raise ValueError("unterminated list")
            if nxt == "]":
                self.pos += 1
                return ("list", items)
            items.append(self.read_value())
            sep = self.peek()
            if sep == ",":
                self.pos += 1
            elif sep == "]":
                self.pos += 1
                return ("list", items)
            else:
                raise ValueError(f"expected ',' or ']' in list, got {sep!r}")

    def read_component_bracket(self) -> tuple[str, list[tuple[str, object]]]:
        assert self.text[self.pos] == "["
        self.pos += 1
        entries: list[tuple[str, object]] = []
        while True:
            nxt = self.peek()
            if not nxt:
                raise ValueError("unterminated component bracket")
            if nxt == "]":
                self.pos += 1
                return ("compound", entries)
            _, _, key = self.read_unquoted_token(allow_colon=True)
            if not key:
                raise ValueError("empty component key")
            if self.peek() == "=":
                self.pos += 1
                val = self.read_value()
            else:
                val = ("raw", self.pos, self.pos, "")
            entries.append((key, val))
            sep = self.peek()
            if sep == ",":
                self.pos += 1
            elif sep == "]":
                self.pos += 1
                return ("compound", entries)
            else:
                raise ValueError(f"expected ',' or ']' in component bracket, got {sep!r}")


def _escape_snbt_string(value: str, quote: str) -> str:
    escaped = value.replace("\\", "\\\\").replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t")
    if quote == '"':
        escaped = escaped.replace('"', '\\"')
    else:
        escaped = escaped.replace("'", "\\'")
    return f"{quote}{escaped}{quote}"


def collect_snbt_text_component_slots(
    text: str,
    start_pos: int,
    *,
    category: str,
    location_hint: str,
    source_lang: str,
    target_lang: str,
    slots: list[TextSlot],
    edits: list[SpanEdit],
) -> int | None:
    reader = _SNBTReader(text, start_pos)
    try:
        node = reader.read_value()
    except ValueError:
        return None
    _walk_component_node(
        node,
        category=category,
        location_hint=location_hint,
        source_lang=source_lang,
        target_lang=target_lang,
        slots=slots,
        edits=edits,
    )
    return reader.pos


def collect_snbt_container_slots(
    text: str,
    start_pos: int,
    *,
    category: str,
    location_hint: str,
    source_lang: str,
    target_lang: str,
    slots: list[TextSlot],
    edits: list[SpanEdit],
    is_component_bracket: bool = False,
) -> int | None:
    reader = _SNBTReader(text, start_pos)
    try:
        node = reader.read_component_bracket() if is_component_bracket else reader.read_value()
    except ValueError:
        return None
    _walk_container_node(
        node,
        category=category,
        location_hint=location_hint,
        source_lang=source_lang,
        target_lang=target_lang,
        slots=slots,
        edits=edits,
    )
    return reader.pos


def _emit_string_node_edit(
    node: tuple[str, int, int, str, str],
    *,
    category: str,
    location_hint: str,
    source_lang: str,
    target_lang: str,
    slots: list[TextSlot],
    edits: list[SpanEdit],
    allow_json_inside: bool = True,
) -> None:
    _, start, end, quote, decoded = node
    stripped = decoded.strip()
    if not stripped:
        return

    if allow_json_inside and stripped.startswith(("{", "[")):
        try:
            parsed = json.loads(decoded)
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, (dict, list)):
            sub_slots: list[TextSlot] = []
            collect_json_component_slots(
                parsed,
                category=category,
                location_hint=location_hint,
                source_lang=source_lang,
                target_lang=target_lang,
                slots=sub_slots,
                strict_identifier_filter=False,
            )
            if sub_slots:
                slots.extend(sub_slots)
                edits.append(
                    SpanEdit(
                        start,
                        end,
                        lambda p=parsed, q=quote: _escape_snbt_string(
                            json.dumps(p, ensure_ascii=False, separators=(",", ":")), q
                        ),
                    )
                )
            return

    if is_translatable_natural_text(decoded, source_lang, target_lang, strict_identifier_filter=False):
        box = [decoded]

        def _apply(new_val: str, b: list[str] = box) -> bool:
            b[0] = new_val
            return True

        slots.append(TextSlot(category, location_hint, decoded, _apply))
        edits.append(SpanEdit(start, end, lambda b=box, q=quote: _escape_snbt_string(b[0], q)))


def _walk_component_node(
    node: object,
    *,
    category: str,
    location_hint: str,
    source_lang: str,
    target_lang: str,
    slots: list[TextSlot],
    edits: list[SpanEdit],
) -> None:
    if not isinstance(node, tuple):
        return
    kind = node[0]
    if kind == "str":
        _emit_string_node_edit(
            node,  # type: ignore[arg-type]
            category=category,
            location_hint=location_hint,
            source_lang=source_lang,
            target_lang=target_lang,
            slots=slots,
            edits=edits,
        )
        return
    if kind == "list":
        for item in node[1]:
            _walk_component_node(
                item,
                category=category,
                location_hint=location_hint,
                source_lang=source_lang,
                target_lang=target_lang,
                slots=slots,
                edits=edits,
            )
        return
    if kind == "compound":
        entries: list[tuple[str, object]] = node[1]
        comp_type = None
        for k, v in entries:
            if k == "type" and isinstance(v, tuple) and v[0] == "str":
                comp_type = v[4]
        allow_text = comp_type in (None, "text", "minecraft:text")
        for k, v in entries:
            if k == "text" and allow_text:
                _walk_component_node(
                    v,
                    category=category,
                    location_hint=location_hint,
                    source_lang=source_lang,
                    target_lang=target_lang,
                    slots=slots,
                    edits=edits,
                )
            elif k in ("fallback", "extra", "with"):
                _walk_component_node(
                    v,
                    category=category,
                    location_hint=location_hint,
                    source_lang=source_lang,
                    target_lang=target_lang,
                    slots=slots,
                    edits=edits,
                )
            elif k in ("hoverEvent", "hover_event") and isinstance(v, tuple) and v[0] == "compound":
                for hk, hv in v[1]:
                    if hk in ("value", "contents"):
                        _walk_component_node(
                            hv,
                            category=category,
                            location_hint=f"{location_hint} [hover]",
                            source_lang=source_lang,
                            target_lang=target_lang,
                            slots=slots,
                            edits=edits,
                        )


def _walk_container_node(
    node: object,
    *,
    category: str,
    location_hint: str,
    source_lang: str,
    target_lang: str,
    slots: list[TextSlot],
    edits: list[SpanEdit],
) -> None:
    if not isinstance(node, tuple):
        return
    kind = node[0]
    if kind == "list":
        for item in node[1]:
            _walk_container_node(
                item,
                category=category,
                location_hint=location_hint,
                source_lang=source_lang,
                target_lang=target_lang,
                slots=slots,
                edits=edits,
            )
        return
    if kind != "compound":
        return

    for k, v in node[1]:
        if k in _DIRECT_TEXT_KEYS and isinstance(v, tuple) and v[0] == "str":
            _emit_string_node_edit(
                v,  # type: ignore[arg-type]
                category=category,
                location_hint=location_hint,
                source_lang=source_lang,
                target_lang=target_lang,
                slots=slots,
                edits=edits,
            )
        elif k in _COMPONENT_OBJECT_KEYS:
            _walk_component_node(
                v,
                category=category,
                location_hint=location_hint,
                source_lang=source_lang,
                target_lang=target_lang,
                slots=slots,
                edits=edits,
            )
        elif k in _COMPONENT_LIST_KEYS and isinstance(v, tuple) and v[0] == "list":
            for item in v[1]:
                if isinstance(item, tuple) and item[0] == "compound":
                    item_keys = {ik for ik, _ in item[1]}
                    if "raw" in item_keys or "filtered" in item_keys:
                        _walk_container_node(
                            item,
                            category=category,
                            location_hint=location_hint,
                            source_lang=source_lang,
                            target_lang=target_lang,
                            slots=slots,
                            edits=edits,
                        )
                    else:
                        _walk_component_node(
                            item,
                            category=category,
                            location_hint=location_hint,
                            source_lang=source_lang,
                            target_lang=target_lang,
                            slots=slots,
                            edits=edits,
                        )
                else:
                    _walk_component_node(
                        item,
                        category=category,
                        location_hint=location_hint,
                        source_lang=source_lang,
                        target_lang=target_lang,
                        slots=slots,
                        edits=edits,
                    )
        elif k in _ITEM_CONTAINER_KEYS:
            _walk_container_node(
                v,
                category=category,
                location_hint=location_hint,
                source_lang=source_lang,
                target_lang=target_lang,
                slots=slots,
                edits=edits,
            )


def apply_span_edits(original: str, edits: list[SpanEdit]) -> str:
    if not edits:
        return original
    parts: list[str] = []
    last = 0
    for edit in sorted(edits, key=lambda e: e.start):
        if edit.start < last:
            continue
        parts.append(original[last : edit.start])
        parts.append(edit.render())
        last = edit.end
    parts.append(original[last:])
    return "".join(parts)
