from __future__ import annotations

import json
from typing import Callable

from ..binary.fast_nbt import (
    Compound,
    NBTList,
    NBTTag,
    TAG_Compound,
    TAG_List,
    TAG_String,
    compound_get,
    string_value,
)
from ..models import Era, TextSlot
from .command import extract_command_slots
from .placeholders import is_translatable_natural_text
from .text_component import (
    collect_json_component_slots,
    collect_nbt_component_slots,
    is_structured_component_dict,
    is_structured_component_nbt,
)

_COMMAND_STORAGE_TEXT_KEYS = frozenset({
    "dialog",
    "dialogue",
    "greeting",
    "message",
    "messages",
    "title",
    "subtitle",
    "caption",
    "prompt",
})


def _attach_command_slots(
    command_tag: NBTTag,
    *,
    category: str,
    location_hint: str,
    source_lang: str,
    target_lang: str,
    slots: list[TextSlot],
) -> None:
    temp_slots: list[TextSlot] = []
    render = extract_command_slots(
        str(command_tag.value),
        category=category,
        location_hint=location_hint,
        source_lang=source_lang,
        target_lang=target_lang,
        slots=temp_slots,
    )
    if render is None or not temp_slots:
        return
    for sub in temp_slots:
        orig_apply = sub.apply_fn

        def _wrapped(
            new_val: str,
            fn: Callable[[str], bool] | None = orig_apply,
            t: NBTTag = command_tag,
            r: Callable[[], str] = render,
        ) -> bool:
            if fn is not None:
                fn(new_val)
            t.value = r()
            return True

        slots.append(TextSlot(sub.category, sub.location_hint, sub.source_text, _wrapped))


def _coord_hint(prefix: str, compound: Compound) -> str:
    x = compound.get("x")
    y = compound.get("y")
    z = compound.get("z")
    if x is not None and y is not None and z is not None:
        return f"{prefix} [{x.value},{y.value},{z.value}]"
    return prefix


def extract_chunk_nbt_slots(
    root: NBTTag,
    *,
    file_label: str,
    era: Era,
    source_lang: str,
    target_lang: str,
    slots: list[TextSlot],
) -> None:
    if root.tag_id != TAG_Compound:
        return
    comp: Compound = root.value

    be_list = compound_get(comp, "block_entities", TAG_List)
    if be_list is not None:
        for be in be_list.value.items:
            if be.tag_id == TAG_Compound:
                _extract_block_entity(be.value, file_label, era, source_lang, target_lang, slots)

    level_tag = compound_get(comp, "Level", TAG_Compound)
    if level_tag is not None:
        level = level_tag.value
        te_list = compound_get(level, "TileEntities", TAG_List)
        if te_list is not None:
            for te in te_list.value.items:
                if te.tag_id == TAG_Compound:
                    _extract_block_entity(te.value, file_label, era, source_lang, target_lang, slots)
        ent_list = compound_get(level, "Entities", TAG_List)
        if ent_list is not None:
            for ent in ent_list.value.items:
                if ent.tag_id == TAG_Compound:
                    _extract_entity(ent.value, file_label, era, source_lang, target_lang, slots)

    for key in ("Entities", "entities"):
        ent_list = compound_get(comp, key, TAG_List)
        if ent_list is not None:
            for ent in ent_list.value.items:
                if ent.tag_id == TAG_Compound:
                    _extract_entity(ent.value, file_label, era, source_lang, target_lang, slots)


def _extract_block_entity(
    compound: Compound,
    file_label: str,
    era: Era,
    source_lang: str,
    target_lang: str,
    slots: list[TextSlot],
) -> None:
    block_id = string_value(compound, "id").lower()
    hint = _coord_hint(file_label, compound)

    is_sign = "sign" in block_id or any(k in compound for k in ("Text1", "Text2", "Text3", "Text4", "front_text", "back_text"))
    if is_sign:
        for key in ("Text1", "Text2", "Text3", "Text4"):
            tag = compound.get(key)
            if tag is not None:
                collect_nbt_component_slots(
                    tag,
                    category="sign",
                    location_hint=f"{hint} {key}",
                    era=era,
                    source_lang=source_lang,
                    target_lang=target_lang,
                    slots=slots,
                    strict_identifier_filter=False,
                )
        for side_key in ("front_text", "back_text"):
            side = compound_get(compound, side_key, TAG_Compound)
            if side is None:
                continue
            for list_key in ("messages", "filtered_messages"):
                msg_list = compound_get(side.value, list_key, TAG_List)
                if msg_list is None:
                    continue
                for idx, item in enumerate(msg_list.value.items):
                    collect_nbt_component_slots(
                        item,
                        category="sign",
                        location_hint=f"{hint} {side_key}[{idx}]",
                        era=era,
                        source_lang=source_lang,
                        target_lang=target_lang,
                        slots=slots,
                        strict_identifier_filter=False,
                    )

    cmd_tag = compound_get(compound, "Command", TAG_String)
    if cmd_tag is not None and (not block_id or "command_block" in block_id or block_id == "control"):
        _attach_command_slots(
            cmd_tag,
            category="command",
            location_hint=f"{hint} Command",
            source_lang=source_lang,
            target_lang=target_lang,
            slots=slots,
        )

    cname = compound.get("CustomName")
    if cname is not None and not (cname.tag_id == TAG_String and str(cname.value).strip() in ("", "@")):
        collect_nbt_component_slots(
            cname,
            category="item" if "chest" in block_id or "barrel" in block_id or "shulker" in block_id else "sign",
            location_hint=f"{hint} CustomName",
            era=era,
            source_lang=source_lang,
            target_lang=target_lang,
            slots=slots,
            strict_identifier_filter=False,
        )

    items_tag = compound_get(compound, "Items", TAG_List)
    if items_tag is not None:
        for item in items_tag.value.items:
            if item.tag_id == TAG_Compound:
                _extract_item(item.value, f"{hint} Items", era, source_lang, target_lang, slots)

    for single_key in ("Book", "RecordItem", "item"):
        single = compound_get(compound, single_key, TAG_Compound)
        if single is not None:
            _extract_item(single.value, f"{hint} {single_key}", era, source_lang, target_lang, slots)


def _extract_entity(
    compound: Compound,
    file_label: str,
    era: Era,
    source_lang: str,
    target_lang: str,
    slots: list[TextSlot],
) -> None:
    ent_id = string_value(compound, "id").lower()
    hint = f"{file_label} ({ent_id or 'entity'})"

    cname = compound.get("CustomName")
    if cname is not None and not (cname.tag_id == TAG_String and not str(cname.value).strip()):
        collect_nbt_component_slots(
            cname,
            category="entity",
            location_hint=f"{hint} CustomName",
            era=era,
            source_lang=source_lang,
            target_lang=target_lang,
            slots=slots,
            strict_identifier_filter=False,
        )

    if ent_id.endswith("text_display") or ent_id == "text_display":
        text_tag = compound.get("text")
        if text_tag is not None:
            collect_nbt_component_slots(
                text_tag,
                category="entity",
                location_hint=f"{hint} text_display",
                era=era,
                source_lang=source_lang,
                target_lang=target_lang,
                slots=slots,
                strict_identifier_filter=False,
            )

    if "command_block" in ent_id or "minecartcommandblock" in ent_id:
        cmd_tag = compound_get(compound, "Command", TAG_String)
        if cmd_tag is not None:
            _attach_command_slots(
                cmd_tag,
                category="command",
                location_hint=f"{hint} Command",
                source_lang=source_lang,
                target_lang=target_lang,
                slots=slots,
            )

    for single_key in ("Item", "SaddleItem", "body_armor_item"):
        item_tag = compound_get(compound, single_key, TAG_Compound)
        if item_tag is not None:
            _extract_item(item_tag.value, f"{hint} {single_key}", era, source_lang, target_lang, slots)

    equip_tag = compound_get(compound, "equipment", TAG_Compound)
    if equip_tag is not None:
        for slot_name, item_tag in equip_tag.value.items():
            if item_tag.tag_id == TAG_Compound:
                _extract_item(item_tag.value, f"{hint} equipment.{slot_name}", era, source_lang, target_lang, slots)

    for list_key in ("Items", "Inventory", "EnderItems", "ArmorItems", "HandItems"):
        item_list = compound_get(compound, list_key, TAG_List)
        if item_list is not None:
            for item in item_list.value.items:
                if item.tag_id == TAG_Compound:
                    _extract_item(item.value, f"{hint} {list_key}", era, source_lang, target_lang, slots)

    offers = compound_get(compound, "Offers", TAG_Compound)
    if offers is not None:
        recipes = compound_get(offers.value, "Recipes", TAG_List)
        if recipes is not None:
            for recipe in recipes.value.items:
                if recipe.tag_id == TAG_Compound:
                    for trade_key in ("buy", "buyB", "sell"):
                        trade_item = compound_get(recipe.value, trade_key, TAG_Compound)
                        if trade_item is not None:
                            _extract_item(trade_item.value, f"{hint} Trade.{trade_key}", era, source_lang, target_lang, slots)

    passengers = compound_get(compound, "Passengers", TAG_List)
    if passengers is not None:
        for child in passengers.value.items:
            if child.tag_id == TAG_Compound:
                _extract_entity(child.value, file_label, era, source_lang, target_lang, slots)

    riding = compound_get(compound, "Riding", TAG_Compound)
    if riding is not None:
        _extract_entity(riding.value, file_label, era, source_lang, target_lang, slots)


def _extract_item(
    compound: Compound,
    location_hint: str,
    era: Era,
    source_lang: str,
    target_lang: str,
    slots: list[TextSlot],
) -> None:
    item_id = string_value(compound, "id").lower().removeprefix("minecraft:")
    hint = f"{location_hint} ({item_id or 'item'})"

    legacy_tag = compound_get(compound, "tag", TAG_Compound)
    if legacy_tag is not None:
        _extract_legacy_item_tag(legacy_tag.value, item_id, hint, era, source_lang, target_lang, slots)

    components_tag = compound_get(compound, "components", TAG_Compound)
    if components_tag is not None:
        _extract_modern_item_components(components_tag.value, hint, era, source_lang, target_lang, slots)


def _extract_legacy_item_tag(
    tag_comp: Compound,
    item_id: str,
    hint: str,
    era: Era,
    source_lang: str,
    target_lang: str,
    slots: list[TextSlot],
) -> None:
    display = compound_get(tag_comp, "display", TAG_Compound)
    if display is not None:
        name_tag = display.value.get("Name")
        if name_tag is not None:
            collect_nbt_component_slots(
                name_tag,
                category="item",
                location_hint=f"{hint} display.Name",
                era=era,
                source_lang=source_lang,
                target_lang=target_lang,
                slots=slots,
                strict_identifier_filter=False,
            )
        lore_tag = compound_get(display.value, "Lore", TAG_List)
        if lore_tag is not None:
            for idx, line in enumerate(lore_tag.value.items):
                collect_nbt_component_slots(
                    line,
                    category="item",
                    location_hint=f"{hint} display.Lore[{idx}]",
                    era=era,
                    source_lang=source_lang,
                    target_lang=target_lang,
                    slots=slots,
                    strict_identifier_filter=False,
                )

    is_book = item_id in ("written_book", "writable_book") or (
        "pages" in tag_comp and ("author" in tag_comp or "title" in tag_comp)
    )
    if is_book:
        title_tag = compound_get(tag_comp, "title", TAG_String)
        if title_tag is not None and is_translatable_natural_text(
            title_tag.value, source_lang, target_lang, strict_identifier_filter=False
        ):
            def _apply_title(new_val: str, t: NBTTag = title_tag) -> bool:
                t.value = new_val
                return True

            slots.append(TextSlot("book", f"{hint} title", str(title_tag.value), _apply_title))

        for pages_key in ("pages", "filtered_pages"):
            pages_tag = compound_get(tag_comp, pages_key, TAG_List)
            if pages_tag is not None:
                for idx, page in enumerate(pages_tag.value.items):
                    collect_nbt_component_slots(
                        page,
                        category="book",
                        location_hint=f"{hint} {pages_key}[{idx}]",
                        era=era,
                        source_lang=source_lang,
                        target_lang=target_lang,
                        slots=slots,
                        strict_identifier_filter=False,
                    )

    be_tag = compound_get(tag_comp, "BlockEntityTag", TAG_Compound)
    if be_tag is not None:
        _extract_block_entity(be_tag.value, f"{hint} BlockEntityTag", era, source_lang, target_lang, slots)

    bundle_items = compound_get(tag_comp, "Items", TAG_List)
    if bundle_items is not None:
        for sub in bundle_items.value.items:
            if sub.tag_id == TAG_Compound:
                _extract_item(sub.value, f"{hint} Items", era, source_lang, target_lang, slots)


def _extract_modern_item_components(
    comps: Compound,
    hint: str,
    era: Era,
    source_lang: str,
    target_lang: str,
    slots: list[TextSlot],
) -> None:
    for key in ("minecraft:custom_name", "custom_name", "minecraft:item_name", "item_name"):
        tag = comps.get(key)
        if tag is not None:
            collect_nbt_component_slots(
                tag,
                category="item",
                location_hint=f"{hint} {key}",
                era=era,
                source_lang=source_lang,
                target_lang=target_lang,
                slots=slots,
                strict_identifier_filter=False,
            )

    for key in ("minecraft:lore", "lore"):
        lore_tag = compound_get(comps, key, TAG_List)
        if lore_tag is not None:
            for idx, item in enumerate(lore_tag.value.items):
                collect_nbt_component_slots(
                    item,
                    category="item",
                    location_hint=f"{hint} {key}[{idx}]",
                    era=era,
                    source_lang=source_lang,
                    target_lang=target_lang,
                    slots=slots,
                    strict_identifier_filter=False,
                )

    for key in (
        "minecraft:written_book_content",
        "written_book_content",
        "minecraft:writable_book_content",
        "writable_book_content",
    ):
        book_tag = compound_get(comps, key, TAG_Compound)
        if book_tag is not None:
            _extract_modern_book_content(book_tag.value, f"{hint} {key}", era, source_lang, target_lang, slots)

    for key in ("minecraft:container", "container"):
        cont_tag = compound_get(comps, key, TAG_List)
        if cont_tag is not None:
            for entry in cont_tag.value.items:
                if entry.tag_id == TAG_Compound:
                    inner_item = compound_get(entry.value, "item", TAG_Compound)
                    if inner_item is not None:
                        _extract_item(inner_item.value, f"{hint} {key}", era, source_lang, target_lang, slots)

    for key in ("minecraft:bundle_contents", "bundle_contents"):
        bundle_tag = compound_get(comps, key, TAG_List)
        if bundle_tag is not None:
            for sub in bundle_tag.value.items:
                if sub.tag_id == TAG_Compound:
                    _extract_item(sub.value, f"{hint} {key}", era, source_lang, target_lang, slots)

    for key in ("minecraft:block_entity_data", "block_entity_data"):
        be_tag = compound_get(comps, key, TAG_Compound)
        if be_tag is not None:
            _extract_block_entity(be_tag.value, f"{hint} {key}", era, source_lang, target_lang, slots)

    for key in ("minecraft:entity_data", "entity_data"):
        ent_tag = compound_get(comps, key, TAG_Compound)
        if ent_tag is not None:
            _extract_entity(ent_tag.value, f"{hint} {key}", era, source_lang, target_lang, slots)


def _extract_modern_book_content(
    book: Compound,
    hint: str,
    era: Era,
    source_lang: str,
    target_lang: str,
    slots: list[TextSlot],
) -> None:
    title_tag = book.get("title")
    if title_tag is not None:
        if title_tag.tag_id == TAG_String and is_translatable_natural_text(
            title_tag.value, source_lang, target_lang, strict_identifier_filter=False
        ):
            def _apply_str(new_val: str, t: NBTTag = title_tag) -> bool:
                t.value = new_val
                return True

            slots.append(TextSlot("book", f"{hint} title", str(title_tag.value), _apply_str))
        elif title_tag.tag_id == TAG_Compound:
            for sub_key in ("raw", "filtered"):
                sub = title_tag.value.get(sub_key)
                if sub is not None and sub.tag_id == TAG_String and is_translatable_natural_text(
                    sub.value, source_lang, target_lang, strict_identifier_filter=False
                ):
                    def _apply_sub(new_val: str, t: NBTTag = sub) -> bool:
                        t.value = new_val
                        return True

                    slots.append(TextSlot("book", f"{hint} title.{sub_key}", str(sub.value), _apply_sub))

    pages_tag = compound_get(book, "pages", TAG_List)
    if pages_tag is not None:
        for idx, page in enumerate(pages_tag.value.items):
            if page.tag_id == TAG_Compound and ("raw" in page.value or "filtered" in page.value):
                for sub_key in ("raw", "filtered"):
                    sub = page.value.get(sub_key)
                    if sub is not None:
                        collect_nbt_component_slots(
                            sub,
                            category="book",
                            location_hint=f"{hint} pages[{idx}].{sub_key}",
                            era=era,
                            source_lang=source_lang,
                            target_lang=target_lang,
                            slots=slots,
                            strict_identifier_filter=False,
                        )
            else:
                collect_nbt_component_slots(
                    page,
                    category="book",
                    location_hint=f"{hint} pages[{idx}]",
                    era=era,
                    source_lang=source_lang,
                    target_lang=target_lang,
                    slots=slots,
                    strict_identifier_filter=False,
                )


def extract_dat_nbt_slots(
    root: NBTTag,
    *,
    rel_path: str,
    era: Era,
    source_lang: str,
    target_lang: str,
    slots: list[TextSlot],
) -> None:
    if root.tag_id != TAG_Compound:
        return
    comp = root.value
    lowered = rel_path.replace("\\", "/").lower()
    name = lowered.rsplit("/", 1)[-1]

    if name == "level.dat":
        data_tag = compound_get(comp, "Data", TAG_Compound)
        data = data_tag.value if data_tag is not None else comp
        boss_events = compound_get(data, "CustomBossEvents", TAG_Compound)
        if boss_events is not None:
            for boss_id, boss_tag in boss_events.value.items():
                if boss_tag.tag_id == TAG_Compound:
                    name_tag = boss_tag.value.get("Name")
                    if name_tag is not None:
                        collect_nbt_component_slots(
                            name_tag,
                            category="scoreboard_bossbar",
                            location_hint=f"{rel_path} BossBar:{boss_id}",
                            era=era,
                            source_lang=source_lang,
                            target_lang=target_lang,
                            slots=slots,
                            strict_identifier_filter=False,
                        )
        player_tag = compound_get(data, "Player", TAG_Compound)
        if player_tag is not None:
            _extract_entity(player_tag.value, f"{rel_path} Player", era, source_lang, target_lang, slots)
        return

    if lowered.startswith(("playerdata/", "players/data/")):
        _extract_entity(comp, rel_path, era, source_lang, target_lang, slots)
        return

    if name == "scoreboard.dat":
        data_tag = compound_get(comp, "data", TAG_Compound)
        data = data_tag.value if data_tag is not None else comp
        objectives = compound_get(data, "Objectives", TAG_List)
        if objectives is not None:
            for obj in objectives.value.items:
                if obj.tag_id == TAG_Compound:
                    obj_name = string_value(obj.value, "Name")
                    disp = obj.value.get("DisplayName")
                    if disp is not None:
                        collect_nbt_component_slots(
                            disp,
                            category="scoreboard_bossbar",
                            location_hint=f"{rel_path} Objective:{obj_name}",
                            era=era,
                            source_lang=source_lang,
                            target_lang=target_lang,
                            slots=slots,
                            strict_identifier_filter=False,
                        )
        teams = compound_get(data, "Teams", TAG_List)
        if teams is not None:
            for team in teams.value.items:
                if team.tag_id == TAG_Compound:
                    team_name = string_value(team.value, "Name")
                    for key in ("DisplayName", "MemberNamePrefix", "MemberNameSuffix"):
                        t_tag = team.value.get(key)
                        if t_tag is not None:
                            collect_nbt_component_slots(
                                t_tag,
                                category="scoreboard_bossbar",
                                location_hint=f"{rel_path} Team:{team_name}.{key}",
                                era=era,
                                source_lang=source_lang,
                                target_lang=target_lang,
                                slots=slots,
                                strict_identifier_filter=False,
                            )
        return

    if name == "custom_boss_events.dat":
        data_tag = compound_get(comp, "data", TAG_Compound)
        data = data_tag.value if data_tag is not None else comp
        for boss_id, boss_tag in data.items():
            if boss_tag.tag_id == TAG_Compound:
                name_tag = boss_tag.value.get("Name")
                if name_tag is not None:
                    collect_nbt_component_slots(
                        name_tag,
                        category="scoreboard_bossbar",
                        location_hint=f"{rel_path} BossBar:{boss_id}",
                        era=era,
                        source_lang=source_lang,
                        target_lang=target_lang,
                        slots=slots,
                        strict_identifier_filter=False,
                    )
        return

    if "command_storage" in name:
        data_tag = compound_get(comp, "data", TAG_Compound)
        contents = compound_get(data_tag.value, "contents", TAG_Compound) if data_tag is not None else None
        if contents is not None:
            _walk_command_storage(contents, rel_path, "", era, source_lang, target_lang, slots)


def _walk_command_storage(
    tag: NBTTag,
    rel_path: str,
    parent_key: str,
    era: Era,
    source_lang: str,
    target_lang: str,
    slots: list[TextSlot],
) -> None:
    if tag.tag_id == TAG_Compound:
        if is_structured_component_nbt(tag):
            collect_nbt_component_slots(
                tag,
                category="command",
                location_hint=f"{rel_path} {parent_key or 'storage'}",
                era=era,
                source_lang=source_lang,
                target_lang=target_lang,
                slots=slots,
                strict_identifier_filter=False,
            )
            return
        for key, child in tag.value.items():
            _walk_command_storage(child, rel_path, key, era, source_lang, target_lang, slots)
        return

    if tag.tag_id == TAG_List:
        nbt_list: NBTList = tag.value
        for item in nbt_list.items:
            _walk_command_storage(item, rel_path, parent_key, era, source_lang, target_lang, slots)
        return

    if tag.tag_id == TAG_String:
        val = str(tag.value)
        stripped = val.strip()
        if stripped.startswith("{"):
            try:
                parsed = json.loads(val)
            except json.JSONDecodeError:
                parsed = None
            if is_structured_component_dict(parsed):
                collect_nbt_component_slots(
                    tag,
                    category="command",
                    location_hint=f"{rel_path} {parent_key}",
                    era=era,
                    source_lang=source_lang,
                    target_lang=target_lang,
                    slots=slots,
                    strict_identifier_filter=False,
                )
                return

        if parent_key.lower() in _COMMAND_STORAGE_TEXT_KEYS and " " in stripped:
            if is_translatable_natural_text(val, source_lang, target_lang, strict_identifier_filter=True):
                def _apply_str(new_val: str, t: NBTTag = tag) -> bool:
                    t.value = new_val
                    return True

                slots.append(TextSlot("command", f"{rel_path} {parent_key}", val, _apply_str))
