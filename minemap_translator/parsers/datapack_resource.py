from __future__ import annotations

import json
import re
from typing import Any, Callable

from ..config import get_language_info
from ..models import TextSlot
from .command import extract_command_slots
from .placeholders import is_translatable_natural_text
from .snbt import SpanEdit, apply_span_edits
from .text_component import collect_json_component_slots

_LANG_ENTRY_RE = re.compile(r"^assets/([^/]+)/lang/([a-z]{2,3}_[a-z0-9]{2,4})\.(json|lang)$", re.IGNORECASE)


def classify_datapack_entry(rel_path: str) -> str | None:
    norm = rel_path.replace("\\", "/").lstrip("/").lower()
    if norm.endswith("/"):
        return None

    parts = norm.split("/")
    if len(parts) >= 3 and parts[0] == "data":
        if parts[1] in ("functions", "function") and norm.endswith(".mcfunction"):
            return "function"
        if parts[1] in ("advancements", "advancement") and norm.endswith(".json"):
            return "advancement"

    if len(parts) >= 4 and parts[0] == "data":
        kind = parts[2]
        if kind in ("function", "functions") and norm.endswith(".mcfunction"):
            return "function"
        if kind in ("advancement", "advancements") and norm.endswith(".json"):
            return "advancement"
        if kind in ("dialog", "dialogs") and norm.endswith(".json"):
            return "dialog"
        if kind in ("loot_table", "loot_tables", "item_modifier", "item_modifiers") and norm.endswith(".json"):
            return "loot_table"
        if kind == "lang" and norm.endswith((".json", ".lang")):
            return "lang"

    return None


def extract_mcfunction_slots(
    text: str,
    *,
    rel_path: str,
    source_lang: str,
    target_lang: str,
    slots: list[TextSlot],
) -> Callable[[], str] | None:
    raw_lines = text.splitlines(keepends=True)
    logical_commands: list[tuple[int, int, str, str]] = []

    idx = 0
    n = len(raw_lines)
    while idx < n:
        line = raw_lines[idx]
        stripped = line.lstrip()
        if not stripped or stripped.startswith("#"):
            idx += 1
            continue

        start_idx = idx
        buf: list[str] = []
        last_nl = ""
        while idx < n:
            cur = raw_lines[idx]
            nl = ""
            body = cur
            if cur.endswith("\r\n"):
                body, nl = cur[:-2], "\r\n"
            elif cur.endswith("\n"):
                body, nl = cur[:-1], "\n"
            if body.endswith("\\") and idx + 1 < n:
                buf.append(body[:-1].rstrip() + " ")
                idx += 1
            else:
                buf.append(body if idx == start_idx else body.lstrip())
                last_nl = nl
                idx += 1
                break
        logical_commands.append((start_idx, idx, "".join(buf), last_nl))

    edits: list[tuple[int, int, Callable[[], str], str]] = []
    for start_idx, end_idx, cmd, nl in logical_commands:
        render = extract_command_slots(
            cmd,
            category="datapack",
            location_hint=f"{rel_path}:{start_idx + 1}",
            source_lang=source_lang,
            target_lang=target_lang,
            slots=slots,
        )
        if render is not None:
            edits.append((start_idx, end_idx, render, nl))

    if not edits:
        return None

    def _render_file() -> str:
        out_lines = list(raw_lines)
        for start_idx, end_idx, render, nl in reversed(edits):
            out_lines[start_idx:end_idx] = [render() + nl]
        return "".join(out_lines)

    return _render_file


def extract_datapack_json_slots(
    text: str,
    *,
    kind: str,
    rel_path: str,
    source_lang: str,
    target_lang: str,
    slots: list[TextSlot],
) -> Callable[[], str] | None:
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return None

    before = len(slots)
    if kind == "advancement":
        _extract_advancement_json(data, rel_path, source_lang, target_lang, slots)
    elif kind == "dialog":
        _extract_dialog_json(data, rel_path, source_lang, target_lang, slots)
    elif kind == "loot_table":
        _extract_loot_table_json(data, rel_path, source_lang, target_lang, slots)
    else:
        return None

    if len(slots) == before:
        return None
    return lambda d=data: json.dumps(d, ensure_ascii=False, indent=2) + "\n"


def _extract_json_field(
    parent: dict[str, Any],
    key: str,
    *,
    location_hint: str,
    source_lang: str,
    target_lang: str,
    slots: list[TextSlot],
) -> None:
    val = parent.get(key)
    if val is None:
        return
    if isinstance(val, str):
        def _set(new_val: str, p: dict[str, Any] = parent, k: str = key) -> None:
            p[k] = new_val

        collect_json_component_slots(
            val,
            category="datapack",
            location_hint=location_hint,
            source_lang=source_lang,
            target_lang=target_lang,
            slots=slots,
            setter=_set,
            strict_identifier_filter=False,
        )
    else:
        collect_json_component_slots(
            val,
            category="datapack",
            location_hint=location_hint,
            source_lang=source_lang,
            target_lang=target_lang,
            slots=slots,
            strict_identifier_filter=False,
        )


def _extract_advancement_json(
    data: Any,
    rel_path: str,
    source_lang: str,
    target_lang: str,
    slots: list[TextSlot],
) -> None:
    if not isinstance(data, dict):
        return
    display = data.get("display")
    if not isinstance(display, dict):
        return
    for key in ("title", "description"):
        _extract_json_field(
            display,
            key,
            location_hint=f"{rel_path} display.{key}",
            source_lang=source_lang,
            target_lang=target_lang,
            slots=slots,
        )


def _extract_dialog_json(
    data: Any,
    rel_path: str,
    source_lang: str,
    target_lang: str,
    slots: list[TextSlot],
) -> None:
    if not isinstance(data, dict):
        return
    for key in ("title", "external_title"):
        _extract_json_field(
            data,
            key,
            location_hint=f"{rel_path} {key}",
            source_lang=source_lang,
            target_lang=target_lang,
            slots=slots,
        )

    body = data.get("body")
    body_items = body if isinstance(body, list) else [body] if isinstance(body, dict) else []
    for idx, entry in enumerate(body_items):
        if isinstance(entry, dict):
            _extract_json_field(
                entry,
                "contents",
                location_hint=f"{rel_path} body[{idx}]",
                source_lang=source_lang,
                target_lang=target_lang,
                slots=slots,
            )

    inputs = data.get("inputs")
    if isinstance(inputs, list):
        for idx, inp in enumerate(inputs):
            if isinstance(inp, dict):
                _extract_json_field(
                    inp,
                    "label",
                    location_hint=f"{rel_path} inputs[{idx}].label",
                    source_lang=source_lang,
                    target_lang=target_lang,
                    slots=slots,
                )

    for action_key in ("action", "yes", "no", "exit_action"):
        act = data.get(action_key)
        if isinstance(act, dict):
            _extract_json_field(
                act,
                "label",
                location_hint=f"{rel_path} {action_key}.label",
                source_lang=source_lang,
                target_lang=target_lang,
                slots=slots,
            )

    actions = data.get("actions")
    if isinstance(actions, list):
        for idx, act in enumerate(actions):
            if isinstance(act, dict):
                _extract_json_field(
                    act,
                    "label",
                    location_hint=f"{rel_path} actions[{idx}].label",
                    source_lang=source_lang,
                    target_lang=target_lang,
                    slots=slots,
                )


def _extract_loot_table_json(
    node: Any,
    rel_path: str,
    source_lang: str,
    target_lang: str,
    slots: list[TextSlot],
) -> None:
    if isinstance(node, list):
        for item in node:
            _extract_loot_table_json(item, rel_path, source_lang, target_lang, slots)
        return
    if not isinstance(node, dict):
        return

    fn_name = node.get("function")
    if isinstance(fn_name, str):
        short_fn = fn_name.lower().removeprefix("minecraft:")
        if short_fn == "set_name":
            _extract_json_field(
                node,
                "name",
                location_hint=f"{rel_path} set_name",
                source_lang=source_lang,
                target_lang=target_lang,
                slots=slots,
            )
        elif short_fn == "set_lore":
            lore = node.get("lore")
            if isinstance(lore, list):
                for idx, entry in enumerate(lore):
                    if isinstance(entry, str):
                        def _set_lore(new_val: str, lst: list[Any] = lore, i: int = idx) -> None:
                            lst[i] = new_val

                        collect_json_component_slots(
                            entry,
                            category="datapack",
                            location_hint=f"{rel_path} set_lore[{idx}]",
                            source_lang=source_lang,
                            target_lang=target_lang,
                            slots=slots,
                            setter=_set_lore,
                            strict_identifier_filter=False,
                        )
                    else:
                        collect_json_component_slots(
                            entry,
                            category="datapack",
                            location_hint=f"{rel_path} set_lore[{idx}]",
                            source_lang=source_lang,
                            target_lang=target_lang,
                            slots=slots,
                            strict_identifier_filter=False,
                        )
        elif short_fn == "set_book_cover":
            title = node.get("title")
            if isinstance(title, dict) and isinstance(title.get("raw"), str):
                _extract_json_field(
                    title,
                    "raw",
                    location_hint=f"{rel_path} set_book_cover.title",
                    source_lang=source_lang,
                    target_lang=target_lang,
                    slots=slots,
                )
            elif isinstance(title, str):
                _extract_json_field(
                    node,
                    "title",
                    location_hint=f"{rel_path} set_book_cover.title",
                    source_lang=source_lang,
                    target_lang=target_lang,
                    slots=slots,
                )
        elif short_fn == "set_written_book_pages":
            pages = node.get("pages")
            if isinstance(pages, list):
                for idx, page in enumerate(pages):
                    if isinstance(page, dict) and "raw" in page:
                        _extract_json_field(
                            page,
                            "raw",
                            location_hint=f"{rel_path} set_written_book_pages[{idx}]",
                            source_lang=source_lang,
                            target_lang=target_lang,
                            slots=slots,
                        )
                    elif isinstance(page, str):
                        def _set_page(new_val: str, lst: list[Any] = pages, i: int = idx) -> None:
                            lst[i] = new_val

                        collect_json_component_slots(
                            page,
                            category="datapack",
                            location_hint=f"{rel_path} set_written_book_pages[{idx}]",
                            source_lang=source_lang,
                            target_lang=target_lang,
                            slots=slots,
                            setter=_set_page,
                            strict_identifier_filter=False,
                        )
                    else:
                        collect_json_component_slots(
                            page,
                            category="datapack",
                            location_hint=f"{rel_path} set_written_book_pages[{idx}]",
                            source_lang=source_lang,
                            target_lang=target_lang,
                            slots=slots,
                            strict_identifier_filter=False,
                        )
        elif short_fn == "set_components":
            comps = node.get("components")
            if isinstance(comps, dict):
                for comp_key in ("minecraft:custom_name", "custom_name", "minecraft:item_name", "item_name"):
                    _extract_json_field(
                        comps,
                        comp_key,
                        location_hint=f"{rel_path} set_components.{comp_key}",
                        source_lang=source_lang,
                        target_lang=target_lang,
                        slots=slots,
                    )
                for comp_key in ("minecraft:lore", "lore"):
                    lore = comps.get(comp_key)
                    if isinstance(lore, list):
                        for idx, entry in enumerate(lore):
                            collect_json_component_slots(
                                entry,
                                category="datapack",
                                location_hint=f"{rel_path} set_components.{comp_key}[{idx}]",
                                source_lang=source_lang,
                                target_lang=target_lang,
                                slots=slots,
                                strict_identifier_filter=False,
                            )

    for val in node.values():
        if isinstance(val, (dict, list)):
            _extract_loot_table_json(val, rel_path, source_lang, target_lang, slots)


def select_resource_lang_entries(
    entry_names: list[str],
    *,
    source_lang: str,
    target_lang: str,
) -> list[tuple[str, str, str, str]]:
    src_info = get_language_info(source_lang)
    tgt_locales = {loc.lower() for loc in get_language_info(target_lang).mc_locales}
    by_ns: dict[str, list[tuple[str, str, str]]] = {}

    for raw_name in entry_names:
        norm = raw_name.replace("\\", "/").lstrip("/")
        m = _LANG_ENTRY_RE.match(norm)
        if not m:
            continue
        ns, locale, ext = m.group(1), m.group(2).lower(), m.group(3).lower()
        by_ns.setdefault(ns, []).append((raw_name, locale, ext))

    selected: list[tuple[str, str, str, str]] = []
    for ns, items in sorted(by_ns.items()):
        if source_lang != "auto":
            allowed = {loc.lower() for loc in src_info.mc_locales}
            matched = False
            for pref in src_info.mc_locales:
                for raw_name, locale, ext in items:
                    if locale == pref.lower() and locale in allowed:
                        selected.append((raw_name, ns, locale, ext))
                        matched = True
                if matched:
                    break
        else:
            chosen = None
            for raw_name, locale, ext in items:
                if locale == "en_us":
                    chosen = (raw_name, ns, locale, ext)
                    break
            if chosen is None:
                for raw_name, locale, ext in items:
                    if locale not in tgt_locales:
                        chosen = (raw_name, ns, locale, ext)
                        break
            if chosen is not None:
                selected.append(chosen)

    return selected


def target_lang_entry_path(
    namespace: str,
    ext: str,
    target_lang: str,
    *,
    pack_format: int | None = None,
) -> str:
    tgt_info = get_language_info(target_lang)
    locale = tgt_info.mc_locales[0] if tgt_info.mc_locales else "zh_cn"
    if ext == "lang" and pack_format is not None and pack_format <= 2 and "_" in locale:
        lang_part, region_part = locale.split("_", 1)
        locale = f"{lang_part}_{region_part.upper()}"
    return f"assets/{namespace}/lang/{locale}.{ext}"


def extract_resource_lang_slots(
    text: str,
    *,
    ext: str,
    rel_path: str,
    source_lang: str,
    target_lang: str,
    slots: list[TextSlot],
) -> Callable[[], str] | None:
    if ext == "json":
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return None
        if not isinstance(data, dict):
            return None
        before = len(slots)
        for key, val in data.items():
            if isinstance(val, str) and is_translatable_natural_text(
                val, source_lang, target_lang, strict_identifier_filter=False
            ):
                def _apply_json(new_val: str, d: dict[str, Any] = data, k: str = key) -> bool:
                    d[k] = new_val
                    return True

                slots.append(TextSlot("resourcepack", f"{rel_path} [{key}]", val, _apply_json))
        if len(slots) == before:
            return None
        return lambda d=data: json.dumps(d, ensure_ascii=False, indent=2) + "\n"

    if ext == "lang":
        lines = text.splitlines(keepends=True)
        edits: list[tuple[int, str, list[str], str]] = []
        for idx, line in enumerate(lines):
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" not in line:
                continue
            newline = ""
            body = line
            if line.endswith("\r\n"):
                body, newline = line[:-2], "\r\n"
            elif line.endswith("\n"):
                body, newline = line[:-1], "\n"
            key_part, val_part = body.split("=", 1)
            if is_translatable_natural_text(val_part, source_lang, target_lang, strict_identifier_filter=False):
                box = [val_part]

                def _apply_lang(new_val: str, b: list[str] = box) -> bool:
                    b[0] = new_val
                    return True

                slots.append(TextSlot("resourcepack", f"{rel_path} [{key_part.strip()}]", val_part, _apply_lang))
                edits.append((idx, key_part + "=", box, newline))
        if not edits:
            return None

        def _render_lang() -> str:
            out = list(lines)
            for idx, prefix, box, nl in edits:
                out[idx] = prefix + box[0] + nl
            return "".join(out)

        return _render_lang

    return None
