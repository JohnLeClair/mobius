#!/usr/bin/env python3
# Copyright (c) 2026 John LeClair
"""
checkguestimg.py - check a prebuilt Mobius guest image against its VM, and
copy it into the build.

Usage: checkguestimg.py <prebuilt.img> <guest_config.h> <out.img>

A [[vm]] with `image = "..."` uses a guest image built out of tree (with
tools/mkguestimg.py or tools/mklinuximg.py, for the layout `make layout`
exports). This makes the same checks the VMM makes when it loads the image
(vmm/main.c load_guest_image), at build time instead of on the board:
header magic, version and checksums, payload checksum, and that the image
was built for this VM's guest RAM base and size and virtual UART address,
and fits in its image area (vm.image_size, default memory.size).
"""

import os
import shutil
import struct
import sys
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mkguestimg import MAGIC, check_fits, config  # noqa: E402

HDR_FMT = "<8sIIQQQQQQII24s"          # bytes 0x00..0x5f, the same in versions 1 and 2
HDR_SIZES = {1: 128, 2: 256}


def fail(path, why):
    sys.exit(f"checkguestimg: {path}: {why}")


def main():
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    img, cfg, out = sys.argv[1:]
    if not os.path.isfile(img):
        fail(img, "not found (vm.image in the TOML)")
    data = open(img, "rb").read()
    ram_size, uart_gpa, vm_name, ram_base = config(cfg, base=True)

    if len(data) < 0x60 or data[:8] != MAGIC:
        fail(img, "not a Mobius guest image (no MOBIUSVM header)")
    (_, version, hdr_size, payload_size, load, entry, footprint, img_ram, img_uart, payload_crc, hdr_crc,
     name) = struct.unpack_from(HDR_FMT, data)
    name = name.split(b"\0")[0].decode(errors="replace")

    if HDR_SIZES.get(version) != hdr_size:
        fail(img, f"unsupported header (version {version}, size {hdr_size})")
    if zlib.crc32(data[:0x44]) != hdr_crc or (version == 2 and zlib.crc32(data[0x48:0xfc]) !=
                                               struct.unpack_from("<I", data, 0xfc)[0]):
        fail(img, "header checksum mismatch")
    if len(data) != hdr_size + payload_size:
        fail(img, f"{len(data)} bytes, but the header says {hdr_size + payload_size} (truncated or padded?)")
    if zlib.crc32(data[hdr_size:]) != payload_crc:
        fail(img, "payload checksum mismatch (corrupt file)")

    wrong = []
    if load != ram_base:
        wrong.append(f"RAM base {load:#x} (VM: memory.guest_base {ram_base:#x})")
    if img_ram != ram_size:
        wrong.append(f"RAM size {img_ram >> 20} MiB (VM: memory.size {ram_size >> 20} MiB)")
    if img_uart != uart_gpa:
        wrong.append(f"vUART at {img_uart:#x} (VM: console.guest_addr {uart_gpa:#x})")
    if wrong:
        fail(img, f"built for a different layout than VM '{vm_name}': " + "; ".join(wrong) +
             ". Rebuild it for this VM (make layout exports its guest_config.h)")
    if footprint > ram_size:
        fail(img, f"doesn't fit VM '{vm_name}': footprint {footprint:#x}, memory.size {ram_size:#x}")
    check_fits("checkguestimg", img, len(data), cfg)
    if not ram_base <= entry < ram_base + ram_size:
        fail(img, f"entry point {entry:#x} outside the VM's RAM")

    shutil.copyfile(img, out)
    note = f" (image named '{name}')" if name != vm_name else ""
    print(f"checkguestimg: {out}: prebuilt {img}, version {version}, {payload_size} bytes, "
          f"layout matches VM '{vm_name}'{note}")


if __name__ == "__main__":
    main()
