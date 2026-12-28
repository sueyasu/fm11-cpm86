#!/usr/bin/env python3
"""Regression contracts for common DMA/retry and controller-specific completion."""
from pathlib import Path
import struct
import sys

bios = Path("src/cbios.asm").read_text()
hdd = Path("src/cbios_hdd.inc").read_text()
cache = Path("src/cbios_track_cache.inc").read_text()
fdc = bios.split("fdc2d_transfer:", 1)[1].split("fdc_position_index:", 1)[0]
mdc = hdd.split("hdd_transfer_buffer:", 1)[1].split("hdd_models:", 1)[0]
retry = bios.split("disk_retry:", 1)[1].split('%include "src/cbios_hdd.inc"', 1)[0]
recover = bios.split("fdc_recover:", 1)[1].split("dma_linear:", 1)[0]
program = bios.split("dma_program:", 1)[1].split("dma_mask:", 1)[0]
terminal = bios.split("dma_terminal:", 1)[1].split("disk_retry:", 1)[0]

for path in (fdc, mdc):
    assert "call disk_retry" in path
    attempt = path.split(".attempt:", 1)[1]
    for name in ("dma_mask", "dma_program", "dma_unmask", "dma_terminal"):
        assert "call " + name in attempt
    assert attempt.index("call dma_mask") < attempt.index("call dma_program") < attempt.index("call dma_unmask")
    assert "stc" in attempt
assert "fdc_attempts" not in bios and "fdc_channel" not in bios
assert "hdd_attempts" not in hdd and "hdd_dma_seg" not in hdd and "hdd_dma_off" not in hdd
assert "call dma_linear" in fdc and "call dma_linear" in mdc and "call dma_linear" in cache

# The channel follows BH bits 1:0. Reset address/count latch, program
# address/count/bank/mode and clear stale TC before enabling DMA.
assert "out 0x1c,al" in program and "in al,0x18" in program
assert "add dl,0x10" in program and "add dl,0x20" in program
assert program.index("out 0x1b,al") < program.index("in al,0x18")
assert "call dma_mask\n    in al,0x18" in terminal
assert "and cl,3" in terminal and "shr al,cl" in terminal and "test al,1" in terminal
assert "call dma_terminal\n    jz .fail" in fdc
assert "call hdd_wait\n    jc .transfer_fail\n    call dma_terminal\n    jz .no_tc" in mdc
assert ".transfer_fail:\n    call dma_mask" in mdc

# One bounded retry counter, unchanged controller-specific recovery.
assert "mov byte [disk_attempts],3" in retry
assert "push cx\n    test bh,2" in retry
assert "call fdc2d_transfer.attempt" in retry
assert "call hdd_transfer_buffer.attempt" in retry
assert "pop cx\n    jnc .done" in retry
assert "test bh,2\n    jnz .next\n    call fdc_recover" in retry
assert "dec byte [disk_attempts]\n    jz .bad" in retry
assert "call fdc_wait_idle\n    jnc .retry" in retry
assert "call hdd_ready\n    jnc .retry" in retry

# MDC commands start only from command-ready state. A result phase
# left by a timed-out command is drained, never read as the next
# command's result (SENSE would misread it as a model code). The
# ready wait is bounded like the FDC idle wait, and a still-busy
# controller ends the retry loop instead of repeating the long wait.
ready = hdd.split("hdd_ready:", 1)[1].split("hdd_read:", 1)[0]
assert "call disk_timer_start" in ready and ready.count("call disk_timer_pending") == 2
assert "mov cx,0xffff" not in ready
assert "test al,0x40" in ready and "test al,0x80" in ready
assert ready.index("test al,0x40") < ready.index("test al,0x80")
assert "mov cx,10" in ready and "mov dx,0xfdc1" in ready
assert "push bx" in ready and "pop bx" in ready
sense = hdd.split("hdd_sense:", 1)[1].split("hdd_wait:", 1)[0]
assert sense.count("call hdd_ready") == 2
assert sense.index("call hdd_ready") < sense.index("mov al,0x14")
assert sense.index("call hdd_ready", sense.index("mov al,0x14")) < sense.index("mov al,0x11")
mdc_attempt = mdc.split(".attempt:", 1)[1]
assert mdc_attempt.index("call dma_mask") < mdc_attempt.index("call hdd_ready") < mdc_attempt.index("call dma_program")
assert "mov byte [disk_attempts],1" in mdc_attempt
assert "mov al,0xd0" in recover and "in al,dx" in recover
assert "call dma_mask" in recover
assert "mov byte [fdc_cylinder+si],0xff" in recover

# Type II masks: WRITE-protect short-circuits retries only for WRITE;
# allow command/status settling before the first poll.
assert "mov ax,0x9c80" in fdc and "mov ax,0xfca0" in fdc
assert "test bh,0x08" in fdc
assert "and al,ah" in fdc and "test al,0x40" in fdc
assert "mov byte [disk_attempts],1" in fdc
assert "out dx,al\n    mov cx,16" in fdc and "loop .command_delay" in fdc
assert "test al,0x03" in fdc
assert "fdc_run" not in bios and "or al,0x10" not in fdc
assert "mov ax,255" in fdc
assert "MULTI_SECTOR" not in bios and "MULTI_SECTOR" not in cache

# Type I positioning precedes the transfer with DMA masked. Position
# cache indexes the logical drive, not the shared controller register.
seek = bios.split("fdc_seek:", 1)[1].split("fdc_type1:", 1)[0]
assert "fdc_cylinder: times 8 db 0xff" in bios
assert "call fdc_position_index" in seek
assert "and si,7" in bios.split("fdc_position_index:", 1)[1].split("fdc_select:", 1)[0]
assert "call fdc_select" in seek
check_write = bios.split("fdc_check_write:", 1)[1].split("write_protect_msg db", 1)[0]
assert "call fdc_select" in check_write
# A BUSY-stuck FDC gets one FORCE INTERRUPT recovery in the WRITE
# pre-check, as on the physical path, then must reach idle before
# the WP status is read; the cache is still untouched at this point.
assert check_write.count("call fdc_wait_idle") == 2
assert check_write.index("call fdc_wait_idle") < check_write.index("call fdc_recover") < check_write.index("call fdc_wait_idle", check_write.index("call fdc_recover"))
assert "shr bh,cl" in check_write
assert check_write.index("call fdc_recover") < check_write.index("test al,0x40")
assert "mov al,[fdc_cylinder+si]" in seek
assert seek.index("mov al,0x0b") < seek.index("mov al,0x1b")
assert "cmp al,ch" in seek and "mov [fdc_cylinder+si],ch" in seek
assert fdc.index("call dma_mask\n    call fdc_seek") < fdc.index("call dma_program")
wait = bios.split("fdc_wait_idle:", 1)[1].split("fdc_forget_all:", 1)[0]
assert "test al,1" in wait and "call disk_timer_start" in wait
assert "call disk_timer_pending" in wait and "jz .poll" in wait
assert "mov cx,0xffff" not in wait
timer = bios.split("disk_timer_start:", 1)[1].split('%include "src/cbios_hdd.inc"', 1)[0]
assert "mov ax,0x9f8c" in timer and "mov dx,0xfd3e" in timer
assert "mov dx,0xfd39" in timer and "test al,4" in timer
assert cache.count("jmp fdc_forget_all") == 2

# All supported MDC geometries, including the largest ALV/DSM.
models = ((4,4,157),(8,2,315),(5,6,157),(9,4,315),(10,6,315),
          (12,8,315),(20,4,747),(21,7,747),(22,11,747))
for code, heads, cyl in models:
    assert f"db 0x{code:02x},{heads}\n    dw {cyl}" in hdd
    assert ((cyl-1)*heads//2+7)//8 <= 514
assert "mov [dpb_hdd+5],ax" in hdd and "mov [dpb_hdd+13],bx" in hdd
table = b"".join(struct.pack("<BBH", *m) for m in models)+b"\0"
for file in sys.argv[1:]:
    data = Path(file).read_bytes()
    assert len(data) == 0x1900
    assert data.count(table) == 1, (file, "missing assembled HDD model table")
    assert bytes.fromhex("b8 80 9c") in data and bytes.fromhex("b8 a0 fc") in data
# LBA goes out big-endian from the contiguous lo/hi words; SI (the
# DMA address) is preserved across the loop.
assert "mov si,hdd_lba_hi+1" in mdc and "loop .lba_byte" in mdc
assert mdc.index("push si") < mdc.index(".lba_byte:") < mdc.index("pop si")
assert "hdd_lba_lo dw 0\nhdd_lba_hi dw 0" in hdd
# The run bank-boundary calculation shares dma_linear; the sector
# offset is scaled to bytes before the call.
run = cache.split("cache_disk_run:", 1)[1].split("; Flush both windows", 1)[0]
assert run.index("mov di,bx") < run.index("shl di,cl") < run.index("call dma_linear")
print("PASS: shared 8237 DMA, bounded retries, FDC recovery and nine MDC geometries")

# Reload must acknowledge stale T3 status in every native/diagnostic IPL.
for name in ("cbios.asm", "cbios_diag.asm", "fdc2d_diag.asm", "ipl_2d.asm", "ipl_2hd.asm", "ipl_hdd.asm"):
    source = Path("src", name).read_text()
    code = "\n".join(line.split(";", 1)[0].strip() for line in source.splitlines())
    assert "out dx,al\ninc dx\nmov al,ah\nout dx,al\nmov dl,0x39\nin al,dx\nmov dl,0x3e\nin al,dx\npopf" in code, name
print("PASS: explicit T3 timeout acknowledgement on all reloads")
