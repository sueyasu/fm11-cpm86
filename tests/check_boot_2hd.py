#!/usr/bin/env python3
"""Check bootable 2HD D88 CHRN, uniform sector sizes and resident layout."""
import pathlib
import struct
import sys
from build_boot_2hd import (CYLINDERS, HEADS, SECTORS, BOOT_SIDE_BYTES,
                           RAW_BYTES, RESERVED_BYTES,
                           RESIDENT_BYTES, HEADER_BYTES, make_d88, build_raw)


def check_directory(raw):
    directory = raw[RESERVED_BYTES:RESERVED_BYTES + 128*32]
    assert len(directory) == 128*32
    for i in range(0, len(directory), 32):
        entry = directory[i:i+32]
        if entry[0] == 0xe5:
            continue
        assert 0 <= entry[0] <= 15, f"invalid CP/M user in directory entry {i//32}"
        assert entry[1:9].strip(b" "), f"empty filename in directory entry {i//32}"
        # DSM=299, with little-endian 16-bit block numbers.
        assert all(block <= 299 for block in struct.unpack_from("<8H", entry, 16)), (
            f"allocation number out of range in entry {i//32}"
        )


def check(ipl_path, bios_path, raw_path, d88_path):
    ipl, bios, raw, d88 = [
        pathlib.Path(path).read_bytes()
        for path in (ipl_path, bios_path, raw_path, d88_path)
    ]
    assert len(ipl) == 512 and len(bios) == 0x1900
    assert bytes.fromhex("ba 23 fd ec f6 d0 24 03 2e a2") in ipl
    assert bytes.fromhex("ba 35 fd 2e a0") in ipl
    assert len(raw) == RAW_BYTES == 1261568
    assert BOOT_SIDE_BYTES == 0x2000
    assert RESERVED_BYTES == 0x8000
    assert d88[0x1b] == 0x20
    assert struct.unpack_from("<I", d88, 0x1c)[0] == len(d88)
    assert raw[:512] == ipl
    assert raw[512:1024] == bytes(512)
    assert raw[BOOT_SIDE_BYTES+RESIDENT_BYTES:3*BOOT_SIDE_BYTES] == bytes(512)
    assert len(d88) == 1281968
    # Resident is contiguous from C0/H1/S1; CP/M directory at C2/H0.
    assert raw[BOOT_SIDE_BYTES+0x2500:BOOT_SIDE_BYTES+RESIDENT_BYTES] == bios
    # A boot image may contain imported .CMD files.  Empty directory
    # slots are E5h; occupied entries have a valid CP/M user number.
    # Do not require the first entry to be empty.
    check_directory(raw)

    pos = HEADER_BYTES
    recovered = bytearray()
    for track in range(CYLINDERS*HEADS):
        assert struct.unpack_from("<I", d88, 0x20+4*track)[0] == pos
        cyl, head = divmod(track, 2)
        length = 1024
        n = 3
        density = 0
        for sector in range(1,SECTORS+1):
            ch, hh, sid, sn, count, den, _, _, _, size = \
                struct.unpack_from("<BBBBHBBB5sH", d88, pos)
            assert (ch,hh,sid,sn,count,den,size) == (
                cyl,head,sector,n,SECTORS,density,length)
            pos += 16
            recovered.extend(d88[pos:pos+length])
            pos += length
    assert pos == len(d88)
    assert recovered == raw, "RAW must equal concatenated D88 sector payloads"

    # Exercise the builder's 4 KiB/EXM=1 allocation-directory path.
    import tempfile
    with tempfile.TemporaryDirectory() as temp:
        path = pathlib.Path(temp)/"BIG.CMD"
        path.write_bytes(bytes(range(256))*4352)  # 1088 KiB, crosses allocation block 255
        disk = build_raw(bytes(0x2500),bios,ipl,[path])
        # Regression: populated images must pass the same directory
        # validation used for bootable images with imported .CMD files.
        check_directory(disk)
        corrupted = bytearray(disk)
        corrupted[RESERVED_BYTES] = 0x30
        try:
            check_directory(corrupted)
            raise AssertionError("invalid CP/M directory user was accepted")
        except AssertionError as exc:
            if "invalid CP/M user" not in str(exc):
                raise
        directory = disk[RESERVED_BYTES:RESERVED_BYTES+64]
        assert directory[:1] == b"\x00"
        assert directory[32:33] == b"\x00"
        assert directory[1:9] == b"BIG     "
        assert directory[12] == 1 and directory[15] == 128
        assert directory[32+12] == 3
        assert struct.unpack_from("<8H", directory, 16) == tuple(range(1,9))
        all_entries = disk[RESERVED_BYTES:RESERVED_BYTES+128*32]
        allocated = []
        for i in range(0, len(all_entries), 32):
            entry = all_entries[i:i+32]
            if entry[0] != 0xe5:
                allocated.extend(b for b in struct.unpack_from("<8H", entry, 16) if b)
        assert allocated == list(range(1,273))
        assert b"".join(disk[RESERVED_BYTES+b*4096:RESERVED_BYTES+(b+1)*4096] for b in allocated) == path.read_bytes()
        many = []
        for i in range(129):
            f = pathlib.Path(temp)/f"F{i:03}.CMD"
            f.write_bytes(b"")
            many.append(f)
        assert build_raw(bytes(0x2500),bios,ipl,many[:128])[RESERVED_BYTES+127*32] == 0
        try:
            build_raw(bytes(0x2500),bios,ipl,many)
        except ValueError as exc:
            assert "directory" in str(exc)
        else:
            raise AssertionError("directory overflow accepted")
        assert disk[RESERVED_BYTES+4096:RESERVED_BYTES+4096+256] == bytes(range(256))
        assert make_d88(disk,"TEST")[0x1b] == 0x20
    print("PASS: 2HD MFM IPL, DMA resident layout, D88 1024-byte CHRN and directory extents")


if __name__ == "__main__":
    if len(sys.argv) != 5:
        sys.exit("usage: check_boot_2hd.py ipl.bin cbios_2hd.bin boot.raw boot.d88")
    check(*sys.argv[1:])
