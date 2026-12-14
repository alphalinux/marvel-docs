# CMM3 flash bank map

Derived from `CMM3_V2_7_5.BIN`, mainly `smlan_get_fwversion` (`0x03FA901D`),
`smlan_fwupdate` (`0x03FA8C78`), `fw_download_and_verify` (`0x03FA0D90`) and
the flash driver that the firmware copies into RAM at startup. Addresses are
CMM physical addresses; see [cmm-memory-map.md](cmm-memory-map.md) for the
overall layout.

## Overview

The CMM can query and update six firmware banks, selected by a numeric type
code in the SM LAN management interface. A version query scans the bank's
flash for an image header. Updates are refused while the write-protect jumper
is installed (I/O port `0x500`, bit 12).

## Bank table

| Type | Flash segment index | Base address | Firmware name | Contents |
|---|--:|---|---|---|
| 0 | `0x1A` | `0x03FA0000` | `cmmfw` | CMM firmware (this image) |
| 1 | `0x18` | `0x03F80000` | `cmmfpga` | CMM FPGA bitstream |
| 2 | `0x16` | `0x03F60000` | `sromfw` | EV7 SROM |
| 3 | `0x17` | `0x03F70000` | `xsromfw` | EV7 extended SROM |
| 4 | `0x00` | `0x03E00000` | `srmfw` | SRM console |
| 7 | `0x1E` | `0x03FE0000` | `cmmfsl` | CMM fail-safe loader |

The base addresses come from the type dispatch in `smlan_get_fwversion`
(jump table at `0x03FA905C`; types 5 and 6 fall through to the error case) and
the segment indices from `smlan_fwupdate`.

For type 0, a query with sub-type `0x02` reports the version of the running
image from RAM (`0x106C6` onward) instead of scanning flash.

```
0x03E00000  +-----------------+
            |   srmfw (SRM)   |  type 4
            +-----------------+
                   ...
0x03F60000  +-----------------+
            |    sromfw       |  type 2
0x03F70000  +-----------------+
            |    xsromfw      |  type 3
0x03F80000  +-----------------+
            |    cmmfpga      |  type 1
            +-----------------+
                   ...
0x03FA0000  +-----------------+
            |    cmmfw        |  type 0
0x03FC9FFF  +-----------------+
                   ...
0x03FE0000  +-----------------+
            |    cmmfsl       |  type 7
            +-----------------+
```

## Flash chip

`fw_download_and_verify` probes the chip and accepts part ID `0x8890`, an
Intel 28F160B3 top-boot part (16 Mbit, 2 MB). The update type codes map to
flash segment indices, which index the driver's block table.

## The RAM-resident flash driver

The flash driver is part of the CMM image, but it never runs from flash. The
startup initialization table (see [cmm-memory-map.md](cmm-memory-map.md))
copies 0x503 bytes from ROM `0x03FC96A8` to RAM `0x16914`, and the firmware
calls the driver at its RAM addresses. This is why the ROM copy at
`0x03FC96B4 - 0x03FC9AA3` has no static callers: it is the same code, seen at
its load address instead of its run address. The names below are
descriptive labels from this analysis; a few small helpers are omitted.
Running from RAM is what allows
the CMM to erase and program the flash device it boots from.

| RAM address | ROM copy | Name | Role |
|---|---|---|---|
| `0x16920` | `0x03FC96B4` | `flash_read_status` | Issue Read Status (`0x70`), return 1 while bit 7 is clear (busy) |
| `0x16953` | `0x03FC96E7` | `flash_read_id` | Issue Read Identifier (`0x90`), read manufacturer and device ID |
| `0x16996` | `0x03FC972A` | `flash_erase_setup_confirm` | Block Erase (`0x20`, `0xD0`) |
| `0x169AA` | `0x03FC973E` | `flash_decode_status` | Map status error bits to a code: bit 3 (VPP) gives 1, bit 5 (erase) gives 2 |
| `0x169F6` | `0x03FC978A` | `flash_reset_read_array` | Read Array (`0xFF`) |
| `0x16A1D` | `0x03FC97B1` | `flash_clear_status` | Clear Status Register (`0x50`) |
| `0x16A2C` | `0x03FC97C0` | `flash_poll_status` | Kick the watchdog, then Read Status |
| `0x16A60` | `0x03FC97F4` | `flash_program_word` | Word Program (`0x40`, data) |
| `0x16AB0` | `0x03FC9844` | `flash_get_segment_table` | Return the block count |
| `0x16ABF` | `0x03FC9853` | `flash_get_sector_info` | `(index, &info)`: look up one block table entry |
| `0x16AE7` | `0x03FC987B` | `flash_erase_sector` | Erase one block |
| `0x16B8A` | `0x03FC991E` | `flash_write_sector` | `(index, offset, buf, len)`: program data |
| `0x16C83` | `0x03FC9A17` | `flash_probe_chip` | Return manufacturer and part ID |
| `0x16CAC` | `0x03FC9A40` | `flash_finalize_and_reset` | Reset the CMM (below) |
| `0x16D0F` | `0x03FC9AA3` | `flash_write_image` | Erase, program in 32 KB chunks, reset after `cmmfw` or `cmmfsl` |

The command and status functions write to the fixed address `0x03E80000`. On
this Intel part the identifier and status commands apply to the whole device,
so any address inside it serves; `0x03E80000` lies 512 KB into the `srmfw`
area. Erase and program use the per-block addresses from the block table.

`flash_write_image` calls `flash_finalize_and_reset` itself when the segment
index is `0x1A` (`cmmfw`) or `0x1E` (`cmmfsl`), and `smlan_fwupdate` also
calls it directly.

### Watchdog, not VPP

The writes of `0xF01E` followed by `0x0FE1` to I/O port `0xF4C8` are the
386EX watchdog timer's clear sequence (`WDTCLR`). The driver issues them
while polling the status register so that long erase and program operations
do not let the watchdog reset the CMM. They do not control the programming
voltage.

### Reset sequence

`flash_finalize_and_reset`:

```
out(0xF4C8, 0xF01E)   ; watchdog clear, first word
out(0xF4C8, 0x0FE1)   ; watchdog clear, second word
out(0xF43C, 0x0000)   ; upper chip select (UCS) registers
out(0xF43A, 0x0008)
out(0xF438, 0x0301)
out(0xF43E, 0x03F7)
out(0xF43C, 0xF801)
out(0xF092, 0x02)     ; PORT92: A20 gate
out(0xF092, 0x03)     ; PORT92 bit 0: CPU reset
<loop>                ; wait for the reset
```

Ports `0xF438 - 0xF43E` are the 386EX upper chip-select unit, which decodes
the boot flash. The CMM startup code reads the same PORT92 bit to tell a
software reset from a cold start.

## Update pipeline

```
smlan_fwupdate
  checks port 0x500 bit 12 (write protect)
  fw_download_and_verify(filename, segment_index, server)
    flash_probe_chip              part ID 0x8890
    flash_get_segment_table       validate the segment index
    TFTP download                 to the RAM staging buffer at 0x50000, at most 0x30000 bytes
    image header parse            name, version, size
    fw_checksum                   over the image after its 0x40-byte header
    per-segment size check        RAM table at 0x2210, 8-byte entries [segment, max size]
  flash write via flash_write_image
```

With the write-protect jumper installed the update stops with
`"smlan_fwupdate: Write Protect Jumper installed"`.

## Open questions

- The block table functions read the block count and table from absolute
  addresses `0x8` and `0xC`, with no segment override. With the flat data
  segment those addresses fall inside the RAM copy of the GDT, so either a
  different data segment is in effect when they run or the table is built
  elsewhere. How the block geometry is set up was not traced.
- The meaning of the values written to the upper chip-select registers before
  the reset was not decoded.
- What the FSL (`cmmfsl`) does beyond serving as the recovery image was not
  analyzed here.
