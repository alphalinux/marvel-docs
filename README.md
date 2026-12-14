# marvel-docs

Reverse engineering notes for the HP AlphaServer GS1280, ES80 and ES47
("Marvel", EV7 Alpha): the system management firmware on the MBM and CMM, the
SM protocol between them, ways to read state out of an EV7, and the root cause
of a silent SMP hang in Linux on these machines.

Live results come from one ES47 (two EV7z CPUs, 8 GB) running MBM V2.7-7,
CMM3 V2.7-5 and SRM V7.3-11. Firmware addresses refer to those images, which
are not included here. Some of the analysis was first done on MBM V2.7-6;
where a document cites a V2.7-6 address that moved in V2.7-7, it says so.

Companion repositories:

- [mbm-decompiler](https://github.com/alphalinux/mbm-decompiler): decompiler,
  symbol tables and patches for the MBM and CMM firmware.
- [marvel-sm-tools](https://github.com/alphalinux/marvel-sm-tools): `smctl`, a command line client for the SM protocol.
- [alpha-reap-churn](https://github.com/alphalinux/alpha-reap-churn): the
  load generator that reproduces the hang in
  [linux-smp-hang.md](linux-smp-hang.md).
- [US6973517](https://github.com/alphalinux/US6973517): a searchable
  transcription of the patent that describes the partition and SM design.

## Documents

File names start with the component they describe, so related documents sort
together.

Start with [overview.md](overview.md): the management hierarchy, a glossary,
and the firmware images the documents refer to, with their sha256 sums. Then
[host-setup.md](host-setup.md): the management LAN addresses and the TFTP
server setup the scripts and procedures assume.

### SM protocol

- [sm-protocol.md](sm-protocol.md): the SM protocol on UDP port 711: packet
  layout, addresses, status codes, every opcode the MBM, CMM and EV7s handle,
  and the rules a client must follow.
- [sm-live-results.md](sm-live-results.md): what each management opcode
  returned on live hardware.

### MBM

- [mbm-pmus.md](mbm-pmus.md): the PMUS dispatch table, the patches that
  change it, and why forwarded requests addressed to 10.253.0.1 loop.
- [mbm-environment.md](mbm-environment.md): voltages, fans and CPU frequency:
  what `envmon voltages` really reports and the functions that read or set
  fans and frequency.
- [mbm-shell.md](mbm-shell.md): the VxWorks shell on port 322, reading flash,
  and console tips.
- [mbm-flashing.md](mbm-flashing.md): flashing MBM firmware, including patched
  images and recovery through the FSL.
- [mbm-flash-map.md](mbm-flash-map.md): which flash addresses each
  `update <module>` writes, and the layout of the `mbmfw` image.
- [mbm-auto-power-on.md](mbm-auto-power-on.md): why the partition powers on by
  itself.
- [mbm-memory-striping.md](mbm-memory-striping.md): memory striping and what it
  means for where the kernel can be loaded.

### CMM

- [cmm-firmware.md](cmm-firmware.md): the CMM3 firmware: SM dispatch, halted
  CPU handling and logout forwarding, EV7 mailbox and CSR access, network and
  serial code.
- [cmm-memory-map.md](cmm-memory-map.md) and
  [cmm-flash-banks.md](cmm-flash-banks.md): the CMM's address space and flash
  banks.

### EV7, SRM and Linux

- [ev7-state-capture.md](ev7-state-capture.md): every way found to read EV7
  state: the SROM mailbox, scan dumps, the OCLA trace buffer and the MBM's
  dump functions.
- [ev7-logout-frames.md](ev7-logout-frames.md): the machine check logout
  frame, how to fetch it from the MBM, and its HALT_CODE values.
- [srm-console-image.md](srm-console-image.md): the `srmfw` image format, how
  to rebuild and flash it, and a patch to netboot from a generic BCM5704.
- [linux-smp-hang.md](linux-smp-hang.md): the silent hang under SMP load. The
  SRM console leaves the PAL rendezvous flag at physical address 0x140 set, so
  the PALcode parks CPU1 from its timer interrupt. Includes the fix and the
  theories ruled out on the way.

### Data

- `srm_v73-11_symbols.tsv`: the SRM V7.3-11 console's own symbol table (4128
  names), extracted with `scripts/extract_srm_symbols.py`.
- `srm_v73-11_csr_tables.tsv`: the CSR name tables from the same image.

## Scripts

`scripts/` holds the tools the documents refer to. The Python scripts need
Python 3.6 or later and nothing outside the standard library. The SM clients
bind UDP port 711 and so run as root, one at a time; see
[host-setup.md](host-setup.md). Some are specific to the setup they were
written on and say so in their header.

Run on the host, against the management LAN:

| Script | What it does | Hardware effect |
|---|---|---|
| `cmmread.py` | reads CMM memory with SM `0x0E05` | read only; needs mbm-decompiler patch 0005 |
| `ev7read.py` | reads EV7 IPRs and CSRs through the CMM mailbox | read only; needs patch 0005; answers only after a pulsed reset |
| `ev7write.py` | arms OCLA 0 with SM `0x0E06` through the mailbox | CSR write; as for `ev7read.py` |
| `oclacapture.py`, `oclafull.py` | read the OCLA trace buffers through the mailbox | read only, but the CPU must first be pulse-reset, which kills a running OS |
| `mbmsh.py` | runs commands in the MBM VxWorks shell | whatever the commands do |
| `fetch_logout.py` | walks the machine check frames in the MBM error log | read only; allocates a few buffers in MBM memory |
| `sdcapture` | takes a scan dump through `smctl` and retries until complete | crashes a running CPU; use on a halted or wedged one only. Uses `sudo` and assumes a TFTP namespace named `fsltftp` |

Run on the ES47 under Linux:

| Script | What it does | Hardware effect |
|---|---|---|
| `ocla/` | kernel module that arms, freezes and reads the OCLA from a running CPU | CSR writes to the EV7s; builds against a Marvel kernel tree |
| `execstorm.sh` | fork/exec storm, the first load found to reproduce the hang | meant to wedge the machine |
| `pcspin.c` | spins at a known PC with interrupts off, for OCLA correlation | holds one CPU |

Offline, on saved files:

| Script | What it does |
|---|---|
| `sdverify.py` | checks a scan dump is complete |
| `oclastate.py` | summarizes OCLA captures |
| `netabootwrap.py` | builds a network boot image (net_aboot, kernel, initrd) |
| `extract_srm_symbols.py` | extracts the SRM console's symbol table from an inflated image |

Read [ev7-state-capture.md](ev7-state-capture.md) before using the ones that
touch hardware; section 2.2 explains why a pulsed reset is never safe on a
healthy, running box.

## License

GPL-3.0-or-later; see `COPYING`.
