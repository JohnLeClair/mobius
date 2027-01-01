# Copyright (c) 2026 John LeClair
# -----------------------------------------------------------------------------
# Mobius PL test design for the ZCU102 (docs/passthrough.md): what a VM
# owns in the programmable logic, to test PL pass-through.
#
#   AXI GPIO (dual)  0x8000_0000  channel 1: the 8 PL LEDs (led_8bits),
#                                  channel 2: the 8 DIP switches (dip_switches_8bits)
#                                  interrupt: pl_ps_irq0[0] = SPI 89 = INTID 121
#   AXI CDMA         0x8001_0000  simple mode; its DMA (M_AXI) on S_AXI_HP0_FPD,
#                                  through axi_nonsecure (non-secure accesses)
#                                  and the SMMU; interrupt: pl_ps_irq0[1] =
#                                  SPI 90 = INTID 122
#
# The PS registers are on M_AXI_HPM0_LPD (0x8000_0000-0x9FFF_FFFF), not
# HPM0_FPD (0xA000_0000-), where the Mobius virtual platform puts its virtio
# devices. pl_clk0 = 100 MHz for all PL IP.
#
# Vivado 2022.2 or later, with its ZCU102 board files (3.3 or later; the
# newest this Vivado has is used). Your license must cover the Vivado version
# (a license "2024.07" covers releases up to July 2024: 2022.2, not 2024.2).
#   vivado -mode batch -source board/zcu102/pl/mobius_pl_test.tcl -tclargs <output dir>
# Output: <dir>/mobius_pl.xsa (with the bitstream), <dir>/mobius_pl.bit, and the
# Vivado project in <dir>/project.
# -----------------------------------------------------------------------------

set out [file normalize [lindex $argv 0]]
if {$out eq ""} { error "usage: vivado -mode batch -source mobius_pl_test.tcl -tclargs <output dir>" }
file mkdir $out

# The newest version of an IP in this Vivado
proc ipdef {name} {
    set defs [lsort -dictionary [get_ipdefs -all xilinx.com:ip:${name}:*]]
    if {[llength $defs] == 0} { error "no IP $name in this Vivado" }
    return [lindex $defs end]
}

create_project -force mobius_pl $out/project -part xczu9eg-ffvb1156-2-e
set board [lindex [lsort -dictionary [get_board_parts -quiet xilinx.com:zcu102:part0:*]] end]
if {$board eq ""} { error "no ZCU102 board files in this Vivado" }
set_property board_part $board [current_project]
add_files -norecurse [file join [file dirname [file normalize [info script]]] axi_nonsecure.v]
update_compile_order -fileset sources_1
create_bd_design mobius_pl

# The PS, with the ZCU102 board preset (DDR, MIO, the PS peripherals as the
# Vitis base platform has them), then only the PS-PL ports this design uses
set ps [create_bd_cell -type ip -vlnv [ipdef zynq_ultra_ps_e] zynq_ultra_ps_e_0]
apply_bd_automation -rule xilinx.com:bd_rule:zynq_ultra_ps_e -config {apply_board_preset "1"} $ps
set_property -dict [list \
    CONFIG.PSU__USE__M_AXI_GP0 {0} \
    CONFIG.PSU__USE__M_AXI_GP1 {0} \
    CONFIG.PSU__USE__M_AXI_GP2 {1} \
    CONFIG.PSU__MAXIGP2__DATA_WIDTH {32} \
    CONFIG.PSU__USE__S_AXI_GP2 {1} \
    CONFIG.PSU__SAXIGP2__DATA_WIDTH {128} \
    CONFIG.PSU__USE__IRQ0 {1} \
    CONFIG.PSU__FPGA_PL0_ENABLE {1} \
    CONFIG.PSU__CRL_APB__PL0_REF_CTRL__FREQMHZ {100} \
] $ps

# AXI GPIO: LEDs out, DIP switches in, an interrupt on input changes
set gpio [create_bd_cell -type ip -vlnv [ipdef axi_gpio] axi_gpio_0]
set_property -dict [list CONFIG.C_IS_DUAL {1} CONFIG.C_INTERRUPT_PRESENT {1}] $gpio
apply_board_connection -board_interface led_8bits -ip_intf axi_gpio_0/GPIO -diagram mobius_pl
apply_board_connection -board_interface dip_switches_8bits -ip_intf axi_gpio_0/GPIO2 -diagram mobius_pl

# AXI CDMA: simple mode, 32-bit addresses (the VMs' guest addresses), 128-bit data like HP0
set cdma [create_bd_cell -type ip -vlnv [ipdef axi_cdma] axi_cdma_0]
set_property -dict [list CONFIG.C_INCLUDE_SG {0} CONFIG.C_M_AXI_DATA_WIDTH {128} CONFIG.C_ADDR_WIDTH {32}] $cdma

# Registers: HPM0_LPD -> GPIO and CDMA; DMA: CDMA -> S_AXI_HP0_FPD. All on pl_clk0.
set axi {Clk_master {/zynq_ultra_ps_e_0/pl_clk0 (100 MHz)} Clk_slave {/zynq_ultra_ps_e_0/pl_clk0 (100 MHz)} \
         Clk_xbar {/zynq_ultra_ps_e_0/pl_clk0 (100 MHz)} ddr_seg {Auto} intc_ip {New AXI SmartConnect} master_apm {0}}
apply_bd_automation -rule xilinx.com:bd_rule:axi4 \
    -config [concat {Master {/zynq_ultra_ps_e_0/M_AXI_HPM0_LPD} Slave {/axi_gpio_0/S_AXI}} $axi] \
    [get_bd_intf_pins axi_gpio_0/S_AXI]
apply_bd_automation -rule xilinx.com:bd_rule:axi4 \
    -config [concat {Master {/zynq_ultra_ps_e_0/M_AXI_HPM0_LPD} Slave {/axi_cdma_0/S_AXI_LITE}} $axi] \
    [get_bd_intf_pins axi_cdma_0/S_AXI_LITE]

# The CDMA's DMA goes through axi_nonsecure (board/zcu102/pl/axi_nonsecure.v)
# to S_AXI_HP0_FPD. The CDMA makes secure accesses (AxPROT = 000), and the
# SMMU doesn't check secure accesses: axi_nonsecure makes them non-secure.
# BRIDGES tells the block design that addresses pass straight through it, so
# the CDMA's address space still sees HP0's DDR.
set ns [create_bd_cell -type module -reference axi_nonsecure axi_nonsecure_0]
set_property BRIDGES {m_axi} [get_bd_intf_pins axi_nonsecure_0/s_axi]
connect_bd_intf_net [get_bd_intf_pins axi_cdma_0/M_AXI] [get_bd_intf_pins axi_nonsecure_0/s_axi]
connect_bd_intf_net [get_bd_intf_pins axi_nonsecure_0/m_axi] [get_bd_intf_pins zynq_ultra_ps_e_0/S_AXI_HP0_FPD]
foreach pin {axi_nonsecure_0/aclk axi_cdma_0/m_axi_aclk zynq_ultra_ps_e_0/saxihp0_fpd_aclk} {
    if {[get_bd_nets -quiet -of [get_bd_pins $pin]] eq ""} {
        connect_bd_net [get_bd_pins zynq_ultra_ps_e_0/pl_clk0] [get_bd_pins $pin]
    }
}

assign_bd_address

# Interrupts: pl_ps_irq0[0] = GPIO, [1] = CDMA
set cc [create_bd_cell -type ip -vlnv [ipdef xlconcat] irq_concat]
set_property CONFIG.NUM_PORTS {2} $cc
connect_bd_net [get_bd_pins axi_gpio_0/ip2intc_irpt] [get_bd_pins irq_concat/In0]
connect_bd_net [get_bd_pins axi_cdma_0/cdma_introut] [get_bd_pins irq_concat/In1]
connect_bd_net [get_bd_pins irq_concat/dout] [get_bd_pins zynq_ultra_ps_e_0/pl_ps_irq0]

# Fixed register addresses (Mobius configurations name them)
foreach {ip off} {axi_gpio_0 0x80000000 axi_cdma_0 0x80010000} {
    set seg [get_bd_addr_segs -of_objects [get_bd_addr_spaces zynq_ultra_ps_e_0/Data] -filter "NAME =~ *${ip}*"]
    set_property offset $off $seg
    set_property range 64K $seg
}

validate_bd_design
save_bd_design

set wrapper [make_wrapper -files [get_files mobius_pl.bd] -top]
add_files -norecurse $wrapper
set_property top mobius_pl_wrapper [current_fileset]

launch_runs impl_1 -to_step write_bitstream -jobs 2
wait_on_run impl_1
if {[get_property PROGRESS [get_runs impl_1]] ne "100%"} { error "implementation failed: see $out/project" }

file copy -force [glob $out/project/mobius_pl.runs/impl_1/*.bit] $out/mobius_pl.bit
write_hw_platform -fixed -include_bit -force $out/mobius_pl.xsa
puts "mobius_pl: $out/mobius_pl.xsa, $out/mobius_pl.bit"
