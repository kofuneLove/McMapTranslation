from __future__ import annotations

import asyncio
import json
from typing import Any, Callable

import httpx

from ..config import get_language_info
from .ssl_util import build_ssl_context


class GoogleTranslationError(RuntimeError):
    pass


class GoogleTranslateEngine:

    def __init__(self, config: dict[str, Any]):
        g_cfg = config.get("google", {})
        self.api_key = str(g_cfg.get("api_key", "") or "").strip()
        self.proxy = str(g_cfg.get("proxy", "") or "").strip() or None
        self.concurrency = max(1, min(32, int(g_cfg.get("concurrency", 8))))
        self.timeout = float(g_cfg.get("timeout_seconds", 20))

    async def translate_batch_async(
        self,
        texts: list[str],
        source_lang: str,
        target_lang: str,
        on_item_done: Callable[[int], None] | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> list[str]:
        if not texts:
            return []

        src_code = get_language_info(source_lang).google_code
        tgt_code = get_language_info(target_lang).google_code
        if src_code == tgt_code and src_code != "auto":
            if on_item_done:
                on_item_done(len(texts))
            return list(texts)

        results = list(texts)
        sem = asyncio.Semaphore(self.concurrency)

        async with httpx.AsyncClient(
            proxy=self.proxy,
            timeout=self.timeout,
            follow_redirects=True,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
            },
            verify=build_ssl_context(),
        ) as client:
            if self.api_key:
                coro = self._translate_official_v2(
                    client, texts, results, src_code, tgt_code, sem, on_item_done, cancel_check
                )
            else:
                coro = self._translate_free_gtx(
                    client, texts, results, src_code, tgt_code, sem, on_item_done, cancel_check
                )
            await _run_cancellable(coro, cancel_check)
        return results

    async def _translate_official_v2(
        self,
        client: httpx.AsyncClient,
        texts: list[str],
        results: list[str],
        src_code: str,
        tgt_code: str,
        sem: asyncio.Semaphore,
        on_item_done: Callable[[int], None] | None,
        cancel_check: Callable[[], bool] | None,
    ) -> None:
        batches = [list(range(i, min(i + 40, len(texts)))) for i in range(0, len(texts), 40)]

        async def _run_batch(indices: list[int]) -> None:
            if cancel_check and cancel_check():
                return
            payload: dict[str, Any] = {
                "q": [texts[i] for i in indices],
                "target": tgt_code,
                "format": "text",
            }
            if src_code != "auto":
                payload["source"] = src_code
            async with sem:
                data = await self._request_with_retry(
                    lambda: client.post(
                        "https://translation.googleapis.com/language/translate/v2",
                        params={"key": self.api_key},
                        json=payload,
                    )
                )
            items = data.get("data", {}).get("translations", [])
            if len(items) != len(indices):
                raise GoogleTranslationError("Google Cloud Translate 返回条数不匹配")
            for idx, item in zip(indices, items):
                results[idx] = str(item.get("translatedText", texts[idx]))
            if on_item_done:
                on_item_done(len(indices))

        await asyncio.gather(*(_run_batch(b) for b in batches))

    async def _translate_free_gtx(
        self,
        client: httpx.AsyncClient,
        texts: list[str],
        results: list[str],
        src_code: str,
        tgt_code: str,
        sem: asyncio.Semaphore,
        on_item_done: Callable[[int], None] | None,
        cancel_check: Callable[[], bool] | None,
    ) -> None:
        groups: list[list[int]] = []
        current_group: list[int] = []
        current_chars = 0

        for idx, text in enumerate(texts):
            if "\n" in text or len(text) > 300:
                groups.append([idx])
                continue
            if current_group and (len(current_group) >= 12 or current_chars + len(text) > 1100):
                groups.append(current_group)
                current_group = []
                current_chars = 0
            current_group.append(idx)
            current_chars += len(text) + 1
        if current_group:
            groups.append(current_group)

        async def _translate_one(idx: int) -> None:
            if cancel_check and cancel_check():
                return
            async with sem:
                translated = await self._gtx_call(client, texts[idx], src_code, tgt_code)
            results[idx] = translated
            if on_item_done:
                on_item_done(1)

        async def _translate_group(indices: list[int]) -> None:
            if cancel_check and cancel_check():
                return
            if len(indices) == 1:
                await _translate_one(indices[0])
                return
            joined = "\n".join(texts[i] for i in indices)
            async with sem:
                translated = await self._gtx_call(client, joined, src_code, tgt_code)
            parts = translated.split("\n")
            if len(parts) == len(indices):
                for idx, part in zip(indices, parts):
                    results[idx] = part
                if on_item_done:
                    on_item_done(len(indices))
            else:
                await asyncio.gather(*(_translate_one(i) for i in indices))

        await asyncio.gather(*(_translate_group(g) for g in groups))

    async def _gtx_call(self, client: httpx.AsyncClient, query: str, src: str, tgt: str) -> str:
        data = await self._request_with_retry(
            lambda: client.get(
                "https://translate.googleapis.com/translate_a/single",
                params={
                    "client": "gtx",
                    "sl": src,
                    "tl": tgt,
                    "dt": "t",
                    "q": query,
                },
            )
        )
        if not isinstance(data, list) or not data or not isinstance(data[0], list):
            raise GoogleTranslationError("Google 翻译返回了异常格式")
        segments = [str(seg[0]) for seg in data[0] if isinstance(seg, list) and seg and seg[0] is not None]
        return "".join(segments)

    async def _request_with_retry(self, request_fn: Callable[[], Any]) -> Any:
        last_exc: Exception | None = None
        for attempt in range(3):
            try:
                resp = await request_fn()
                if resp.status_code == 429 or resp.status_code >= 500:
                    raise GoogleTranslationError(f"HTTP {resp.status_code}")
                resp.raise_for_status()
                return resp.json()
            except (httpx.HTTPError, json.JSONDecodeError, GoogleTranslationError) as exc:
                last_exc = exc
                if attempt < 2:
                    await asyncio.sleep(1.0 * (2 ** attempt))
        raise GoogleTranslationError(
            f"Google 翻译连接失败 ({last_exc})。如在国内网络环境，请在设置中填写代理地址（例如 http://127.0.0.1:7890）。"
        ) from last_exc

    def test_connection(self, source_lang: str, target_lang: str) -> str:
        sample = "Hello adventurer! Welcome to the temple."
        orig_timeout = self.timeout
        self.timeout = min(self.timeout, 12.0)
        try:
            src_code = get_language_info(source_lang).google_code
            tgt_code = get_language_info(target_lang).google_code

            async def _probe() -> str:
                async with httpx.AsyncClient(
                    proxy=self.proxy,
                    timeout=self.timeout,
                    follow_redirects=True,
                    headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
                    verify=build_ssl_context(),
                ) as client:
                    if self.api_key:
                        payload: dict[str, Any] = {"q": [sample], "target": tgt_code, "format": "text"}
                        if src_code != "auto":
                            payload["source"] = src_code
                        resp = await client.post(
                            "https://translation.googleapis.com/language/translate/v2",
                            params={"key": self.api_key},
                            json=payload,
                        )
                        resp.raise_for_status()
                        items = resp.json().get("data", {}).get("translations", [])
                        return str(items[0]["translatedText"]) if items else sample
                    resp = await client.get(
                        "https://translate.googleapis.com/translate_a/single",
                        params={"client": "gtx", "sl": src_code, "tl": tgt_code, "dt": "t", "q": sample},
                    )
                    resp.raise_for_status()
                    data = resp.json()
                    return "".join(str(seg[0]) for seg in data[0] if isinstance(seg, list) and seg and seg[0] is not None)

            return asyncio.run(_probe())
        except Exception as exc:
            raise GoogleTranslationError(
                f"Google 翻译连接失败 ({exc})。如在国内网络，请填写代理地址（如 http://127.0.0.1:7890）。"
            ) from exc
        finally:
            self.timeout = orig_timeout


async def _run_cancellable(coro: Any, cancel_check: Callable[[], bool] | None) -> None:
    if cancel_check is None:
        await coro
        return
    work_task = asyncio.ensure_future(coro)
    try:
        while not work_task.done():
            if cancel_check():
                work_task.cancel()
                try:
                    await work_task
                except asyncio.CancelledError:
                    pass
                return
            await asyncio.sleep(0.15)
        await work_task
    finally:
        if not work_task.done():
            work_task.cancel()
