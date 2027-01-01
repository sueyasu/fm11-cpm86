# FM-11 CP/M-86 native 2HD bootable D88

The CBIOS uses fixed drive letters independently of the boot medium:

- A:..D: 2D Mini-FDC units 0..3, DMA channel 0.
- E:..H: 2HD standard FDC units 0..3, DMA channel 1.

The initial drive is A: through D: for 2D or E: through H: for 2HD, according to the boot DIP unit (0..3).

## Build

Provide the external 0x2500-byte CP/M-86 core at
`external/system/cpm86_core.bin`, optionally supply command files in
`external/commands/`, and run `make boot-2hd`.

Outputs are `build/ipl_2hd.bin` (512 bytes),
`build/cbios_2hd.bin` (0x1900 bytes),
`build/fm11_cpm86_2hd.raw` (1,261,568 bytes), and
`build/fm11_cpm86_2hd.d88` (all-MFM D88, 1,281,968 bytes).

## Physical layout

| Physical location | Format | Data |
|---|---|---|
| C0/H0 | 8 x 1024 bytes, MFM | 512-byte IPL in S1, padded |
| C0/H1 | 8 x 1024 bytes, MFM | Resident sectors 1..8 |
| C1/H0 | 8 x 1024 bytes, MFM | Resident sectors 9..16 (last 512 bytes padded) |
| C1/H1 | 8 x 1024 bytes, MFM | Reserved |
| C2/H0 onward | 8 x 1024 bytes, MFM | CP/M filesystem |

The IPL relocates from physical 07C00h to 01000h, then DMA-loads
16 x 1024-byte sectors at 04000h..07FFFh (the last 512 bytes are
padding), entering CBIOS at 0400:2500.

The DPB is SPT=64, BSH=5, BLM=31, EXM=1, DSM=299, DRM=127,
AL0=80h, AL1=0, CKS=32, OFF=4. Of 300 4-KiB blocks, block 0
is directory storage and 299 blocks hold file data. Each directory
entry has eight 16-bit allocation pointers. The ALV and CSV are
38 and 32 bytes per drive, respectively.

RAW is a uniform payload stream; resident starts at 0x2000 and
the filesystem at 0x8000. D88 uses N=3 and density=0 throughout.
The updated `diskdefs` uses 154 side-tracks and boottrk 4.
Legacy mixed-geometry disks are incompatible; copy files out using
the old BIOS/diskdefs and rebuild. The bundled FORMAT supports the new format; do not use older FORMAT binaries.
FORMAT /S writes and verifies the padded IPL and resident sectors.

Run `make test` without a proprietary CP/M core to verify geometry,
D88 record headers, CBIOS layout, resident placement, and allocations
using a synthetic **nonbootable** core. Boot of this revised geometry has been confirmed by the project maintainer; real hardware validation remains necessary.

Mount the image in the desired physical 2HD FDD (0..3), set `[DIPSW] 2HD_FDD=true` and `boot_drive` to that unit, and disable the other boot media. For example, unit 2 starts CP/M-86 on G:.
