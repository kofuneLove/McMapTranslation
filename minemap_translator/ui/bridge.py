from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import threading
import webbrowser
from dataclasses import asdict
from pathlib import Path
from typing import Any

from ..config import (
    APP_DIR,
    BUNDLE_DIR,
    DEFAULT_CACHE_PATH,
    DEFAULT_CONFIG_PATH,
    IS_FROZEN,
    LANGUAGES,
    PROVIDER_PRESETS,
    get_language_info,
    load_config,
    save_config,
)
from ..models import CATEGORY_LABELS, WorldScanReport
from ..translators.cache import TranslationCache
from ..translators.glossary import BUILTIN_MC_GLOSSARY_EN_ZH
from ..translators.google_engine import GoogleTranslateEngine
from ..translators.llm_engine import LLMTranslateEngine
from ..version_detect import detect_world_version
from ..workflow.pipeline import default_output_dir, export_translated_world, scan_world


def discover_background_images(root_dir: Path | None = None) -> list[Path]:
    exts = {".webp", ".png", ".jpg", ".jpeg"}
    found: list[Path] = []
    seen_names: set[str] = set()
    if root_dir is not None:
        search_dirs = [
            root_dir / "assets" / "backgrounds",
            root_dir / "backgrounds",
            root_dir,
        ]
    elif IS_FROZEN:
        search_dirs = [
            APP_DIR / "assets" / "backgrounds",
            APP_DIR / "backgrounds",
            BUNDLE_DIR / "assets" / "backgrounds",
        ]
    else:
        search_dirs = [
            APP_DIR / "assets" / "backgrounds",
            APP_DIR / "backgrounds",
            APP_DIR,
        ]
    for folder in search_dirs:
        if not folder.is_dir():
            continue
        for p in sorted(folder.iterdir()):
            if not p.is_file() or p.suffix.lower() not in exts:
                continue
            if p.stem.lower() in ("icon", "avatar") or p.name in seen_names:
                continue
            seen_names.add(p.name)
            found.append(p)
    return found


def _detect_local_saves(max_items: int = 8) -> list[dict[str, str]]:
    candidates: list[Path] = []
    appdata = os.environ.get("APPDATA")
    if appdata:
        candidates.append(Path(appdata) / ".minecraft" / "saves")

    for drive in ("D:", "C:", "E:"):
        pcl_versions = Path(drive + "\\MinecraftPCL\\work\\versions")
        if pcl_versions.is_dir():
            for ver_dir in sorted(pcl_versions.iterdir(), reverse=True):
                saves = ver_dir / "saves"
                if saves.is_dir():
                    candidates.append(saves)

    found: list[dict[str, str]] = []
    seen: set[str] = set()
    for saves_root in candidates:
        if not saves_root.is_dir():
            continue
        for entry in sorted(saves_root.iterdir()):
            if not entry.is_dir() or not (entry / "level.dat").is_file():
                continue
            resolved = str(entry.resolve())
            if resolved in seen:
                continue
            seen.add(resolved)
            ver_tag = saves_root.parent.name
            short_ver = ver_tag.split("-", 1)[0] if saves_root.parent.name != ".minecraft" else "MC"
            has_icon = (entry / "icon.png").is_file()
            found.append({
                "name": entry.name,
                "version": short_ver,
                "path": resolved,
                "has_icon": has_icon,
            })
            if len(found) >= max_items:
                return found
    return found


class AppBridge:

    def __init__(self, config_path: Path = DEFAULT_CONFIG_PATH, cache_path: Path = DEFAULT_CACHE_PATH):
        self.config_path = config_path
        self.cache_path = cache_path
        self._window: Any = None
        self._pinned = False
        self._revealed = False
        self._lock = threading.Lock()
        self._dialog_lock = threading.Lock()
        self._cancel_event = threading.Event()
        self._current_report: WorldScanReport | None = None
        self._task_state: dict[str, Any] = {
            "status": "idle",
            "done": 0,
            "total": 0,
            "cache_hits": 0,
            "message": "",
            "scan_summary": None,
            "export_summary": None,
            "error": "",
        }

    def attach_window(self, window: Any) -> None:
        self._window = window

    def reveal_window(self) -> dict[str, Any]:
        if self._revealed:
            return {"ok": True}
        self._revealed = True
        if self._window is not None:
            form = self._winforms_form()
            if form is not None:
                def _show() -> None:
                    if not getattr(form, "IsDisposed", False):
                        if getattr(form, "Opacity", 1.0) < 1.0:
                            form.Opacity = 1.0
                        if not form.Visible:
                            form.Show()
                        form.Activate()

                if self._winforms_begin_invoke(_show):
                    return {"ok": True}
            try:
                self._window.show()
            except Exception:
                pass
        return {"ok": True}

    def _winforms_form(self) -> Any:
        if sys.platform != "win32" or self._window is None:
            return None
        try:
            from webview.platforms.winforms import BrowserView  # type: ignore[import-not-found]

            return BrowserView.instances.get(self._window.uid)
        except Exception:
            return None

    def _winforms_begin_invoke(self, fn: Any) -> bool:
        form = self._winforms_form()
        if form is None:
            return False
        try:
            from System import Action  # type: ignore[import-not-found]

            if getattr(form, "IsDisposed", False):
                return True
            form.BeginInvoke(Action(fn))
            return True
        except Exception:
            return False

    def minimize_window(self) -> dict[str, Any]:
        if self._window is not None:
            form = self._winforms_form()
            if form is not None:
                import System.Windows.Forms as WinForms  # type: ignore[import-not-found]

                if self._winforms_begin_invoke(lambda: setattr(form, "WindowState", WinForms.FormWindowState.Minimized)):
                    return {"ok": True}
            try:
                self._window.minimize()
            except Exception:
                pass
        return {"ok": True}

    def close_window(self) -> dict[str, Any]:
        self._cancel_event.set()
        if self._window is not None:
            form = self._winforms_form()
            if form is not None and self._winforms_begin_invoke(lambda: form.Close()):
                return {"ok": True}
            threading.Timer(0.05, self._window.destroy).start()
        return {"ok": True}

    def toggle_pin(self) -> dict[str, Any]:
        self._pinned = not self._pinned
        pinned = self._pinned
        if self._window is not None:
            form = self._winforms_form()
            if form is not None and self._winforms_begin_invoke(lambda: setattr(form, "TopMost", pinned)):
                return {"ok": True, "pinned": self._pinned}
            try:
                self._window.on_top = pinned
            except Exception:
                pass
        return {"ok": True, "pinned": self._pinned}

    def get_initial_state(self) -> dict[str, Any]:
        cfg = load_config(self.config_path)
        cache = TranslationCache(self.cache_path)
        try:
            cache_count = cache.count()
        finally:
            cache.close()

        bg_files = discover_background_images()
        backgrounds = [f"/bg/{p.name}" for p in bg_files]

        return {
            "config": cfg,
            "languages": [asdict(lang) for lang in LANGUAGES],
            "provider_presets": PROVIDER_PRESETS,
            "category_labels": CATEGORY_LABELS,
            "builtin_glossary_count": len(BUILTIN_MC_GLOSSARY_EN_ZH),
            "cache_count": cache_count,
            "detected_saves": [],
            "backgrounds": backgrounds,
            "pinned": self._pinned,
            "task": self.get_task_status(),
        }

    def get_local_saves(self) -> dict[str, Any]:
        return {"ok": True, "detected_saves": _detect_local_saves()}

    def _open_folder_dialog(self, directory: str = "") -> str | None:
        if self._window is None:
            return None
        if not self._dialog_lock.acquire(blocking=False):
            return None
        try:
            init_dir = directory if (directory and Path(directory).is_dir()) else ""
            form = self._winforms_form()
            if form is not None:
                try:
                    from System import Action  # type: ignore[import-not-found]
                    from webview.platforms.winforms import OpenFolderDialog  # type: ignore[import-not-found]

                    holder: dict[str, Any] = {"result": None, "error": None}
                    start_dir = init_dir or os.environ.get("USERPROFILE") or os.environ.get("HOMEPATH") or ""

                    def _show_modal() -> None:
                        try:
                            holder["result"] = OpenFolderDialog.show(form, start_dir, False)
                        except Exception as exc:
                            holder["error"] = exc

                    form.Invoke(Action(_show_modal))
                    if holder["error"] is None:
                        res = holder["result"]
                        return str(res[0]) if res else None
                except Exception:
                    pass

            import webview

            result = self._window.create_file_dialog(
                webview.FOLDER_DIALOG,
                directory=init_dir,
                allow_multiple=False,
            )
            return str(result[0]) if result else None
        finally:
            self._dialog_lock.release()

    def browse_world_folder(self) -> dict[str, Any]:
        if self._window is None:
            return {"ok": False, "error": "仅桌面窗口模式支持文件夹选择框"}
        chosen = self._open_folder_dialog()
        if not chosen:
            return {"ok": False, "cancelled": True}
        return self.inspect_world(chosen)

    def browse_output_folder(self, current_path: str = "") -> dict[str, Any]:
        if self._window is None:
            return {"ok": False, "error": "仅桌面窗口模式支持文件夹选择框"}
        directory = str(Path(current_path).parent) if current_path else ""
        chosen = self._open_folder_dialog(directory=directory)
        if not chosen:
            return {"ok": False, "cancelled": True}
        return {"ok": True, "path": chosen}

    def inspect_world(self, world_path: str, target_lang: str | None = None) -> dict[str, Any]:
        try:
            p = Path(world_path).expanduser().resolve()
            info = detect_world_version(p)
            cfg = load_config(self.config_path)
            tgt = target_lang or cfg.get("target_lang", "zh-CN")
            out_dir = default_output_dir(p, get_language_info(tgt))

            recent: list[str] = [str(p)] + [x for x in cfg["ui"].get("recent_worlds", []) if x != str(p)]
            cfg["ui"]["recent_worlds"] = recent[:8]
            cfg["ui"]["last_world_dir"] = str(p)
            save_config(cfg, self.config_path)

            return {
                "ok": True,
                "world": {
                    "path": str(info.path),
                    "level_name": info.level_name,
                    "data_version": info.data_version,
                    "version_name": info.version_name,
                    "era": info.era.value,
                    "layout_26": info.layout_26,
                },
                "default_output_dir": str(out_dir),
            }
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def get_suggested_output_dir(self, world_path: str, target_lang: str) -> str:
        p = Path(world_path).expanduser().resolve()
        return str(default_output_dir(p, get_language_info(target_lang)))

    def get_task_status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "status": self._task_state["status"],
                "done": self._task_state["done"],
                "total": self._task_state["total"],
                "cache_hits": self._task_state["cache_hits"],
                "message": self._task_state["message"],
                "scan_summary": self._task_state["scan_summary"],
                "export_summary": self._task_state["export_summary"],
                "error": self._task_state["error"],
            }

    def _scan_summary_dict(self, report: WorldScanReport) -> dict[str, Any]:
        return {
            "unique_units": len(report.units),
            "total_occurrences": report.total_occurrences,
            "dirty_files": len(report.dirty_files),
            "scanned_files": report.scanned_files,
            "elapsed_ms": round(report.elapsed_ms, 1),
            "category_counts": dict(report.category_counts),
            "world": {
                "path": str(report.world_info.path),
                "level_name": report.world_info.level_name,
                "data_version": report.world_info.data_version,
                "version_name": report.world_info.version_name,
                "era": report.world_info.era.value,
                "layout_26": report.world_info.layout_26,
            },
        }

    def start_scan(self, world_path: str, source_lang: str, target_lang: str) -> dict[str, Any]:
        with self._lock:
            if self._task_state["status"] in ("scanning", "exporting"):
                return {"ok": False, "error": "当前已有任务正在运行"}
            self._cancel_event.clear()
            self._task_state.update({
                "status": "scanning",
                "done": 0,
                "total": 0,
                "cache_hits": 0,
                "message": "正在快速扫描地图文本…",
                "scan_summary": None,
                "export_summary": None,
                "error": "",
            })

        def _worker() -> None:
            try:
                report = scan_world(
                    Path(world_path),
                    source_lang=source_lang,
                    target_lang=target_lang,
                    progress_cb=lambda m: self._set_msg(m),
                    cancel_event=self._cancel_event,
                )
                summary = self._scan_summary_dict(report)
                with self._lock:
                    self._current_report = report
                    self._task_state.update({
                        "status": "scanned",
                        "done": len(report.units),
                        "total": len(report.units),
                        "message": f"扫描完成 · {len(report.units)} 条独特文本（共 {report.total_occurrences} 处），耗时 {summary['elapsed_ms']} ms",
                        "scan_summary": summary,
                    })
            except InterruptedError:
                with self._lock:
                    self._task_state.update({"status": "cancelled", "message": "已取消扫描"})
            except Exception as exc:
                with self._lock:
                    self._task_state.update({
                        "status": "error",
                        "error": str(exc),
                        "message": f"扫描失败：{exc}",
                    })

        threading.Thread(target=_worker, daemon=True).start()
        return {"ok": True}

    def _set_msg(self, msg: str) -> None:
        with self._lock:
            self._task_state["message"] = msg

    def query_preview_units(
        self,
        category: str = "all",
        search: str = "",
        page: int = 1,
        page_size: int = 25,
    ) -> dict[str, Any]:
        with self._lock:
            report = self._current_report
        if report is None:
            return {"ok": True, "total": 0, "page": 1, "page_size": page_size, "items": [], "category_counts": {}}

        kw = search.strip().lower()
        filtered = []
        for u in report.units:
            if category != "all" and u.category != category:
                continue
            if kw:
                hay = f"{u.source_text} {u.translated_text or ''} {u.manual_translation or ''} {' '.join(u.samples)}".lower()
                if kw not in hay:
                    continue
            filtered.append(u)

        total = len(filtered)
        page = max(1, int(page))
        page_size = max(10, min(100, int(page_size)))
        start = (page - 1) * page_size
        slice_items = filtered[start : start + page_size]
        return {
            "ok": True,
            "total": total,
            "page": page,
            "page_size": page_size,
            "category_counts": dict(report.category_counts),
            "items": [
                {
                    "index": start + i + 1,
                    "unit_id": u.unit_id,
                    "source_text": u.source_text,
                    "category": u.category,
                    "category_label": CATEGORY_LABELS.get(u.category, u.category),
                    "count": u.count,
                    "samples": u.samples,
                    "enabled": u.enabled,
                    "manual_translation": u.manual_translation or "",
                    "translated_text": u.translated_text or "",
                }
                for i, u in enumerate(slice_items)
            ],
        }

    def update_unit_override(
        self,
        unit_id: str,
        enabled: bool | None = None,
        manual_translation: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            report = self._current_report
            if report is None:
                return {"ok": False, "error": "没有扫描结果"}
            for u in report.units:
                if u.unit_id == unit_id:
                    if enabled is not None:
                        u.enabled = bool(enabled)
                    if manual_translation is not None:
                        u.manual_translation = manual_translation if manual_translation.strip() != "" else None
                    return {"ok": True}
        return {"ok": False, "error": "找不到条目"}

    def start_export(
        self,
        world_path: str,
        output_dir: str,
        config_patch: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            if self._task_state["status"] in ("scanning", "exporting"):
                return {"ok": False, "error": "当前已有任务正在运行"}
            self._cancel_event.clear()
            self._task_state.update({
                "status": "exporting",
                "done": 0,
                "total": 0,
                "cache_hits": 0,
                "message": "正在翻译并导出新地图副本…",
                "export_summary": None,
                "error": "",
            })

        cfg = load_config(self.config_path)
        if config_patch:
            for k, v in config_patch.items():
                if isinstance(v, dict) and isinstance(cfg.get(k), dict) and k != "glossary":
                    cfg[k].update(v)
                else:
                    cfg[k] = v
            save_config(cfg, self.config_path)

        source_lang = str(cfg.get("source_lang", "en"))
        target_lang = str(cfg.get("target_lang", "zh-CN"))

        def _worker() -> None:
            try:
                src_resolved = Path(world_path).expanduser().resolve()
                with self._lock:
                    existing = self._current_report
                use_existing = (
                    existing is not None
                    and existing.world_info.path == src_resolved
                    and existing.source_lang == source_lang
                    and existing.target_lang == target_lang
                )
                if not use_existing:
                    report = scan_world(
                        src_resolved,
                        source_lang=source_lang,
                        target_lang=target_lang,
                        progress_cb=lambda m: self._set_msg(m),
                        cancel_event=self._cancel_event,
                    )
                    with self._lock:
                        self._current_report = report
                        self._task_state["scan_summary"] = self._scan_summary_dict(report)
                else:
                    report = existing  # type: ignore[assignment]

                def _on_progress(done: int, total: int, cache_hits: int, msg: str) -> None:
                    with self._lock:
                        self._task_state.update({
                            "done": done,
                            "total": total,
                            "cache_hits": cache_hits,
                            "message": msg,
                        })

                auto_beside = bool(cfg.get("export", {}).get("auto_export_beside_source", True))
                suggested_dir = default_output_dir(src_resolved, get_language_info(target_lang))
                if auto_beside or output_dir:
                    out_path = Path(output_dir).expanduser().resolve() if output_dir else suggested_dir
                    summary = export_translated_world(
                        report,
                        output_dir=out_path,
                        config=cfg,
                        cache_path=self.cache_path,
                        progress_cb=_on_progress,
                        cancel_event=self._cancel_event,
                    )
                else:
                    stage_root = Path(tempfile.mkdtemp(prefix="minemap_export_"))
                    try:
                        staged_world = stage_root / suggested_dir.name
                        summary = export_translated_world(
                            report,
                            output_dir=staged_world,
                            config=cfg,
                            cache_path=self.cache_path,
                            progress_cb=_on_progress,
                            cancel_event=self._cancel_event,
                        )
                        self._set_msg("翻译完成，请选择要保存翻译存档的文件夹…")
                        chosen = self._open_folder_dialog(directory=str(src_resolved.parent))
                        if not chosen:
                            raise InterruptedError("用户取消了保存位置选择")
                        dest_parent = Path(chosen).expanduser().resolve()
                        final_dir = dest_parent / suggested_dir.name
                        idx = 2
                        while final_dir.exists():
                            final_dir = dest_parent / f"{suggested_dir.name}_{idx}"
                            idx += 1
                        self._set_msg(f"正在保存翻译存档到 {dest_parent.name}…")
                        shutil.move(str(staged_world), str(final_dir))
                        summary.output_dir = final_dir
                    finally:
                        shutil.rmtree(stage_root, ignore_errors=True)
                cache = TranslationCache(self.cache_path)
                try:
                    cache_count = cache.count()
                finally:
                    cache.close()

                exp_dict = {
                    "output_dir": str(summary.output_dir),
                    "translated_units": summary.translated_units,
                    "reused_cache_units": summary.reused_cache_units,
                    "modified_files": summary.modified_files,
                    "written_occurrences": summary.written_occurrences,
                    "elapsed_ms": round(summary.elapsed_ms, 1),
                    "warnings": summary.warnings,
                    "cache_count": cache_count,
                }
                with self._lock:
                    self._task_state.update({
                        "status": "done",
                        "message": f"导出完成 · 写入 {summary.written_occurrences} 处译文到 {summary.modified_files} 个文件（{summary.elapsed_ms:.0f} ms）",
                        "export_summary": exp_dict,
                    })
            except InterruptedError:
                with self._lock:
                    self._task_state.update({"status": "cancelled", "message": "已取消转换"})
            except Exception as exc:
                with self._lock:
                    self._task_state.update({"status": "error", "error": str(exc), "message": f"导出失败：{exc}"})

        threading.Thread(target=_worker, daemon=True).start()
        return {"ok": True}

    def cancel_task(self) -> dict[str, Any]:
        self._cancel_event.set()
        return {"ok": True}

    def open_external_url(self, url: str) -> dict[str, Any]:
        u = str(url or "").strip()
        if not u.startswith(("https://", "http://")):
            return {"ok": False, "error": "仅支持打开 http/https 链接"}
        try:
            webbrowser.open(u)
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def open_folder(self, path_str: str) -> dict[str, Any]:
        p = Path(path_str).expanduser().resolve()
        if not p.exists():
            return {"ok": False, "error": f"路径不存在: {p}"}
        try:
            if sys.platform == "win32":
                os.startfile(str(p))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(p)])
            else:
                subprocess.Popen(["xdg-open", str(p)])
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def save_settings(self, new_config: dict[str, Any]) -> dict[str, Any]:
        cfg = load_config(self.config_path)
        for k, v in new_config.items():
            if isinstance(v, dict) and isinstance(cfg.get(k), dict) and k != "glossary":
                cfg[k].update(v)
            else:
                cfg[k] = v
        save_config(cfg, self.config_path)
        return {"ok": True, "config": cfg}

    def fetch_llm_models(self, config_patch: dict[str, Any] | None = None) -> dict[str, Any]:
        cfg = load_config(self.config_path)
        if config_patch:
            for k, v in config_patch.items():
                if isinstance(v, dict) and isinstance(cfg.get(k), dict) and k != "glossary":
                    cfg[k].update(v)
                else:
                    cfg[k] = v
        try:
            models = LLMTranslateEngine(cfg).list_models()
            return {"ok": True, "models": models}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def test_engine_connection(self, engine: str, config_patch: dict[str, Any] | None = None) -> dict[str, Any]:
        cfg = load_config(self.config_path)
        if config_patch:
            for k, v in config_patch.items():
                if isinstance(v, dict) and isinstance(cfg.get(k), dict) and k != "glossary":
                    cfg[k].update(v)
                else:
                    cfg[k] = v
        src = str(cfg.get("source_lang", "en"))
        tgt = str(cfg.get("target_lang", "zh-CN"))
        try:
            if engine == "google":
                res = GoogleTranslateEngine(cfg).test_connection(src, tgt)
            elif engine == "llm":
                res = LLMTranslateEngine(cfg).test_connection(src, tgt)
            else:
                return {"ok": False, "error": f"未知引擎: {engine}"}
            return {"ok": True, "sample": res}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def clear_cache(self) -> dict[str, Any]:
        cache = TranslationCache(self.cache_path)
        try:
            deleted = cache.clear()
            remaining = cache.count()
        finally:
            cache.close()
        return {"ok": True, "deleted": deleted, "cache_count": remaining}
