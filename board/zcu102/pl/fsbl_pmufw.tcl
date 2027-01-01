# Copyright (c) 2026 John LeClair
# -----------------------------------------------------------------------------
# The FSBL and PMU firmware for a ZCU102 PL design, from its XSA
# (docs/passthrough.md). The FSBL's psu_init is the design's PS
# settings (its PL clocks and the PL-PS interfaces), so it must come from the
# same XSA as the bitstream. Use the XSCT of the Vivado that built the XSA.
#
#   xsct board/zcu102/pl/fsbl_pmufw.tcl <design.xsa> <output dir>
# Output: <dir>/fsbl.elf, <dir>/pmufw.elf (the sources in <dir>/fsbl, <dir>/pmufw).
# -----------------------------------------------------------------------------

if {[llength $argv] != 2} { error "usage: xsct fsbl_pmufw.tcl <design.xsa> <output dir>" }
set xsa [file normalize [lindex $argv 0]]
set out [file normalize [lindex $argv 1]]
file mkdir $out

hsi open_hw_design $xsa
set hw [hsi current_hw_design]

hsi generate_app -hw $hw -os standalone -proc psu_cortexa53_0 -app zynqmp_fsbl \
    -compile -sw fsbl -dir $out/fsbl
hsi generate_app -hw $hw -os standalone -proc psu_pmu_0 -app zynqmp_pmufw \
    -compile -sw pmufw -dir $out/pmufw

file copy -force $out/fsbl/executable.elf $out/fsbl.elf
file copy -force $out/pmufw/executable.elf $out/pmufw.elf
hsi close_hw_design $hw
puts "fsbl_pmufw: $out/fsbl.elf $out/pmufw.elf"
