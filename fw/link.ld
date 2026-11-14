OUTPUT_ARCH(riscv)
ENTRY(_start)
SECTIONS {
  . = 0x00000000;
  .text : { *(.text.init) *(.text*) *(.rodata*) }
  .bss 0x20000000 (NOLOAD) : { *(.sbss*) *(.bss*) *(COMMON) }
  /DISCARD/ : { *(.comment) *(.riscv.attributes) *(.eh_frame*) }
}
