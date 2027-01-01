#!/usr/bin/env python3
"""MFM-6: compare the FM-11 CP/M 2HD builders and verify guest file exchange.

No system ROM, CP/M binaries, cpmtools or third-party Python modules required.
The exchange disk is data-only. Never use it as a boot or FORMAT target.
"""
import argparse
from collections import defaultdict
import hashlib
import importlib.util
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile

import build_boot_2hd as cpm86

TRACKS, SECTORS, SECTOR_BYTES = 154, 8, 1024
SIDE_BYTES = SECTORS * SECTOR_BYTES
RAW_SIZE = TRACKS * SIDE_BYTES
DATA_OFFSET = 4 * SIDE_BYTES
BLOCK_SIZE, BLOCKS, DIRECTORY_ENTRIES = 4096, 300, 128
RECORD_SIZE, EXTENT_RECORDS = 128, 256
HEADER_SIZE = 0x2b0
SECTOR_HEADER = struct.Struct("<BBBBHBBB5sH")
CPM86_ROOT = Path(__file__).resolve().parents[1]
COPY_NAMES = ("C80.BIN", "C3.BIN", "C86.BIN", "BACK80.BIN")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def payload(name, size):
    # Unique deterministic byte stream; includes binary controls such as ^Z.
    return hashlib.shake_256(("FM11 MFM-6 " + name).encode("ascii")).digest(size)


def originals():
    # FILLER and SMALL occupy blocks 1..251. CHAIN occupies 252..260,
    # crosses 255/256 and has two physical directory extents (32+4 KiB).
    return {
        "FILLER.BIN": payload("FILLER", 250 * BLOCK_SIZE),
        "SMALL.BIN": payload("SMALL", BLOCK_SIZE),
        "CHAIN.BIN": payload("CHAIN", 9 * BLOCK_SIZE),
    }


def d88_to_raw(data):
    require(len(data) >= HEADER_SIZE, "short D88 header")
    require(data[0x1b] == 0x20, "not a 2HD D88")
    require(struct.unpack_from("<I", data, 0x1c)[0] == len(data),
            "D88 size mismatch or multiple disks")
    offsets = struct.unpack_from("<164I", data, 0x20)
    require(not any(offsets[TRACKS:]), "unexpected extra tracks")
    tracks = offsets[:TRACKS]
    ordered = sorted(tracks)
    require(len(set(tracks)) == TRACKS and ordered[0] == HEADER_SIZE
            and ordered[-1] < len(data), "missing or invalid D88 track offsets")
    ends = dict(zip(ordered, ordered[1:] + [len(data)]))
    raw = bytearray()
    for index, pos in enumerate(tracks):
        end = ends[pos]
        cyl, head = divmod(index, 2)
        sectors = {}
        for _ in range(SECTORS):
            require(pos + SECTOR_HEADER.size <= end, "short sector header")
            c, h, r, n, total, density, deleted, status, _, length = (
                SECTOR_HEADER.unpack_from(data, pos))
            pos += SECTOR_HEADER.size
            require((c, h, n, total, density, deleted, status, length) ==
                    (cyl, head, 3, SECTORS, 0, 0, 0, SECTOR_BYTES),
                    f"C{cyl}/H{head}/R{r}: invalid 1024-byte MFM sector")
            require(1 <= r <= SECTORS and r not in sectors,
                    f"C{cyl}/H{head}: invalid or duplicate sector ID")
            require(pos + length <= end, "short sector data")
            sectors[r] = data[pos:pos + length]
            pos += length
        require(pos == end, "unexpected track padding")
        for sector in range(1, SECTORS + 1):
            raw.extend(sectors[sector])
    require(len(raw) == RAW_SIZE, "unexpected raw size")
    return bytes(raw)


def read_image(path):
    data = path.read_bytes()
    if path.suffix.lower() == ".raw":
        require(len(data) == RAW_SIZE, "not a uniform FM-11 2HD RAW")
        return data
    require(path.suffix.lower() in (".d88", ".d77"), "expected RAW/D88/D77")
    return d88_to_raw(data)


def files_from_raw(raw):
    """Return {(user, name): (record-aligned data, allocation block list)}.

    Independently decode EX/S2/RC with EXM=1 and 16-bit block pointers.
    Check all live file entries, physical extents, and cross-file allocation.
    The fixture contains no directory labels or date-stamp entries.
    """
    require(len(raw) == RAW_SIZE, "wrong RAW size")
    entries = defaultdict(dict)
    used_blocks = set()
    for i in range(DIRECTORY_ENTRIES):
        off = DATA_OFFSET + 32 * i
        ent = raw[off:off + 32]
        user = ent[0]
        if user == 0xe5 or user in (0x20, 0x21):
            continue
        require(user <= 15, f"entry {i}: unexpected status {user:02x}")
        name = bytes(x & 127 for x in ent[1:9]).decode("ascii").rstrip()
        ext = bytes(x & 127 for x in ent[9:12]).decode("ascii").rstrip()
        key = (user, name + ("." + ext if ext else ""))
        require(bool(name), f"entry {i}: empty filename")
        extent = (ent[12] & 31) + 32 * (ent[14] & 63)
        physical = extent // 2
        require(ent[15] <= 128, f"{key}: invalid record count")
        records = (extent % 2) * 128 + ent[15]
        blocks = list(struct.unpack_from("<8H", ent, 16))
        needed = (records * RECORD_SIZE + BLOCK_SIZE - 1) // BLOCK_SIZE
        require(all(blocks[:needed]) and not any(blocks[needed:]),
                f"{key}: invalid allocation vector for extent {extent}")
        blocks = blocks[:needed]
        require(physical not in entries[key], f"{key}: duplicate physical extent")
        data = bytearray()
        for block in blocks:
            require(1 <= block < BLOCKS and block not in used_blocks,
                    f"{key}: invalid or cross-linked allocation block {block}")
            used_blocks.add(block)
            start = DATA_OFFSET + block * BLOCK_SIZE
            data.extend(raw[start:start + BLOCK_SIZE])
        entries[key][physical] = (bytes(data[:records * RECORD_SIZE]), blocks)
    files = {}
    for key, parts in entries.items():
        require(sorted(parts) == list(range(len(parts))), f"{key}: missing extent")
        for i in range(len(parts) - 1):
            require(len(parts[i][0]) == EXTENT_RECORDS * RECORD_SIZE,
                    f"{key}: short intermediate extent")
        files[key] = (b"".join(parts[i][0] for i in range(len(parts))),
                      [b for i in range(len(parts)) for b in parts[i][1]])
    return files


def verify_raw(raw, expected_copies=(), verbose=True):
    files = files_from_raw(raw)
    expected = originals()
    for name in COPY_NAMES:
        if (0, name) in files or name in expected_copies:
            expected[name] = expected["CHAIN.BIN"]
    require(set(files) == {(0, name) for name in expected},
            "missing or unexpected files (use the dedicated user-0 exchange disk)")
    for name, content in expected.items():
        data, blocks = files[0, name]
        require(data == content, f"{name}: file contents/record length differ")
        if name in ("CHAIN.BIN", *COPY_NAMES):
            require(len(data) > 32768 and max(blocks) >= 256,
                    f"{name}: did not exercise high-block multi-extent data")
        if verbose:
            digest = hashlib.sha256(data).hexdigest()
            limits = f"{min(blocks)}..{max(blocks)}" if blocks else "-"
            print(f"PASS {name:12} {len(data):7} bytes blocks {limits:>8} sha256={digest}")
    if verbose:
        used = sum(len(blocks) for _, blocks in files.values())
        print(f"PASS: directory and data, {BLOCKS - 1 - used} free 4 KiB blocks")


def stage_files(folder, contents):
    files = []
    for name, data in contents.items():
        path = folder / name
        path.write_bytes(data)
        files.append(path)
    return files


def raw86(files):
    # Placeholder inputs only exercise the existing image builder, not code.
    return cpm86.build_raw(bytes(cpm86.CORE_BYTES),
                           b"\xe9" + bytes(cpm86.BIOS_BYTES - 1),
                           bytes(cpm86.IPL_BYTES), files)


def create(path):
    with tempfile.TemporaryDirectory() as temp:
        raw = raw86(stage_files(Path(temp), originals()))
    # Erased reserved cylinders: no system is installed.
    raw = b"\xe5" * DATA_OFFSET + raw[DATA_OFFSET:]
    verify_raw(raw, verbose=False)
    data = cpm86.make_d88(raw, "MFM6 EXCHANGE") if path.suffix.lower() == ".d88" else raw
    require(path.suffix.lower() in (".d88", ".raw"), "choose .d88 or .raw")
    with path.open("xb") as f:
        f.write(data)
    print(f"Created data-only exchange disk: {path} ({len(data)} bytes)")


def load_builder(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    require(spec is not None and spec.loader is not None, f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def diskdef(path, name):
    source = path.read_text()
    match = re.search(rf"(?m)^diskdef {re.escape(name)}\s*\n(.*?)^end\b",
                      source, flags=re.S)
    require(match is not None, f"{path}: missing {name}")
    return dict(line.split() for line in match[1].splitlines()
                if line.strip() and not line.lstrip().startswith("#"))


def dpb(path, label, size):
    # Parse the numeric DB/DW data only, ignoring labels and comments.
    source = path.read_text()
    match = re.search(rf"(?im)^{re.escape(label)}\b:?\s*", source)
    require(match is not None, f"{path}: missing {label}")
    raw = bytearray()
    for line in source[match.end():].splitlines():
        line = line.split(";", 1)[0].strip()
        if not line:
            continue
        m = re.fullmatch(r"(?i)(db|dw)\s+(.+)", line)
        require(m is not None, f"{path}: incomplete numeric DPB")
        for v in m[2].split(","):
            v = v.strip().lower()
            n = int(v[:-1], 16) if v.endswith("h") else int(v, 0)
            raw.extend(n.to_bytes(1 if m[1].lower() == "db" else 2, "little"))
        if len(raw) >= size:
            break
    require(len(raw) == size, f"{path}: wrong DPB size")
    return struct.unpack("<HBBBHHBBHH" + ("BB" if size == 17 else ""), raw)


def host_test(cpm80_root, cpm3_root):
    defs = {"seclen": "1024", "tracks": "154", "sectrk": "8",
            "blocksize": "4096", "maxdir": "128", "boottrk": "4",
            "skew": "0", "os": "2.2"}
    for root, name in ((CPM86_ROOT, "fm11-cpm86-2hd"),
                       (cpm80_root, "fm11-cpm80-2hd"),
                       (cpm3_root, "fm11-cpm80-2hd")):
        require(diskdef(root / "diskdefs", name) == defs,
                f"{root}: diskdefs mismatch")

    for root, path, label, spt, off, cks, size in (
        (CPM86_ROOT, "src/cbios.asm", "dpb_2hd", 64, 4, 32, 15),
        (cpm80_root, "cpm22/bios/bios.asm", "DPB2HD", 128, 2, 32, 15),
        (cpm3_root, "cpm3/fm11/ldrbios.asm", "dpbhd", 128, 2, 0, 17),
        (cpm3_root, "cpm3/fm11/fm11bios.asm", "dpbhd", 128, 2, 32, 17),
    ):
        expected = (spt, 5, 31, 1, 299, 127, 128, 0, cks, off)
        if size == 17:
            expected += (0, 0)
        require(dpb(root / path, label, size) == expected, f"{path}: DPB mismatch")
        require(spt * off * RECORD_SIZE == DATA_OFFSET, "reserved area mismatch")
        for record in range((BLOCKS * BLOCK_SIZE) // RECORD_SIZE):
            track, within = divmod(record, spt)
            if spt == 128:
                cyl = track + off
                head, within = divmod(within, 64)
            else:
                cyl, head = divmod(track + off, 2)
            sector, sub = divmod(within, 8)
            physical = ((cyl * 2 + head) * SIDE_BYTES +
                        sector * SECTOR_BYTES + sub * RECORD_SIZE)
            require(physical == DATA_OFFSET + record * RECORD_SIZE,
                    f"{path}: logical record translation differs")
    print("PASS: diskdefs, four DPBs and all 9600 filesystem records")

    cpm80 = load_builder(cpm80_root / "tools/mk2hd_d88.py", "builder80")
    cpm3 = load_builder(cpm3_root / "tools/mk2hd_d88.py", "builder3")
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp)
        base = originals()
        for name in COPY_NAMES:
            base[name] = base["CHAIN.BIN"]
        files = stage_files(folder, base)
        raws = (raw86(files), cpm80.make_raw(b"", b"", b"", files),
                cpm3.make_raw(b"", b"", b"", files))
        for name, raw, builder in zip(("CP/M-86", "CP/M-80", "CP/M 3"),
                                      raws, (cpm86, cpm80, cpm3)):
            verify_raw(raw, COPY_NAMES, verbose=False)
            require(raw[DATA_OFFSET:] == raws[0][DATA_OFFSET:],
                    f"{name}: filesystem bytes differ")
            d88 = builder.make_d88(raw, "MFM6 HOST")
            require(d88_to_raw(d88) == raw, f"{name}: D88 round trip differs")
            # Use CP/M 3's real conversion utility as a separate reader/writer.
            src = folder / "host.d88"
            dst = folder / "host.raw"
            back = folder / "back.d88"
            src.write_bytes(d88)
            converter = cpm3_root / "tools/raw2d88.py"
            for inp, out in ((src, dst), (dst, back)):
                subprocess.run([sys.executable, str(converter), str(inp), str(out),
                                "--media", "2hd", "--force"],
                               check=True, stdout=subprocess.DEVNULL)
            require(dst.read_bytes() == raw and d88_to_raw(back.read_bytes()) == raw,
                    f"{name}: CP/M 3 converter round trip differs")
            print(f"PASS: {name} identical directory/data bytes, D88 and RAW")

        # Verify boundary file lengths, including empty and partial records.
        lengths = (0, 1, 127, 128, 129, 4095, 4096, 4097,
                   16383, 16384, 16385, 32767, 32768, 32769, 65536, 65537)
        boundary = {f"B{i:02}.BIN": payload(str(i), n) for i, n in enumerate(lengths)}
        files = stage_files(folder, boundary)
        raw_images = (raw86(files), cpm80.make_raw(b"", b"", b"", files),
                      cpm3.make_raw(b"", b"", b"", files))
        for raw in raw_images:
            decoded = files_from_raw(raw)
            require(len(decoded) == len(boundary), "boundary file count mismatch")
            for name, original in boundary.items():
                data, blocks = decoded[0, name]
                require(data[:len(original)] == original and
                        len(data) == ((len(original) + 127) // 128) * 128,
                        f"{name}: record length/content mismatch")
        require(all(raw[DATA_OFFSET:DATA_OFFSET + BLOCK_SIZE] ==
                    raw_images[0][DATA_OFFSET:DATA_OFFSET + BLOCK_SIZE]
                    for raw in raw_images), "boundary directory entries differ")
        print("PASS: 16 file-size cases (empty, sector/block/extent boundaries)")

        # Check the final 16-bit block ID and the exact 128-entry directory limit.
        builders = (raw86, lambda f: cpm80.make_raw(b"", b"", b"", f),
                    lambda f: cpm3.make_raw(b"", b"", b"", f))
        full = payload("FULL", (BLOCKS - 1) * BLOCK_SIZE)
        files = stage_files(folder, {"FULL.BIN": full})
        for build in builders:
            require(files_from_raw(build(files))[0, "FULL.BIN"] ==
                    (full, list(range(1, BLOCKS))), "last allocation block mismatch")
        overflow = stage_files(folder, {"OVER.BIN": full + b"x"})
        directory = stage_files(folder, {f"D{i:03}.BIN": b"" for i in range(129)})
        for build in builders:
            require(len(files_from_raw(build(directory[:128]))) == 128,
                    "128-entry directory limit mismatch")
            expect_failure(lambda: build(overflow), "disk overflow")
            expect_failure(lambda: build(directory), "directory overflow")
        print("PASS: block 299, 128 directory entries and capacity limits")

        # Demonstrate verifier rejection, not simply success on its own output.
        bad = bytearray(raws[0])
        bad[DATA_OFFSET + 256 * BLOCK_SIZE] ^= 1
        expect_failure(lambda: verify_raw(bad, COPY_NAMES, verbose=False), "data corruption")
        bad = bytearray(cpm86.make_d88(raws[0], "MFM6 HOST"))
        bad[HEADER_SIZE + 6] = 0x40
        expect_failure(lambda: d88_to_raw(bad), "FM density")
        bad = bytearray(raws[0])
        # Duplicate a live allocation block inside the first directory entry.
        bad[DATA_OFFSET + 18:DATA_OFFSET + 20] = bad[DATA_OFFSET + 16:DATA_OFFSET + 18]
        expect_failure(lambda: files_from_raw(bad), "cross-linked allocation")
        print("PASS: corrupted data, FM sectors and cross-linked allocation rejected")


def expect_failure(call, description):
    try:
        call()
    except ValueError:
        return
    raise ValueError(f"negative test accepted {description}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="op", required=True)
    p = sub.add_parser("host-test", help="compare all three source trees")
    p.add_argument("--cpm80", type=Path, required=True)
    p.add_argument("--cpm3", type=Path, required=True)
    p = sub.add_parser("create", help="create new, data-only fixture (no overwrite)")
    p.add_argument("image", type=Path)
    p = sub.add_parser("verify", help="read-only verification of guest-written files")
    p.add_argument("image", type=Path)
    p.add_argument("--expect", nargs="+", choices=COPY_NAMES, default=())
    p.add_argument("--complete", action="store_true", help="require all four guest copies")
    args = parser.parse_args()
    try:
        if args.op == "host-test":
            host_test(args.cpm80.resolve(), args.cpm3.resolve())
        elif args.op == "create":
            create(args.image)
        else:
            verify_raw(read_image(args.image),
                       COPY_NAMES if args.complete else args.expect)
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"FAIL: {exc}\n")


if __name__ == "__main__":
    main()
