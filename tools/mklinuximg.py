#!/usr/bin/env python3
# Copyright (c) 2026 John LeClair
"""
mklinuximg.py - build a Mobius Linux VM image: kernel Image + device tree
(+ initramfs) in a version 2 guest image header.

Usage: mklinuximg.py <Image> <initramfs or ""> <linux.dts> <guest_config.h> <out.img> [<out.dtb>]

The VMM copies each section to its guest-physical address and starts the
vCPU at the kernel with x0 = the DTB address (arm64 boot protocol). All
addresses are fixed here, so the VMM patches nothing:
  kernel     at RAM base + text_offset (from the Image header)
  DTB        at RAM base + size - 2 MiB (2 MiB aligned, at most 2 MiB)
  initramfs  right below the DTB (4 KiB aligned); /chosen linux,initrd-start/end
             in the device tree (novacfg's linux.dts, @INITRD@) point at it

Header version 2 (little endian, 256 bytes; 0x00..0x5f as version 1, see
mkguestimg.py):
  0x08  u32      header version (2)
  0x0c  u32      header size (256)
  0x10  u64      payload size: bytes following the header (all sections)
  0x18  u64      load address: the guest RAM base
  0x20  u64      entry point: the kernel
  0x28  u64      footprint: end of the highest section (or kernel image_size) - RAM base
  0x40  u32      CRC-32 of the payload
  0x44  u32      CRC-32 of header bytes 0x00..0x43
  0x48  char[24] guest name
  0x60  u64      x0 at entry: the DTB's guest-physical address
  0x68  u32      number of sections (1..4)
  0x70  4 x { u64 offset in the payload, u64 size, u64 guest-physical address }
  0xfc  u32      CRC-32 of header bytes 0x48..0xfb
"""

import os
import struct
import subprocess
import sys
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mkguestimg import MAGIC, check_fits, config  # noqa: E402

VERSION = 2
HDR_SIZE = 256
MAX_SECT = 4
MiB = 1 << 20
DTB_MAX = 2 * MiB
ARM64_MAGIC = 0x644D5241            # "ARM\x64" at offset 0x38 of an arm64 Image


def kernel_layout(img, path):
    """(text_offset, image_size) from the arm64 Image header"""
    if len(img) < 64 or struct.unpack_from("<I", img, 0x38)[0] != ARM64_MAGIC:
        sys.exit(f"mklinuximg: {path}: not an arm64 Linux Image (use the uncompressed Image, not Image.gz)")
    text_offset, image_size, flags = struct.unpack_from("<QQQ", img, 0x08)
    if image_size == 0:                                     # kernels before 3.17: unknown, assume generously
        image_size = len(img) + 16 * MiB
    if flags & 1:
        sys.exit(f"mklinuximg: {path}: big-endian kernel")
    return text_offset, image_size


def dtc(dts, initrd, out_dtb):
    if initrd:
        chosen = (f"linux,initrd-start = <{initrd[0] >> 32:#x} {initrd[0] & 0xffffffff:#x}>;\n"
                  f"\t\tlinux,initrd-end = <{initrd[1] >> 32:#x} {initrd[1] & 0xffffffff:#x}>;")
    else:
        chosen = "/* no initramfs */"
    src = open(dts).read()
    if "/* @INITRD@ */" not in src:
        sys.exit(f"mklinuximg: {dts}: no /* @INITRD@ */ marker in /chosen")
    src = src.replace("/* @INITRD@ */", chosen)
    try:
        r = subprocess.run(["dtc", "-q", "-I", "dts", "-O", "dtb", "-o", out_dtb, "-"], input=src.encode(),
                           capture_output=True)
    except FileNotFoundError:
        sys.exit("mklinuximg: dtc (device tree compiler) not found: install it (e.g. apt install device-tree-compiler)")
    if r.returncode:
        sys.exit(f"mklinuximg: dtc failed on {dts}:\n{r.stderr.decode()}")
    return open(out_dtb, "rb").read()


def main():
    if len(sys.argv) not in (6, 7):
        sys.exit(__doc__)
    kernel_path, initrd_path, dts, cfg, out = sys.argv[1:6]
    out_dtb = sys.argv[6] if len(sys.argv) > 6 else os.path.splitext(out)[0] + ".dtb"
    ram_size, uart_gpa, name, ram_base = config(cfg, base=True)

    if not os.path.isfile(kernel_path):
        sys.exit(f"mklinuximg: kernel '{kernel_path}' not found (vm.linux.kernel in the TOML)")
    kernel = open(kernel_path, "rb").read()
    text_offset, image_size = kernel_layout(kernel, kernel_path)
    initrd = open(initrd_path, "rb").read() if initrd_path else b""

    kernel_gpa = ram_base + text_offset
    dtb_gpa = ram_base + ram_size - DTB_MAX
    initrd_gpa = (dtb_gpa - len(initrd)) & ~0xfff if initrd else dtb_gpa
    kernel_end = kernel_gpa + image_size

    if kernel_end > initrd_gpa:
        sys.exit(f"mklinuximg: kernel (image_size {image_size:#x}) and initramfs ({len(initrd):#x} bytes) "
                 f"don't fit in {ram_size // MiB} MiB of RAM: raise memory.size")
    if initrd_gpa - kernel_end < 32 * MiB:
        print(f"mklinuximg: warning: only {(initrd_gpa - kernel_end) // MiB} MiB of RAM left for the kernel to run in")

    dtb = dtc(dts, (initrd_gpa, initrd_gpa + len(initrd)) if initrd else None, out_dtb)
    if len(dtb) > DTB_MAX:
        sys.exit(f"mklinuximg: DTB is {len(dtb)} bytes, more than 2 MiB")

    sections, payload = [], b""
    for data, gpa in ((kernel, kernel_gpa), (initrd, initrd_gpa), (dtb, dtb_gpa)):
        if not data:
            continue
        payload += b"\0" * (-len(payload) % 8)              # 8-byte aligned in the file
        sections.append((len(payload), len(data), gpa))
        payload += data
    footprint = max(max(g + s for _, s, g in sections), kernel_end) - ram_base

    hdr = struct.pack("<8sIIQQQQQQI", MAGIC, VERSION, HDR_SIZE, len(payload), ram_base, kernel_gpa,
                      footprint, ram_size, uart_gpa, zlib.crc32(payload))
    hdr += struct.pack("<I", zlib.crc32(hdr))
    hdr += name.encode()[:23].ljust(24, b"\0")
    hdr += struct.pack("<QII", dtb_gpa, len(sections), 0)
    for sect in sections:
        hdr += struct.pack("<QQQ", *sect)
    hdr = hdr.ljust(HDR_SIZE - 4, b"\0")
    hdr += struct.pack("<I", zlib.crc32(hdr[0x48:]))
    assert len(hdr) == HDR_SIZE

    check_fits("mklinuximg", out, HDR_SIZE + len(payload), cfg)
    with open(out, "wb") as f:
        f.write(hdr + payload)
    print(f"mklinuximg: {out}: '{name}' kernel {len(kernel)} bytes @ {kernel_gpa:#x}"
          + (f", initramfs {len(initrd)} bytes @ {initrd_gpa:#x}" if initrd else ", no initramfs")
          + f", DTB {len(dtb)} bytes @ {dtb_gpa:#x}; footprint {footprint:#x} of {ram_size:#x} RAM")


if __name__ == "__main__":
    main()
