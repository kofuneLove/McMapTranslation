from __future__ import annotations

import json
from typing import Any, Callable

from ..binary.fast_nbt import (
    NBTList,
    NBTTag,
    TAG_Compound,
    TAG_List,
    TAG_String,
    compound_get,
    string_value,
)
from ..models import Era, TextSlot
from .placeholders import is_translatable_natural_text

VALID_TEXT_COMPONENT_KEYS: frozenset[str] = frozenset({
    "text",
    "translate",
    "fallback",
    "with",
    "extra",
    "color",
    "font",
    "bold",
    "italic",
    "underlined",
    "strikethrough",
    "obfuscated",
    "insertion",
    "clickEvent",
    "click_event",
    "hoverEvent",
    "hover_event",
    "shadow_color",
    "type",
    "score",
    "selector",
    "separator",
    "keybind",
    "nbt",
    "interpret",
    "block",
    "entity",
    "storage",
    "plain",
    "object",
    "atlas",
    "sprite",
    "player",
    "hat",
})


def is_structured_component_dict(obj: Any) -> bool:
    if not isinstance(obj, dict) or not obj:
        return False
    keys = set(obj.keys())
    if not keys.issubset(VALID_TEXT_COMPONENT_KEYS):
        return False
    return "text" in keys or "translate" in keys or "extra" in keys or "fallback" in keys


def is_structured_component_nbt(tag: NBTTag) -> bool:
    if tag.tag_id != TAG_Compound:
        return False
    comp = tag.value
    if len(comp) == 1 and "" in comp:
        return isinstance(comp[""].value, str) or is_structured_component_nbt(comp[""])
    keys = set(comp.keys())
    if not keys or not keys.issubset(VALID_TEXT_COMPONENT_KEYS):
        return False
    return "text" in keys or "translate" in keys or "extra" in keys or "fallback" in keys


def collect_json_component_slots(
    obj: Any,
    *,
    category: str,
    location_hint: str,
    source_lang: str,
    target_lang: str,
    slots: list[TextSlot],
    setter: Callable[[str], Any] | None = None,
    strict_identifier_filter: bool = True,
) -> None:
    if isinstance(obj, str):
        if setter is not None and is_translatable_natural_text(
            obj, source_lang, target_lang, strict_identifier_filter=strict_identifier_filter
        ):
            def _apply(new_text: str, s: Callable[[str], Any] = setter) -> bool:
                s(new_text)
                return True

            slots.append(TextSlot(category, location_hint, obj, _apply))
        return

    if isinstance(obj, list):
        for idx, item in enumerate(obj):
            if isinstance(item, str):
                def _set_list(val: str, lst: list[Any] = obj, i: int = idx) -> None:
                    lst[i] = val

                collect_json_component_slots(
                    item,
                    category=category,
                    location_hint=location_hint,
                    source_lang=source_lang,
                    target_lang=target_lang,
                    slots=slots,
                    setter=_set_list,
                    strict_identifier_filter=strict_identifier_filter,
                )
            else:
                collect_json_component_slots(
                    item,
                    category=category,
                    location_hint=location_hint,
                    source_lang=source_lang,
                    target_lang=target_lang,
                    slots=slots,
                    strict_identifier_filter=strict_identifier_filter,
                )
        return

    if not isinstance(obj, dict):
        return

    comp_type = obj.get("type")
    allow_text = comp_type in (None, "text", "minecraft:text")
    for key in ("text", "fallback"):
        if key == "text" and not allow_text:
            continue
        val = obj.get(key)
        if isinstance(val, str):
            def _set_dict(new_val: str, d: dict[str, Any] = obj, k: str = key) -> None:
                d[k] = new_val

            collect_json_component_slots(
                val,
                category=category,
                location_hint=location_hint,
                source_lang=source_lang,
                target_lang=target_lang,
                slots=slots,
                setter=_set_dict,
                strict_identifier_filter=strict_identifier_filter,
            )
        elif key == "fallback" and isinstance(val, (dict, list)):
            collect_json_component_slots(
                val,
                category=category,
                location_hint=location_hint,
                source_lang=source_lang,
                target_lang=target_lang,
                slots=slots,
                strict_identifier_filter=strict_identifier_filter,
            )

    for key in ("extra", "with"):
        if key in obj:
            collect_json_component_slots(
                obj[key],
                category=category,
                location_hint=location_hint,
                source_lang=source_lang,
                target_lang=target_lang,
                slots=slots,
                strict_identifier_filter=strict_identifier_filter,
            )

    for hover_key in ("hoverEvent", "hover_event"):
        hover = obj.get(hover_key)
        if isinstance(hover, dict) and hover.get("action") in (None, "show_text", "minecraft:show_text"):
            for sub_key in ("value", "contents"):
                if sub_key in hover:
                    def _set_hover(new_val: str, h: dict[str, Any] = hover, k: str = sub_key) -> None:
                        h[k] = new_val

                    collect_json_component_slots(
                        hover[sub_key],
                        category=category,
                        location_hint=f"{location_hint} [hover]",
                        source_lang=source_lang,
                        target_lang=target_lang,
                        slots=slots,
                        setter=_set_hover if isinstance(hover[sub_key], str) else None,
                        strict_identifier_filter=strict_identifier_filter,
                    )


def collect_nbt_component_slots(
    tag: NBTTag,
    *,
    category: str,
    location_hint: str,
    era: Era,
    source_lang: str,
    target_lang: str,
    slots: list[TextSlot],
    strict_identifier_filter: bool = False,
) -> None:
    if tag.tag_id == TAG_String:
        raw_str = str(tag.value)
        stripped = raw_str.strip()
        if not stripped:
            return

        if era == Era.NATIVE_NBT_1_21_5_PLUS:
            if is_translatable_natural_text(
                raw_str, source_lang, target_lang, strict_identifier_filter=strict_identifier_filter
            ):
                def _apply_native_str(new_val: str, t: NBTTag = tag) -> bool:
                    t.value = new_val
                    return True

                slots.append(TextSlot(category, location_hint, raw_str, _apply_native_str))
            return

        looks_json = stripped.startswith(("{", "[")) or (
            era != Era.LEGACY_1_7 and stripped.startswith('"') and stripped.endswith('"')
        )
        if looks_json:
            try:
                parsed = json.loads(raw_str)
            except json.JSONDecodeError:
                parsed = None

            if isinstance(parsed, (dict, list, str)):
                sub_slots: list[TextSlot] = []
                root_container = {"_root": parsed}

                def _set_root(new_val: str) -> None:
                    root_container["_root"] = new_val

                collect_json_component_slots(
                    parsed,
                    category=category,
                    location_hint=location_hint,
                    source_lang=source_lang,
                    target_lang=target_lang,
                    slots=sub_slots,
                    setter=_set_root if isinstance(parsed, str) else None,
                    strict_identifier_filter=strict_identifier_filter,
                )
                if sub_slots:
                    for sub in sub_slots:
                        orig_apply = sub.apply_fn

                        def _wrapped_apply(
                            new_val: str,
                            fn: Callable[[str], bool] | None = orig_apply,
                            t: NBTTag = tag,
                            rc: dict[str, Any] = root_container,
                        ) -> bool:
                            if fn is not None:
                                fn(new_val)
                            t.value = json.dumps(rc["_root"], ensure_ascii=False, separators=(",", ":"))
                            return True

                        slots.append(TextSlot(sub.category, sub.location_hint, sub.source_text, _wrapped_apply))
                return

        if is_translatable_natural_text(
            raw_str, source_lang, target_lang, strict_identifier_filter=strict_identifier_filter
        ):
            def _apply_plain(new_val: str, t: NBTTag = tag) -> bool:
                t.value = new_val
                return True

            slots.append(TextSlot(category, location_hint, raw_str, _apply_plain))
        return

    if tag.tag_id == TAG_List:
        nbt_list: NBTList = tag.value
        for item in nbt_list.items:
            collect_nbt_component_slots(
                item,
                category=category,
                location_hint=location_hint,
                era=era,
                source_lang=source_lang,
                target_lang=target_lang,
                slots=slots,
                strict_identifier_filter=strict_identifier_filter,
            )
        return

    if tag.tag_id == TAG_Compound:
        comp = tag.value
        # Unwrap 1.21.5+ heterogeneous list wrapper: {"": ...}
        if len(comp) == 1 and "" in comp:
            collect_nbt_component_slots(
                comp[""],
                category=category,
                location_hint=location_hint,
                era=era,
                source_lang=source_lang,
                target_lang=target_lang,
                slots=slots,
                strict_identifier_filter=strict_identifier_filter,
            )
            return

        comp_type = string_value(comp, "type")
        allow_text = comp_type in ("", "text", "minecraft:text")

        for key in ("text", "fallback"):
            if key == "text" and not allow_text:
                continue
            sub = comp.get(key)
            if sub is None:
                continue
            if sub.tag_id == TAG_String:
                val = str(sub.value)
                if is_translatable_natural_text(
                    val, source_lang, target_lang, strict_identifier_filter=strict_identifier_filter
                ):
                    def _apply_tag_str(new_val: str, t: NBTTag = sub) -> bool:
                        t.value = new_val
                        return True

                    slots.append(TextSlot(category, location_hint, val, _apply_tag_str))
            elif key == "fallback":
                collect_nbt_component_slots(
                    sub,
                    category=category,
                    location_hint=location_hint,
                    era=era,
                    source_lang=source_lang,
                    target_lang=target_lang,
                    slots=slots,
                    strict_identifier_filter=strict_identifier_filter,
                )

        for key in ("extra", "with"):
            sub = comp.get(key)
            if sub is not None:
                collect_nbt_component_slots(
                    sub,
                    category=category,
                    location_hint=location_hint,
                    era=era,
                    source_lang=source_lang,
                    target_lang=target_lang,
                    slots=slots,
                    strict_identifier_filter=strict_identifier_filter,
                )

        for hover_key in ("hover_event", "hoverEvent"):
            hover = compound_get(comp, hover_key, TAG_Compound)
            if hover is None:
                continue
            action = string_value(hover.value, "action")
            if action in ("", "show_text", "minecraft:show_text"):
                for sub_key in ("value", "contents"):
                    sub = hover.value.get(sub_key)
                    if sub is not None:
                        collect_nbt_component_slots(
                            sub,
                            category=category,
                            location_hint=f"{location_hint} [hover]",
                            era=era,
                            source_lang=source_lang,
                            target_lang=target_lang,
                            slots=slots,
                            strict_identifier_filter=strict_identifier_filter,
                        )
