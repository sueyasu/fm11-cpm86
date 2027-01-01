#!/usr/bin/env python3
"""Static regression for runtime CP/M-86 IOBYTE CON routing.

Hardware/emulator integration remains a separate test.
"""
from pathlib import Path

source = Path("src/cbios.asm").read_text()
assert "jmp strict near GETIOBF" in source
assert "jmp strict near SETIOBF" in source
assert "GETIOBF:\n    mov al,[iobyte]" in source
assert "SETIOBF:\n    mov [iobyte],cl" in source

init = source.split("\nINIT:\n", 1)[1].split("\nWBOOT:\n", 1)[0]
assert "mov byte [iobyte],1" in init
assert "mov byte [iobyte],0" in init
assert init.index("mov byte [iobyte],1") < init.index("mov cx,BOOT_DRIVE")

for start, stop in (("CONST:", "CONIN:"), ("CONIN:", "CONOUT:"), ("CONOUT:", "LISTOUT:")):
    part = source.split("\n" + start + "\n", 1)[1].split("\n" + stop + "\n", 1)[0]
    assert "mov al,[iobyte]" in part, start
    assert "and al,3" in part, start
    assert "cmp al,1" in part and "cmp al,3" in part, start
    assert ".local:" in part, start

conin = source.split("\nCONIN:\n", 1)[1].split("\nCONOUT:\n", 1)[0]
assert "call serial_const" in conin and "call serial_get" in conin
assert ".shared_wait:" in conin
assert "call local_const" in conin
assert "mov bl,al" in conin
assert "cmp byte [uc1_next],0" in conin
assert "mov byte [uc1_next],1" in conin
assert "mov byte [uc1_next],0" in conin
assert "call local_conin" in conin.split(".shared_local:",1)[1]
assert "call serial_get" in conin.split(".serial_read:",1)[1]
assert "uc1_next db 0" in source

const = source.split("\nCONST:\n",1)[1].split("\nCONIN:\n",1)[0]
assert ".shared:" in const
assert "call local_const" in const.split(".shared:",1)[1]
assert "call serial_const" in const.split(".serial:",1)[1]
assert "call local_conin" in conin
conout = source.split("\nCONOUT:\n", 1)[1].split("\nLISTOUT:\n", 1)[0]
assert "call local_putc" in conout
assert "call serial_putc" in conout
assert "call serial_putc_mirror" in conout
assert conout.index("call local_putc", conout.index(".mirror:")) < conout.index("call serial_putc_mirror")
mirror = source.split("\nserial_putc_mirror:\n", 1)[1].split("\nHOME:\n", 1)[0]
assert "call sub_timer_start" in mirror and "call disk_timer_pending" in mirror
assert "loop .wait" not in mirror and "jz .wait" in mirror
assert "jz .wait" in source.split("\nserial_putc:\n", 1)[1].split("\nserial_putc_mirror:\n", 1)[0]
# IRQ4 producer and non-consuming foreground status. Verify that no
# USART control writes/reset or TX IRQ enable were added.
irq_init = source.split("\nserial_irq_init:\n", 1)[1].split("\nserial_irq_handler:\n", 1)[0]
isr = source.split("\nserial_irq_handler:\n", 1)[1].split("\nserial_rx_fill:\n", 1)[0]
fill = source.split("\nserial_rx_fill:\n", 1)[1].split("\nserial_const:\n", 1)[0]
status = source.split("\nserial_const:\n", 1)[1].split("\nserial_get:\n", 1)[0]
get = source.split("\nserial_get:\n", 1)[1].split("\nserial_idle:\n", 1)[0]
idle = source.split("\nserial_idle:\n", 1)[1].split("\nserial_head db", 1)[0]
assert init.index("call local_irq_init") < init.index("call serial_irq_init") < init.index("\n    sti")
assert "mov word [0x0c*4],serial_irq_handler" in irq_init
assert "mov [0x0c*4+2],cs" in irq_init
assert "mov word [serial_head],ax" in irq_init
assert "mov dx,0xfd02\n    mov al,0x04\n    out dx,al" in irq_init
assert "in al,1\n    and al,0xef\n    out 1,al" in irq_init
assert "SER_STATUS" not in irq_init and "SER_DATA" not in irq_init
assert "push ds\n    push cs\n    pop ds" in isr
assert "call serial_rx_fill\n    mov al,0x64\n    out 0,al" in isr
assert "pop ds\n    pop ax\n    iret" in isr
assert "test al,SER_RX_READY" in fill and "dec dx\n    in al,dx\n    inc dx" in fill
assert "cmp ah,[serial_tail]\n    je .next" in fill
assert "mov [serial_fifo+bx],al\n    mov [serial_head],ah" in fill
assert "pushf\n    cli\n    call serial_rx_fill\n    popf" in status
assert "mov [serial_tail]" not in status
assert "mov al,[serial_fifo+bx]\n    inc bl\n    mov [serial_tail],bl" in get
assert "pushf\n    sti\n    nop" in idle and "popf" in idle
assert conin.count("call serial_idle") == 2
assert "serial_head db 0\nserial_tail db 0\nserial_fifo: times 256 db 0" in source
assert '%include "src/cbios_local_console.inc"' in source
assert source.count('%include "src/cbios_local_console.inc"') == 1
print("PASS: runtime IOBYTE TTY/CRT/dual-input UC1 console routing and bounded mirror")
