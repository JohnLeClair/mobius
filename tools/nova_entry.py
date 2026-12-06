#!/usr/bin/env python3
"""Print NOVA's entry point after relocating its image to <load_phys>.

The relocated entry is: e_entry - (lowest p_paddr of a non-empty PT_LOAD) + load_phys
Usage: nova_entry.py <nova-elf> <load_phys>
"""
import struct
import sys

def main():
    path, load = sys.argv[1], int(sys.argv[2], 0)
    with open(path, "rb") as f:
        d = f.read()
    if d[:4] != b"\x7fELF" or d[4] != 2:
        sys.exit("nova_entry: not an ELF64 file")
    entry, phoff = struct.unpack_from("<QQ", d, 0x18)
    phentsize, phnum = struct.unpack_from("<HH", d, 0x36)
    low = None
    for i in range(phnum):
        p_type, _, _, _, p_paddr, p_filesz = struct.unpack_from("<IIQQQQ", d, phoff + i * phentsize)
        if p_type == 1 and p_filesz:
            low = p_paddr if low is None else min(low, p_paddr)
    if low is None or not low <= entry:
        sys.exit("nova_entry: no loadable segment below the entry point")
    print(hex(entry - low + load))

main()
