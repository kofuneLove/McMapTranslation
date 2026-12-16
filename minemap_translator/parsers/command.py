from __future__ import annotations

import re
from typing import Callable

from ..models import TextSlot
from .placeholders import is_translatable_natural_text
from .snbt import (
    SpanEdit,
    apply_span_edits,
    collect_snbt_container_slots,
    collect_snbt_text_component_slots,
)

_DATA_DISPLAY_KEYS = frozenset({
    "customname",
    "custom_name",
    "item_name",
    "text",
    "text1",
    "text2",
    "text3",
    "text4",
    "front_text",
    "back_text",
    "messages",
    "pages",
    "title",
    "name",
    "lore",
    "dialog",
    "dialogue",
    "greeting",
    "message",
})


def _skip_token(text: str, pos: int) -> tuple[int, int] | None:
    length = len(text)
    while pos < length and text[pos].isspace():
        pos += 1
    if pos >= length:
        return None
    start = pos
    bracket_depth = 0
    in_quote: str | None = None
    escape = False
    while pos < length:
        ch = text[pos]
        if in_quote:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == in_quote:
                in_quote = None
            pos += 1
            continue
        if ch in ('"', "'"):
            in_quote = ch
        elif ch in "{[(":
            bracket_depth += 1
        elif ch in "}])":
            bracket_depth = max(0, bracket_depth - 1)
        elif ch.isspace() and bracket_depth == 0:
            break
        pos += 1
    return start, pos


def _find_execute_run(text: str) -> int | None:
    length = len(text)
    pos = 0
    depth = 0
    in_quote: str | None = None
    escape = False
    while pos < length:
        ch = text[pos]
        if in_quote:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == in_quote:
                in_quote = None
            pos += 1
            continue
        if ch in ('"', "'"):
            in_quote = ch
            pos += 1
            continue
        if ch in "{[(":
            depth += 1
            pos += 1
            continue
        if ch in "}])":
            depth = max(0, depth - 1)
            pos += 1
            continue
        if depth == 0 and text[pos : pos + 5].lower() == " run " and (pos == 0 or text[pos - 1].isspace() or True):
            return pos + 5
        pos += 1
    return None


def _find_unbracketed_snbt_start(text: str, pos: int) -> tuple[int, bool] | None:
    in_quote: str | None = None
    escape = False
    while pos < len(text):
        ch = text[pos]
        if in_quote:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == in_quote:
                in_quote = None
        else:
            if ch in ('"', "'"):
                in_quote = ch
            elif ch == "{":
                return pos, False
            elif ch == "[":
                return pos, True
        pos += 1
    return None


def _collect_plain_tail(
    command_str: str,
    start: int,
    *,
    category: str,
    location_hint: str,
    source_lang: str,
    target_lang: str,
    slots: list[TextSlot],
    edits: list[SpanEdit],
) -> None:
    tail = command_str[start:].strip()
    if not tail:
        return
    if is_translatable_natural_text(tail, source_lang, target_lang, strict_identifier_filter=False):
        box = [tail]

        def _apply(new_val: str, b: list[str] = box) -> bool:
            b[0] = new_val
            return True

        slots.append(TextSlot(category, location_hint, tail, _apply))
        edits.append(SpanEdit(start, len(command_str), lambda b=box: b[0]))


def _collect_component_or_tail(
    command_str: str,
    arg_start: int,
    *,
    category: str,
    location_hint: str,
    source_lang: str,
    target_lang: str,
    slots: list[TextSlot],
    edits: list[SpanEdit],
) -> None:
    while arg_start < len(command_str) and command_str[arg_start].isspace():
        arg_start += 1
    if arg_start >= len(command_str):
        return
    if command_str[arg_start] in ('{', '[', '"', "'"):
        end_pos = collect_snbt_text_component_slots(
            command_str,
            arg_start,
            category=category,
            location_hint=location_hint,
            source_lang=source_lang,
            target_lang=target_lang,
            slots=slots,
            edits=edits,
        )
        if end_pos is not None:
            return
    _collect_plain_tail(
        command_str,
        arg_start,
        category=category,
        location_hint=location_hint,
        source_lang=source_lang,
        target_lang=target_lang,
        slots=slots,
        edits=edits,
    )


def extract_command_slots(
    command_str: str,
    *,
    category: str,
    location_hint: str,
    source_lang: str,
    target_lang: str,
    slots: list[TextSlot],
) -> Callable[[], str] | None:
    edits: list[SpanEdit] = []
    _analyze_command(
        command_str,
        offset=0,
        category=category,
        location_hint=location_hint,
        source_lang=source_lang,
        target_lang=target_lang,
        slots=slots,
        edits=edits,
    )
    if not edits:
        return None
    return lambda orig=command_str, ed=edits: apply_span_edits(orig, ed)


def _analyze_command(
    text: str,
    offset: int,
    *,
    category: str,
    location_hint: str,
    source_lang: str,
    target_lang: str,
    slots: list[TextSlot],
    edits: list[SpanEdit],
) -> None:
    pos = offset
    while pos < len(text) and text[pos].isspace():
        pos += 1
    if pos >= len(text):
        return
    while pos < len(text) and text[pos] in ("/", "$"):
        pos += 1

    tok0 = _skip_token(text, pos)
    if tok0 is None:
        return
    verb = text[tok0[0] : tok0[1]].lower().removeprefix("minecraft:")
    cursor = tok0[1]

    if verb == "execute":
        run_pos = _find_execute_run(text[cursor:])
        if run_pos is not None:
            _analyze_command(
                text,
                cursor + run_pos,
                category=category,
                location_hint=location_hint,
                source_lang=source_lang,
                target_lang=target_lang,
                slots=slots,
                edits=edits,
            )
            return
        t_pos = cursor
        for _ in range(4):
            tk = _skip_token(text, t_pos)
            if tk is None:
                return
            t_pos = tk[1]
        nxt = _skip_token(text, t_pos)
        if nxt is not None and text[nxt[0] : nxt[1]].lower() == "detect":
            t_pos = nxt[1]
            for _ in range(5):
                tk = _skip_token(text, t_pos)
                if tk is None:
                    return
                t_pos = tk[1]
        _analyze_command(
            text,
            t_pos,
            category=category,
            location_hint=location_hint,
            source_lang=source_lang,
            target_lang=target_lang,
            slots=slots,
            edits=edits,
        )
        return

    if verb in ("say", "me", "tm", "teammsg"):
        while cursor < len(text) and text[cursor].isspace():
            cursor += 1
        _collect_plain_tail(
            text,
            cursor,
            category=category,
            location_hint=location_hint,
            source_lang=source_lang,
            target_lang=target_lang,
            slots=slots,
            edits=edits,
        )
        return

    if verb in ("tell", "msg", "w"):
        t1 = _skip_token(text, cursor)
        if t1 is None:
            return
        msg_start = t1[1]
        while msg_start < len(text) and text[msg_start].isspace():
            msg_start += 1
        _collect_plain_tail(
            text,
            msg_start,
            category=category,
            location_hint=location_hint,
            source_lang=source_lang,
            target_lang=target_lang,
            slots=slots,
            edits=edits,
        )
        return

    if verb == "tellraw":
        t1 = _skip_token(text, cursor)
        if t1 is None:
            return
        _collect_component_or_tail(
            text,
            t1[1],
            category=category,
            location_hint=location_hint,
            source_lang=source_lang,
            target_lang=target_lang,
            slots=slots,
            edits=edits,
        )
        return

    if verb == "title":
        t1 = _skip_token(text, cursor)
        if t1 is None:
            return
        t2 = _skip_token(text, t1[1])
        if t2 is None:
            return
        action = text[t2[0] : t2[1]].lower()
        if action in ("title", "subtitle", "actionbar"):
            _collect_component_or_tail(
                text,
                t2[1],
                category=category,
                location_hint=location_hint,
                source_lang=source_lang,
                target_lang=target_lang,
                slots=slots,
                edits=edits,
            )
        return

    if verb == "bossbar":
        t1 = _skip_token(text, cursor)
        t2 = _skip_token(text, t1[1]) if t1 else None
        if t1 is None or t2 is None:
            return
        sub = text[t1[0] : t1[1]].lower()
        if sub == "add":
            _collect_component_or_tail(
                text,
                t2[1],
                category=category,
                location_hint=location_hint,
                source_lang=source_lang,
                target_lang=target_lang,
                slots=slots,
                edits=edits,
            )
        elif sub == "set":
            t3 = _skip_token(text, t2[1])
            if t3 and text[t3[0] : t3[1]].lower() == "name":
                _collect_component_or_tail(
                    text,
                    t3[1],
                    category=category,
                    location_hint=location_hint,
                    source_lang=source_lang,
                    target_lang=target_lang,
                    slots=slots,
                    edits=edits,
                )
        return

    if verb == "scoreboard":
        t1 = _skip_token(text, cursor)
        t2 = _skip_token(text, t1[1]) if t1 else None
        t3 = _skip_token(text, t2[1]) if t2 else None
        if not (t1 and t2 and t3):
            return
        if text[t1[0] : t1[1]].lower() != "objectives":
            return
        sub = text[t2[0] : t2[1]].lower()
        t4 = _skip_token(text, t3[1])
        if t4 is None:
            return
        if sub == "add":
            _collect_component_or_tail(
                text,
                t4[1],
                category=category,
                location_hint=location_hint,
                source_lang=source_lang,
                target_lang=target_lang,
                slots=slots,
                edits=edits,
            )
        elif sub == "modify" and text[t4[0] : t4[1]].lower() == "displayname":
            _collect_component_or_tail(
                text,
                t4[1],
                category=category,
                location_hint=location_hint,
                source_lang=source_lang,
                target_lang=target_lang,
                slots=slots,
                edits=edits,
            )
        return

    if verb == "team":
        t1 = _skip_token(text, cursor)
        t2 = _skip_token(text, t1[1]) if t1 else None
        if not (t1 and t2):
            return
        sub = text[t1[0] : t1[1]].lower()
        if sub == "add":
            _collect_component_or_tail(
                text,
                t2[1],
                category=category,
                location_hint=location_hint,
                source_lang=source_lang,
                target_lang=target_lang,
                slots=slots,
                edits=edits,
            )
        elif sub == "modify":
            t3 = _skip_token(text, t2[1])
            if t3 and text[t3[0] : t3[1]].lower() in ("displayname", "prefix", "suffix"):
                _collect_component_or_tail(
                    text,
                    t3[1],
                    category=category,
                    location_hint=location_hint,
                    source_lang=source_lang,
                    target_lang=target_lang,
                    slots=slots,
                    edits=edits,
                )
        return

    if verb == "data":
        t1 = _skip_token(text, cursor)
        if t1 is None:
            return
        sub = text[t1[0] : t1[1]].lower()
        if sub == "merge":
            found = _find_unbracketed_snbt_start(text, t1[1])
            if found and not found[1]:
                collect_snbt_container_slots(
                    text,
                    found[0],
                    category=category,
                    location_hint=location_hint,
                    source_lang=source_lang,
                    target_lang=target_lang,
                    slots=slots,
                    edits=edits,
                    is_component_bracket=False,
                )
        elif sub == "modify":
            t2 = _skip_token(text, t1[1])
            t3 = _skip_token(text, t2[1]) if t2 else None
            t4 = _skip_token(text, t3[1]) if t3 else None
            if not (t2 and t3 and t4):
                return
            path_token = text[t4[0] : t4[1]].strip("'\"").lower()
            path_parts = [p for p in re.split(r"[.\[\]{}]+", path_token) if p]
            if not any(part in _DATA_DISPLAY_KEYS for part in path_parts):
                return
            t5 = _skip_token(text, t4[1])
            if t5 is None:
                return
            op = text[t5[0] : t5[1]].lower()
            cur = t5[1]
            if op == "insert":
                idx_tok = _skip_token(text, cur)
                if idx_tok is None:
                    return
                cur = idx_tok[1]
            t_val = _skip_token(text, cur)
            if t_val is None or text[t_val[0] : t_val[1]].lower() != "value":
                return
            val_pos = t_val[1]
            while val_pos < len(text) and text[val_pos].isspace():
                val_pos += 1
            if val_pos >= len(text):
                return
            if text[val_pos] in ('{', '['):
                collect_snbt_container_slots(
                    text,
                    val_pos,
                    category=category,
                    location_hint=location_hint,
                    source_lang=source_lang,
                    target_lang=target_lang,
                    slots=slots,
                    edits=edits,
                )
            elif text[val_pos] in ('"', "'"):
                collect_snbt_text_component_slots(
                    text,
                    val_pos,
                    category=category,
                    location_hint=location_hint,
                    source_lang=source_lang,
                    target_lang=target_lang,
                    slots=slots,
                    edits=edits,
                )
        return

    if verb in ("give", "item", "summon", "setblock", "fill"):
        scan_pos = cursor
        while scan_pos < len(text):
            found = _find_unbracketed_snbt_start(text, scan_pos)
            if found is None:
                break
            start_idx, is_bracket = found
            end_pos = collect_snbt_container_slots(
                text,
                start_idx,
                category=category,
                location_hint=location_hint,
                source_lang=source_lang,
                target_lang=target_lang,
                slots=slots,
                edits=edits,
                is_component_bracket=is_bracket,
            )
            if end_pos is None or end_pos <= start_idx:
                scan_pos = start_idx + 1
            else:
                scan_pos = end_pos
        return
