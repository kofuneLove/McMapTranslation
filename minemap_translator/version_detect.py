from __future__ import annotations

import base64
import gzip
from pathlib import Path

from .binary.fast_nbt import TAG_Compound, TAG_Int, compound_get, read_nbt, string_value
from .models import Era, WorldInfo


def classify_era(data_version: int | None) -> Era:
    if data_version is None:
        return Era.LEGACY_1_7
    if data_version <= 1343:
        return Era.JSON_1_8_TO_1_12
    if data_version <= 3700:
        return Era.FLATTENED_1_13_TO_1_20_4
    if data_version <= 4189:
        return Era.COMPONENTS_1_20_5_TO_1_21_4
    return Era.NATIVE_NBT_1_21_5_PLUS


def detect_world_version(world_dir: Path) -> WorldInfo:
    level_dat = world_dir / "level.dat"
    if not level_dat.is_file():
        raise FileNotFoundError(f"找不到 level.dat：{world_dir}")

    raw = level_dat.read_bytes()
    if len(raw) >= 2 and raw[0] == 0x1F and raw[1] == 0x8B:
        raw = gzip.decompress(raw)

    _, root_tag = read_nbt(raw)
    root_compound = root_tag.value
    data_tag = compound_get(root_compound, "Data", TAG_Compound)
    data = data_tag.value if data_tag is not None else root_compound

    level_name = string_value(data, "LevelName") or world_dir.name

    dv_tag = compound_get(data, "DataVersion", TAG_Int) or compound_get(root_compound, "DataVersion", TAG_Int)
    data_version: int | None = int(dv_tag.value) if dv_tag is not None else None

    version_name = ""
    ver_tag = compound_get(data, "Version", TAG_Compound)
    if ver_tag is not None:
        version_name = string_value(ver_tag.value, "Name")
    if not version_name:
        if data_version is None:
            version_name = "1.7.10 ~ 1.8.9 (远古版)"
        elif data_version <= 1343:
            version_name = f"1.9~1.12.2 (DV {data_version})"
        elif data_version >= 4770:
            version_name = f"26.x+ (DV {data_version})"
        else:
            version_name = f"DV {data_version}"

    era = classify_era(data_version)
    layout_26 = (world_dir / "dimensions").is_dir() or (world_dir / "players" / "data").is_dir()

    icon_base64 = ""
    icon_path = world_dir / "icon.png"
    if icon_path.is_file():
        try:
            icon_base64 = "data:image/png;base64," + base64.b64encode(icon_path.read_bytes()).decode("ascii")
        except OSError:
            icon_base64 = ""

    return WorldInfo(
        path=world_dir,
        level_name=level_name,
        data_version=data_version,
        version_name=version_name,
        era=era,
        layout_26=layout_26,
        icon_base64=icon_base64,
    )
