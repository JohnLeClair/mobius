#!/usr/bin/env python3
"""
mkguestimg.py - wrap a guest's flat binary in a Mobius guest image header.

Usage: mkguestimg.py <guest.elf> <guest.bin> <guest_config.h> <out.img>

The image is a 128-byte header followed by the flat binary (objcopy -O binary
of guest.elf). The VMM checks the header before copying the binary into guest
RAM, so a guest built for a different memory layout is refused with a clear
message instead of crashing.

Header (little endian):
  0x00  char[8]  magic "MOBIUSVM"
  0x08  u32      header version (1)
  0x0c  u32      header size (128)
  0x10  u64      payload size: bytes of binary following the header
  0x18  u64      load address: guest-physical address the binary is linked at
  0x20  u64      entry point (guest-physical)
  0x28  u64      memory footprint from the load address, incl. .bss and stacks
  0x30  u64      guest RAM size the guest was built for
  0x38  u64      guest-physical address of the virtual UART it was built for
  0x40  u32      CRC-32 (zlib / IEEE 802.3) of the payload
  0x44  u32      CRC-32 of header bytes 0x00..0x43
  0x48  char[24] guest name (NUL padded)
  0x60  ...      zero (reserved)
"""

import re
import struct
import sys
import zlib

MAGIC = b"MOBIUSVM"
VERSION = 1
HDR_SIZE = 128


def elf_layout(path):
    """(lowest loaded paddr, end of loaded memory, entry) of an ELF64 LE file."""
    d = open(path, "rb").read()
    if d[:4] != b"\x7fELF" or d[4] != 2 or d[5] != 1:
        sys.exit(f"mkguestimg: {path}: not a little-endian ELF64 file")
    e_entry, e_phoff = struct.unpack_from("<QQ", d, 0x18)
    e_phentsize, e_phnum = struct.unpack_from("<HH", d, 0x36)
    lo, hi = None, 0
    for i in range(e_phnum):
        p_type, _, _, _, p_paddr, p_filesz, p_memsz, _ = struct.unpack_from("<IIQQQQQQ", d, e_phoff + i * e_phentsize)
        if p_type != 1 or p_memsz == 0:          # PT_LOAD with content
            continue
        if p_filesz and (lo is None or p_paddr < lo):
            lo = p_paddr
        hi = max(hi, p_paddr + p_memsz)
    if lo is None:
        sys.exit(f"mkguestimg: {path}: no loadable segment")
    return lo, hi, e_entry


def config(path):
    vals = {}
    for m in re.finditer(r"#define\s+(CFG_\w+)\s+(\S+)", open(path).read()):
        vals[m.group(1)] = m.group(2)
    try:
        return int(vals["CFG_RAM_SIZE"], 0), int(vals["CFG_UART_BASE"], 0), vals["CFG_VM_NAME"].strip('"')
    except KeyError as e:
        sys.exit(f"mkguestimg: {path}: missing {e}")


def main():
    if len(sys.argv) != 5:
        sys.exit(__doc__)
    elf, binf, cfg, out = sys.argv[1:]
    load, end, entry = elf_layout(elf)
    payload = open(binf, "rb").read()
    ram_size, uart_gpa, name = config(cfg)

    if not load <= entry < load + len(payload):
        sys.exit(f"mkguestimg: entry {entry:#x} is outside the binary [{load:#x}-{load + len(payload):#x})")
    if end - load > ram_size:
        sys.exit(f"mkguestimg: guest needs {end - load:#x} bytes but its RAM is {ram_size:#x}")

    hdr = struct.pack("<8sIIQQQQQQI", MAGIC, VERSION, HDR_SIZE, len(payload), load, entry,
                      end - load, ram_size, uart_gpa, zlib.crc32(payload))
    hdr += struct.pack("<I", zlib.crc32(hdr))
    hdr += name.encode()[:23].ljust(24, b"\0")
    hdr = hdr.ljust(HDR_SIZE, b"\0")
    assert len(hdr) == HDR_SIZE

    with open(out, "wb") as f:
        f.write(hdr + payload)
    print(f"mkguestimg: {out}: '{name}' {len(payload)} bytes, load {load:#x}, entry {entry:#x}, "
          f"footprint {end - load:#x} of {ram_size:#x} RAM")


if __name__ == "__main__":
    main()
