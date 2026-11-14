    .section .text.init
    .globl _start
_start:
    li   sp, 0x20000080      # top of the 128-byte RAM
    call main
1:  j    1b
