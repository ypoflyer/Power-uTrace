"""Wrap a complete RP2040 flash binary in the UF2 format."""

from pathlib import Path
import argparse
import struct

PAYLOAD_SIZE = 256
FLASH_BASE = 0x10000000
FLASH_SIZE = 2 * 1024 * 1024
RP2040_FAMILY = 0xE48BFF56


def encode(binary: bytes) -> bytes:
    if not 256 <= len(binary) <= FLASH_SIZE:
        raise ValueError("expected a bootable RP2040 binary within 2 MiB flash")
    count = (len(binary) + PAYLOAD_SIZE - 1) // PAYLOAD_SIZE
    blocks = bytearray()
    for index in range(count):
        offset = index * PAYLOAD_SIZE
        blocks.extend(struct.pack(
            "<8I", 0x0A324655, 0x9E5D5157, 0x2000, FLASH_BASE + offset,
            PAYLOAD_SIZE, index, count, RP2040_FAMILY,
        ))
        blocks.extend(binary[offset:offset + PAYLOAD_SIZE].ljust(476, b"\0"))
        blocks.extend(struct.pack("<I", 0x0AB16F30))
    return bytes(blocks)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("uf2", type=Path)
    args = parser.parse_args()
    args.uf2.write_bytes(encode(args.binary.read_bytes()))
