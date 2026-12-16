from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Callable


class Era(str, Enum):
    LEGACY_1_7 = "legacy_1_7"
    JSON_1_8_TO_1_12 = "json_1_8_to_1_12"
    FLATTENED_1_13_TO_1_20_4 = "flattened_1_13_to_1_20_4"
    COMPONENTS_1_20_5_TO_1_21_4 = "components_1_20_5_to_1_21_4"
    NATIVE_NBT_1_21_5_PLUS = "native_nbt_1_21_5_plus"


CATEGORY_LABELS: dict[str, str] = {
    "sign": "告示牌",
    "book": "书本",
    "command": "命令",
    "item": "物品",
    "entity": "实体悬浮字",
    "datapack": "数据包",
    "resourcepack": "资源包",
    "scoreboard_bossbar": "计分板/Boss栏",
}


@dataclass
class WorldInfo:
    path: Path
    level_name: str
    data_version: int | None
    version_name: str
    era: Era
    layout_26: bool
    icon_base64: str = ""


@dataclass
class TextSlot:

    category: str
    location_hint: str
    source_text: str
    apply_fn: Callable[[str], bool] | None = None


@dataclass
class TranslationUnit:
    unit_id: str
    source_text: str
    category: str
    count: int = 1
    samples: list[str] = field(default_factory=list)
    enabled: bool = True
    manual_translation: str | None = None
    translated_text: str | None = None


@dataclass
class DirtyFileRecord:
    file_type: str
    rel_path: str
    dirty_chunk_indices: set[int] = field(default_factory=set)
    occurrences: int = 0


@dataclass
class WorldScanReport:
    world_info: WorldInfo
    source_lang: str
    target_lang: str
    units: list[TranslationUnit]
    unit_by_text: dict[str, TranslationUnit]
    dirty_files: list[DirtyFileRecord]
    category_counts: dict[str, int]
    total_occurrences: int
    scanned_files: int
    elapsed_ms: float


@dataclass
class ExportSummary:
    output_dir: Path
    translated_units: int
    reused_cache_units: int
    modified_files: int
    written_occurrences: int
    elapsed_ms: float
    warnings: list[str] = field(default_factory=list)
