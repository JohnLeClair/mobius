#!/usr/bin/env python3
# Copyright (c) 2026 John LeClair
"""
mkguestimg.py - wrap a guest's flat binary in a Mobius guest image header.

Usage: mkguestimg.py <guest.elf> <guest.bin> <guest_config.h> <out.img>
       mkguestimg.py <guest.elf> <guest.bin> <out.img> --ram-size SIZE [--name NAME] [--uart ADDR]

The first form is Mobius's in-tree build: the VM's generated guest_config.h
gives its RAM size, virtual UART address and name, and the image area it must
fit. The second form needs no Mobius configuration (a guest built elsewhere,
docs/guest-image-format.md): SIZE is the guest RAM the binary was linked for
(bytes, or with a K / M / G suffix), NAME defaults to the ELF's file name,
ADDR to the virtual platform's UART (0xff000000). Mobius checks such an image
against its VM later (tools/checkguestimg.py, and the VMM at boot).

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

Linux VMs use header version 2 (kernel, initramfs and device tree as
separate sections): see mklinuximg.py.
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


def config(path, base=False):
    """(RAM size, vUART address, VM name[, RAM base]) from a VM's guest_config.h"""
    vals = {}
    for m in re.finditer(r"#define\s+(CFG_\w+)\s+(\S+)", open(path).read()):
        vals[m.group(1)] = m.group(2)
    try:
        r = (int(vals["CFG_RAM_SIZE"], 0), int(vals["CFG_UART_BASE"], 0), vals["CFG_VM_NAME"].strip('"'))
        return r + (int(vals["CFG_RAM_BASE"], 0),) if base else r
    except KeyError as e:
        sys.exit(f"mkguestimg: {path}: missing {e}")


def image_max(path):
    """The largest image (header included) the VM takes: CFG_IMAGE_MAX (vm.image_size), else its RAM size"""
    vals = dict(re.findall(r"#define\s+(CFG_\w+)\s+(\S+)", open(path).read()))
    return int(vals.get("CFG_IMAGE_MAX", vals.get("CFG_RAM_SIZE", "0")), 0)


def check_fits(tool, out, total, path):
    """Exit if an image of total bytes doesn't fit the VM's image area"""
    limit = image_max(path)
    if total > limit:
        sys.exit(f"{tool}: {out}: {total} bytes, but the VM's image area (vm.image_size, default memory.size) "
                 f"is {limit} bytes: raise vm.image_size")


VPLAT_UART = 0xFF000000                 # include/mobius/vplat_gicv2.h MOBIUS_VPLAT_UART


def parse_size(text):
    m = re.fullmatch(r"(0x[0-9a-fA-F]+|\d+)([KMG]?)", text.strip())
    if not m:
        sys.exit(f"mkguestimg: '{text}' is not a size (bytes, or with K / M / G)")
    return int(m.group(1), 0) << {"": 0, "K": 10, "M": 20, "G": 30}[m.group(2)]


def parse_args(argv):
    """(elf, bin, out, ram_size, uart_gpa, name, guest_config.h or None)"""
    pos, opt = [], {}
    it = iter(argv)
    for a in it:
        if a in ("--ram-size", "--name", "--uart"):
            opt[a] = next(it, None)
            if opt[a] is None:
                sys.exit(f"mkguestimg: {a} needs a value")
        elif a.startswith("--"):
            sys.exit(f"mkguestimg: unknown option {a}\n{__doc__}")
        else:
            pos.append(a)
    if len(pos) == 4 and not opt:
        elf, binf, cfg, out = pos
        ram_size, uart_gpa, name = config(cfg)
        return elf, binf, out, ram_size, uart_gpa, name, cfg
    if len(pos) == 3 and "--ram-size" in opt:
        elf, binf, out = pos
        name = opt.get("--name") or re.sub(r"\.elf$", "", elf.rsplit("/", 1)[-1])
        uart = int(opt["--uart"], 0) if "--uart" in opt else VPLAT_UART
        return elf, binf, out, parse_size(opt["--ram-size"]), uart, name, None
    sys.exit(__doc__)


def main():
    elf, binf, out, ram_size, uart_gpa, name, cfg = parse_args(sys.argv[1:])
    load, end, entry = elf_layout(elf)
    payload = open(binf, "rb").read()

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

    if cfg:
        check_fits("mkguestimg", out, HDR_SIZE + len(payload), cfg)
    with open(out, "wb") as f:
        f.write(hdr + payload)
    print(f"mkguestimg: {out}: '{name}' {len(payload)} bytes, load {load:#x}, entry {entry:#x}, "
          f"footprint {end - load:#x} of {ram_size:#x} RAM")


if __name__ == "__main__":
    main()
