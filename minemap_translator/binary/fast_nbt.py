from __future__ import annotations

import struct
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any


TAG_End = 0
TAG_Byte = 1
TAG_Short = 2
TAG_Int = 3
TAG_Long = 4
TAG_Float = 5
TAG_Double = 6
TAG_Byte_Array = 7
TAG_String = 8
TAG_List = 9
TAG_Compound = 10
TAG_Int_Array = 11
TAG_Long_Array = 12
TAG_RAW_OPAQUE = 99

CHUNK_SKIP_KEYS: frozenset[str] = frozenset({
    "sections",
    "Sections",
    "Heightmaps",
    "HeightMap",
    "Biomes",
    "biomes",
    "Structures",
    "structures",
    "PostProcessing",
    "block_ticks",
    "fluid_ticks",
    "TileTicks",
    "LiquidTicks",
    "CarvingMasks",
    "Lights",
    "SkyLight",
    "BlockLight",
    "Blocks",
    "Data",
    "Add",
    "UpgradeData",
    "blending_data",
    "below_zero_retrogen",
})


class NBTError(ValueError):
    pass


@dataclass
class NBTList:
    item_type: int
    items: list["NBTTag"]


@dataclass
class NBTTag:
    tag_id: int
    value: Any


Compound = OrderedDict[str, NBTTag]

_STRUCT_BYTE = struct.Struct(">b")
_STRUCT_SHORT = struct.Struct(">h")
_STRUCT_USHORT = struct.Struct(">H")
_STRUCT_INT = struct.Struct(">i")
_STRUCT_LONG = struct.Struct(">q")
_STRUCT_FLOAT = struct.Struct(">f")
_STRUCT_DOUBLE = struct.Struct(">d")


def read_nbt(
    data: bytes | bytearray | memoryview,
    skip_compound_keys: frozenset[str] | None = None,
) -> tuple[str, NBTTag]:
    buf = memoryview(data)
    if not buf:
        raise NBTError("empty NBT payload")
    tag_id = buf[0]
    if tag_id != TAG_Compound:
        raise NBTError(f"root tag must be compound, got {tag_id}")
    offset = 1
    name, offset = _read_string(buf, offset)
    val, offset = _read_payload(buf, offset, tag_id, skip_compound_keys, depth=0)
    if offset != len(buf):
        raise NBTError(f"trailing bytes after NBT root ({len(buf) - offset} bytes)")
    return name, NBTTag(tag_id, val)


def write_nbt(name: str, root: NBTTag) -> bytes:
    if root.tag_id != TAG_Compound:
        raise NBTError("root tag must be compound")
    out = bytearray()
    out.append(TAG_Compound)
    _write_string(out, name)
    _write_payload(out, root)
    return bytes(out)


def compound_get(compound: Compound, key: str, tag_id: int | None = None) -> NBTTag | None:
    tag = compound.get(key)
    if tag is None:
        return None
    if tag_id is not None and tag.tag_id != tag_id:
        return None
    return tag


def string_value(compound: Compound, key: str, default: str = "") -> str:
    tag = compound_get(compound, key, TAG_String)
    if tag is None:
        return default
    return str(tag.value)


def _read_string(buf: memoryview, offset: int) -> tuple[str, int]:
    if offset + 2 > len(buf):
        raise NBTError("unexpected end of NBT string length")
    length = _STRUCT_USHORT.unpack_from(buf, offset)[0]
    offset += 2
    end = offset + length
    if end > len(buf):
        raise NBTError("unexpected end of NBT string payload")
    return bytes(buf[offset:end]).decode("utf-8", errors="surrogatepass"), end


def _skip_string(buf: memoryview, offset: int) -> int:
    if offset + 2 > len(buf):
        raise NBTError("unexpected end of NBT string length")
    length = _STRUCT_USHORT.unpack_from(buf, offset)[0]
    end = offset + 2 + length
    if end > len(buf):
        raise NBTError("unexpected end of NBT string payload")
    return end


def _skip_payload(buf: memoryview, offset: int, tag_id: int) -> int:
    total = len(buf)
    if tag_id == TAG_Byte:
        end = offset + 1
    elif tag_id == TAG_Short:
        end = offset + 2
    elif tag_id in (TAG_Int, TAG_Float):
        end = offset + 4
    elif tag_id in (TAG_Long, TAG_Double):
        end = offset + 8
    elif tag_id == TAG_Byte_Array:
        if offset + 4 > total:
            raise NBTError("truncated byte array")
        length = _STRUCT_INT.unpack_from(buf, offset)[0]
        if length < 0:
            raise NBTError("negative byte array length")
        end = offset + 4 + length
    elif tag_id == TAG_String:
        return _skip_string(buf, offset)
    elif tag_id == TAG_List:
        if offset + 5 > total:
            raise NBTError("truncated list header")
        item_type = buf[offset]
        length = _STRUCT_INT.unpack_from(buf, offset + 1)[0]
        if length < 0:
            raise NBTError("negative list length")
        pos = offset + 5
        if item_type == TAG_End or length == 0:
            return pos
        if item_type == TAG_Byte:
            end = pos + length
        elif item_type == TAG_Short:
            end = pos + length * 2
        elif item_type in (TAG_Int, TAG_Float):
            end = pos + length * 4
        elif item_type in (TAG_Long, TAG_Double):
            end = pos + length * 8
        else:
            for _ in range(length):
                pos = _skip_payload(buf, pos, item_type)
            return pos
    elif tag_id == TAG_Compound:
        pos = offset
        while True:
            if pos >= total:
                raise NBTError("unexpected end of skipped compound")
            child_type = buf[pos]
            pos += 1
            if child_type == TAG_End:
                return pos
            pos = _skip_string(buf, pos)
            pos = _skip_payload(buf, pos, child_type)
    elif tag_id == TAG_Int_Array:
        if offset + 4 > total:
            raise NBTError("truncated int array")
        length = _STRUCT_INT.unpack_from(buf, offset)[0]
        if length < 0:
            raise NBTError("negative int array length")
        end = offset + 4 + length * 4
    elif tag_id == TAG_Long_Array:
        if offset + 4 > total:
            raise NBTError("truncated long array")
        length = _STRUCT_INT.unpack_from(buf, offset)[0]
        if length < 0:
            raise NBTError("negative long array length")
        end = offset + 4 + length * 8
    else:
        raise NBTError(f"unsupported NBT tag id {tag_id}")

    if end > total:
        raise NBTError("unexpected end of skipped NBT payload")
    return end


def _read_payload(
    buf: memoryview,
    offset: int,
    tag_id: int,
    skip_keys: frozenset[str] | None,
    depth: int,
) -> tuple[Any, int]:
    total = len(buf)
    if tag_id == TAG_Byte:
        if offset + 1 > total:
            raise NBTError("truncated byte")
        return _STRUCT_BYTE.unpack_from(buf, offset)[0], offset + 1
    if tag_id == TAG_Short:
        if offset + 2 > total:
            raise NBTError("truncated short")
        return _STRUCT_SHORT.unpack_from(buf, offset)[0], offset + 2
    if tag_id == TAG_Int:
        if offset + 4 > total:
            raise NBTError("truncated int")
        return _STRUCT_INT.unpack_from(buf, offset)[0], offset + 4
    if tag_id == TAG_Long:
        if offset + 8 > total:
            raise NBTError("truncated long")
        return _STRUCT_LONG.unpack_from(buf, offset)[0], offset + 8
    if tag_id == TAG_Float:
        if offset + 4 > total:
            raise NBTError("truncated float")
        return _STRUCT_FLOAT.unpack_from(buf, offset)[0], offset + 4
    if tag_id == TAG_Double:
        if offset + 8 > total:
            raise NBTError("truncated double")
        return _STRUCT_DOUBLE.unpack_from(buf, offset)[0], offset + 8
    if tag_id == TAG_Byte_Array:
        if offset + 4 > total:
            raise NBTError("truncated byte array")
        length = _STRUCT_INT.unpack_from(buf, offset)[0]
        if length < 0 or offset + 4 + length > total:
            raise NBTError("invalid byte array length")
        end = offset + 4 + length
        return bytes(buf[offset + 4 : end]), end
    if tag_id == TAG_String:
        return _read_string(buf, offset)
    if tag_id == TAG_List:
        if offset + 5 > total:
            raise NBTError("truncated list")
        item_type = buf[offset]
        length = _STRUCT_INT.unpack_from(buf, offset + 1)[0]
        if length < 0:
            raise NBTError("negative list length")
        pos = offset + 5
        if length > 0 and item_type != TAG_End and length > total - pos:
            raise NBTError("list length exceeds remaining NBT bytes")
        items: list[NBTTag] = []
        for _ in range(length):
            val, pos = _read_payload(buf, pos, item_type, skip_keys, depth + 1)
            items.append(NBTTag(item_type, val))
        return NBTList(item_type, items), pos
    if tag_id == TAG_Compound:
        compound: Compound = OrderedDict()
        pos = offset
        allow_skip = skip_keys is not None and depth <= 1
        while True:
            if pos >= total:
                raise NBTError("unexpected end of compound")
            child_type = buf[pos]
            pos += 1
            if child_type == TAG_End:
                break
            child_name, pos = _read_string(buf, pos)
            if allow_skip and child_name in skip_keys:  # type: ignore[operator]
                start = pos
                pos = _skip_payload(buf, pos, child_type)
                compound[child_name] = NBTTag(TAG_RAW_OPAQUE, (child_type, bytes(buf[start:pos])))
            else:
                val, pos = _read_payload(buf, pos, child_type, skip_keys, depth + 1)
                compound[child_name] = NBTTag(child_type, val)
        return compound, pos
    if tag_id == TAG_Int_Array:
        if offset + 4 > total:
            raise NBTError("truncated int array")
        length = _STRUCT_INT.unpack_from(buf, offset)[0]
        end = offset + 4 + length * 4
        if length < 0 or end > total:
            raise NBTError("invalid int array length")
        if length == 0:
            return [], end
        return list(struct.unpack_from(f">{length}i", buf, offset + 4)), end
    if tag_id == TAG_Long_Array:
        if offset + 4 > total:
            raise NBTError("truncated long array")
        length = _STRUCT_INT.unpack_from(buf, offset)[0]
        end = offset + 4 + length * 8
        if length < 0 or end > total:
            raise NBTError("invalid long array length")
        if length == 0:
            return [], end
        return list(struct.unpack_from(f">{length}q", buf, offset + 4)), end
    raise NBTError(f"unsupported NBT tag id {tag_id}")


def _write_string(out: bytearray, value: str) -> None:
    raw = value.encode("utf-8", errors="surrogatepass")
    if len(raw) > 65535:
        raise NBTError("NBT string is longer than 65535 bytes")
    out.extend(_STRUCT_USHORT.pack(len(raw)))
    out.extend(raw)


def _write_payload(out: bytearray, tag: NBTTag) -> None:
    tag_id = tag.tag_id
    value = tag.value
    if tag_id == TAG_RAW_OPAQUE:
        _, raw_payload = value
        out.extend(raw_payload)
        return
    if tag_id == TAG_Byte:
        out.extend(_STRUCT_BYTE.pack(int(value)))
    elif tag_id == TAG_Short:
        out.extend(_STRUCT_SHORT.pack(int(value)))
    elif tag_id == TAG_Int:
        out.extend(_STRUCT_INT.pack(int(value)))
    elif tag_id == TAG_Long:
        out.extend(_STRUCT_LONG.pack(int(value)))
    elif tag_id == TAG_Float:
        out.extend(_STRUCT_FLOAT.pack(float(value)))
    elif tag_id == TAG_Double:
        out.extend(_STRUCT_DOUBLE.pack(float(value)))
    elif tag_id == TAG_Byte_Array:
        out.extend(_STRUCT_INT.pack(len(value)))
        out.extend(value)
    elif tag_id == TAG_String:
        _write_string(out, str(value))
    elif tag_id == TAG_List:
        nbt_list: NBTList = value
        out.append(nbt_list.item_type)
        out.extend(_STRUCT_INT.pack(len(nbt_list.items)))
        for item in nbt_list.items:
            if item.tag_id != nbt_list.item_type:
                raise NBTError("list item tag id mismatch")
            _write_payload(out, item)
    elif tag_id == TAG_Compound:
        for key, child in value.items():
            real_id = child.value[0] if child.tag_id == TAG_RAW_OPAQUE else child.tag_id
            out.append(real_id)
            _write_string(out, key)
            _write_payload(out, child)
        out.append(TAG_End)
    elif tag_id == TAG_Int_Array:
        out.extend(_STRUCT_INT.pack(len(value)))
        if value:
            out.extend(struct.pack(f">{len(value)}i", *(int(v) for v in value)))
    elif tag_id == TAG_Long_Array:
        out.extend(_STRUCT_INT.pack(len(value)))
        if value:
            out.extend(struct.pack(f">{len(value)}q", *(int(v) for v in value)))
    else:
        raise NBTError(f"unsupported NBT tag id {tag_id}")
