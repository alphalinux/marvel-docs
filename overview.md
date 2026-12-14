# Overview

The HP AlphaServer ES47, ES80 and GS1280 ("Marvel") are one design built at
different sizes from EV7 Alpha CPUs. Alongside the Alpha side runs a separate
system management subsystem of small x86 microcontrollers on their own LAN.
It powers the machine up, configures and partitions the CPUs, loads their
firmware, and watches voltages, fans and errors. Most of this repository is
about that subsystem.

## Management hierarchy

```
management station (the PMU, or a host running smctl or scripts/)
  |  management LAN, UDP 711 (SM protocol)
  v
MBM, one per drawer (i386, VxWorks); one MBM is elected PMUS
  |  SM LAN: the MBM is 10.0.0.1
  |-- CMM, one per dual-CPU module (386EX); PPP serial link to the MBM; 10.0.1.0
  |     |-- EV7 0 (10.0.1.1)  reset, halt and SROM lines, mailbox
  |     `-- EV7 1 (10.0.1.2)
  `-- PBM, one per PCI I/O drawer
```

The addresses are those of a single-drawer system; the firmware derives them
from each micro's physical position (see
[sm-protocol.md](sm-protocol.md#network-architecture)). The PMUS answers at
10.253.0.1. [host-setup.md](host-setup.md) covers connecting a host to this
network.

The MBM holds the flash for every firmware image in the system, its own and
those of the CMMs and EV7s, and pushes updates down
([mbm-flash-map.md](mbm-flash-map.md)). The CMM keeps its own copy of the
images its CPUs need ([cmm-flash-banks.md](cmm-flash-banks.md)) and loads
them into its EV7s.

## Glossary

Expansions follow US patent 6,973,517 B1
([US6973517](https://github.com/alphalinux/US6973517)).

**CBOX, RBOX, ZBOX**
: EV7 units: the cache controller, the router for the interprocessor network
  and IO7 links, and the RAMBUS memory controller. Machine check frames report
  each one separately ([ev7-logout-frames.md](ev7-logout-frames.md)).

**CMM** (CPU Module Manager)
: The 386EX microcontroller on each dual-CPU module. It holds the EV7s' reset
  and SROM lines, relays SM requests to them, and watches them for hangs
  ([cmm-firmware.md](cmm-firmware.md)).

**DUO**
: A dual-CPU module: two EV7s, their RIMMs and VRMs, and a CMM. The firmware
  and `show duo` use the name.

**EV7**
: The Alpha 21364 CPU, with on-chip memory controllers and a router. The
  ES47 described here has two EV7z parts.

**FSL** (Fail Safe Loader)
: A minimal loader in a protected flash slot on each micro. It runs when the
  main firmware is invalid and can fetch a new image by TFTP
  ([mbm-flashing.md](mbm-flashing.md#recovery-through-the-fsl)).

**Hard partition**
: In the patent's words, "hardware resources capable of supporting a separate
  instance of an operating system". The router configuration keeps the CPUs
  of one hard partition from reaching the memory and I/O of another. Firmware
  messages abbreviate it `hp`.

**IO7**
: The I/O bridge chip attached to an EV7's router, with PCI and AGP ports.

**Logout frame**
: The machine check record PALcode writes when a CPU takes an error, also
  stored in the MBM's flash error log
  ([ev7-logout-frames.md](ev7-logout-frames.md)).

**MBM** (Backplane Manager)
: The i386 VxWorks board in each drawer. It runs the CLI (`MBM>`), the SM
  protocol coordinator, the flash store and environmental monitoring. The
  MBMs of a multi-drawer system elect a leader. See the `mbm-*.md` documents.

**OCLA** (on-chip logic analyzer)
: Two trace buffers in each EV7, 16384 entries each
  ([ev7-state-capture.md](ev7-state-capture.md#5-ocla)).

**PBM** (PCI Backplane Manager)
: The micro in an external PCI I/O drawer that monitors its power and
  temperature. The single-drawer ES47 has none.

**PMU** (Platform Management Utility)
: The patent's management application, which runs on a management station
  and talks to the PMUS.

**PMUS** (PMU Server)
: The SM server on the elected MBM, at 10.253.0.1. It services some requests
  itself and forwards the rest ([mbm-pmus.md](mbm-pmus.md)).

**RIMM**
: A RAMBUS memory module. `show fru` lists five per CPU on the ES47 described
  here; see [mbm-memory-striping.md](mbm-memory-striping.md) for RAID memory.

**Scan dump**
: A JTAG scan of an EV7's internal latches, taken by the CMM and sent by TFTP
  ([ev7-state-capture.md](ev7-state-capture.md#4-scan-dump)).

**SM protocol** (Server Management)
: The UDP protocol on port 711 that the micros use among themselves and that
  hosts use to reach the PMUS ([sm-protocol.md](sm-protocol.md)).

**SMV** (Server Management Variable), or **knob**
: A named setting kept in MBM NVRAM, read with `show` at the `MBM>` prompt
  and over SM with opcodes `0x0E01` and `0x0E02`.

**Soft partition** (sub-partition)
: A division of the CPUs within one hard partition, each running its own
  operating system instance. Firmware messages abbreviate it `sp`.

**SROM, XSROM**
: The first code an EV7 runs after reset, supplied by the CMM. SROM and XSROM
  (extended SROM) initialize the CPU, memory and router and run diagnostics
  before the SRM console is loaded.

**SRM**
: The Alpha console firmware (`>>>`) and its PALcode, kept on flash as
  `srmfw` ([srm-console-image.md](srm-console-image.md)).

## Firmware images

The documents refer to these HP images. They are not included here; the sums
identify the copies the analysis used.

| Image | File | Size (bytes) | sha256 |
|---|---|---|---|
| MBM V2.7-7 | `mbm_v2_7_7.bin` | 1,820,160 | `cc4b6344c25ed48fdc72080108a468a8784fdbf3f085e855505f708b0cba55f8` |
| MBM V2.7-6 | `MBM_V2_7_6.BIN` | 1,820,160 | `9be2c032dabf4d767f0be7a6f06d44471b22511759dcdc28fa51abb4fe78fc65` |
| CMM V2.7-5 | `CMM3_V2_7_5.BIN` | 172,032 | `50aec63f49e52ab721e075bf84fb90ca2b5a46348b214853847fec7419239eab` |
| XSROM V1.0-31 | `MVXSROM_V1_0_31.BIN` | 65,024 | `6eefddad592c2c4279f1a5198233e73e091355ef81ac2e037b6721e345be6b8a` |
| SRM V7.3-11, `srmfw` as on flash | read from the CMM | 832,580 | `5d678e98b3e9193963e3fde83f5e5a50ae6bf7094ad003e678f9c9dd6e0ffe90` |
| SRM V7.3-11, inflated | `srmfw_v73-11_inflated.bin` | 4,806,656 | `b719a3620b27cd1f231c1edb6b32b03bc5fb8bad18610c2b9ddc28b6a2c0a904` |
| SRM V7.2-11, `srmfw` as on flash | read from the MBM | 832,580 | `c9353d90a39064d538cadf2ab02774402b303cb4c672b8f66f78b142ec79d2fc` |
| SRM V7.3A CD update | `GS1280_V73A.SYS` | 3,102,208 | `32c4924cee542cbd5c990819ea7bf010f9319e05be12426096ced94573b10065` |

MBM V2.7-6, `CMM3_V2_7_5.BIN` and the XSROM image are in HP's March 2007
firmware kit. MBM V2.7-7 is a later stock build: its VxWorks banner is dated
June 4, 2007. The inflated SRM image is the on-flash V7.3-11 image after the inflation
step in [srm-console-image.md](srm-console-image.md#building-a-modified-srmfw);
[srm_v73-11_symbols.tsv](srm_v73-11_symbols.tsv) and
[srm_v73-11_csr_tables.tsv](srm_v73-11_csr_tables.tsv) index into it.
