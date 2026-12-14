# Flashing MBM firmware

How to put a new or patched firmware image on the MBM (the backplane
manager of an AlphaServer ES47/ES80/GS1280), either from the running
`MBM>` prompt or, if the MBM no longer boots, from its failsafe loader (FSL).
Both use the same `update` command, which fetches the image over TFTP.

Patched images come from
[mbm-decompiler](https://github.com/alphalinux/mbm-decompiler). The flash
layout behind `update` is in [mbm-flash-map.md](mbm-flash-map.md); the SRM
console image (`srmfw`) is covered in
[srm-console-image.md](srm-console-image.md).

## Network

The MBM's `update` client fetches from 10.0.0.1, so the TFTP server must be
on 10.0.0.0/24, and stock firmware needs mbm-decompiler patch 0001 to reach
it. [host-setup.md](host-setup.md#tftp-server) gives the setup.

## Building an image

In mbm-decompiler:

```bash
make patched.bin      # applies patches/*.patch, writes output/firmware.bin
```

`output/firmware.bin` is the reassembled firmware wrapped by
`tools/add_header.py`: the 0x40-byte APU header copied from the original
image (MBM V2.7-7 by default), `data_size` at 0x2c updated, the 32-bit
rotate-left-and-add checksum appended, and the result padded to a 512-byte
boundary.

**Never change the size of anything in the image.** Change bytes in place, or
append after all existing content. The reassembled image relocates every
reference the decompiler emits as a label, but not values it emits as raw
`dd` constants because it could not match them to a symbol. Any such value
that points above an insertion is left stale. These include raw pointers into
code and data, and VxWorks class and pool pointers in initialized data
(`_pNetDpool`, `_pNetSysPool`, `splSemId`, `taskClassId`, `msgQClassId`,
`wdClassId` and others) that point into BSS and move when the image grows.

Two images that broke this rule were accepted by `update` and then hung the
MBM at boot:

- 32 bytes of code inserted into `envgrp_getFanRpm`. The MBM stopped after the
  POST bytes `06 07 08 09` and never printed `Attaching interface lo0...done`.
  The network pool pointers are used while the network driver attaches,
  which matches where it stopped.
- A 12-byte `pmuscmdtbl` row inserted for `0x0D06` (uptime). The boot stopped
  after `Adding 2600888 00 01 02 03 F1`, with no network and no FSL retry,
  and the MBM needed a physical reset and an FSL reflash. That patch was dropped, so `0x0D06` is still unregistered.

Copy the image into the TFTP root.

## Flashing from the `MBM>` prompt

This is the normal path. Power the partition off first.

```
MBM> update mbmfw 10.0.0.200 -file firmware.bin
MBM> reset -micro -all
```

The update takes about 45 seconds. The MBM does not reset itself afterward:
run `reset -micro -all` (or `smctl --yes resetmicro all` from
marvel-sm-tools) and watch
the console for `MBM Init finished`. The reset takes at least 20 seconds and
passes through the FSL on the way back to `MBM>`.

The full syntax is:

```
update <fw_module> <ip_address> [-file <file_name>]
        [-cabinet <cabinet> -drawer <drawer>] [device]
```

The MBM accepts these modules: `cmmfw`, `cmmfpga`, `sromfw`, `xsromfw`,
`srmfw`, `mbmfw`, `cmmfsl`, `mbmfsl`, `pbmfpga`, `mbmfpga`, `xshfpga` and
`cpld`.

A replacement MBM comes up with its clock at 2000-01-01; set it with
`set time yyyy/mm/dd hh:mm:ss` at the `MBM>` prompt.

## Recovery through the FSL

The FSL is a minimal VxWorks environment in its own flash slot (`mbmfsl`). It
boots when the main MBM firmware is invalid, or when Enter is pressed during
the 5-second countdown at MBM startup. A patched image that hangs at POST
`06 07 08 09` leaves the FSL to come up on the next power cycle. Its console
is the MBM serial port.

### Bootline

The FSL's network defaults put it on the wrong subnet
(`inet on ethernet (e)` = 10.250.250.250). Set them once with `bootline`,
which stores them in MBM NVRAM:

```
FSL> bootline
'.' = clear field;  '-' = go to previous field;  ^D = quit

boot device          : flash0
...
inet on ethernet (e) : 10.253.0.2     <- was 10.250.250.250
host inet (h)        : 10.253.0.200   <- the TFTP server
...
```

`e` can be any free address in 10.253.0.0/24 other than 10.253.0.1 (the
PMUS).

The FSL recovery setup that was tested (June 2026) had the TFTP server at
10.253.0.200, with a route to 10.0.0.0/24 on the same interface. MBM
`update` from the `MBM>` prompt was later tested with the server at
10.0.0.200. Whether the FSL can fetch from 10.0.0.200 has not been tested;
giving the TFTP interface both addresses (10.253.0.200/24 and
10.0.0.200/24) covers both cases.

### Flashing

Flash the known-good original:

```
FSL> update mbmfw 10.253.0.200 -file mbm_v2_7_7.bin
```

```
Updating MBMFW on node 10.0.0.1
...
Update of module MBMFW successful on node 10.0.0.1
```

An unmodified HP image needs no rewrapping; it already has a valid APU
header and checksum.

### FSL commands

```
FSL> help                              list all commands
FSL> show network                      SM node IP table
FSL> show version                      firmware version info
FSL> bootline                          edit the VxWorks boot parameters (persists to NVRAM)
FSL> update <module> <ip> [-file <f>]  TFTP firmware update
FSL> mbmboot                           leave the FSL and boot the main firmware
FSL> reset                             hard reset
```

## Open questions

- Whether the list of stale pointers above is complete. Only the class and
  pool pointers were linked to the hang by reasoning; the hang was not traced.
- Whether the FSL can fetch an image from a TFTP server on 10.0.0.0/24.
- Whether the FSL resets itself after a successful `update`, as the main
  firmware does not.
