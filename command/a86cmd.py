#!/usr/bin/env python3
"""Build the repository's small-model ASM86 sources using NASM.
Only the explicit syntax used by FORMAT.A86 is supported; NASM rejects
unsupported constructs. Code and data have independent segment offsets.
"""
import argparse
import re
import subprocess
import tempfile
from pathlib import Path

HEADER = """cpu 8086
bits 16
section .header start=0
db 1
dw (code_end-code_start)/16,0,(code_end-code_start)/16,(code_end-code_start)/16
db 2
dw (data_end-data_start)/16,0,(data_end-data_start)/16,(data_end-data_start)/16
times 128-($-$$) db 0
section .text follows=.header align=16 vstart=0
code_start:
"""

def translate(path, multi_sector=1, include_dir=None):
    lines = [HEADER]
    segment = None
    for raw in path.read_text(encoding="ascii").rstrip("\x1a\r\n").splitlines():
        # Quoted semicolons in DB strings must survive. Only transform
        # instruction lines; data definitions are otherwise NASM syntax.
        line = raw.strip()
        if not line or line.startswith(";"):
            continue
        if line.lower() == "cseg":
            segment = "code"
            continue
        if line.lower() == "dseg":
            if segment != "code":
                raise ValueError("expected CSEG before DSEG")
            lines += ["times (-($-$$)) & 15 db 0", "code_end:",
                      "section .data follows=.text align=16 vstart=0", "data_start:"]
            segment = "data"
            continue
        if re.fullmatch(r"org\s+100h", line, re.I):
            if segment != "data":
                raise ValueError("unexpected ORG")
            lines.append("times 256 db 0")
            continue
        if line.lower() == "end":
            break
        inc = re.fullmatch(r"include\s+(\S+)", line, re.I)
        if inc:
            data = ((include_dir or path.parent) / inc[1]).read_text(encoding="ascii").rstrip("\x1a\r\n")
            lines.append(data)
            continue
        rs = re.fullmatch(r"(\w+)\s+rs\s+(.+)", line, re.I)
        if rs:
            lines.append(f"{rs[1]}: times {rs[2]} db 0")
            continue
        if re.match(r"FMT_MULTI\s+equ\s", line, re.I):
            lines.append(f"FMT_MULTI equ {multi_sector}")
            continue
        if re.match(r"(?:\w+\s+)?(?:db|dw|dd|equ)\s", line, re.I):
            lines.append(line)
            continue
        # Explicit ASM86 memory operands become NASM brackets.
        line = re.sub(r"\b(byte|word)\s+ptr\s+(\[[^\]]+\]|\.?[\w]+(?:\+[\w]+)?)",
                      lambda m: m[1].lower()+" "+(m[2] if m[2].startswith("[") else "["+m[2].lstrip(".")+"]"),
                      line, flags=re.I)
        line = re.sub(r"\boffset\s+", "", line, flags=re.I)
        lines.append(line)
    if segment != "data":
        raise ValueError("missing DSEG")
    lines += ["times (-($-$$)) & 15 db 0", "data_end:"]
    return "\n".join(lines)+"\n"

def main():
    p = argparse.ArgumentParser()
    p.add_argument("source", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--nasm", default="nasm")
    p.add_argument("--multi-sector", type=int, choices=(0, 1), default=1)
    p.add_argument("--include-dir", type=Path)
    a = p.parse_args()
    a.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        asm = Path(tmp)/"command.asm"
        asm.write_text(translate(a.source, a.multi_sector, a.include_dir), encoding="ascii")
        subprocess.run([a.nasm, "-f", "bin", str(asm), "-o", str(a.output)], check=True)

if __name__ == "__main__":
    main()
