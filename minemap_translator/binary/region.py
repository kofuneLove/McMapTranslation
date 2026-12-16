from __future__ import annotations

import gzip
import os
import re
import struct
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

from .fast_nbt import CHUNK_SKIP_KEYS, NBTTag, read_nbt, write_nbt
from .lz4java import compress_lz4_java_raw, decompress_lz4_java

SECTOR_BYTES = 4096
HEADER_BYTES = SECTOR_BYTES * 2

COMPRESSION_GZIP = 1
COMPRESSION_ZLIB = 2
COMPRESSION_NONE = 3
COMPRESSION_LZ4 = 4

_TEXT_ANCHOR_BYTES = (b"block_entities", b"TileEntities", b"Entities", b"entities")


class RegionError(ValueError):
    pass


@dataclass
class RegionChunk:
    index: int
    local_x: int
    local_z: int
    global_x: int
    global_z: int
    timestamp: int
    compression: int
    external: bool
    payload: bytes
    root_name: str | None = None
    root_tag: NBTTag | None = None
    changed: bool = False
    parse_error: str | None = None


class RegionFile:

    def __init__(self, path: Path):
        self.path = Path(path)
        self.region_x, self.region_z = _parse_region_coords(self.path.name)
        self._data = self.path.read_bytes()
        if len(self._data) == 0:
            self.chunks: list[RegionChunk | None] = [None] * 1024
            self.is_empty_file = True
            return
        if len(self._data) < HEADER_BYTES:
            raise RegionError("region file is smaller than 8 KiB")
        self.is_empty_file = False
        self.chunks = self._read_chunk_headers()

    def iter_present_chunks(self) -> Iterator[RegionChunk]:
        for chunk in self.chunks:
            if chunk is not None:
                yield chunk

    def ensure_parsed(self, chunk: RegionChunk, *, fast_skip_terrain: bool = True) -> bool:
        if chunk.root_tag is not None:
            return True
        if chunk.parse_error is not None:
            return False
        try:
            nbt_bytes = decompress_payload(chunk.compression, chunk.payload)
        except Exception as exc:
            chunk.parse_error = str(exc)
            return False

        if fast_skip_terrain and not any(anchor in nbt_bytes for anchor in _TEXT_ANCHOR_BYTES):
            return False

        try:
            skip_keys = CHUNK_SKIP_KEYS if fast_skip_terrain else None
            chunk.root_name, chunk.root_tag = read_nbt(nbt_bytes, skip_compound_keys=skip_keys)
            return True
        except Exception as exc:
            chunk.parse_error = str(exc)
            return False

    def save(self) -> None:
        if self.is_empty_file:
            return
        external_payloads: list[tuple[Path, bytes]] = []
        new_data = self._build_region_bytes(external_payloads)

        for external_path, payload in external_payloads:
            tmp_ext = external_path.with_name(external_path.name + ".tmp")
            tmp_ext.write_bytes(payload)
            os.replace(tmp_ext, external_path)

        tmp_path = self.path.with_name(self.path.name + ".tmp")
        tmp_path.write_bytes(new_data)
        os.replace(tmp_path, self.path)

    def _read_chunk_headers(self) -> list[RegionChunk | None]:
        chunks: list[RegionChunk | None] = [None] * 1024
        data = self._data
        total = len(data)
        for index in range(1024):
            loc_offset = index * 4
            location = data[loc_offset : loc_offset + 4]
            sector_offset = int.from_bytes(location[:3], "big")
            sector_count = location[3]
            if sector_offset == 0 or sector_count == 0:
                continue
            timestamp = struct.unpack_from(">I", data, 4096 + loc_offset)[0]
            local_x = index % 32
            local_z = index // 32
            global_x = self.region_x * 32 + local_x
            global_z = self.region_z * 32 + local_z
            chunk = RegionChunk(
                index=index,
                local_x=local_x,
                local_z=local_z,
                global_x=global_x,
                global_z=global_z,
                timestamp=timestamp,
                compression=COMPRESSION_ZLIB,
                external=False,
                payload=b"",
            )
            chunks[index] = chunk
            try:
                start = sector_offset * SECTOR_BYTES
                end = min(start + sector_count * SECTOR_BYTES, total)
                if start + 5 > total:
                    raise RegionError("chunk offset is outside file")
                length = struct.unpack_from(">I", data, start)[0]
                if length < 1 or start + 4 + length > end:
                    raise RegionError("chunk length invalid or exceeds allocated sectors")
                compression_byte = data[start + 4]
                chunk.compression = compression_byte & 0x7F
                chunk.external = bool(compression_byte & 0x80)
                if chunk.external:
                    ext_path = self.external_chunk_path(global_x, global_z)
                    if not ext_path.is_file():
                        raise RegionError(f"external chunk missing: {ext_path}")
                    chunk.payload = ext_path.read_bytes()
                else:
                    chunk.payload = data[start + 5 : start + 4 + length]
            except Exception as exc:
                chunk.parse_error = str(exc)
        return chunks

    def _build_region_bytes(self, external_payloads: list[tuple[Path, bytes]]) -> bytes:
        header_locations = bytearray(SECTOR_BYTES)
        header_timestamps = bytearray(SECTOR_BYTES)
        body = bytearray()
        next_sector = 2

        for index, chunk in enumerate(self.chunks):
            if chunk is None:
                continue
            compression = chunk.compression if chunk.compression in {1, 2, 3, 4} else COMPRESSION_ZLIB
            if chunk.changed:
                if chunk.root_name is None or chunk.root_tag is None:
                    raise RegionError("changed chunk has no NBT root")
                nbt_bytes = write_nbt(chunk.root_name, chunk.root_tag)
                payload = compress_payload(compression, nbt_bytes)
                external = chunk.external
            else:
                payload = chunk.payload
                external = chunk.external

            if external:
                external_payloads.append((self.external_chunk_path(chunk.global_x, chunk.global_z), payload))
                chunk_block = struct.pack(">I", 1) + bytes([compression | 0x80])
            else:
                chunk_block = struct.pack(">I", len(payload) + 1) + bytes([compression]) + payload

            sector_count = (len(chunk_block) + SECTOR_BYTES - 1) // SECTOR_BYTES
            if sector_count > 255:
                external_payloads.append((self.external_chunk_path(chunk.global_x, chunk.global_z), payload))
                chunk_block = struct.pack(">I", 1) + bytes([compression | 0x80])
                sector_count = 1

            padded_len = sector_count * SECTOR_BYTES
            if len(chunk_block) < padded_len:
                chunk_block += b"\x00" * (padded_len - len(chunk_block))

            loc_offset = index * 4
            header_locations[loc_offset : loc_offset + 3] = next_sector.to_bytes(3, "big")
            header_locations[loc_offset + 3] = sector_count
            struct.pack_into(">I", header_timestamps, loc_offset, chunk.timestamp)

            body.extend(chunk_block)
            next_sector += sector_count

        return bytes(header_locations + header_timestamps + body)

    def external_chunk_path(self, chunk_x: int, chunk_z: int) -> Path:
        return self.path.with_name(f"c.{chunk_x}.{chunk_z}.mcc")


def decompress_payload(compression: int, payload: bytes) -> bytes:
    if compression == COMPRESSION_GZIP:
        return gzip.decompress(payload)
    if compression == COMPRESSION_ZLIB:
        return zlib.decompress(payload)
    if compression == COMPRESSION_NONE:
        return payload
    if compression == COMPRESSION_LZ4:
        return decompress_lz4_java(payload)
    raise RegionError(f"unsupported chunk compression type {compression}")


def compress_payload(compression: int, payload: bytes) -> bytes:
    if compression == COMPRESSION_GZIP:
        return gzip.compress(payload)
    if compression == COMPRESSION_ZLIB:
        return zlib.compress(payload)
    if compression == COMPRESSION_NONE:
        return payload
    if compression == COMPRESSION_LZ4:
        return compress_lz4_java_raw(payload)
    raise RegionError(f"unsupported chunk compression type {compression}")


def _parse_region_coords(name: str) -> tuple[int, int]:
    match = re.fullmatch(r"r\.(-?\d+)\.(-?\d+)\.mca", name)
    if not match:
        raise RegionError(f"not an MCA region file name: {name}")
    return int(match.group(1)), int(match.group(2))
