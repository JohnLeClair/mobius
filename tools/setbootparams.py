#!/usr/bin/env python3
# Copyright (c) 2026 John LeClair
"""
setbootparams.py - make a configuration's mobius.bin from a board's shim.bin.

Usage: setbootparams.py <shim.bin> <boot_params.bin> <mobius.bin>

Writes the boot parameter block (tools/novacfg.py: gen/boot_params.bin) over
the empty block at offset 0x40 of the board's shim.bin. Checks first that
both are what they should be: the shim has an empty block of this version
there, and the new block is for this version and filled in. The format is
in docs/boot-params.md (include/mobius/boot_params.h).
"""

import struct
import sys

OFFSET = 0x40
SIZE = 0x400
MAGIC = 0x5250544F4F42424D       # "MBBOOTPR"
VERSION = 1


def main():
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    shim_path, params_path, out_path = sys.argv[1:]
    shim = bytearray(open(shim_path, "rb").read())
    params = open(params_path, "rb").read()

    if len(shim) < OFFSET + SIZE or shim[56:60] != b"ARM\x64":
        sys.exit(f"setbootparams: {shim_path} is not a Mobius boot shim (no arm64 Image header)")
    magic, version, used = struct.unpack_from("<QII", shim, OFFSET)
    if magic != MAGIC or version != VERSION:
        sys.exit(f"setbootparams: {shim_path} has no version {VERSION} boot parameter block at {OFFSET:#x}")
    if used:
        sys.exit(f"setbootparams: {shim_path} has a filled-in block already (a mobius.bin, not a shim.bin)")

    if len(params) != SIZE:
        sys.exit(f"setbootparams: {params_path} is {len(params)} bytes, not {SIZE}")
    magic, version, used = struct.unpack_from("<QII", params, 0)
    if magic != MAGIC or version != VERSION or not 16 < used <= SIZE:
        sys.exit(f"setbootparams: {params_path} is not a filled-in version {VERSION} boot parameter block")

    shim[OFFSET:OFFSET + SIZE] = params
    with open(out_path, "wb") as f:
        f.write(shim)


if __name__ == "__main__":
    main()
