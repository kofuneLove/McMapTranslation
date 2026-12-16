from __future__ import annotations

import asyncio
import json
from typing import Any, Callable

import httpx

from ..config import get_language_info
from .glossary import build_active_glossary, match_glossary_in_texts
from .ssl_util import build_ssl_context


class LLMTranslationError(RuntimeError):
    pass


class LLMTranslateEngine:

    def __init__(self, config: dict[str, Any]):
        llm_cfg = config.get("llm", {})
        self.base_url = str(llm_cfg.get("base_url", "https://api.openai.com/v1") or "").rstrip("/")
        self.api_key = str(llm_cfg.get("api_key", "") or "").strip()
        self.model = str(llm_cfg.get("model", "gpt-4o-mini") or "").strip()
        self.proxy = str(llm_cfg.get("proxy", "") or "").strip() or None
        self.concurrency = max(1, min(16, int(llm_cfg.get("concurrency", 4))))
        self.batch_size = max(1, int(llm_cfg.get("batch_size", 30)))
        self.max_batch_chars = max(500, int(llm_cfg.get("max_batch_chars", 3500)))
        self.timeout = float(llm_cfg.get("timeout_seconds", 90))
        self.custom_prompt = str(config.get("custom_prompt", "") or "").strip()
        self.custom_glossary = config.get("glossary", {}) or {}

    def _chat_url(self) -> str:
        if self.base_url.endswith("/chat/completions"):
            return self.base_url
        return self.base_url + "/chat/completions"

    def _models_url(self) -> str:
        base = self.base_url.rstrip("/")
        if base.endswith("/chat/completions"):
            base = base[: -len("/chat/completions")]
        if base.endswith("/models"):
            return base
        return base + "/models"

    def list_models(self) -> list[str]:
        if not self.base_url:
            raise LLMTranslationError("请先填写 API Base URL。")
        headers = {"Accept": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        try:
            with httpx.Client(
                proxy=self.proxy,
                timeout=15.0,
                follow_redirects=True,
                headers=headers,
                verify=build_ssl_context(),
            ) as client:
                resp = client.get(self._models_url())
                if resp.status_code in (401, 403):
                    raise LLMTranslationError(f"鉴权失败 (HTTP {resp.status_code})，请检查 API Key。")
                resp.raise_for_status()
                payload = resp.json()
        except LLMTranslationError:
            raise
        except httpx.HTTPError as exc:
            raise LLMTranslationError(f"无法拉取模型列表：{exc}") from exc
        except Exception as exc:
            raise LLMTranslationError(f"解析模型列表失败：{exc}") from exc

        raw_items = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(raw_items, list) and isinstance(payload, dict):
            raw_items = payload.get("models")
        if not isinstance(raw_items, list):
            raise LLMTranslationError("接口返回格式不包含模型列表。")

        seen: set[str] = set()
        models: list[str] = []
        for item in raw_items:
            mid = ""
            if isinstance(item, dict):
                mid = str(item.get("id") or item.get("name") or "").strip()
            elif isinstance(item, str):
                mid = item.strip()
            if mid.startswith("models/"):
                mid = mid[len("models/") :]
            if mid and mid not in seen:
                seen.add(mid)
                models.append(mid)

        models.sort(key=str.lower)
        if not models:
            raise LLMTranslationError("该接口返回的可用模型列表为空。")
        return models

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
        if not self.base_url or not self.model:
            raise LLMTranslationError("请先在设置中填写大模型 API Base URL 和模型名称。")

        glossary = build_active_glossary(source_lang, target_lang, self.custom_glossary)
        results = list(texts)
        sem = asyncio.Semaphore(self.concurrency)

        batches: list[list[int]] = []
        cur: list[int] = []
        cur_chars = 0
        for idx, text in enumerate(texts):
            if cur and (len(cur) >= self.batch_size or cur_chars + len(text) > self.max_batch_chars):
                batches.append(cur)
                cur = []
                cur_chars = 0
            cur.append(idx)
            cur_chars += len(text)
        if cur:
            batches.append(cur)

        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        async with httpx.AsyncClient(
            proxy=self.proxy,
            timeout=self.timeout,
            follow_redirects=True,
            headers=headers,
            verify=build_ssl_context(),
        ) as client:
            async def _run(indices: list[int]) -> None:
                if cancel_check and cancel_check():
                    return
                await self._translate_indices(
                    client, indices, texts, results, source_lang, target_lang, glossary, sem, on_item_done, cancel_check
                )

            coro = asyncio.gather(*(_run(b) for b in batches))
            await _run_cancellable(coro, cancel_check)

        return results

    async def _translate_indices(
        self,
        client: httpx.AsyncClient,
        indices: list[int],
        texts: list[str],
        results: list[str],
        source_lang: str,
        target_lang: str,
        glossary: dict[str, str],
        sem: asyncio.Semaphore,
        on_item_done: Callable[[int], None] | None,
        cancel_check: Callable[[], bool] | None,
    ) -> None:
        if cancel_check and cancel_check():
            return
        batch_texts = [texts[i] for i in indices]
        try:
            async with sem:
                translated = await self._call_llm(client, batch_texts, source_lang, target_lang, glossary)
        except Exception as exc:
            if len(indices) > 1 and _should_split_error(exc):
                mid = len(indices) // 2
                await self._translate_indices(
                    client, indices[:mid], texts, results, source_lang, target_lang, glossary, sem, on_item_done, cancel_check
                )
                await self._translate_indices(
                    client, indices[mid:], texts, results, source_lang, target_lang, glossary, sem, on_item_done, cancel_check
                )
                return
            raise

        for idx, dst in zip(indices, translated):
            results[idx] = dst
        if on_item_done:
            on_item_done(len(indices))

    def build_system_prompt(self, source_lang: str, target_lang: str, matched_glossary: dict[str, str]) -> str:
        src_name = get_language_info(source_lang).english_name
        tgt_name = get_language_info(target_lang).english_name
        glossary_note = ""
        if matched_glossary:
            pairs = "; ".join(f"{k} -> {v}" for k, v in list(matched_glossary.items())[:25])
            glossary_note = f" Glossary terms to follow consistently: {pairs}."
        extra_instruction = (
            f"\nAdditional user translation instructions:\n{self.custom_prompt}\n"
            if self.custom_prompt
            else " "
        )
        return (
            f"You are a professional Minecraft adventure map localizer. "
            f"Translate the given items from {src_name} into {tgt_name}. "
            f"Use natural, accurate, idiomatic wording. "
            f"CRITICAL: Preserve placeholder tokens like ⟦P0⟧, ⟦P1⟧, line breaks (\\n), and spacing cleanly. "
            f"Do NOT translate placeholders or turn them into words.{glossary_note}"
            f"{extra_instruction}"
            f"Return ONLY a JSON array of objects with exact matching ids: "
            f'[{{"id": 0, "dst": "..."}}, ...].'
        )

    async def _call_llm(
        self,
        client: httpx.AsyncClient,
        batch_texts: list[str],
        source_lang: str,
        target_lang: str,
        glossary: dict[str, str],
    ) -> list[str]:
        matched_glossary = match_glossary_in_texts(batch_texts, glossary)
        system_prompt = self.build_system_prompt(source_lang, target_lang, matched_glossary)
        items_payload = [{"id": i, "src": txt} for i, txt in enumerate(batch_texts)]
        body = {
            "model": self.model,
            "temperature": 0.2,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": json.dumps(items_payload, ensure_ascii=False)},
            ],
        }

        last_exc: Exception | None = None
        for attempt in range(3):
            try:
                resp = await client.post(self._chat_url(), json=body)
                if resp.status_code in (401, 403):
                    raise LLMTranslationError(f"HTTP {resp.status_code}: API Key 无效或无权限，请检查密钥与模型设置。")
                if resp.status_code == 429 or resp.status_code >= 500:
                    raise LLMTranslationError(f"HTTP {resp.status_code}: 接口限流或服务繁忙。")
                resp.raise_for_status()
                data = resp.json()
                content = str(data["choices"][0]["message"]["content"])
                return _parse_llm_output(content, len(batch_texts))
            except (httpx.HTTPError, KeyError, json.JSONDecodeError, LLMTranslationError) as exc:
                last_exc = exc
                if "401" in str(exc) or "403" in str(exc):
                    raise
                if attempt < 2:
                    await asyncio.sleep(1.5 * (2 ** attempt))
        raise LLMTranslationError(f"大模型 API 请求失败: {last_exc}") from last_exc

    def test_connection(self, source_lang: str, target_lang: str) -> str:
        if not self.base_url or not self.model:
            raise LLMTranslationError("请先填写大模型 API Base URL 和模型名称。")
        sample = "Hello adventurer! Welcome to the temple."
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        glossary = build_active_glossary(source_lang, target_lang, self.custom_glossary)
        sys_prompt = self.build_system_prompt(source_lang, target_lang, match_glossary_in_texts([sample], glossary))
        body = {
            "model": self.model,
            "temperature": 0.2,
            "messages": [
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": json.dumps([{"id": 0, "src": sample}], ensure_ascii=False)},
            ],
        }

        async def _probe() -> str:
            async with httpx.AsyncClient(
                proxy=self.proxy,
                timeout=min(self.timeout, 15.0),
                follow_redirects=True,
                headers=headers,
                verify=build_ssl_context(),
            ) as client:
                resp = await client.post(self._chat_url(), json=body)
                if resp.status_code in (401, 403):
                    raise LLMTranslationError(f"HTTP {resp.status_code}: API Key 无效或无权限。")
                resp.raise_for_status()
                content = str(resp.json()["choices"][0]["message"]["content"])
                return _parse_llm_output(content, 1)[0]

        try:
            return asyncio.run(_probe())
        except LLMTranslationError:
            raise
        except Exception as exc:
            raise LLMTranslationError(f"连接失败：{exc}") from exc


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


def _parse_llm_output(content: str, expected_count: int) -> list[str]:
    text = content.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if len(lines) >= 2:
            lines = lines[1:]
            if lines and lines[-1].strip().startswith("```"):
                lines = lines[:-1]
            text = "\n".join(lines).strip()

    parsed = None
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        start = text.find("[")
        end = text.rfind("]")
        if start >= 0 and end > start:
            parsed = json.loads(text[start : end + 1])

    if isinstance(parsed, dict) and isinstance(parsed.get("translations"), list):
        parsed = parsed["translations"]

    if not isinstance(parsed, list):
        raise LLMTranslationError("API 返回不是 JSON 数组")

    if all(isinstance(x, str) for x in parsed):
        if len(parsed) != expected_count:
            raise LLMTranslationError(f"API 返回条数不匹配: {len(parsed)} != {expected_count}")
        return list(parsed)

    by_id: dict[int, str] = {}
    for entry in parsed:
        if isinstance(entry, dict) and "id" in entry and "dst" in entry:
            by_id[int(entry["id"])] = str(entry["dst"])
    if len(by_id) != expected_count or any(i not in by_id for i in range(expected_count)):
        raise LLMTranslationError(f"API 返回缺少部分 id ({len(by_id)}/{expected_count})")
    return [by_id[i] for i in range(expected_count)]


def _should_split_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    if "401" in msg or "403" in msg:
        return False
    return any(k in msg for k in ("timeout", "timed out", "不匹配", "缺少", "json", "format"))
