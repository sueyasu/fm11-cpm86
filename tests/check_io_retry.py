#!/usr/bin/env python3
"""Static regression for physical I/O retry paths (not a hardware test)."""
from pathlib import Path

bios = Path("src/cbios.asm").read_text()
hdd = Path("src/cbios_hdd.inc").read_text()
fdc = bios.split("fdc2d_transfer:", 1)[1].split('%include "src/cbios_hdd.inc"', 1)[0]
mdc = hdd.split("hdd_transfer:", 1)[1].split("hdd_cylinders dw", 1)[0]

for code, counter, limit, busy_check in (
    (fdc, "fdc_attempts", 3, "call fdc_wait_idle"),
    (mdc, "hdd_attempts", 3, "test al,0x80"),
):
    assert f"mov byte [{counter}],{limit}" in code
    retry, attempt = code.split(".retry:", 1)[1].split(".attempt:", 1)
    assert "call .attempt" in retry
    assert "jc .retry_failed" in retry
    assert f"dec byte [{counter}]" in retry
    assert "jz .give_up" in retry
    assert busy_check in retry
    assert "jmp .bad" in retry
    assert "mov dx,0x1c" in attempt   # reprogram DMA on every attempt
    assert "mov dx,0x18" in attempt   # clear/check DMA terminal count
    if counter == "hdd_attempts":
        finish = attempt.split(".finish:", 1)[1].split(".bad:", 1)[0]
        assert "pushf" in finish and "popf" in finish and "ret" in finish
    else:
        assert "call .mask_dma" in retry and "call .mask_dma" in attempt
        assert ".mask_dma:" in attempt and "out dx,al\n    clc\n    ret" in attempt
        assert "mov al,0xd0" in retry and "in al,dx" in retry
        assert "mov byte [fdc_attempts],1" in attempt
        assert "test al,0x03" in attempt
    assert "stc" in attempt.split(".bad:", 1)[1]
assert "push cx\n    call .attempt\n    pop cx" in fdc
assert "jnc .retry" in fdc
assert "jnz .retry" in mdc
# Type I positioning precedes every physical READ/WRITE attempt, with DMA
# masked. The cached physical cylinder belongs to the drive, not controller.
seek = bios.split("fdc_seek:", 1)[1].split("fdc_type1:", 1)[0]
assert "fdc_cylinder: times 8 db 0xff" in bios
assert "call fdc_position_index" in seek
assert "mov al,[fdc_cylinder+si]" in seek
assert seek.index("mov al,0x0b") < seek.index("mov al,0x1b")
assert "cmp al,ch" in seek and "mov [fdc_cylinder+si],ch" in seek
assert "mov byte [fdc_cylinder+si],0xff" in fdc
assert fdc.index("call .mask_dma\n    call fdc_seek") < fdc.index("mov dx,0x1c")
assert "test al,1" in bios.split("fdc_wait_idle:", 1)[1]
# A single 0xFFFF poll loop is too short for full-stroke 2HD SEEK in
# timed FDC mode (76 tracks x 30 ms). Bound retries with an outer loop.
wait = bios.split("fdc_wait_idle:", 1)[1].split("fdc_forget_all:", 1)[0]
assert "mov bx,64" in wait and "mov cx,0xffff" in wait
assert "dec bx" in wait and "jnz .retry" in wait
assert "push bx" in wait and "pop bx" in wait
cache = Path("src/cbios_track_cache.inc").read_text()
assert cache.count("jmp fdc_forget_all") == 2
print("PASS: bounded physical FDD/MDC retries, DMA reinitialization and per-drive SEEK contracts")
