from __future__ import annotations

import copy
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any


IS_FROZEN = bool(getattr(sys, "frozen", False))
if IS_FROZEN:
    APP_DIR = Path(sys.executable).resolve().parent
    BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR)).resolve()
else:
    APP_DIR = Path(__file__).resolve().parent.parent
    BUNDLE_DIR = APP_DIR

PROJECT_ROOT = APP_DIR
DEFAULT_CONFIG_PATH = APP_DIR / "config.json"
DEFAULT_CACHE_PATH = APP_DIR / ".translation_cache.sqlite3"


@dataclass(frozen=True)
class LanguageInfo:
    code: str
    label: str
    short_label: str
    google_code: str
    mc_locales: tuple[str, ...]
    english_name: str


LANGUAGES: tuple[LanguageInfo, ...] = (
    LanguageInfo("auto", "自动检测 (Auto)", "Auto", "auto", ("en_us",), "Auto-detected language"),
    LanguageInfo("en", "英语 (English)", "EN", "en", ("en_us", "en_gb", "en_ca", "en_au"), "English"),
    LanguageInfo("zh-CN", "简体中文", "简中", "zh-CN", ("zh_cn",), "Simplified Chinese"),
    LanguageInfo("zh-TW", "繁體中文", "繁中", "zh-TW", ("zh_tw", "zh_hk"), "Traditional Chinese"),
    LanguageInfo("ja", "日语 (日本語)", "日文", "ja", ("ja_jp",), "Japanese"),
    LanguageInfo("ko", "韩语 (한국어)", "韩文", "ko", ("ko_kr",), "Korean"),
    LanguageInfo("ru", "俄语 (Русский)", "俄文", "ru", ("ru_ru",), "Russian"),
    LanguageInfo("fr", "法语 (Français)", "法文", "fr", ("fr_fr", "fr_ca"), "French"),
    LanguageInfo("de", "德语 (Deutsch)", "德文", "de", ("de_de", "de_at", "de_ch"), "German"),
    LanguageInfo("es", "西班牙语 (Español)", "西文", "es", ("es_es", "es_mx", "es_ar"), "Spanish"),
    LanguageInfo("pt", "葡萄牙语 (Português)", "葡文", "pt", ("pt_br", "pt_pt"), "Portuguese"),
    LanguageInfo("it", "意大利语 (Italiano)", "意文", "it", ("it_it",), "Italian"),
    LanguageInfo("pl", "波兰语 (Polski)", "波兰文", "pl", ("pl_pl",), "Polish"),
    LanguageInfo("id", "印尼语 (Bahasa Indonesia)", "印尼文", "id", ("id_id",), "Indonesian"),
    LanguageInfo("tl", "菲律宾语 (Filipino)", "菲文", "tl", ("tl_ph", "fil_ph"), "Filipino"),
)

_LANG_BY_CODE: dict[str, LanguageInfo] = {lang.code: lang for lang in LANGUAGES}


def get_language_info(code: str) -> LanguageInfo:
    if code in _LANG_BY_CODE:
        return _LANG_BY_CODE[code]
    lowered = code.strip().lower()
    for lang in LANGUAGES:
        if lang.code.lower() == lowered or lang.google_code.lower() == lowered:
            return lang
    return _LANG_BY_CODE["en"]


PROVIDER_PRESETS: dict[str, dict[str, str]] = {
    "deepseek": {
        "label": "DeepSeek (深度求索)",
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-chat",
    },
    "openai": {
        "label": "OpenAI (官方 / 中转)",
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4o-mini",
    },
    "gemini": {
        "label": "Google Gemini (OpenAI 兼容)",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "model": "gemini-2.5-flash",
    },
    "siliconflow": {
        "label": "SiliconFlow (硅基流动)",
        "base_url": "https://api.siliconflow.cn/v1",
        "model": "Qwen/Qwen2.5-72B-Instruct",
    },
    "ollama": {
        "label": "Ollama 本地模型",
        "base_url": "http://127.0.0.1:11434/v1",
        "model": "qwen2.5:14b",
    },
    "custom": {
        "label": "自定义 OpenAI 兼容接口",
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4o-mini",
    },
}


DEFAULT_CONFIG: dict[str, Any] = {
    "engine": "google",
    "source_lang": "en",
    "target_lang": "zh-CN",
    "custom_prompt": "",
    "google": {
        "api_key": "",
        "proxy": "",
        "concurrency": 8,
        "timeout_seconds": 20,
    },
    "llm": {
        "preset": "deepseek",
        "base_url": "https://api.deepseek.com/v1",
        "api_key": "",
        "model": "deepseek-chat",
        "proxy": "",
        "concurrency": 4,
        "batch_size": 30,
        "max_batch_chars": 3500,
        "timeout_seconds": 90,
    },
    "export": {
        "also_override_source_lang_file": True,
        "suffix_level_name": True,
        "auto_export_beside_source": True,
    },
    "glossary": {},
    "ui": {
        "theme": "light",
        "language": "zh-CN",
        "border_radius": 12,
        "last_world_dir": "",
        "recent_worlds": [],
    },
}


def _deep_merge(defaults: dict[str, Any], user_data: dict[str, Any]) -> dict[str, Any]:
    merged: dict[str, Any] = {}
    for key, val in defaults.items():
        if isinstance(val, dict):
            sub = user_data.get(key)
            merged[key] = _deep_merge(val, sub if isinstance(sub, dict) else {})
        else:
            merged[key] = copy.deepcopy(user_data[key]) if key in user_data else copy.deepcopy(val)
    for key, val in user_data.items():
        if key not in merged:
            merged[key] = copy.deepcopy(val)
    return merged


def load_config(path: Path = DEFAULT_CONFIG_PATH) -> dict[str, Any]:
    if not path.exists():
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        save_config(cfg, path)
        return cfg
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(raw, dict):
            raw = {}
    except (OSError, json.JSONDecodeError):
        raw = {}
    return _deep_merge(DEFAULT_CONFIG, raw)


def save_config(config: dict[str, Any], path: Path = DEFAULT_CONFIG_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
