# The SRM console image (`srmfw`)

The SRM console and its PALcode live in the MBM's `srmfw` flash partition.
Through the MBM's TFTP server the image can be read back, rebuilt and
reflashed with the Alpha side powered off or unbootable, so recovery does not
depend on a working SRM or on booting an update CD. This doc covers the image
format, the procedure that was used to flash modified images safely, and the
one patch made so far: a match-table entry that lets SRM netboot from a
generic BCM5704.

Reading flash and the MBM shell are in [mbm-shell.md](mbm-shell.md).

## Reading the image

A TFTP GET of `srmfw` from the MBM at 10.0.0.1 returns the stored image; see
[mbm-shell.md](mbm-shell.md#reading-flash).

## The `srmfw` image format

The `srmfw` partition held 832,580 bytes on V7.2-11:

```
0x00     APU header (0x40 bytes)
0x40     Alpha decompressor stub (to 0x2454, 9,236 bytes)
0x2454   raw DEFLATE stream (RFC 1951, no zlib header)
end-4    LE32 checksum
```

Header of the on-flash V7.2-11 image:

```
+0x00 01 01 00 00 55 00 aa ff   APU magic
+0x08 "V7.2-11"                 version
+0x14 "CPQ"   +0x18 "MARVEL"   +0x20 "ALPH"
+0x2c 0x000cb400                data_size = 832,512 (stub + deflate, excluding header and checksum)
+0x30 "SRM"                     module name
+0x3c 0x11223344                marker
```

The checksum is a 32-bit rotate-left-by-one then add, byte by byte, over the
header and payload, seeded with 0 (`tools/add_header.py` in mbm-decompiler).
Over the V7.2-11 image it gives `0x7449e665`, matching the stored trailer
`65 e6 49 74`, and rebuilding header + payload + checksum reproduces the
832,580-byte original exactly.

The DEFLATE stream inflates to 4,806,656 bytes: the whole SRM console plus
the OSF (UNIX) PALcode, starting at the PALcode reset vector
(`10 04 ff 47 4e 39 40 c3 ...`). It contains the `>>>` prompt, `boot`,
`show`, `full_SRM_prompt` and the `EV7` strings. The V7.3-11 image has the
same inflated size.

The `.SYS` file HP distributed for CD updates is a different container (DEC
MOP, starting `a8 00`, deflate stream at 0x2614; V7.3A inflates to 6.9 MB).
`update srmfw` rejects it because it has no APU header.

## Flashing `srmfw` safely

The MBM is an x86 board independent of the Alpha side, so the partition can be
read, rewritten, read back and restored with the partition off or with an SRM
that does not boot. The procedure that was followed:

1. Back up `srmfw` (and `sromfw`) with a TFTP GET as above.
2. Prove the write path with no change: flash an image rebuilt from the backup
   (byte-identical to it), read it back with TFTP, and compare. This was done
   in June 2026; the image read back matched the backup
   (sha256 `c9353d90a39064d538cadf2ab02774402b303cb4c672b8f66f78b142ec79d2fc`,
   832,580 bytes).
3. Flash the modified image, read it back and compare. If the SRM does not
   come up, flash the backup again from the MBM.

The command, at the `MBM>` prompt:

```
MBM> update srmfw 10.0.0.200 -file <image>
```

The MBM reports `Update of module SRMFW completed on node 10.0.0.1` and again
for `node 10.0.1.0`: the CMM receives a copy too. Then `Update is complete!`.

The TFTP server must sit on the MBM's 10.0.0.0/24 subnet, the stock firmware
needs mbm-decompiler patch 0001 to reach it, and its replies must leave the
host on the management LAN; see [host-setup.md](host-setup.md#tftp-server).

## Building a modified `srmfw`

1. Inflate the raw deflate stream from offset 0x2454 of an on-flash image.
2. Patch the inflated image, keeping its size unchanged.
3. Raw-deflate it again.
4. Write the original APU header (with `data_size` at 0x2c updated), the
   original 9,236-byte stub, the new deflate stream and a fresh checksum.

Images built this way, with a compressed size different from the original
(827,732 bytes) but the same inflated size, were flashed to the ES47 in August 2026 and the console booted
from them. Whether the stub tolerates a different inflated size has not been
tested.

## Netbooting with a generic BCM5704

SRM V7.3-11 matches PCI devices on vendor:device **and** subsystem. Its match
table (offset `0x37a874` in the inflated console image, 28-byte entries: tag,
`vendor|device<<16`, `subvendor|subdevice<<16`, three handler pointers, common)
has a BCM5704 (`14e4:1648`) entry, but only for the HP/Compaq DEGXA subsystem
`0e11:00c9`. A generic Broadcom-branded 5704 reports subsystem `14e4:1648`, so
SRM attaches no driver and `show device` lists no network device.

Rewriting that entry's subsystem word (`0x37a924`: `0x00c90e11` to
`0x164814e4`, four bytes, size-preserving) makes both ports appear:

```
P00>>> show device
ega0.0.0.1.0    EGA0    00-10-18-0D-87-1A
egb0.0.0.101.0  EGB0    00-10-18-0D-87-1B
```

The device prefix is `eg`, not `ew`. Then `set ega0_protocols bootp` (the
default is MOP) and `boot ega0`. The patched image is rebuilt and flashed as
described above.

aboot's commit "aboot.lds: Split PT_LOAD into separate text and data segments"
broke its own `objstrip`, which copied only the first PT_LOAD and dropped
`.data` from both `aboot` and `net_aboot` (symptom: a garbage initrd size, then
a halt). aboot has since been fixed ("objstrip: flatten all PT_LOAD segments");
`scripts/netabootwrap.py` flattens the segments itself for older trees.

## Open questions

- Whether the decompressor stub has any assumption about the inflated size.
