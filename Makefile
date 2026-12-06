#
# NOVA microhypervisor + FreeRTOS guest for the Xilinx ZCU102
#
#   make                 build build/nova-freertos.{elf,bin} and build/freertos-guest.img
#   make qemu            boot it in QEMU (xlnx-zcu102 machine, EL2 enabled)
#   make CONFIG=my.toml  use another partition configuration
#   make bootbin         SD-card BOOT.BIN (U-Boot at EL2) + image in build/sd/
#   make clean
#
# The partition layout (physical core, guest RAM, console, ...) is defined in
# the TOML file and turned into headers / make variables by tools/novacfg.py.
#

CONFIG    ?= config/zcu102-freertos.toml
BUILD     ?= build

# Two toolchains (the programs are never linked together, see README):
#   NOVA_CROSS  NOVA itself: GCC >= 14.4 / binutils >= 2.45, as NOVA requires
#               (Arm GNU Toolchain 15.2.Rel1, installed as described in README)
#   CROSS       FreeRTOS guest, VMM and boot shim: the Vitis 2024.2 GCC 13.3
VITIS     ?= /tools/Xilinx/Vitis/2024.2
CROSS     ?= $(VITIS)/gnu/aarch64/lin/aarch64-none/bin/aarch64-none-elf-
ARM_GCC   ?= $(HOME)/tools/arm-gnu-toolchain-15.2.rel1-x86_64-aarch64-none-elf
NOVA_CROSS ?= $(ARM_GCC)/bin/aarch64-none-elf-
FREERTOS  ?= $(VITIS)/data/embeddedsw/ThirdParty/bsp/freertos10_xilinx_v1_16/src/Source
QEMU      ?= qemu-system-aarch64
QEMU_SECS ?= 0

CC        := $(CROSS)gcc
OBJCOPY   := $(CROSS)objcopy
READELF   := $(CROSS)readelf
PYTHON    ?= python3

GEN       := $(BUILD)/gen
NOVA_BLD  := $(abspath $(BUILD)/nova)

.DEFAULT_GOAL := all

# Generated from the TOML (make re-reads config.mk after regenerating). The
# generator only rewrites files whose content changed, so objects are rebuilt
# only when the configuration really changes; the stamp tracks freshness.
-include $(GEN)/config.mk
$(GEN)/.stamp: $(CONFIG) tools/novacfg.py tools/minitoml.py
	$(PYTHON) tools/novacfg.py $(CONFIG) $(GEN)
	@touch $@
$(GEN)/config.mk $(GEN)/vmm_config.h $(GEN)/guest_config.h $(GEN)/boot_config.h: $(GEN)/.stamp ;

BOARD     ?= xilinx_zynq_zcu102
NOVA_ELF  := $(NOVA_BLD)/aarch64-$(BOARD)-nova
NOVA_BIN  := $(BUILD)/nova.bin

COMMON_CFLAGS := -march=armv8-a -mtune=cortex-a53 -O2 -g -std=gnu11 -ffreestanding -fno-pic -fno-common \
                 -fno-stack-protector -fno-asynchronous-unwind-tables -mgeneral-regs-only \
                 -Wall -Wextra -Wno-unused-parameter -Icommon -I$(GEN)

all: $(BUILD)/nova-freertos.bin $(BUILD)/freertos-guest.img
	@echo
	@echo "Boot image : $(BUILD)/nova-freertos.bin (load at $(BOOT_IMAGE_PHYS), enter at EL2/EL3)"
	@echo "Guest image: $(BUILD)/freertos-guest.img (load at $(BOOT_GUEST_PHYS))"
	@echo "Run in QEMU: make qemu"

# ---------------------------------------------------------------------------
# NOVA
# ---------------------------------------------------------------------------
.PHONY: nova
nova: $(NOVA_ELF)

# NOVA is built unmodified from the NOVA/ submodule with its own makefile and
# NOVA_CROSS. A change of NOVA_CROSS rebuilds NOVA from scratch (its makefile
# doesn't track the compiler).
$(NOVA_ELF): $(GEN)/config.mk FORCE
	@test -x $(NOVA_CROSS)gcc || { echo "*** NOVA compiler not found: $(NOVA_CROSS)gcc"; \
	    echo "*** Install the Arm GNU Toolchain 15.2.Rel1 (see README.md, 'Toolchains') or set NOVA_CROSS=..."; exit 1; }
	@mkdir -p $(NOVA_BLD)
	@echo '$(NOVA_CROSS)' | cmp -s - $(NOVA_BLD)/.cross || { rm -rf $(NOVA_BLD); mkdir -p $(NOVA_BLD); echo '$(NOVA_CROSS)' > $(NOVA_BLD)/.cross; }
	$(MAKE) -C NOVA ARCH=aarch64 BOARD=$(BOARD) PREFIX_aarch64=$(NOVA_CROSS) BLD_DIR=$(NOVA_BLD) $(NOVA_ELF)

$(NOVA_BIN): $(NOVA_ELF)
	$(NOVA_CROSS)objcopy -O binary $< $@

# NOVA's entry point after relocation to NOVA_PHYS (entry - lowest loaded physical address)
NOVA_ENTRY = $(shell $(PYTHON) tools/nova_entry.py $(NOVA_ELF) $(NOVA_PHYS))

# ---------------------------------------------------------------------------
# FreeRTOS guest (kernel + ARM_CA53 port files straight from Vitis)
# ---------------------------------------------------------------------------
GUEST_BLD  := $(BUILD)/guest
FRT_PORT   := $(FREERTOS)/portable/GCC/ARM_CA53

GUEST_CFLAGS := $(COMMON_CFLAGS) -mstrict-align -Iguest -Iguest/port -I$(FREERTOS)/include -I$(FRT_PORT)

GUEST_C   := $(FREERTOS)/tasks.c $(FREERTOS)/queue.c $(FREERTOS)/list.c $(FREERTOS)/timers.c \
             $(FREERTOS)/event_groups.c $(FREERTOS)/stream_buffer.c $(FREERTOS)/portable/MemMang/heap_4.c \
             guest/port/port_nova.c guest/platform.c guest/app/main.c common/lib.c
GUEST_S   := $(FRT_PORT)/port_asm_vectors.S $(FRT_PORT)/portASM.S guest/crt0.S
GUEST_OBJ := $(addprefix $(GUEST_BLD)/,$(addsuffix .o,$(notdir $(basename $(GUEST_C) $(GUEST_S)))))

vpath %.c $(sort $(dir $(GUEST_C)))
vpath %.S $(sort $(dir $(GUEST_S)))

$(GUEST_BLD)/%.o: %.c $(GEN)/guest_config.h guest/FreeRTOSConfig.h | $(GUEST_BLD)
	$(CC) $(GUEST_CFLAGS) -c $< -o $@

$(GUEST_BLD)/%.o: %.S $(GEN)/guest_config.h | $(GUEST_BLD)
	$(CC) $(GUEST_CFLAGS) -c $< -o $@

$(GUEST_BLD)/guest.ld: guest/guest.ld.S $(GEN)/guest_config.h | $(GUEST_BLD)
	$(CC) -E -P -x c -I$(GEN) $< -o $@

$(GUEST_BLD)/guest.elf: $(GUEST_OBJ) $(GUEST_BLD)/guest.ld
	$(CC) -nostdlib -static -Wl,--build-id=none -Wl,--gc-sections -Wl,-T,$(GUEST_BLD)/guest.ld -Wl,-Map,$(GUEST_BLD)/guest.map $(GUEST_OBJ) -lgcc -o $@

$(GUEST_BLD)/guest.bin: $(GUEST_BLD)/guest.elf
	$(OBJCOPY) -O binary $< $@

# Separate guest image: header (load/entry/size/checksum/layout) + flat binary
$(BUILD)/freertos-guest.img: $(GUEST_BLD)/guest.elf $(GUEST_BLD)/guest.bin $(GEN)/guest_config.h tools/mkguestimg.py
	$(PYTHON) tools/mkguestimg.py $(GUEST_BLD)/guest.elf $(GUEST_BLD)/guest.bin $(GEN)/guest_config.h $@

.PHONY: guest
guest: $(BUILD)/freertos-guest.img

# ---------------------------------------------------------------------------
# VMM (NOVA root task)
# ---------------------------------------------------------------------------
VMM_BLD    := $(BUILD)/vmm
VMM_CFLAGS := $(COMMON_CFLAGS) -mno-outline-atomics -Ivmm
VMM_SRC    := vmm/main.c vmm/console.c vmm/vdev.c common/lib.c vmm/start.S
VMM_OBJ    := $(addprefix $(VMM_BLD)/,$(addsuffix .o,$(notdir $(basename $(VMM_SRC)))))

$(VMM_BLD)/%.o: vmm/%.c $(GEN)/vmm_config.h vmm/*.h | $(VMM_BLD)
	$(CC) $(VMM_CFLAGS) -c $< -o $@

$(VMM_BLD)/lib.o: common/lib.c common/lib.h | $(VMM_BLD)
	$(CC) $(VMM_CFLAGS) -c $< -o $@

$(VMM_BLD)/start.o: vmm/start.S | $(VMM_BLD)
	$(CC) $(VMM_CFLAGS) -c $< -o $@

$(BUILD)/root.elf: $(VMM_OBJ) vmm/vmm.ld
	$(CC) -nostdlib -static -Wl,--build-id=none -Wl,-z,max-page-size=4096 -Wl,-T,vmm/vmm.ld -Wl,-Map,$(VMM_BLD)/root.map $(VMM_OBJ) -lgcc -o $@

# ---------------------------------------------------------------------------
# Boot image: shim + Multiboot v2 info + root task + NOVA
# ---------------------------------------------------------------------------
$(BUILD)/shim.o: boot/shim.S $(GEN)/boot_config.h $(BUILD)/root.elf $(NOVA_BIN)
	$(CC) -I$(GEN) -DNOVA_ENTRY=$(NOVA_ENTRY) -DROOT_ELF='"$(BUILD)/root.elf"' -DNOVA_BIN='"$(NOVA_BIN)"' -c $< -o $@

$(BUILD)/nova-freertos.elf: $(BUILD)/shim.o boot/shim.ld
	$(CC) -nostdlib -static -Wl,--build-id=none -Wl,--defsym=BOOT_IMAGE_PHYS=$(BOOT_IMAGE_PHYS) -Wl,-T,boot/shim.ld $< -o $@

$(BUILD)/nova-freertos.bin: $(BUILD)/nova-freertos.elf
	$(OBJCOPY) -O binary $< $@

# ---------------------------------------------------------------------------
# SD-card BOOT.BIN: FSBL, PMUFW, ATF (EL3) and U-Boot at EL2 from the Vitis ZCU102 base
# platform. NOVA must be entered at EL2, so U-Boot has to run there (not at EL1).
# No bitstream: the design doesn't use the PL.
# ---------------------------------------------------------------------------
BOOTGEN   ?= $(VITIS)/bin/bootgen
BASE_BOOT ?= $(VITIS)/base_platforms/xilinx_zcu102_base_202420_1/sw/xilinx_zcu102_base_202420_1/boot

.PHONY: bootbin
bootbin: $(BUILD)/sd/BOOT.BIN $(BUILD)/sd/nova-freertos.bin $(BUILD)/sd/freertos-guest.img
	@echo
	@echo "Copy BOOT.BIN, nova-freertos.bin and freertos-guest.img from $(BUILD)/sd/ to the SD card's FAT partition."

$(BUILD)/sd/boot.bif: Makefile
	@mkdir -p $(@D)
	printf '%s\n' 'the_ROM_image:' '{' \
	  '  [bootloader, destination_cpu=a53-0] $(BASE_BOOT)/fsbl.elf' \
	  '  [pmufw_image] $(BASE_BOOT)/pmufw.elf' \
	  '  [destination_cpu=a53-0, exception_level=el-3, trustzone] $(BASE_BOOT)/bl31.elf' \
	  '  [load=0x00100000] $(BASE_BOOT)/system.dtb' \
	  '  [destination_cpu=a53-0, exception_level=el-2] $(BASE_BOOT)/u-boot.elf' \
	  '}' > $@

$(BUILD)/sd/BOOT.BIN: $(BUILD)/sd/boot.bif
	$(BOOTGEN) -arch zynqmp -image $< -o $@ -w on

$(BUILD)/sd/nova-freertos.bin: $(BUILD)/nova-freertos.bin
	@mkdir -p $(@D)
	cp $< $@

$(BUILD)/sd/freertos-guest.img: $(BUILD)/freertos-guest.img
	@mkdir -p $(@D)
	cp $< $@

# ---------------------------------------------------------------------------
# QEMU (upstream xlnx-zcu102 model with EL2; UART0 and UART1 both on stdio)
# ---------------------------------------------------------------------------
# Guest image QEMU loads at boot.guest_addr (override to try another guest build)
QEMU_GUEST ?= $(BUILD)/freertos-guest.img

QEMU_ARGS := -M xlnx-zcu102,virtualization=on -m 4G -nographic -no-reboot \
             -chardev stdio,id=con,mux=on,signal=off -serial chardev:con -serial chardev:con -mon chardev=con \
             -device loader,file=$(BUILD)/nova-freertos.elf,cpu-num=0 \
             -device loader,file=$(QEMU_GUEST),addr=$(BOOT_GUEST_PHYS),force-raw=on

.PHONY: qemu
qemu: $(BUILD)/nova-freertos.bin $(BUILD)/freertos-guest.img
ifeq ($(QEMU_SECS),0)
	$(QEMU) $(QEMU_ARGS)
else
	-timeout --foreground $(QEMU_SECS) $(QEMU) $(QEMU_ARGS)
endif

$(GUEST_BLD) $(VMM_BLD):
	mkdir -p $@

.PHONY: all clean FORCE
FORCE:

clean:
	rm -rf $(BUILD)
