# MBM flash map: `update <module>` to flash addresses

How the MBM firmware maps a firmware module name (`mbmfw`, `srmfw`, ...) to a
region of its flash, and where each region sits. Derived from the MBM V2.7-7
image as disassembled by [mbm-decompiler](https://github.com/alphalinux/mbm-decompiler);
function names and addresses below refer to that image.

## How `update` resolves a module

1. `cmd_update` (0x00189240) calls `cli_isValidFwModule` (0x00187b00), which
   checks the name against the `UPDATE_MODULES` string-pointer table at
   0x00298dac.
2. `fwgroup_task` (0x0011f588) calls `mvflash_modname` (0x0010a6a8), which
   maps the module to a flash directory entry by scanning `pSectorToModule[]`
   for an entry whose field at +0x14 equals the requested ID. The result is a
   sector index, not a byte address.
3. `rawwrite_program_flash` (0x00120268) reads the partition length with
   `lseek(fd, 0, SEEK_END)`, seeks back to the start and writes the image
   verbatim in chunks of at most 0x10000 bytes. Nothing is compressed or
   decompressed on the way.
4. `fwg_check_header` (0x0011ed58) gates the write on the APU image header:
   bytes 0 and 1 are 0x01, bytes 4 to 7 are `55 00 AA FF`, the data size is at
   +0x2c, the version string at +0x08 and the image name at +0x30. A wrong
   magic is rejected before anything is written. This is why the
   `GS1280_V73A.SYS` container (which starts `a8 00`) is rejected by
   `update srmfw`.

## Flash directory: `flDirLayout` at 0x00295a0c

Nineteen 32-byte `FL_DIR_ENTRY` records:

```
+0x00  field0   0 for every entry except errorlog (0x10000); meaning not confirmed
+0x04  name[20] partition name, NUL padded
+0x18  field1   packed: (erase_sector_index << 8) | directory_index
+0x1c  field2   size mask: partition_size - 1
```

`field1` is not a byte address. For example `srmfw` has `field1 = 0x2d04`:
sector 45, directory index 4.

## Flash geometry: one device, base 0x08400000, 8 MB

Device descriptors start at 0x00291148, one 72-byte (0x48) record per device.
Device 0 (magic `0x22c422c4`) is the one the directory uses:

```
+0x04 baseAddr      0x08400000
+0x08 halfSecCount  0x23 = 35         (sector % 35 selects the lower or upper 4 MB half)
+0x0c numRuns       4
+0x18[4] startSec   0, 31, 32, 34
+0x28[4] endSec     30, 31, 33, 34
+0x38[4] secSize    0x20000, 0x10000, 0x4000, 0x8000   (128K, 64K, 16K, 32K)
```

Sector sizes within each 4 MB half:

- sectors 0 to 30: 128 KB each (3.875 MB)
- sector 31: 64 KB
- sectors 32 and 33: 16 KB each
- sector 34: 32 KB

That adds up to exactly 0x400000 (4 MB) per half, 8 MB in all.

Device 1 (magic `0xc8c8c8c8`) is an alternative profile, 16 sectors of 256 KB
(4 MB), which the directory does not reference.

### Sector number to byte offset

`locate_mvflash_sector` (0x00108288) computes:

```
base = 0x08400000
if secnum >= 35: base += 0x400000      # upper 4 MB half
idx = secnum % 35
offset = base + sum(sector_size for sectors [0 .. idx))
```

`mvget_sector_size` (0x00108c58) walks the same descriptor to return a
sector's size.

## Address layout (device 0)

| Module | Sector | Start | End | Size |
|---|---|---|---|---|
| `mbmfw` / `pbmfw` | 0 | 0x08400000 | 0x08600000 | 2 MB |
| `cmmfw` | 16 | 0x08600000 | 0x08640000 | 256 KB |
| `cmmfsl` | 18 | 0x08640000 | 0x08660000 | 128 KB |
| `cmmfpga` | 19 | 0x08660000 | 0x08680000 | 128 KB |
| `sromfw` | 20 | 0x08680000 | 0x086a0000 | 128 KB |
| `xsromfw` | 21 | 0x086a0000 | 0x086c0000 | 128 KB |
| `nvram` | 22 | 0x086c0000 | 0x08780000 | 768 KB |
| `mbmfsl` / `pbmfsl` | 28 | 0x08780000 | 0x08800000 | 512 KB |
| `mbmboot` | 32 | 0x087f0000 | 0x08800000 | 64 KB |
| *upper half (sector 35 and up)* | | | | |
| `errorlog` | 35 | 0x08800000 | 0x08900000 | 1 MB |
| `pbmfpga` | 43 | 0x08900000 | 0x08920000 | 128 KB |
| `mbmfpga` | 44 | 0x08920000 | 0x08940000 | 128 KB |
| `srmfw` | 45 | 0x08940000 | 0x08b40000 | 2 MB |
| `xshfpga` | 64 | 0x08ba0000 | 0x08bc0000 | 128 KB |
| `cpld` | 65 | 0x08bc0000 | 0x08bd0000 | 64 KB |
| `sel` | 66 | 0x08be0000 | 0x08be4000 | 16 KB |
| `sdr` | 67 | 0x08bf0000 | 0x08bf4000 | 16 KB |

Start is computed from the sector number with the formula above; end is start
plus `field2 + 1`.

Not every directory entry is an `update` target. `UPDATE_MODULES` holds twelve
names: `CMMFW`, `CMMFPGA`, `SROMFW`, `XSROMFW`, `SRMFW`, `MBMFW`, `CMMFSL`,
`MBMFSL`, `PBMFPGA`, `MBMFPGA`, `XSHFPGA` and `CPLD`. `pbmfw`, `pbmfsl`,
`nvram`, `mbmboot`, `errorlog`, `sel` and `sdr` are not in it.

## Consequences

- The `srmfw` partition is 2 MB. The SRM console and PALcode inflate to about
  4.8 MB (V7.2-11 and V7.3-11), and the on-flash image is an APU-wrapped,
  self-decompressing image of about 830 KB. That is the correct input to
  `update srmfw`: not the inflated payload, and not HP's `.SYS` container. See
  [srm-console-image.md](srm-console-image.md).
- `mbmfw` and `pbmfw` share sector 0, and `mbmfsl` and `pbmfsl` share sector
  28. The MBM and PBM images select the same physical slot; they are not two
  regions.
- `mbmboot` (sector 32, 64 KB) sits in the top 64 KB of the `mbmfsl` slot.
  It is the only overlap.
- There is one physical flash device and no separate banks. There are no
  `/mvflashN` device path strings.

## Layout of the `mbmfw` image

- The image is 1,820,160 bytes (0x1BC600), for both V2.7-6 and V2.7-7.
- File offsets 0x000 to 0xF47 are ROM boot code, run from flash at
  0x08400000.
- The application from file offset 0xF48 onward is copied to RAM and linked
  to run at 0x00108000. A disassembler must therefore load the whole file at
  base 0x001070B8 (0x00108000 minus 0xF48), so that file offset plus
  0x001070B8 gives the runtime address. The file then covers 0x001070B8 to
  0x002C36B7. mbm-decompiler uses this base.

Loading at 0x00100000 instead leaves every absolute reference 0x70B8 off.
The mismatch first showed up as a switch whose jump table was referenced at
0x001E47D0 but whose 0x59 pointers sat at file offset 0x001DD718;
0x001E47D0 minus 0x001DD718 is 0x70B8. String references check out the same
way: `"CLI"` at 0x0016D4F4 is at file offset 0x0016643C.
