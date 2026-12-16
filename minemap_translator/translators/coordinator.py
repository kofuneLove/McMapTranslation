from __future__ import annotations

import asyncio
import threading
from pathlib import Path
from typing import Any, Callable

from ..config import DEFAULT_CACHE_PATH
from ..models import TranslationUnit
from ..parsers.placeholders import protect_text, restore_text
from .cache import TranslationCache, make_cache_key
from .google_engine import GoogleTranslateEngine
from .llm_engine import LLMTranslateEngine


class TranslationCoordinator:

    def __init__(self, config: dict[str, Any], cache_path: Path = DEFAULT_CACHE_PATH):
        self.config = config
        self.engine_name = str(config.get("engine", "google")).lower()
        self.source_lang = str(config.get("source_lang", "en"))
        self.target_lang = str(config.get("target_lang", "zh-CN"))
        self.custom_prompt = str(config.get("custom_prompt", "") or "").strip()
        self.cache = TranslationCache(cache_path)

    def _model_tag(self) -> str:
        if self.engine_name == "google":
            return "google-cloud-v2" if str(self.config.get("google", {}).get("api_key", "")).strip() else "google-gtx"
        if self.engine_name == "llm":
            return str(self.config.get("llm", {}).get("model", "llm"))
        return "mock"

    def translate_units(
        self,
        units: list[TranslationUnit],
        *,
        progress_cb: Callable[[int, int, int, str], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> tuple[int, int]:
        active_units = [u for u in units if u.enabled]
        if not active_units:
            return 0, 0

        protected_map: dict[str, tuple[str, list[str]]] = {}
        pending_units: list[TranslationUnit] = []
        for u in active_units:
            if u.manual_translation is not None and u.manual_translation.strip() != "":
                u.translated_text = u.manual_translation
                continue
            protected, tokens = protect_text(u.source_text)
            protected_map[u.source_text] = (protected, tokens)
            pending_units.append(u)

        if not pending_units:
            if progress_cb:
                progress_cb(len(active_units), len(active_units), 0, "使用手动校对译文完成")
            return len(active_units), 0

        unique_protected = list(dict.fromkeys(protected_map[u.source_text][0] for u in pending_units))
        model_tag = self._model_tag()
        prompt_key = self.custom_prompt if self.engine_name == "llm" else ""
        keys_by_protected = {
            prot: make_cache_key(
                provider=self.engine_name,
                model=model_tag,
                source_lang=self.source_lang,
                target_lang=self.target_lang,
                style=prompt_key,
                source_text=prot,
            )
            for prot in unique_protected
        }

        cached_by_key = self.cache.get_many(list(keys_by_protected.values()))
        translated_by_protected: dict[str, str] = {}
        uncached_protected: list[str] = []
        cache_hits = 0
        for prot in unique_protected:
            ck = keys_by_protected[prot]
            if ck in cached_by_key:
                translated_by_protected[prot] = cached_by_key[ck]
                cache_hits += 1
            else:
                uncached_protected.append(prot)

        total_unique = len(unique_protected)
        done_count = cache_hits
        lock = threading.Lock()
        if progress_cb:
            progress_cb(done_count, total_unique, cache_hits, f"命中缓存 {cache_hits}/{total_unique} 条")

        if uncached_protected:
            def _on_done(n: int) -> None:
                nonlocal done_count
                with lock:
                    done_count = min(total_unique, done_count + n)
                    snap = done_count
                if progress_cb:
                    progress_cb(snap, total_unique, cache_hits, f"正在翻译 ({snap}/{total_unique})...")

            cancel_check = (lambda: cancel_event.is_set()) if cancel_event else None

            if self.engine_name == "mock":
                translated_uncached = [f"[{self.target_lang}] {txt}" for txt in uncached_protected]
                _on_done(len(uncached_protected))
            elif self.engine_name == "google":
                engine = GoogleTranslateEngine(self.config)
                translated_uncached = asyncio.run(
                    engine.translate_batch_async(
                        uncached_protected,
                        self.source_lang,
                        self.target_lang,
                        on_item_done=_on_done,
                        cancel_check=cancel_check,
                    )
                )
            elif self.engine_name == "llm":
                engine_llm = LLMTranslateEngine(self.config)
                translated_uncached = asyncio.run(
                    engine_llm.translate_batch_async(
                        uncached_protected,
                        self.source_lang,
                        self.target_lang,
                        on_item_done=_on_done,
                        cancel_check=cancel_check,
                    )
                )
            else:
                raise ValueError(f"不支持的翻译引擎: {self.engine_name}")

            if cancel_event and cancel_event.is_set():
                return 0, cache_hits

            new_cache_entries = []
            for prot, dst in zip(uncached_protected, translated_uncached):
                translated_by_protected[prot] = dst
                new_cache_entries.append((
                    keys_by_protected[prot],
                    self.engine_name,
                    model_tag,
                    self.source_lang,
                    self.target_lang,
                    prompt_key,
                    prot,
                    dst,
                ))
            self.cache.put_many(new_cache_entries)

        for u in pending_units:
            prot, tokens = protected_map[u.source_text]
            raw_dst = translated_by_protected.get(prot, prot)
            u.translated_text = restore_text(raw_dst, tokens)

        if progress_cb:
            progress_cb(total_unique, total_unique, cache_hits, "翻译完成")
        return len(active_units), cache_hits

    def close(self) -> None:
        self.cache.close()
