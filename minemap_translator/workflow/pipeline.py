from __future__ import annotations

import gzip
import json
import os
import shutil
import threading
import time
import zipfile
from pathlib import Path
from typing import Any, Callable

from ..binary.fast_nbt import TAG_Compound, TAG_String, compound_get, read_nbt, write_nbt
from ..binary.region import RegionError, RegionFile
from ..config import DEFAULT_CACHE_PATH, LanguageInfo, get_language_info
from ..models import (
    DirtyFileRecord,
    Era,
    ExportSummary,
    TextSlot,
    TranslationUnit,
    WorldInfo,
    WorldScanReport,
)
from ..parsers.datapack_resource import (
    classify_datapack_entry,
    extract_datapack_json_slots,
    extract_mcfunction_slots,
    extract_resource_lang_slots,
    select_resource_lang_entries,
    target_lang_entry_path,
)
from ..parsers.nbt_extractor import extract_chunk_nbt_slots, extract_dat_nbt_slots
from ..translators.coordinator import TranslationCoordinator
from ..version_detect import detect_world_version


def default_output_dir(world_dir: Path, target_lang_info: LanguageInfo) -> Path:
    return world_dir.parent / f"{world_dir.name} [{target_lang_info.short_label}]"


def _is_ignored_rel_path(parts: tuple[str, ...]) -> bool:
    lowered = [p.lower() for p in parts]
    return any(p in ("poi", ".git", "__pycache__") for p in lowered)


def _discover_world_files(world_dir: Path) -> dict[str, list[Path]]:
    mca_files: list[Path] = []
    dat_files: list[Path] = []
    loose_text_files: list[Path] = []
    datapack_zips: list[Path] = []
    resource_packs: list[Path] = []

    for p in sorted(world_dir.rglob("*.mca")):
        if not p.is_file() or not p.name.startswith("r."):
            continue
        if p.stat().st_size == 0:
            continue
        rel = p.relative_to(world_dir)
        if _is_ignored_rel_path(rel.parts):
            continue
        mca_files.append(p)

    level_dat = world_dir / "level.dat"
    if level_dat.is_file():
        dat_files.append(level_dat)

    for p in sorted(world_dir.rglob("*.dat")):
        if not p.is_file():
            continue
        rel = p.relative_to(world_dir)
        rel_posix = rel.as_posix().lower()
        name = p.name.lower()
        if rel_posix == "level.dat":
            continue
        if rel_posix.startswith(("playerdata/", "players/data/")):
            dat_files.append(p)
        elif name in ("scoreboard.dat", "custom_boss_events.dat") or "command_storage" in name:
            dat_files.append(p)

    dp_root = world_dir / "datapacks"
    if dp_root.is_dir():
        for entry in sorted(dp_root.iterdir()):
            if entry.is_dir():
                for sub in sorted(entry.rglob("*")):
                    if sub.is_file() and classify_datapack_entry(sub.relative_to(entry).as_posix()):
                        loose_text_files.append(sub)
            elif entry.is_file() and entry.suffix.lower() == ".zip":
                datapack_zips.append(entry)

    data_root = world_dir / "data"
    if data_root.is_dir():
        for sub_name in ("functions", "function", "advancements", "advancement"):
            sub_dir = data_root / sub_name
            if sub_dir.is_dir():
                for f in sorted(sub_dir.rglob("*")):
                    if f.is_file() and classify_datapack_entry(f.relative_to(world_dir).as_posix()):
                        loose_text_files.append(f)

    world_res = world_dir / "resources.zip"
    if world_res.is_file():
        resource_packs.append(world_res)
    rp_dir = world_dir / "resourcepacks"
    if rp_dir.is_dir():
        for entry in sorted(rp_dir.iterdir()):
            if entry.is_file() and entry.suffix.lower() == ".zip":
                resource_packs.append(entry)
            elif entry.is_dir() and (entry / "assets").is_dir():
                resource_packs.append(entry)

    return {
        "mca": mca_files,
        "dat": dat_files,
        "text": loose_text_files,
        "datapack_zip": datapack_zips,
        "resourcepack": resource_packs,
    }


def _read_dat(path: Path) -> tuple[str, Any, bool]:
    raw = path.read_bytes()
    compressed = len(raw) >= 2 and raw[0] == 0x1F and raw[1] == 0x8B
    payload = gzip.decompress(raw) if compressed else raw
    root_name, root_tag = read_nbt(payload, skip_compound_keys=None)
    return root_name, root_tag, compressed


def _write_dat(path: Path, root_name: str, root_tag: Any, compressed: bool) -> None:
    payload = write_nbt(root_name, root_tag)
    out = gzip.compress(payload) if compressed else payload
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(out)
    os.replace(tmp, path)


def _datapack_rel_for_loose_file(world_dir: Path, path: Path) -> str:
    rel = path.relative_to(world_dir).as_posix()
    parts = rel.split("/")
    if len(parts) >= 3 and parts[0].lower() == "datapacks":
        return "/".join(parts[2:])
    return rel


def _parse_pack_format(mcmeta_bytes: bytes | None) -> int | None:
    if not mcmeta_bytes:
        return None
    try:
        data = json.loads(mcmeta_bytes.decode("utf-8-sig"))
        pf = data.get("pack", {}).get("pack_format")
        return int(pf) if isinstance(pf, int) else None
    except Exception:
        return None


def _copy_world_with_progress(
    src_dir: Path,
    out_dir: Path,
    *,
    progress_cb: Callable[[str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> None:
    ignored_names = {"session.lock"}
    ignored_suffixes = (".tmp", ".bak")
    all_files: list[Path] = []
    for root, dirs, files in os.walk(src_dir):
        if cancel_event and cancel_event.is_set():
            raise InterruptedError("用户已取消导出")
        dirs[:] = [d for d in dirs if not d.endswith(ignored_suffixes)]
        root_p = Path(root)
        for fname in files:
            low = fname.lower()
            if low in ignored_names or low.endswith(ignored_suffixes):
                continue
            all_files.append(root_p / fname)

    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    total = max(1, len(all_files))
    try:
        for idx, src_file in enumerate(all_files, start=1):
            if cancel_event and cancel_event.is_set():
                raise InterruptedError("用户已取消导出")
            rel = src_file.relative_to(src_dir)
            dst_file = out_dir / rel
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_file, dst_file)
            if progress_cb and (idx == 1 or idx == total or idx % 20 == 0):
                progress_cb(f"正在复制存档副本 ({idx}/{total})…")
    except InterruptedError:
        shutil.rmtree(out_dir, ignore_errors=True)
        raise


def scan_world(
    world_dir: Path,
    *,
    source_lang: str = "en",
    target_lang: str = "zh-CN",
    progress_cb: Callable[[str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> WorldScanReport:
    t0 = time.perf_counter()
    world_dir = Path(world_dir).resolve()
    world_info: WorldInfo = detect_world_version(world_dir)
    era = world_info.era

    discovered = _discover_world_files(world_dir)
    total_files = sum(len(v) for v in discovered.values())

    units: list[TranslationUnit] = []
    unit_by_text: dict[str, TranslationUnit] = {}
    dirty_files: list[DirtyFileRecord] = []
    category_counts: dict[str, int] = {}
    total_occurrences = 0

    def _record_slots(slots: list[TextSlot]) -> int:
        nonlocal total_occurrences
        for slot in slots:
            total_occurrences += 1
            category_counts[slot.category] = category_counts.get(slot.category, 0) + 1
            existing = unit_by_text.get(slot.source_text)
            if existing is None:
                unit = TranslationUnit(
                    unit_id=f"u{len(units) + 1}",
                    source_text=slot.source_text,
                    category=slot.category,
                    count=1,
                    samples=[slot.location_hint],
                )
                units.append(unit)
                unit_by_text[slot.source_text] = unit
            else:
                existing.count += 1
                if len(existing.samples) < 3 and slot.location_hint not in existing.samples:
                    existing.samples.append(slot.location_hint)
        return len(slots)

    for mca_path in discovered["mca"]:
        if cancel_event and cancel_event.is_set():
            raise InterruptedError("用户已取消扫描")
        rel_path = mca_path.relative_to(world_dir).as_posix()
        if progress_cb:
            progress_cb(f"扫描区块: {rel_path}")
        try:
            rf = RegionFile(mca_path)
        except (RegionError, OSError):
            continue
        dirty_chunks: set[int] = set()
        file_occ = 0
        for chunk in rf.iter_present_chunks():
            if cancel_event and cancel_event.is_set():
                raise InterruptedError("用户已取消扫描")
            if not rf.ensure_parsed(chunk, fast_skip_terrain=True):
                continue
            if chunk.root_tag is None:
                continue
            chunk_slots: list[TextSlot] = []
            extract_chunk_nbt_slots(
                chunk.root_tag,
                file_label=rel_path,
                era=era,
                source_lang=source_lang,
                target_lang=target_lang,
                slots=chunk_slots,
            )
            if chunk_slots:
                dirty_chunks.add(chunk.index)
                file_occ += _record_slots(chunk_slots)
        if dirty_chunks:
            dirty_files.append(
                DirtyFileRecord(
                    file_type="mca",
                    rel_path=rel_path,
                    dirty_chunk_indices=dirty_chunks,
                    occurrences=file_occ,
                )
            )

    for dat_path in discovered["dat"]:
        if cancel_event and cancel_event.is_set():
            raise InterruptedError("用户已取消扫描")
        rel_path = dat_path.relative_to(world_dir).as_posix()
        if progress_cb:
            progress_cb(f"扫描数据文件: {rel_path}")
        try:
            _, root_tag, _ = _read_dat(dat_path)
        except Exception:
            continue
        slots: list[TextSlot] = []
        extract_dat_nbt_slots(
            root_tag,
            rel_path=rel_path,
            era=era,
            source_lang=source_lang,
            target_lang=target_lang,
            slots=slots,
        )
        if slots:
            _record_slots(slots)
            dirty_files.append(DirtyFileRecord(file_type="dat", rel_path=rel_path, occurrences=len(slots)))

    for text_path in discovered["text"]:
        if cancel_event and cancel_event.is_set():
            raise InterruptedError("用户已取消扫描")
        rel_path = text_path.relative_to(world_dir).as_posix()
        dp_rel = _datapack_rel_for_loose_file(world_dir, text_path)
        kind = classify_datapack_entry(dp_rel)
        if not kind:
            continue
        try:
            content = text_path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError):
            continue
        slots = []
        if kind == "function":
            extract_mcfunction_slots(
                content, rel_path=rel_path, source_lang=source_lang, target_lang=target_lang, slots=slots
            )
        elif kind in ("advancement", "dialog", "loot_table"):
            extract_datapack_json_slots(
                content, kind=kind, rel_path=rel_path, source_lang=source_lang, target_lang=target_lang, slots=slots
            )
        if slots:
            _record_slots(slots)
            dirty_files.append(DirtyFileRecord(file_type="text", rel_path=rel_path, occurrences=len(slots)))

    for dp_zip in discovered["datapack_zip"]:
        if cancel_event and cancel_event.is_set():
            raise InterruptedError("用户已取消扫描")
        rel_path = dp_zip.relative_to(world_dir).as_posix()
        if progress_cb:
            progress_cb(f"扫描数据包压缩包: {rel_path}")
        zip_occ = 0
        try:
            with zipfile.ZipFile(dp_zip, "r") as zf:
                for info in zf.infolist():
                    kind = classify_datapack_entry(info.filename)
                    if not kind:
                        continue
                    try:
                        content = zf.read(info).decode("utf-8-sig")
                    except UnicodeDecodeError:
                        continue
                    slots = []
                    entry_label = f"{rel_path}!{info.filename}"
                    if kind == "function":
                        extract_mcfunction_slots(
                            content, rel_path=entry_label, source_lang=source_lang, target_lang=target_lang, slots=slots
                        )
                    elif kind in ("advancement", "dialog", "loot_table"):
                        extract_datapack_json_slots(
                            content,
                            kind=kind,
                            rel_path=entry_label,
                            source_lang=source_lang,
                            target_lang=target_lang,
                            slots=slots,
                        )
                    if slots:
                        zip_occ += _record_slots(slots)
        except zipfile.BadZipFile:
            continue
        if zip_occ:
            dirty_files.append(DirtyFileRecord(file_type="datapack_zip", rel_path=rel_path, occurrences=zip_occ))

    for rp_path in discovered["resourcepack"]:
        if cancel_event and cancel_event.is_set():
            raise InterruptedError("用户已取消扫描")
        rel_path = rp_path.relative_to(world_dir).as_posix()
        if progress_cb:
            progress_cb(f"扫描资源包: {rel_path}")
        rp_occ = 0
        if rp_path.is_dir():
            all_files = [
                p.relative_to(rp_path).as_posix()
                for p in sorted(rp_path.rglob("*"))
                if p.is_file()
            ]
            selected = select_resource_lang_entries(all_files, source_lang=source_lang, target_lang=target_lang)
            for entry_name, _, _, ext in selected:
                try:
                    content = (rp_path / entry_name).read_text(encoding="utf-8-sig")
                except (OSError, UnicodeDecodeError):
                    continue
                slots = []
                extract_resource_lang_slots(
                    content,
                    ext=ext,
                    rel_path=f"{rel_path}/{entry_name}",
                    source_lang=source_lang,
                    target_lang=target_lang,
                    slots=slots,
                )
                if slots:
                    rp_occ += _record_slots(slots)
        else:
            try:
                with zipfile.ZipFile(rp_path, "r") as zf:
                    names = [info.filename for info in zf.infolist() if not info.is_dir()]
                    selected = select_resource_lang_entries(names, source_lang=source_lang, target_lang=target_lang)
                    for entry_name, _, _, ext in selected:
                        try:
                            content = zf.read(entry_name).decode("utf-8-sig")
                        except (KeyError, UnicodeDecodeError):
                            continue
                        slots = []
                        extract_resource_lang_slots(
                            content,
                            ext=ext,
                            rel_path=f"{rel_path}!{entry_name}",
                            source_lang=source_lang,
                            target_lang=target_lang,
                            slots=slots,
                        )
                        if slots:
                            rp_occ += _record_slots(slots)
            except zipfile.BadZipFile:
                continue
        if rp_occ:
            dirty_files.append(DirtyFileRecord(file_type="resourcepack", rel_path=rel_path, occurrences=rp_occ))

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return WorldScanReport(
        world_info=world_info,
        source_lang=source_lang,
        target_lang=target_lang,
        units=units,
        unit_by_text=unit_by_text,
        dirty_files=dirty_files,
        category_counts=category_counts,
        total_occurrences=total_occurrences,
        scanned_files=total_files,
        elapsed_ms=elapsed_ms,
    )


def _apply_slots(slots: list[TextSlot], unit_by_text: dict[str, TranslationUnit]) -> int:
    changed = 0
    for slot in slots:
        unit = unit_by_text.get(slot.source_text)
        if unit is None or not unit.enabled:
            continue
        dst = unit.translated_text
        if dst is None or dst == slot.source_text:
            continue
        if slot.apply_fn is not None and slot.apply_fn(dst):
            changed += 1
    return changed


def export_translated_world(
    report_or_world_dir: WorldScanReport | Path,
    *,
    output_dir: Path,
    config: dict[str, Any],
    unit_overrides: dict[str, dict[str, Any]] | None = None,
    cache_path: Path = DEFAULT_CACHE_PATH,
    progress_cb: Callable[[int, int, int, str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> ExportSummary:
    t0 = time.perf_counter()

    if isinstance(report_or_world_dir, WorldScanReport):
        report = report_or_world_dir
    else:
        report = scan_world(
            Path(report_or_world_dir),
            source_lang=str(config.get("source_lang", "en")),
            target_lang=str(config.get("target_lang", "zh-CN")),
        )

    src_dir = report.world_info.path.resolve()
    out_dir = Path(output_dir).resolve()
    if out_dir == src_dir or out_dir.is_relative_to(src_dir) or src_dir.is_relative_to(out_dir):
        raise ValueError("安全拦截：输出目录不能与原存档目录相同或互相包含！")

    if unit_overrides:
        for unit in report.units:
            ov = unit_overrides.get(unit.unit_id)
            if not ov:
                continue
            if "enabled" in ov:
                unit.enabled = bool(ov["enabled"])
            if "manual_translation" in ov:
                unit.manual_translation = ov["manual_translation"]

    coordinator = TranslationCoordinator(config, cache_path=cache_path)
    try:
        translated_units, cache_hits = coordinator.translate_units(
            report.units,
            progress_cb=progress_cb,
            cancel_event=cancel_event,
        )
    finally:
        coordinator.close()

    if cancel_event and cancel_event.is_set():
        raise InterruptedError("用户已取消导出")

    _copy_world_with_progress(
        src_dir,
        out_dir,
        progress_cb=(
            (lambda m: progress_cb(len(report.units), len(report.units), cache_hits, m))
            if progress_cb
            else None
        ),
        cancel_event=cancel_event,
    )

    era = report.world_info.era
    source_lang = report.source_lang
    target_lang = report.target_lang
    export_cfg = config.get("export", {})
    override_src_lang = bool(export_cfg.get("also_override_source_lang_file", True))
    suffix_level_name = bool(export_cfg.get("suffix_level_name", True))

    modified_files = 0
    written_occurrences = 0
    warnings: list[str] = []

    total_dirty = max(1, len(report.dirty_files))
    for idx, rec in enumerate(report.dirty_files, start=1):
        if cancel_event and cancel_event.is_set():
            raise InterruptedError("用户已取消导出")
        out_file = out_dir / rec.rel_path
        if not out_file.exists():
            continue
        if progress_cb and (idx == 1 or idx == total_dirty or idx % 5 == 0):
            progress_cb(len(report.units), len(report.units), cache_hits, f"写入地图文件 ({idx}/{total_dirty}): {rec.rel_path}")

        if rec.file_type == "mca":
            try:
                rf = RegionFile(out_file)
                any_chunk_changed = False
                for chunk_idx in rec.dirty_chunk_indices:
                    chunk = rf.chunks[chunk_idx]
                    if chunk is None or not rf.ensure_parsed(chunk, fast_skip_terrain=True) or chunk.root_tag is None:
                        continue
                    slots: list[TextSlot] = []
                    extract_chunk_nbt_slots(
                        chunk.root_tag,
                        file_label=rec.rel_path,
                        era=era,
                        source_lang=source_lang,
                        target_lang=target_lang,
                        slots=slots,
                    )
                    applied = _apply_slots(slots, report.unit_by_text)
                    if applied:
                        chunk.changed = True
                        any_chunk_changed = True
                        written_occurrences += applied
                if any_chunk_changed:
                    rf.save()
                    modified_files += 1
            except Exception as exc:
                warnings.append(f"写入 {rec.rel_path} 失败: {exc}")

        elif rec.file_type == "dat":
            try:
                root_name, root_tag, compressed = _read_dat(out_file)
                slots = []
                extract_dat_nbt_slots(
                    root_tag,
                    rel_path=rec.rel_path,
                    era=era,
                    source_lang=source_lang,
                    target_lang=target_lang,
                    slots=slots,
                )
                applied = _apply_slots(slots, report.unit_by_text)
                if applied:
                    _write_dat(out_file, root_name, root_tag, compressed)
                    modified_files += 1
                    written_occurrences += applied
            except Exception as exc:
                warnings.append(f"写入 {rec.rel_path} 失败: {exc}")

        elif rec.file_type == "text":
            try:
                content = out_file.read_text(encoding="utf-8-sig")
                dp_rel = _datapack_rel_for_loose_file(out_dir, out_file)
                kind = classify_datapack_entry(dp_rel)
                slots = []
                render = None
                if kind == "function":
                    render = extract_mcfunction_slots(
                        content, rel_path=rec.rel_path, source_lang=source_lang, target_lang=target_lang, slots=slots
                    )
                elif kind in ("advancement", "dialog", "loot_table"):
                    render = extract_datapack_json_slots(
                        content,
                        kind=kind,
                        rel_path=rec.rel_path,
                        source_lang=source_lang,
                        target_lang=target_lang,
                        slots=slots,
                    )
                if render is not None:
                    applied = _apply_slots(slots, report.unit_by_text)
                    if applied:
                        out_file.write_text(render(), encoding="utf-8")
                        modified_files += 1
                        written_occurrences += applied
            except Exception as exc:
                warnings.append(f"写入 {rec.rel_path} 失败: {exc}")

        elif rec.file_type == "datapack_zip":
            try:
                replacements: dict[str, bytes] = {}
                with zipfile.ZipFile(out_file, "r") as zf:
                    for info in zf.infolist():
                        kind = classify_datapack_entry(info.filename)
                        if not kind:
                            continue
                        try:
                            content = zf.read(info).decode("utf-8-sig")
                        except UnicodeDecodeError:
                            continue
                        slots = []
                        entry_label = f"{rec.rel_path}!{info.filename}"
                        render = None
                        if kind == "function":
                            render = extract_mcfunction_slots(
                                content, rel_path=entry_label, source_lang=source_lang, target_lang=target_lang, slots=slots
                            )
                        elif kind in ("advancement", "dialog", "loot_table"):
                            render = extract_datapack_json_slots(
                                content,
                                kind=kind,
                                rel_path=entry_label,
                                source_lang=source_lang,
                                target_lang=target_lang,
                                slots=slots,
                            )
                        if render is not None:
                            applied = _apply_slots(slots, report.unit_by_text)
                            if applied:
                                replacements[info.filename] = render().encode("utf-8")
                                written_occurrences += applied
                if replacements:
                    _rewrite_zip_entries(out_file, replacements)
                    modified_files += 1
            except Exception as exc:
                warnings.append(f"写入 {rec.rel_path} 失败: {exc}")

        elif rec.file_type == "resourcepack":
            try:
                if out_file.is_dir():
                    mcmeta = out_file / "pack.mcmeta"
                    pack_fmt = _parse_pack_format(mcmeta.read_bytes() if mcmeta.is_file() else None)
                    all_files = [p.relative_to(out_file).as_posix() for p in sorted(out_file.rglob("*")) if p.is_file()]
                    selected = select_resource_lang_entries(all_files, source_lang=source_lang, target_lang=target_lang)
                    rp_changed = False
                    for entry_name, ns, _, ext in selected:
                        content = (out_file / entry_name).read_text(encoding="utf-8-sig")
                        slots = []
                        render = extract_resource_lang_slots(
                            content,
                            ext=ext,
                            rel_path=f"{rec.rel_path}/{entry_name}",
                            source_lang=source_lang,
                            target_lang=target_lang,
                            slots=slots,
                        )
                        if render is not None:
                            applied = _apply_slots(slots, report.unit_by_text)
                            if applied:
                                rendered = render()
                                tgt_rel = target_lang_entry_path(ns, ext, target_lang, pack_format=pack_fmt)
                                tgt_path = out_file / tgt_rel
                                tgt_path.parent.mkdir(parents=True, exist_ok=True)
                                tgt_path.write_text(rendered, encoding="utf-8")
                                if override_src_lang:
                                    (out_file / entry_name).write_text(rendered, encoding="utf-8")
                                written_occurrences += applied
                                rp_changed = True
                    if rp_changed:
                        modified_files += 1
                else:
                    replacements = {}
                    with zipfile.ZipFile(out_file, "r") as zf:
                        names = [info.filename for info in zf.infolist() if not info.is_dir()]
                        mcmeta_bytes = zf.read("pack.mcmeta") if "pack.mcmeta" in names else None
                        pack_fmt = _parse_pack_format(mcmeta_bytes)
                        selected = select_resource_lang_entries(names, source_lang=source_lang, target_lang=target_lang)
                        for entry_name, ns, _, ext in selected:
                            content = zf.read(entry_name).decode("utf-8-sig")
                            slots = []
                            render = extract_resource_lang_slots(
                                content,
                                ext=ext,
                                rel_path=f"{rec.rel_path}!{entry_name}",
                                source_lang=source_lang,
                                target_lang=target_lang,
                                slots=slots,
                            )
                            if render is not None:
                                applied = _apply_slots(slots, report.unit_by_text)
                                if applied:
                                    rendered_bytes = render().encode("utf-8")
                                    tgt_rel = target_lang_entry_path(ns, ext, target_lang, pack_format=pack_fmt)
                                    replacements[tgt_rel] = rendered_bytes
                                    if override_src_lang:
                                        replacements[entry_name] = rendered_bytes
                                    written_occurrences += applied
                    if replacements:
                        _rewrite_zip_entries(out_file, replacements)
                        modified_files += 1
            except Exception as exc:
                warnings.append(f"写入 {rec.rel_path} 失败: {exc}")

    if suffix_level_name:
        out_level = out_dir / "level.dat"
        if out_level.is_file():
            try:
                rn, rt, compressed = _read_dat(out_level)
                data_tag = compound_get(rt.value, "Data", TAG_Compound)
                data = data_tag.value if data_tag is not None else rt.value
                lvl_name_tag = compound_get(data, "LevelName", TAG_String)
                lang_short = get_language_info(target_lang).short_label
                if lvl_name_tag is not None:
                    orig_name = str(lvl_name_tag.value)
                    tag_suffix = f" [{lang_short}]"
                    if not orig_name.endswith(tag_suffix):
                        lvl_name_tag.value = orig_name + tag_suffix
                        _write_dat(out_level, rn, rt, compressed)
                        old_level = out_dir / "level.dat_old"
                        if old_level.is_file():
                            shutil.copy2(out_level, old_level)
            except Exception as exc:
                warnings.append(f"更新 level.dat 地图名称失败: {exc}")

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    if progress_cb:
        progress_cb(len(report.units), len(report.units), cache_hits, "导出完成！")
    return ExportSummary(
        output_dir=out_dir,
        translated_units=translated_units,
        reused_cache_units=cache_hits,
        modified_files=modified_files,
        written_occurrences=written_occurrences,
        elapsed_ms=elapsed_ms,
        warnings=warnings,
    )


def _rewrite_zip_entries(zip_path: Path, replacements: dict[str, bytes]) -> None:
    norm_replacements = {k.replace("\\", "/"): v for k, v in replacements.items()}
    tmp_path = zip_path.with_name(zip_path.name + ".tmp")
    written_keys: set[str] = set()
    with zipfile.ZipFile(zip_path, "r") as src_zip, zipfile.ZipFile(tmp_path, "w") as dst_zip:
        for info in src_zip.infolist():
            norm = info.filename.replace("\\", "/")
            if norm in norm_replacements:
                data = norm_replacements[norm]
                written_keys.add(norm)
            else:
                data = src_zip.read(info)
            new_info = zipfile.ZipInfo(info.filename, info.date_time)
            new_info.comment = info.comment
            new_info.extra = info.extra
            new_info.internal_attr = info.internal_attr
            new_info.external_attr = info.external_attr
            new_info.create_system = info.create_system
            new_info.compress_type = info.compress_type
            dst_zip.writestr(new_info, data)
        for key, data in norm_replacements.items():
            if key not in written_keys:
                dst_zip.writestr(key, data, compress_type=zipfile.ZIP_DEFLATED)
    os.replace(tmp_path, zip_path)
