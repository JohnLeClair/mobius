<!-- Copyright (c) 2026 John LeClair -->
# The Möbius boot parameter block

The boot shim (the start of `mobius.bin`) runs first, before NOVA and before anything
can read the configuration DTB ([config-dtb.md](config-dtb.md)). What it
needs to know about one configuration is in the **boot parameter block**:
1 KiB at **offset 0x40 of `mobius.bin`**, right after the arm64 Image
header. The C definition is `include/mobius/boot_params.h`.

The shim is position independent and **built once per board**
(`build/shim.bin`, with an empty block). For each configuration:
1. `tools/novacfg.py` writes the filled-in block, `gen/boot_params.bin`;
2. `tools/setbootparams.py shim.bin boot_params.bin mobius.bin` writes it
   over the empty one. It checks that `shim.bin` has an empty block of the
   same version, and that the new block is filled in.

So every configuration of a board uses the same shim, root task and VMM;
only this block and the configuration DTB differ.

## What the shim does with it

| Check | If it fails, the shim prints (and returns to U-Boot) |
|---|---|
| the image starts 2 MiB aligned | `mobius: wrong load address: mobius.bin must start 2 MiB aligned (at boot.image_addr).` |
| magic, version, `size`, a NOVA address | `mobius: no boot parameters for a configuration in this image ...` (for example a board's `shim.bin` booted as it is) |
| NOVA's address 16 MiB aligned | `mobius: the boot parameters' NOVA address is not 16 MiB aligned.` |
| each guest image is at its address and fits | `mobius: no guest image for VM 'freertos1' at its image_addr. ...` or `... is larger than its VM's image area ...` |

| the NOVA part, `nova.img`, 8.5 MiB above the start of `mobius.bin` (below) | `mobius: no NOVA part (nova.img) 8.5 MiB above the start of mobius.bin.` |

Then it copies NOVA from `nova.img` to `nova_phys`, gives NOVA the command
line, cleans the caches over NOVA, itself and each listed guest image, and
starts NOVA at `nova_phys` + the entry offset from `nova.img`'s header.

Its messages go to the block's early UART, or the board's first UART
(`CFG_BOARD_CONSOLE_PHYS` in `gen/boot_config.h`) if that is 0.

## Format, version 1

All fields little-endian. Offsets are from the start of the block (add 0x40
for the offset in `mobius.bin`).

| Offset | Size | Field | Meaning |
|---|---|---|---|
| 0x00 | 8 | `magic` | `0x5250544f4f42424d` ("MBBOOTPR") |
| 0x08 | 4 | `version` | 1 |
| 0x0c | 4 | `size` | bytes used from the start of the block; 0 in an empty block |
| 0x10 | 8 | `nova_phys` | where NOVA is copied to: 16 MiB aligned, 64 MiB of RAM (`nova.load_addr`) |
| 0x18 | 8 | `early_uart` | the UART for the shim's messages (`vmm.console`'s address); 0 = the board's first UART |
| 0x20 | 4 | `num_images` | guest images to check, at most 8 |
| 0x24 | 4 | `reserved` | 0 |
| 0x28 | 8 × 48 | `images` | per VM: `addr` (u64, `vm.image_addr`), `max` (u64, `vm.image_size`), `name` (32 bytes, NUL-terminated) |
| 0x1a8 | 256 | `cmdline` | NOVA's command line (`nova.cmdline`), NUL-terminated |

The rest of the 1 KiB is 0. Later versions only add fields after
`cmdline`, and say so with a larger `size`; a change older shims can't
handle gets a new `version`.

## The NOVA part: `nova.img`

NOVA is not in `mobius.bin`. It is GPL-2.0, and the shim and root task
are not, so it is a file of its own: `nova.img` (`tools/mknovaimg.py`),
NOVA's raw binary **unchanged** after a 64-byte header. In `mobius.itb` it
is the loadable `nova`; from separate files, load it yourself.

It is loaded at **`boot.image_addr` + 8.5 MiB** (at most 512 KiB, header
included): in the boot image's 16 MiB reserve, after the configuration DTB
(8 MiB) and before the VMM areas (9 MiB). That is below U-Boot's `ram_top`
on every board, which NOVA's own address may not be (0xF800_0000 on the Pi
4B), so the shim copies NOVA from there to `nova_phys`.

| Offset | Size | Field | Meaning |
|---|---|---|---|
| 0x00 | 8 | `magic` | `0x564e535549424f4d` ("MOBIUSNV") |
| 0x08 | 4 | `version` | 1 |
| 0x0c | 4 | `hdr_size` | 64 |
| 0x10 | 8 | `size` | NOVA's binary, in bytes (the file pads it to 16) |
| 0x18 | 8 | `entry` | NOVA's entry point from the start of its binary |
| 0x20 | 32 | `desc` | e.g. `"NOVA 144ddf12"`: the NOVA commit it was built from |
| 0x40 | `size` | | NOVA's binary (`objcopy -O binary` of its ELF) |

Because the header gives the size and entry point, the shim doesn't depend
on which NOVA build it starts: `shim.bin` is the same file for every
configuration of a board.

## Relation to the other files

| File | Who reads it | When |
|---|---|---|
| boot parameter block (in `mobius.bin`) | the boot shim | before NOVA |
| `nova.img` | the boot shim (copies it) | before NOVA |
| `config.dtb` ([config-dtb.md](config-dtb.md)) | the root task | after NOVA started it |
| `<vm>.img` | the shim (header) and the VMM | before NOVA, and when the VM is loaded |

The block and the DTB repeat a few values (the image addresses and sizes):
`novacfg.py` writes both from the same configuration.
