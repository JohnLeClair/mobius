#!/usr/bin/env python3
# Copyright (c) 2026 John LeClair
"""
mobius-run-qemu - run a Mobius boot image (from mobius-build) in QEMU.

Usage: mobius-run-qemu <image.itb> [--qemu <qemu-system-aarch64>] [--gdb-port <port>]

QEMU starts the image the way U-Boot's bootm does on the board: every part
of the FIT image (mobius.bin, nova.img, config.dtb, each VM's image) at its
load address, then the boot shim. The board comes from the image's
configuration DTB, and its QEMU machine from the board data
(board/<board>/board.toml [qemu]): for the ZCU102, QEMU's own xlnx-zcu102
model, which standard QEMU has (Ubuntu: sudo apt install qemu-system-arm).

The Mobius console is this terminal: Ctrl-] then a VM's number switches VM,
Ctrl-] ? shows the console's keys, Ctrl-A x quits QEMU. A gdb UART
(debug.gdb), if the configuration has one, listens on TCP port 1234.

Needs: QEMU, mkimage and dumpimage (u-boot-tools), dtc (device-tree-compiler).
"""

import argparse
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import novacfg  # noqa: E402


def fail(msg):
    sys.exit(f"mobius-run-qemu: {msg}")


def need(prog, package):
    if not shutil.which(prog):
        fail(f"{prog} not found: install {package} (Ubuntu: sudo apt install {package})")


def main():
    ap = argparse.ArgumentParser(prog="mobius-run-qemu", description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    ap.add_argument("image")
    ap.add_argument("--qemu", default="qemu-system-aarch64")
    ap.add_argument("--gdb-port", type=int, default=1234)
    a = ap.parse_args()

    need("mkimage", "u-boot-tools")
    need("dumpimage", "u-boot-tools")
    need("dtc", "device-tree-compiler")
    if not shutil.which(a.qemu):
        fail(f"{a.qemu} not found: install QEMU (Ubuntu: sudo apt install qemu-system-arm)")
    if not os.path.isfile(a.image):
        fail(f"{a.image}: no such file")

    # The FIT's parts and their load addresses
    listing = subprocess.run(["mkimage", "-l", a.image], capture_output=True, text=True)
    if listing.returncode:
        fail(f"{a.image} is not a FIT image (mkimage -l: {listing.stderr.strip()})")
    parts = re.findall(r"Image (\d+) \((\S+)\)\n(?:.*\n)*?\s+Load Address:\s+(0x[0-9a-fA-F]+)", listing.stdout)
    names = [n for _, n, _ in parts]
    for want in ("mobius", "nova", "config"):
        if want not in names:
            fail(f"{a.image} has no '{want}' part: is it from mobius-build?")

    out = a.image + ".parts"
    os.makedirs(out, exist_ok=True)
    loaders = []
    for idx, name, load in parts:
        f = os.path.join(out, name)
        r = subprocess.run(["dumpimage", "-T", "flat_dt", "-p", idx, "-o", f, a.image], capture_output=True, text=True)
        if r.returncode:
            fail(f"dumpimage could not unpack part '{name}': {r.stderr.strip()}")
        loaders += ["-device", f"loader,file={f},addr={load},force-raw=on" + (",cpu-num=0" if name == "mobius" else "")]

    # The board, and its console and gdb UARTs, from the configuration DTB
    dts = subprocess.run(["dtc", "-q", "-I", "dtb", "-O", "dts", os.path.join(out, "config")],
                         capture_output=True, text=True).stdout
    m = re.search(r'mobius,board = "([^"]+)"', dts)
    if not m:
        fail(f"{a.image}: its 'config' part is not a Mobius configuration DTB")
    board = m.group(1)
    con = re.search(r'\bconsole \{\s*uart = "([^"]+)"', dts)
    gdb = re.search(r'\bgdb \{\s*uart = "([^"]+)"', dts)
    try:
        bd = novacfg.load_board(board)
    except novacfg.ConfigError as e:
        fail(f"board '{board}': {e}")
    if not bd.get("qemu_machine"):
        fail(f"board '{board}' has no QEMU model (QEMU has none of the Raspberry Pi boards Mobius "
             f"needs): see ROADMAP.md, 'Running in QEMU', for the qemu-virt board")

    nser = max([u["qemu_serial"] for u in novacfg.UARTS.values()] + [-1]) + 1
    serial = ["null"] * nser
    for name, u in novacfg.UARTS.items():
        if u["qemu_serial"] < 0:
            continue
        if con and name == con.group(1):
            serial[u["qemu_serial"]] = "mon:stdio"
        elif gdb and name == gdb.group(1):
            serial[u["qemu_serial"]] = f"tcp::{a.gdb_port},server,nowait"

    args = [a.qemu, "-M", bd["qemu_machine"], "-m", bd["qemu_memory"], "-nographic", "-no-reboot"] + \
           bd.get("qemu_args", "").split()
    for s in serial:
        args += ["-serial", s]
    args += loaders

    print(f"mobius-run-qemu: {os.path.basename(a.image)} on QEMU's {bd['qemu_machine'].split(',')[0]} "
          f"({board}): {', '.join(n for n in names if n not in ('fdt',))}")
    print("mobius-run-qemu: Ctrl-] then a VM's number switches VM, Ctrl-] ? shows the keys, Ctrl-A x quits QEMU"
          + (f"; gdb: target remote :{a.gdb_port}" if gdb else ""), flush=True)
    os.execvp(args[0], args)


if __name__ == "__main__":
    main()
