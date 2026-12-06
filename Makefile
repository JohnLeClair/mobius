#
# NOVA microhypervisor + FreeRTOS guest for the Xilinx ZCU102
#
#   make                 build build/mobius.{elf,bin} and one build/<vm>.img per VM
#   make qemu            boot it in QEMU (xlnx-zcu102 machine, EL2 enabled)
#   make CONFIG=my.toml  use another partition configuration
#   make bootbin         SD-card BOOT.BIN (U-Boot at EL2) + images in build/sd/
#   make clean
#
# The VMs ([[vm]] entries: physical core, guest RAM, console, application, ...)
# are defined in the TOML file and turned into headers / make variables by
# tools/novacfg.py.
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
$(GEN)/config.mk $(GEN)/vmm_config.h $(GEN)/boot_config.h $(GEN)/boot_guests.inc: $(GEN)/.stamp ;
$(GEN)/%/guest_config.h: $(GEN)/.stamp ;

BOARD     ?= xilinx_zynq_zcu102
NOVA_ELF  := $(NOVA_BLD)/aarch64-$(BOARD)-nova
NOVA_BIN  := $(BUILD)/nova.bin

COMMON_CFLAGS := -march=armv8-a -mtune=cortex-a53 -O2 -g -std=gnu11 -ffreestanding -fno-pic -fno-common \
                 -fno-stack-protector -fno-asynchronous-unwind-tables -mgeneral-regs-only \
                 -Wall -Wextra -Wno-unused-parameter -Icommon -I$(GEN)

all: $(BUILD)/mobius.bin guest
	@echo
	@echo "Boot image : $(BUILD)/mobius.bin (load at $(BOOT_IMAGE_PHYS), enter at EL2/EL3)"
	@$(foreach v,$(VMS),echo "Guest image: $(BUILD)/$(v).img (load at $(VM_$(v)_IMAGE_ADDR))";)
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
# FreeRTOS guests (kernel + ARM_CA53 port files straight from Vitis), one per
# [[vm]]. Each VM is built in $(BUILD)/<vm>/guest/ with its own generated
# $(GEN)/<vm>/guest_config.h and its own application directory (vm.app), and
# packaged as $(BUILD)/<vm>.img (header + flat binary, tools/mkguestimg.py).
# Object files keep their source paths, so two applications may both have a
# main.c; FreeRTOS sources go under freertos/.
# ---------------------------------------------------------------------------
FRT_PORT     := $(FREERTOS)/portable/GCC/ARM_CA53
GUEST_CFLAGS := $(COMMON_CFLAGS) -mstrict-align -Iguest -Iguest/port -I$(FREERTOS)/include -I$(FRT_PORT)

GUEST_SRC := $(FREERTOS)/tasks.c $(FREERTOS)/queue.c $(FREERTOS)/list.c $(FREERTOS)/timers.c \
             $(FREERTOS)/event_groups.c $(FREERTOS)/stream_buffer.c $(FREERTOS)/portable/MemMang/heap_4.c \
             $(FRT_PORT)/port_asm_vectors.S $(FRT_PORT)/portASM.S \
             guest/port/port_nova.c guest/platform.c guest/crt0.S common/lib.c

guest_obj = $(addprefix $(BUILD)/$(1)/guest/,$(addsuffix .o,$(basename $(patsubst $(FREERTOS)/%,freertos/%,$(2)))))

define GUEST_template
$(1)_BLD := $(BUILD)/$(1)/guest
$(1)_OBJ := $$(call guest_obj,$(1),$(GUEST_SRC) $$(wildcard $(VM_$(1)_APP)/*.c))
$(1)_DEP := $(GEN)/$(1)/guest_config.h guest/FreeRTOSConfig.h

$$($(1)_BLD)/freertos/%.o: $(FREERTOS)/%.c $$($(1)_DEP)
	@mkdir -p $$(@D)
	$(CC) $(GUEST_CFLAGS) -I$(GEN)/$(1) -c $$< -o $$@
$$($(1)_BLD)/freertos/%.o: $(FREERTOS)/%.S $$($(1)_DEP)
	@mkdir -p $$(@D)
	$(CC) $(GUEST_CFLAGS) -I$(GEN)/$(1) -c $$< -o $$@
$$($(1)_BLD)/%.o: %.c $$($(1)_DEP)
	@mkdir -p $$(@D)
	$(CC) $(GUEST_CFLAGS) -I$(GEN)/$(1) -c $$< -o $$@
$$($(1)_BLD)/%.o: %.S $$($(1)_DEP)
	@mkdir -p $$(@D)
	$(CC) $(GUEST_CFLAGS) -I$(GEN)/$(1) -c $$< -o $$@

$$($(1)_BLD)/guest.ld: guest/guest.ld.S $(GEN)/$(1)/guest_config.h
	@mkdir -p $$(@D)
	$(CC) -E -P -x c -I$(GEN)/$(1) $$< -o $$@

$$($(1)_BLD)/guest.elf: $$($(1)_OBJ) $$($(1)_BLD)/guest.ld
	$(CC) -nostdlib -static -Wl,--build-id=none -Wl,--gc-sections -Wl,-T,$$($(1)_BLD)/guest.ld -Wl,-Map,$$($(1)_BLD)/guest.map $$($(1)_OBJ) -lgcc -o $$@

$$($(1)_BLD)/guest.bin: $$($(1)_BLD)/guest.elf
	$(OBJCOPY) -O binary $$< $$@

$(BUILD)/$(1).img: $$($(1)_BLD)/guest.elf $$($(1)_BLD)/guest.bin $(GEN)/$(1)/guest_config.h tools/mkguestimg.py
	$(PYTHON) tools/mkguestimg.py $$($(1)_BLD)/guest.elf $$($(1)_BLD)/guest.bin $(GEN)/$(1)/guest_config.h $$@

$(BUILD)/sd/$(1).img: $(BUILD)/$(1).img
	@mkdir -p $$(@D)
	cp $$< $$@
endef

$(foreach v,$(VMS),$(eval $(call GUEST_template,$(v))))

GUEST_IMGS := $(foreach v,$(VMS),$(BUILD)/$(v).img)

.PHONY: guest
guest: $(GUEST_IMGS)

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

$(VMM_BLD)/start.o: vmm/start.S $(GEN)/vmm_config.h | $(VMM_BLD)
	$(CC) $(VMM_CFLAGS) -c $< -o $@

$(BUILD)/root.elf: $(VMM_OBJ) vmm/vmm.ld
	$(CC) -nostdlib -static -Wl,--build-id=none -Wl,-z,max-page-size=4096 -Wl,-T,vmm/vmm.ld -Wl,-Map,$(VMM_BLD)/root.map $(VMM_OBJ) -lgcc -o $@

# ---------------------------------------------------------------------------
# Boot image: shim + Multiboot v2 info + root task + NOVA
# ---------------------------------------------------------------------------
$(BUILD)/shim.o: boot/shim.S $(GEN)/boot_config.h $(GEN)/boot_guests.inc $(BUILD)/root.elf $(NOVA_BIN)
	$(CC) -I$(GEN) -DNOVA_ENTRY=$(NOVA_ENTRY) -DROOT_ELF='"$(BUILD)/root.elf"' -DNOVA_BIN='"$(NOVA_BIN)"' -c $< -o $@

$(BUILD)/mobius.elf: $(BUILD)/shim.o boot/shim.ld
	$(CC) -nostdlib -static -Wl,--build-id=none -Wl,--defsym=BOOT_IMAGE_PHYS=$(BOOT_IMAGE_PHYS) -Wl,-T,boot/shim.ld $< -o $@

$(BUILD)/mobius.bin: $(BUILD)/mobius.elf
	$(OBJCOPY) -O binary $< $@

# ---------------------------------------------------------------------------
# SD-card BOOT.BIN: FSBL, PMUFW, ATF (EL3) and U-Boot at EL2 from the Vitis ZCU102 base
# platform. NOVA must be entered at EL2, so U-Boot has to run there (not at EL1).
# No bitstream: the design doesn't use the PL.
# ---------------------------------------------------------------------------
BOOTGEN   ?= $(VITIS)/bin/bootgen
BASE_BOOT ?= $(VITIS)/base_platforms/xilinx_zcu102_base_202420_1/sw/xilinx_zcu102_base_202420_1/boot

.PHONY: bootbin
bootbin: $(BUILD)/sd/BOOT.BIN $(BUILD)/sd/mobius.bin $(foreach v,$(VMS),$(BUILD)/sd/$(v).img)
	@echo
	@echo "Copy BOOT.BIN, mobius.bin and $(foreach v,$(VMS),$(v).img) from $(BUILD)/sd/ to the SD card's FAT partition."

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

$(BUILD)/sd/mobius.bin: $(BUILD)/mobius.bin
	@mkdir -p $(@D)
	cp $< $@

# ---------------------------------------------------------------------------
# QEMU (upstream xlnx-zcu102 model with EL2; UART0 and UART1 both on stdio)
# ---------------------------------------------------------------------------
# Each VM's image is loaded at its image_addr. QEMU_IMG_<vm>=file runs another
# build of that VM's image (e.g. make qemu QEMU_IMG_freertos1=other/freertos1.img).
QEMU_ARGS = -M xlnx-zcu102,virtualization=on -m 4G -nographic -no-reboot \
            -chardev stdio,id=con,mux=on,signal=off -serial chardev:con -serial chardev:con -mon chardev=con \
            -device loader,file=$(BUILD)/mobius.elf,cpu-num=0 \
            $(foreach v,$(VMS),-device loader,file=$(or $(QEMU_IMG_$(v)),$(BUILD)/$(v).img),addr=$(VM_$(v)_IMAGE_ADDR),force-raw=on)

.PHONY: qemu
qemu: $(BUILD)/mobius.bin $(GUEST_IMGS)
ifeq ($(QEMU_SECS),0)
	$(QEMU) $(QEMU_ARGS)
else
	-timeout --foreground $(QEMU_SECS) $(QEMU) $(QEMU_ARGS)
endif

$(VMM_BLD):
	mkdir -p $@

.PHONY: all clean FORCE
FORCE:

clean:
	rm -rf $(BUILD)
