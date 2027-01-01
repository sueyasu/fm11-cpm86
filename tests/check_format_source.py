#!/usr/bin/env python3
"""Static ABI/geometry checks for FM-11 FORMAT.A86 (ASM86 is guest-only)."""
from pathlib import Path
import re

source = Path("command/FORMAT.A86").read_text(encoding="ascii")
instructions = "\n".join(line.split(";", 1)[0] for line in source.splitlines())
symbols = set(re.findall(r"^([A-Za-z_][A-Za-z_0-9]*):", source, flags=re.M))
refs = set(re.findall(r"^\s*(?:call|jmp|je|jne|jz|jnz|jc|jnc|ja|jae|jb|jbe|loop)\s+(?:short\s+)?([a-z_][a-z_0-9]*)\b",instructions, flags=re.M|re.I))
missing = sorted(x for x in refs if x.lower() not in {s.lower() for s in symbols})
assert not missing, missing
assert len(re.findall(r"^end[ \t]*$", source, re.M|re.I)) == 1

# ASM86 symbol identifiers are case-insensitive: HDD_SECTOR EQU and
# hdd_sector DB cannot coexist, even if their case differs.
definitions = re.findall(
    r"^([A-Za-z_][A-Za-z_0-9]*)\\s*(?::|\\s+(?:equ|db|dw|dd|rs)\\b)",
    source, re.M | re.I,
)
normalized = [symbol.upper() for symbol in definitions]
assert len(normalized) == len(set(normalized)), (
    "ASM86 duplicate symbol definitions",
    sorted(symbol for symbol in set(normalized) if normalized.count(symbol) > 1),
)
assert "HDD_SECTOR     equ" not in source
assert "FMT_MULTI" not in source
assert not re.search(r"mov\s+Byte Ptr dma_command,(?:090h|0b0h)", source, re.I)
assert "mov     ax,Word Ptr physical_bytes" in source
assert "mov     Word Ptr dma_length,ax" in source
assert "dec     Word Ptr remaining" in source

assert not re.search(r"\[(?:si|di|bx|bp)\s*\+\s*\d+\]", instructions,re.I)
assert not re.search(r"\b(?:es|cs|ss|ds):\s*\[", instructions,re.I)
assert "mov     cl,Byte Ptr .080h" in source
assert "HD_DRIVE" not in source  # must use HDD_DRIVE consistently
assert "HDD_DRIVE      equ     8" in source
assert "cmp     al,'I'" in source
assert "cmp     ah,'D'" in source
assert "hdd_initialize:" in source
assert "hdd_result_wait:" in source
assert "hdd_sector_io:" in source
assert "mov     al,014h" in source
assert "mov     al,011h" in source
assert "mov     al,023h" in source
assert "mov     dx,0fdc0h" in source
assert "mov     dx,0fdc2h" in source
assert "mov     dx,014h" in source   # DMA2 address
assert "mov     dx,015h" in source   # DMA2 count
assert "mov     dx,022h" in source   # DMA2 bank
assert "mov     al,04ah" in source   # DMA2 memory -> device
assert "mov     al,6" in source      # DMA2 mask
assert "mov     al,2" in source      # DMA2 unmask
assert "mov     Word Ptr hdd_remaining,64" in source
assert "mov     Word Ptr hdd_cyl,0" in source
assert "mov     ax,0e5e5h" in source
assert "msg_hdd_options" in source
assert "INCLUDE FDIPL2D.INC" in source
assert "INCLUDE FDIPL2HD.INC" in source
assert "INCLUDE HDIPL.INC" in source
assert "hdd_install_system:" in source
assert "hdd_verify_system:" in source
assert "hdd_copy_to_sectorbuf:" in source
assert "hdd_compare_sector:" in source
assert "hdd_read_sector:" in source
assert "call    hdd_install_system" in source
assert "call    hdd_verify_system" in source
assert "call    hdd_sense" in source
assert "cmp     al,HDD_DRIVE" in source
assert "cmp     Byte Ptr mode,MODE_LOW" in source
assert "msg_hdd_system_done" in source
assert "mov     al,070h" in source  # binary LBA mode, same as CBIOS
assert "hdd_lba_shift:" in source
assert "rcl     dx,1" in source
assert "mov     Word Ptr hdd_remaining,64" in source
assert "mov     Word Ptr remaining,RES_SECTORS" in source
assert "mov     Word Ptr remaining,2" in source
assert source.count("call    hdd_write_sector") >= 3
assert source.count("call    hdd_read_sector") >= 3
for name in ("msg_title","msg_usage","msg_hdd_name","msg_hdd_options",
             "msg_hdd_install","msg_hdd_format","msg_hdd_error",
             "msg_hdd_system_done"):
    matches = re.findall(r"^" + name + r"\s+db\b", source, re.M | re.I)
    assert len(matches) == 1, f"missing or duplicated {name}"


# Check all nine known MDC geometries against original emulator constants.
geometries = (
    (0x04,157,4),(0x08,315,2),(0x05,157,6),
    (0x09,315,4),(0x0a,315,6),(0x0c,315,8),
    (0x14,747,4),(0x15,747,7),(0x16,747,11)
)
for dtype, cylinders, heads in geometries:
    assert f"cmp     al,0{dtype:02x}h" in source
    assert f"mov     Word Ptr hdd_cylinders,{cylinders}" in source
    assert f"mov     Byte Ptr hdd_heads,{heads}" in source
    # 32 sectors x 256 bytes, 16-KiB blocks. One cylinder reserved.
    blocks = ((cylinders-1)*heads*32*256)//16384
    assert 1 < blocks < 65536
    assert heads >= 2  # 16KiB directory fits at start of cylinder 1
assert max(c*h*32*256 for _,c,h in geometries) == 67313664
# Direct FDC operations invalidate both the BIOS sector cache and its
# remembered physical cylinder positions before BDOS resumes. Errors after
# a partial format must take the same route.
reset_exit = source.split("reset_exit:", 1)[1].split("exit_program:", 1)[0]
assert "call    bios_cache_reset" in reset_exit
assert reset_exit.index("call    bios_cache_reset") < reset_exit.index("int     BDOSINT")
failed = source.split("io_failed:", 1)[1].split("cache_reset_failed:", 1)[0]
assert "jmp     reset_exit" in failed
# FORMAT /S reads 62 or 16 physical resident sectors and may need full-stroke
# timed seeks. Reject the former single 0xFFFF-cycle timeout.
seek_wait = source.split("floppy_idle:", 1)[1].split("; ----- Single physical", 1)[0]
assert "call    disk_timer_start" in seek_wait
assert "call    disk_timer_pending" in seek_wait and "jz      fp_poll" in seek_wait
assert "mov     cx,0ffffh" not in seek_wait
assert "push    bx" in seek_wait and "pop     bx" in seek_wait
assert "call    floppy_position" in source
assert "positioned_drive db     0ffh" in source
assert "mov     al,00bh" in source
assert "mov     al,01bh" in source
assert "mov     Byte Ptr positioned_drive,0ffh" in source
# Type II status masks match CBIOS: READ excludes record-type and
# deleted-data-mark bits, WRITE includes WP/write-fault, and WRITE
# TRACK keeps its own mask. Command bit 5 selects READ vs WRITE.
transfer = source.split("physical_dma_transfer:", 1)[1].split("; ---- Floppy Type I", 1)[0]
assert transfer.index("mov     ah,0e4h") < transfer.index("cmp     Byte Ptr dma_command,0f0h")
assert transfer.index("mov     ah,09ch") < transfer.index("test    Byte Ptr dma_command,020h") < transfer.index("mov     ah,0fch")
# A transfer ending exactly at a 64 KiB page end is valid DMA.
assert "or      bx,bx" in transfer and "jz      fdf_dma_page_ok" in transfer
# MDC commands start only from command-ready state; a stale result
# phase is drained, never read as SENSE model data (as in CBIOS).
ready = source.split("\nhdd_ready:", 1)[1].split("hdd_result_wait:", 1)[0]
assert "call    disk_timer_start" in ready and ready.count("call    disk_timer_pending") == 2
assert "mov     cx,0ffffh" not in ready
assert ready.index("test    al,040h") < ready.index("test    al,080h")
assert "mov     cx,10" in ready
assert source.count("call    hdd_ready") == 3
sense = source.split("hdd_sense:", 1)[1].split("hdd_ready:", 1)[0]
assert sense.index("call    hdd_ready") < sense.index("mov     al,014h")
assert sense.index("call    hdd_ready", sense.index("mov     al,014h")) < sense.index("mov     al,011h")
sector_io = source.split("hdd_sector_io:", 1)[1].split("bios_cache_reset:", 1)[0]
assert sector_io.index("call    hdd_ready") < sector_io.index("mov     al,023h")
# A BUSY-stuck FDC gets one FORCE INTERRUPT recovery in positioning,
# and Type I timeouts do not leave BUSY behind for CBIOS.
position = source.split("floppy_position:", 1)[1].split("check_target_write:", 1)[0]
assert position.count("mov     al,0d0h") == 2
assert "mov     Byte Ptr positioned_drive,0ffh" in position
# Write-protect/not-ready is rejected before the first WRITE TRACK,
# and format failures report sector 1 rather than a stale value.
assert source.index("call    check_target_write") < source.index("call    initialize_media")
assert "msg_write_protected" in source and "test    al,0c0h" in source
init_media = source.split("initialize_media:", 1)[1].split("choose_track_buffer:", 1)[0]
assert "mov     Byte Ptr io_sector,1" in init_media
assert source.rstrip("\r\n\x1a").endswith("end")
# All sectors MFM: N=1/3 only; the track minimum includes the final
# CRC token, excludes the trailing 22 gap bytes. CRC generation takes
# an extra physical byte per F7. Check real revolution budget as well.
assert "mov     Byte Ptr sectors_per_side,8" in source
assert "mov     Word Ptr physical_bytes,1024" in source
assert "mov     Byte Ptr fmt_n,3" in source
assert "mov     Byte Ptr fmt_n,0" not in source
assert "mov     bx,FMT_TRACK2HD-(128+8*(1024+FMT_OVERHEAD)-22)-1" in transfer
assert "or      al,040h" in transfer
assert "or      al,Byte Ptr io_cyl" not in transfer
for count, size, budget, revolution in ((16,256,6400,6250),(8,1024,10900,10416)):
    end = 128+count*(size+82)-22
    assert end+2*count <= revolution <= budget
    assert budget-end-1 >= 0
# /S source, install and verify use actual media sizes and independent
# padded resident storage. The 2D/HDD resident remains 0x3E00 bytes.
assert "RES_SECTORS_HD equ     16" in source
assert "system_image    rs      RES_PADDED" in source
assert "ipl_image       rs      1024" in source
assert "call    check_resident_geometry" in source
assert "mov     Word Ptr remaining,RES_SECTORS_HD" in source
assert source.count("call    clear_resident_padding") == 2
assert "mov     Word Ptr remaining,1" in source.split("ipl_runs:",1)[1].split("resident_runs:",1)[0]
assert "repe    cmpsb" in source.split("ipl_runs:",1)[1].split("resident_runs:",1)[0]
assert "cmp     al,HDD_DRIVE" in source.split("find_source:",1)[1].split("set_geometry:",1)[0]
print("PASS: FORMAT A:..I:/HDD, all-MFM 1024-byte 2HD, IPL verification and ASM86 source checks")
