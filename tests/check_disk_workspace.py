#!/usr/bin/env python3
"""Verify all nine assembled DPH pointers and the cold-init RAM reservation."""
from pathlib import Path
import re
import struct
import sys

bios_source = Path("src/cbios.asm").read_text()
cache_source = Path("src/cbios_track_cache.inc").read_text()
init = bios_source.split("\nINIT:\n", 1)[1].split("\nWBOOT:\n", 1)[0]
work = bios_source.split("\ninit_disk_work:\n", 1)[1].split("\n; Cold-start banner", 1)[0]
assert init.index("call init_mrt") < init.index("call init_disk_work") < init.index("call cache_init")
assert bios_source.count("call init_disk_work") == 1  # never on warm boot
assert re.search(r"cld\s+xor ax,ax\s+mov di,DISK_WORK_BASE\s+mov cx,DISK_WORK_SIZE/2\s+rep stosw", work)
assert "mov word [mrt_tpa_start],TPA_START_SEG" in work
assert "sub word [mrt_tpa_len],DISK_WORK_PARAS" in work
assert "add ax,[mrt_tpa_start]" in cache_source
assert "ST_SEG    equ 0x0888" in Path("src/cbios_selftest.inc").read_text()

# Resolve the contiguous near-offset workspace layout independently.
base, end = 0x4000, 0x4880
csv_sizes = [32] * 8
alv_sizes = [20] * 4 + [38] * 4 + [514]
csv = [base + 128 + sum(csv_sizes[:i]) for i in range(8)] + [0]
alv = [base + 128 + sum(csv_sizes) + sum(alv_sizes[:i]) for i in range(9)]
assert alv[-1] + alv_sizes[-1] == base + 1130 <= 0x4480
assert 0x4480 + 1024 == end
# Assemble-time guard: growing CSV/ALV past the reservation must fail
# the build instead of silently overlapping the TPA.
assert "%if disk_work_end > fdc2d_buffer || fdc2d_buffer+1024 > DISK_WORK_BASE+DISK_WORK_SIZE" in bios_source
assert "%error" in bios_source
# CSV/ALV sizes follow the DPBs: CSV is CKS bytes, ALV covers DSM+1
# allocation blocks. HDD has no CSV; its ALV fits the largest model.
dpb = {}
for name in ("dpb_2d", "dpb_2hd"):
    block = bios_source.split(name + ":", 1)[1].split("\n\n", 1)[0]
    words = [int(x) for x in re.findall(r"dw (\d+)", block)]
    dpb[name] = {"dsm": words[1], "cks": words[3]}
assert csv_sizes == [dpb["dpb_2d"]["cks"]] * 4 + [dpb["dpb_2hd"]["cks"]] * 4
assert all(size >= (dpb["dpb_2d"]["dsm"] + 8) // 8 for size in alv_sizes[:4])
assert all(size >= (dpb["dpb_2hd"]["dsm"] + 8) // 8 for size in alv_sizes[4:8])
assert alv_sizes[8] >= max(((c - 1) * h // 2 + 7) // 8
                           for h, c in ((4,157),(2,315),(6,157),(4,315),
                                        (6,315),(8,315),(4,747),(7,747),
                                        (11,747)))

for filename in sys.argv[1:]:
    image = Path(filename).read_bytes()
    assert len(image) == 0x1900, filename
    # DPH: four scratch words, DIRBUF, DPB, CSV, ALV. Find the table
    # by matching all nine rows, retaining only the actual DPH table
    # (the DPB addresses vary with build options).
    matches = []
    for p in range(len(image) - 16*9 + 1):
        if image[p:p+10] != bytes(8) + struct.pack("<H", base):
            continue
        rows = [struct.unpack_from("<8H", image, p+16*i) for i in range(9)]
        if all(r[:4] == (0,)*4 and r[4] == base and
               r[6:] == (csv[i], alv[i]) for i, r in enumerate(rows)):
            matches.append((p, rows))
    assert len(matches) == 1, (filename, "invalid DPH workspace pointers")
    p, rows = matches[0]
    ptrs = [r[5] for r in rows]
    assert len(set(ptrs[:4])) == len(set(ptrs[4:8])) == 1
    assert len(set(ptrs)) == 3 and all(0x2500 <= x < 0x3dd8 for x in ptrs)
    table = struct.pack("<9H", *(0x2500+p+i*16 for i in range(9)))
    assert image.count(table) == 1, (filename, "DPH lookup table")
    # Check that GETSEGT exposes an in-image table and not the new workspace.
    vector = 18*3
    assert image[vector] == 0xe9
    target = vector+3+struct.unpack_from("<h", image, vector+1)[0]
    assert image[target] == 0xbb and image[target+3] == 0xc3
    mrt = struct.unpack_from("<H", image, target+1)[0]-0x2500
    assert image[mrt:mrt+5] == bytes.fromhex("01 00 08 00 78")
    # Actual initialization code, including the addresses of both MRT fields.
    # 0x88 paragraphs requires a full word immediate for SUB.
    lead = bytes.fromhex("fc31c0bf0040b94004f3abc706") + struct.pack("<HH", mrt+0x2501, 0x0888)
    pos = image.find(lead)
    if pos < 0:  # equivalent XOR AX,AX encoding
        lead = lead[:1] + b"\x33" + lead[2:]
        pos = image.find(lead)
    assert pos >= 0, (filename, "workspace clear and MRT start")
    sub = pos+len(lead)
    addr = struct.pack("<H", mrt+0x2503)
    assert image[sub:sub+7] == b"\x81\x2e"+addr+b"\x88\x00\xc3", (filename, "MRT length")
    assert image[ptrs[0]-0x2500:ptrs[0]-0x2500+15] == struct.pack("<HBBBHHBBHH",32,4,15,1,151,127,0xc0,0,32,4)
    assert image[ptrs[4]-0x2500:ptrs[4]-0x2500+15] == struct.pack("<HBBBHHBBHH",64,5,31,1,299,127,0x80,0,32,4)
    # A near CALL reaches this routine from INIT.
    init_pos = 3+struct.unpack_from("<h", image, 1)[0]
    assert any(image[i] == 0xe8 and i+3+struct.unpack_from("<h", image, i+1)[0] == pos
               for i in range(init_pos, init_pos+96)), (filename, "missing INIT reservation")
    print(f"PASS: {filename}: 1130-byte disk tables and 1024-byte DMA buffer, TPA 0888h")
