from __future__ import annotations

import re

_PLACEHOLDER_PATTERNS = re.compile(
    r"\$\([A-Za-z0-9_]+\)"
    r"|§[0-9a-fk-orA-FK-OR]"
    r"|%(?:\d+\$)?[-#+ 0,(]*\d*(?:\.\d+)?[hlLzjt]*[diouxXeEfFgGaAcspn%]"
    r"|\{\d+\}"
    r"|[\uE000-\uF8FF]+"
)

_TOKEN_RE = re.compile(r"⟦P(\d+)⟧")
_RELAXED_TOKEN_RE = re.compile(r"(?:⟦|\[\[|【)\s*[Pp]\s*(\d+)\s*(?:⟧|\]\]|】)")

URL_RE = re.compile(r"^[a-z][a-z0-9+.-]*://", re.IGNORECASE)
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE)
COORD_RE = re.compile(r"^(?:[~^]?-?\d*(?:\.\d+)?)(?:\s+(?:[~^]?-?\d*(?:\.\d+)?)){1,2}$")
SELECTOR_RE = re.compile(r"^@[paresn](?:\[.*\])?$")
NAMESPACE_ID_RE = re.compile(r"^[a-z0-9_.-]+:[a-z0-9_./-]+$")
FILELIKE_RE = re.compile(r"^[\w./:-]+\.(?:json|mcfunction|png|ogg|wav|mca|dat|nbt|txt|lang|zip)$", re.IGNORECASE)
SNAKE_OR_DOT_ID_RE = re.compile(r"^[a-z0-9_.-]+(?:[_./-][a-z0-9_.-]+)+$")
LOWER_PLAIN_ID_RE = re.compile(r"^[a-z0-9_.:/-]+$")
CJK_CHAR_RE = re.compile(r"[\u4e00-\u9fff]")
LATIN_WORD_RE = re.compile(r"[A-Za-z]{2,}")
CYRILLIC_WORD_RE = re.compile(r"[\u0400-\u04FF]{2,}")


def protect_text(text: str) -> tuple[str, list[str]]:
    tokens: list[str] = []

    def _repl(match: re.Match[str]) -> str:
        idx = len(tokens)
        tokens.append(match.group(0))
        return f"⟦P{idx}⟧"

    protected = _PLACEHOLDER_PATTERNS.sub(_repl, text)
    return protected, tokens


def restore_text(translated: str, tokens: list[str]) -> str:
    if not tokens:
        return translated

    seen: set[int] = set()

    def _repl(match: re.Match[str]) -> str:
        idx = int(match.group(1))
        if 0 <= idx < len(tokens):
            seen.add(idx)
            return tokens[idx]
        return match.group(0)

    restored = _RELAXED_TOKEN_RE.sub(_repl, translated)

    missing_prefix: list[str] = []
    missing_suffix: list[str] = []
    for idx, tok in enumerate(tokens):
        if idx in seen:
            continue
        if tok.startswith("§") and idx == 0:
            missing_prefix.append(tok)
        elif tok.startswith(("$", "%", "{")):
            missing_suffix.append(tok)
    if missing_prefix:
        restored = "".join(missing_prefix) + restored
    if missing_suffix:
        restored = restored + " " + " ".join(missing_suffix)
    return restored


def is_translatable_natural_text(
    text: str,
    source_lang: str = "en",
    target_lang: str = "zh-CN",
    *,
    strict_identifier_filter: bool = True,
) -> bool:
    if not isinstance(text, str):
        return False
    stripped = text.strip()
    if not stripped:
        return False

    protected, _ = protect_text(stripped)
    cleaned = _TOKEN_RE.sub(" ", protected).strip()
    if not cleaned:
        return False
    if not any(ch.isalpha() for ch in cleaned):
        return False

    if URL_RE.match(stripped):
        return False
    if UUID_RE.match(stripped):
        return False
    if COORD_RE.match(stripped):
        return False
    if SELECTOR_RE.match(stripped):
        return False
    if FILELIKE_RE.match(stripped):
        return False
    if NAMESPACE_ID_RE.match(stripped.lower()):
        return False
    if stripped.startswith(("/", "#")) and " " not in stripped:
        return False

    if strict_identifier_filter and " " not in cleaned:
        if SNAKE_OR_DOT_ID_RE.match(cleaned) and not cleaned[0].isupper():
            return False
        if LOWER_PLAIN_ID_RE.match(cleaned) and cleaned == cleaned.lower() and len(cleaned) <= 24:
            if "_" in cleaned or "." in cleaned or "/" in cleaned or ":" in cleaned or len(cleaned) <= 2:
                return False

    if source_lang != target_lang and target_lang in {"zh-CN", "zh-TW"} and source_lang not in {"zh-CN", "zh-TW", "ja"}:
        if CJK_CHAR_RE.search(cleaned) and not LATIN_WORD_RE.search(cleaned) and not CYRILLIC_WORD_RE.search(cleaned):
            return False

    return True
