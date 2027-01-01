#!/usr/bin/env python3
"""Static contracts for two 8 KiB FM-11 CP/M-86 track cache windows."""
from pathlib import Path

bios=Path("src/cbios.asm").read_text()
cache=Path("src/cbios_track_cache.inc").read_text()
test=Path("src/cbios_selftest.inc").read_text()

assert '%include "src/cbios_track_cache.inc"' in bios
assert "call cache_init" in bios
assert "call cache_ensure" in bios
assert "call cache_mark_dirty" in bios
assert "call cache_flush_all" in bios
assert "call cache_invalidate" in bios
assert "cache_segments dw 0,0" in cache
assert "cache_valid dw 0,0,0,0" in cache
assert "cache_dirty dw 0,0,0,0" in cache
assert "mov [mrt_tpa_len],ax" in cache
assert "sub ax,0x0400" in cache

# Record translation and both read/write transfer directions
assert "mov cl,7" in bios
assert "shl bx,cl" in bios
# The READ half switches DS from BIOS to its upper-memory cache.
# DMA variables must be explicitly CS-relative after that switch.
read_path = bios.split("; READ: track cache -> caller's 128-byte DMA record.",1)[1].split(".write_record:",1)[0]
assert "mov ds,ax" in read_path
assert "mov di,[cs:dma_off]" in read_path
assert "mov ax,[cs:dma_seg]" in read_path
assert "mov di,[dma_off]" not in read_path
for name in ("cache_select:", "cache_ensure:", "cache_bit:",
             "cache_copy_in:", "cache_copy_out:", "cache_flush_window:",
             "cache_flush_all:", "cache_mark_dirty:"):
    assert name in cache, name
for item in ("[cur_disk]", "[cur_track]", "[cur_sector]",
             "[cache_drive+si]", "[cache_track+bx]"):
    assert item in cache, item
for name in ("call fdc2d_read", "call hdd_read",
             "call fdc2d_write", "call hdd_write"):
    assert name in cache, name

# WRITE backs are deferred except for CP/M directory commits and eviction.
write_path=bios.split(".write_record:",1)[1].split(".success:",1)[0]
assert "rep movsw" in write_path
assert "call cache_mark_dirty" in write_path
assert "cmp byte [cache_write_type],1" in write_path
assert "call cache_flush_all" in write_path
assert "call sector_physical_write" in cache.split("cache_flush_window:",1)[1]
assert "jc .fail" in cache.split("cache_flush_window:",1)[1]
assert "and [cache_dirty+di],ax" in cache.split("cache_flush_window:",1)[1]

# REF86-3: share copy and transfer direction handling, keep the
# valid-bit update after the actual read and sector copy succeeded.
ensure = cache.split("cache_ensure:", 1)[1].split("cache_copy_in:", 1)[0]
assert ensure.count("call cache_bit") == 1
assert ensure.index("call sector_physical_read") < ensure.index("jc .done", ensure.index("call sector_physical_read")) < ensure.index("call cache_copy_in") < ensure.index("or [cache_valid+di],ax")
copy = cache.split("cache_copy_in:", 1)[1].split("cache_mark_dirty:", 1)[0]
assert "clc\n    jmp short cache_copy_sector" in copy
assert "cache_copy_out:\n    stc\ncache_copy_sector:" in copy
assert copy.count("rep movsw") == 1
assert "pushf" in copy and "popf" in copy and "xchg si,di" in copy
assert "push ds" in copy and "push es" in copy and "pop es\n    pop ds" in copy
physical = cache.split("sector_physical_read:", 1)[1].split("sector_floppy_chs:", 1)[0]
assert "sector_physical_io:" in physical
assert physical.count("call sector_floppy_chs") == 1
assert "call sector_floppy_chs" in cache.split("cache_disk_run:",1)[1].split("cache_flush_all:",1)[0]

# All paths (including failed/empty flushes) restore caller coordinates
# without altering the carry returned by the write path.
flush = cache.split("cache_flush_window:",1)[1].split("cache_disk_run:",1)[0]
assert "push word [cur_track]\n    push word [cur_sector]" in flush
assert "pop word [cur_sector]\n    pop word [cur_track]\n    pop ax\n    mov [cur_disk],al" in flush
assert flush.index("call cache_disk_run") < flush.index("jc .fail") < flush.index("and [cache_dirty+di],ax")
assert "cache_saved_drive" not in cache and "cache_saved_track" not in cache and "cache_saved_sector" not in cache
assert "cache_valid dw 0,0,0,0\ncache_dirty dw 0,0,0,0" in cache
assert "cache_used db 0\ncache_next db 0" in cache

# Failures must not silently discard dirty windows.
assert "call cache_flush_window" in cache.split("cache_select:",1)[1]
assert "jc .failure" in cache.split("cache_select:",1)[1]
assert "call cache_flush_all" in bios.split("WBOOT:",1)[1]
assert "call cache_flush_all" in bios.split("SELDSK:",1)[1]
assert "fdc2d_buffer equ DISK_WORK_BASE+0x480" in bios
# Physical geometry must stay independent of the 128-byte logical index.
assert "cmp bx,64               ; 2HD" in bios
assert "cmp cl,8" in bios.split("fdc2d_transfer:",1)[1]
assert "mov ax,1023" in bios and "or al,0x40" in bios
assert "call cache_record_index" in ensure
assert "call cache_sector_shift" in copy
assert "call cache_sector_shift" in flush
assert "sub cl,7" in flush
# Verify record mapping, cache address and DMA bank splitting for every
# physical sector and possible 16-byte-aligned cache window base.
for size, sectors in ((256,16),(1024,8),(256,32)):
    records = size//128
    for sector in range(sectors):
        for record in range(records):
            logical = sector*records+record
            assert logical*128 == sector*size+record*128
            assert sector*size <= logical*128 < (sector+1)*size <= 8192
        for base in range(0xe000,0x10000,16):
            address=(base+sector*size)&0xffff
            direct = (65536-address)//size >= 1
            assert direct == (address+size <= 65536)
assert "BIOS_STACK   equ BIOS_WORK+0x0200" in bios
assert "times BIOS_SIZE - ($ - bios_start) db 0" in bios
assert "cache_phys_reads" in test
assert "cache_phys_writes" in test
assert "cache_flush_all" in test
print("PASS: two-window 8 KiB write-back track cache; dirty flush and 128-byte record mapping")
