from __future__ import annotations

import struct

MAGIC = b"LZ4Block"
COMPRESSION_METHOD_RAW = 0x10
COMPRESSION_METHOD_LZ4 = 0x20


class LZ4JavaError(ValueError):
    pass


def decompress_lz4_java(data: bytes) -> bytes:
    offset = 0
    out = bytearray()
    total = len(data)
    while offset < total:
        if offset + 21 > total:
            raise LZ4JavaError("truncated LZ4Block header")
        if data[offset : offset + 8] != MAGIC:
            raise LZ4JavaError("invalid LZ4Block magic")
        token = data[offset + 8]
        method = token & 0xF0
        compressed_len, original_len, check = struct.unpack_from("<III", data, offset + 9)
        offset += 21
        if offset + compressed_len > total:
            raise LZ4JavaError("truncated LZ4Block payload")
        block = data[offset : offset + compressed_len]
        offset += compressed_len
        if original_len == 0:
            if compressed_len != 0:
                raise LZ4JavaError("non-empty LZ4Block end block")
            continue
        if method == COMPRESSION_METHOD_RAW:
            if compressed_len != original_len:
                raise LZ4JavaError("raw LZ4Block length mismatch")
            decompressed = block
        elif method == COMPRESSION_METHOD_LZ4:
            decompressed = _lz4_decompress_block(block, original_len)
        else:
            raise LZ4JavaError(f"unsupported LZ4Block compression method {method:#x}")
        if _xxhash32(decompressed, seed=0x9747B28C) & 0x0FFFFFFF != check:
            raise LZ4JavaError("LZ4Block checksum mismatch")
        out.extend(decompressed)
    return bytes(out)


def compress_lz4_java_raw(payload: bytes, block_size: int = 1 << 16) -> bytes:
    out = bytearray()
    block_shift = 4
    while (1 << block_shift) < block_size:
        block_shift += 1
    token = COMPRESSION_METHOD_RAW | max(0, block_shift - 10)
    for start in range(0, len(payload), block_size):
        chunk = payload[start : start + block_size]
        check = _xxhash32(chunk, seed=0x9747B28C) & 0x0FFFFFFF
        out.extend(MAGIC)
        out.append(token)
        out.extend(struct.pack("<III", len(chunk), len(chunk), check))
        out.extend(chunk)
    out.extend(MAGIC)
    out.append(token)
    out.extend(struct.pack("<III", 0, 0, 0))
    return bytes(out)


def _lz4_decompress_block(src: bytes, original_len: int) -> bytes:
    out = bytearray()
    index = 0
    length = len(src)
    while index < length:
        token = src[index]
        index += 1
        literal_len = token >> 4
        if literal_len == 15:
            while True:
                if index >= length:
                    raise LZ4JavaError("truncated LZ4 literal length")
                add = src[index]
                index += 1
                literal_len += add
                if add != 255:
                    break
        if index + literal_len > length:
            raise LZ4JavaError("truncated LZ4 literals")
        out.extend(src[index : index + literal_len])
        index += literal_len
        if index >= length:
            break
        if index + 2 > length:
            raise LZ4JavaError("truncated LZ4 match offset")
        match_offset = struct.unpack_from("<H", src, index)[0]
        index += 2
        if match_offset == 0 or match_offset > len(out):
            raise LZ4JavaError("invalid LZ4 match offset")
        match_len = token & 0x0F
        if match_len == 15:
            while True:
                if index >= length:
                    raise LZ4JavaError("truncated LZ4 match length")
                add = src[index]
                index += 1
                match_len += add
                if add != 255:
                    break
        match_len += 4
        match_pos = len(out) - match_offset
        for _ in range(match_len):
            out.append(out[match_pos])
            match_pos += 1
    if len(out) != original_len:
        raise LZ4JavaError("LZ4 decompressed length mismatch")
    return bytes(out)


def _xxhash32(data: bytes, seed: int = 0) -> int:
    prime1 = 0x9E3779B1
    prime2 = 0x85EBCA77
    prime3 = 0xC2B2AE3D
    prime4 = 0x27D4EB2F
    prime5 = 0x165667B1
    mask = 0xFFFFFFFF

    def rotl(value: int, bits: int) -> int:
        return ((value << bits) | (value >> (32 - bits))) & mask

    length = len(data)
    idx = 0
    if length >= 16:
        v1 = (seed + prime1 + prime2) & mask
        v2 = (seed + prime2) & mask
        v3 = seed & mask
        v4 = (seed - prime1) & mask
        limit = length - 16
        while idx <= limit:
            p1, p2, p3, p4 = struct.unpack_from("<4I", data, idx)
            v1 = (rotl((v1 + p1 * prime2) & mask, 13) * prime1) & mask
            v2 = (rotl((v2 + p2 * prime2) & mask, 13) * prime1) & mask
            v3 = (rotl((v3 + p3 * prime2) & mask, 13) * prime1) & mask
            v4 = (rotl((v4 + p4 * prime2) & mask, 13) * prime1) & mask
            idx += 16
        h32 = (rotl(v1, 1) + rotl(v2, 7) + rotl(v3, 12) + rotl(v4, 18)) & mask
    else:
        h32 = (seed + prime5) & mask

    h32 = (h32 + length) & mask
    while idx <= length - 4:
        val = struct.unpack_from("<I", data, idx)[0]
        h32 = (rotl((h32 + val * prime3) & mask, 17) * prime4) & mask
        idx += 4
    while idx < length:
        h32 = (rotl((h32 + data[idx] * prime5) & mask, 11) * prime1) & mask
        idx += 1

    h32 ^= h32 >> 15
    h32 = (h32 * prime2) & mask
    h32 ^= h32 >> 13
    h32 = (h32 * prime3) & mask
    h32 ^= h32 >> 16
    return h32
