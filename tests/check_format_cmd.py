#!/usr/bin/env python3
"""Verify the generated two-group CP/M-86 CMD file and embedded IPLs."""
import struct
import sys
from pathlib import Path

cmd = Path(sys.argv[1]).read_bytes()
code = struct.unpack_from("<B4H", cmd, 0)
data = struct.unpack_from("<B4H", cmd, 9)
assert code[0] == 1 and data[0] == 2
assert cmd[18:128] == bytes(110)
for _, size, base, minimum, maximum in (code, data):
    assert size and base == 0 and minimum == maximum == size
assert len(cmd) == 128 + 16*(code[1]+data[1])
assert cmd[128:130] == bytes.fromhex("8cd8")  # MOV AX,DS
dseg = cmd[128+16*code[1]:]
assert dseg[:256] == bytes(256)
ipls = b"".join(Path(p).read_bytes() for p in sys.argv[2:])
assert ipls in dseg
assert len(dseg) < 65536
print("PASS: FORMAT.CMD header, code/data groups and IPL assets")
