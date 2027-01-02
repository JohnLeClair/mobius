#!/usr/bin/env python3
# Copyright (c) 2026 John LeClair
"""
mobius-build - make a Mobius boot image (a U-Boot FIT) from a configuration,
your guest OS images and a Mobius release archive for your board.

Usage:
  mobius-build --config my.toml --release mobius-<board>-<version>.tar.gz \\
               [--out my.itb] [--fdt <board.dtb>] [--work <dir>]

  --config   the system's configuration (TOML): the board, the VMs, and
             where their OS images are (vm.image, or vm.linux.kernel and
             vm.linux.initramfs). Relative paths are from the configuration's
             folder, so a project folder can hold it and its images.
  --release  the release archive for the board (or the folder it unpacks to)
  --fdt      the board's device tree, for a board: U-Boot's bootm wants one
             in the FIT (Mobius doesn't use it); the one your U-Boot build
             made. Without it the image is for QEMU (mobius-run-qemu) only.
  --out      the FIT image to write, any name (default: the configuration's
             name, .itb, next to it: my-project/my.toml -> my-project/my.itb)
  --work     where to put the intermediate files (default: <out>.d)

What it does:
  1. reads the release's manifest.toml and checks every file's SHA-256, that
     the release is for the configuration's board, and that it reads the
     formats this tool writes;
  2. checks the configuration (tools/novacfg.py) and that the chosen shim
     has every feature it uses (shim-debug.bin when debug.gdb is set);
  3. writes the configuration DTB (dtc) and the boot parameter block, and
     makes mobius.bin from the release's shim;
  4. checks each prebuilt guest image against its VM, and packs each Linux
     VM (kernel + generated device tree + initramfs);
  5. packs mobius.bin, nova.img, config.dtb and the guest images into the
     FIT (mkimage), and prints how to boot it.

Needs: Python 3, dtc (device-tree-compiler) and mkimage (u-boot-tools).
"""

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import tarfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import novacfg  # noqa: E402

TOOL_FORMATS = {"config_dtb": "mobius,config-v1", "boot_params": 1, "nova_image": 1}


def fail(msg):
    sys.exit(f"mobius-build: {msg}")


def run(args, what):
    r = subprocess.run(args, capture_output=True, text=True)
    if r.returncode:
        fail(f"{what} failed:\n{r.stdout}{r.stderr}")
    return r.stdout


def need_program(name, package):
    if not shutil.which(name):
        fail(f"{name} not found: install {package} (Ubuntu: sudo apt install {package})")


def open_release(path, work):
    """The release folder and its manifest; an archive is unpacked into <work>/release"""
    if os.path.isdir(path):
        root = path
    else:
        dest = os.path.join(work, "release")
        os.makedirs(dest, exist_ok=True)
        with tarfile.open(path) as tar:
            names = tar.getnames()
            tops = {n.split("/")[0] for n in names}
            for m in tar.getmembers():
                if m.name.startswith("/") or ".." in m.name.split("/") or not (m.isfile() or m.isdir()):
                    fail(f"{path}: unexpected entry '{m.name}' in the archive")
            if len(tops) != 1:
                fail(f"{path}: not a Mobius release archive (one top folder expected)")
            tar.extractall(dest)
        root = os.path.join(dest, tops.pop())

    mpath = os.path.join(root, "manifest.toml")
    if not os.path.isfile(mpath):
        fail(f"{path}: no manifest.toml: not a Mobius release")
    with open(mpath, "rb") as f:
        man = novacfg.tomllib.load(f)

    for entry in man.get("file", []):
        p = os.path.join(root, entry["name"])
        if not os.path.isfile(p):
            fail(f"release: {entry['name']} is missing")
        if hashlib.sha256(open(p, "rb").read()).hexdigest() != entry["sha256"]:
            fail(f"release: {entry['name']} doesn't match its SHA-256 in manifest.toml")
    return root, man


def check_release(man, c):
    rel, fmt, lay = man["release"], man["formats"], man["layout"]
    if rel["board"] != c["board"]:
        fail(f"the release is for board '{rel['board']}', the configuration for '{c['board']}'")
    if TOOL_FORMATS["config_dtb"] not in fmt["config_dtb"]:
        fail(f"the release reads configuration DTB formats {fmt['config_dtb']}, this tool writes "
             f"'{TOOL_FORMATS['config_dtb']}': use a matching tool and release")
    for k in ("boot_params", "nova_image"):
        if fmt[k] != TOOL_FORMATS[k]:
            fail(f"the release's {k} format is version {fmt[k]}, this tool's {TOOL_FORMATS[k]}")
    ours = {"config_dtb_offset": novacfg.CONFIG_DTB_OFF, "config_dtb_max": novacfg.CONFIG_DTB_MAX,
            "nova_image_offset": novacfg.NOVA_IMG_OFF, "vmm_areas_offset": novacfg.VMM_AREA_OFF,
            "vmm_area_size": novacfg.VMM_AREA, "ring_area_size": novacfg.RING_AREA,
            "boot_image_reserve": novacfg.IMAGE_RESERVE}
    for k, v in ours.items():
        if lay.get(k) != v:
            fail(f"the release's layout.{k} is {lay.get(k)}, this tool's {v}: use a matching tool and release")
    if len(c["vms"]) > lay["max_vms"]:
        fail(f"{len(c['vms'])} VMs, but the release takes at most {lay['max_vms']}")


def pick_shim(man, c):
    want = set()
    for v in c["vms"]:
        want.add(v["os"])
        if v["vsock_cid"]:
            want.add("vsock")
        if v["vnics"]:
            want.add("vnet")
        if v["devices"]:
            want.add("passthrough")
        if any(d["edge"] for d in v["devices"]):
            want.add("edge-interrupts")     # e.g. rp1 (MIP0's outputs): a VMM from before 0.3.0 routes them as level
    if c["bd"]["gic"] == "gicv3":
        want.add("vgicv3")                  # the virtual GICv3: a VMM from before 0.4.0 has only the GICv2 view
    want.add("virtio-console")
    gdb = c["gdb"] in novacfg.UARTS
    if gdb:
        want.add("gdb")
    kind = "debug" if gdb else "release"
    entry = next((f for f in man["file"] if f.get("kind") == kind), None)
    if not entry:
        fail(f"the release has no {kind} shim")
    missing = sorted(want - set(entry.get("features", [])))
    if missing:
        fail(f"{entry['name']} doesn't support {', '.join(missing)}, which the configuration uses")
    return entry["name"]


def main():
    ap = argparse.ArgumentParser(prog="mobius-build", description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    ap.add_argument("--config", required=True)
    ap.add_argument("--release", required=True)
    ap.add_argument("--fdt")
    ap.add_argument("--out")
    ap.add_argument("--work")
    a = ap.parse_args()

    if not a.out:
        a.out = os.path.splitext(a.config)[0] + ".itb"
    need_program("dtc", "device-tree-compiler")
    need_program("mkimage", "u-boot-tools")
    work = os.path.abspath(a.work or a.out + ".d")
    gen = os.path.join(work, "gen")
    os.makedirs(gen, exist_ok=True)
    if a.fdt and not os.path.isfile(a.fdt):
        fail(f"--fdt {a.fdt}: no such file")

    # 1-2. the release and the configuration
    root, man = open_release(os.path.abspath(a.release), work)
    try:
        c = novacfg.load(a.config)
    except (novacfg.ConfigError, OSError) as e:
        fail(f"{a.config}: {e}")
    except Exception as e:                      # TOML syntax errors (tomllib or minitoml)
        fail(f"{a.config}: {e}")
    c["src"] = a.config
    check_release(man, c)
    shim = pick_shim(man, c)

    # 3. configuration DTB, boot parameters, mobius.bin
    novacfg.emit(c, gen)
    dtb = os.path.join(work, "config.dtb")
    run(["dtc", "-q", "-I", "dts", "-O", "dtb", "-o", dtb, os.path.join(gen, "config.dts")], "dtc")
    if os.path.getsize(dtb) > novacfg.CONFIG_DTB_MAX:
        fail("the configuration DTB is larger than its area")
    run([sys.executable, os.path.join(HERE, "setbootparams.py"), os.path.join(root, shim),
         os.path.join(gen, "boot_params.bin"), os.path.join(work, "mobius.bin")], "setbootparams")
    shutil.copyfile(os.path.join(root, "nova.img"), os.path.join(work, "nova.img"))

    # 4. guest images
    for v in c["vms"]:
        out = os.path.join(work, f"{v['name']}.img")
        cfg = os.path.join(gen, v["name"], "guest_config.h")
        if v["image"]:
            run([sys.executable, os.path.join(HERE, "checkguestimg.py"), v["image"], cfg, out],
                f"VM '{v['name']}': its image {v['image']}")
        elif v["os"] == "linux":
            run([sys.executable, os.path.join(HERE, "mklinuximg.py"), v["kernel"], v["initramfs"],
                 os.path.join(gen, v["name"], "linux.dts"), cfg, out, os.path.join(work, f"{v['name']}.dtb")],
                f"VM '{v['name']}': packing Linux")
        else:
            fail(f"VM '{v['name']}': no image (vm.image) to use")

    # 5. the FIT
    its = os.path.join(work, "mobius.its")
    # Without --fdt the FIT's fdt part (only for bootm) is the configuration DTB: fine for QEMU
    fdt = os.path.abspath(a.fdt) if a.fdt else dtb
    run([sys.executable, os.path.join(HERE, "mkits.py"), work, fdt, its], "mkits")
    run(["mkimage", "-f", its, os.path.abspath(a.out)], "mkimage")
    size = os.path.getsize(a.out)
    if size > c["fit_size"]:
        fail(f"{a.out} is {size} bytes, more than boot.fit_size ({c['fit_size']}): raise boot.fit_size")

    r = man["release"]
    print(f"mobius-build: {a.out}: {size} bytes")
    print(f"mobius-build:   Mobius {r['version']} for {r['board']} ({shim}), NOVA {man['nova']['commit'][:8]}, "
          f"{len(c['vms'])} VM(s): {', '.join(v['name'] for v in c['vms'])}")
    if not r.get("hardware_tested"):
        print(f"mobius-build:   note: this release was not run on a {r['board']} board before it was published")
    if a.fdt:
        print(f"mobius-build:   U-Boot: load {os.path.basename(a.out)} at {c['fit_addr']:#x} (boot.fit_addr), then "
              f"bootm {c['fit_addr']:#x}")
    else:
        print(f"mobius-build:   for QEMU (no --fdt): mobius-run-qemu {a.out}")


if __name__ == "__main__":
    main()
