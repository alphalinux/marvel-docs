# EV7 Machine Check Logout Frame Analysis

GS1280 / AlphaServer ES47. Firmware versions: CMM3 V2.7-5, MBM V2.7-7, SRM
V7.3-11 (UNIX PALcode V2.08-19). Function addresses are from the Ghidra
analysis of these images (see mbm-decompiler).

## Retrieval procedure

The machine check frames the PALcode builds are kept in the MBM's flash error
log. Read them through the MBM's VxWorks C shell: telnet to the MBM
on TCP port 322, at the PMUS address 10.253.0.1 from the management LAN or
at 10.0.0.1 from a host on the MBM's own subnet. There is no login; the
prompt is `10.0.0.1->` whichever address you used (it is fixed banner text). Arguments are comma-separated and functions are called by name;
the `MBM> call f a b c` form found in older notes is a syntax error on this
firmware. `malloc` prints `value = <dec> = <hex>`.

```
malloc 0x10                          -> sp   search state (zeroed = start)
malloc 0x1020                        -> buf  output buffer
malloc 4                             -> sz   output size
memset sp,0,0x10
err_find_next_logout sp,0,buf,sz     0 = found, non-zero = no more frames
cli_plogout 0,buf+0x24               pretty-print the frame
```

Repeat `err_find_next_logout` and `cli_plogout` to iterate over the stored
frames; the state at `sp` advances the search each call. `scripts/mbmsh.py`
drives the shell, and `scripts/fetch_logout.py` runs the whole loop.

Do not use `cli_getEv7Logout`: it passes the CPU index (0 or 1) as the log
entry index, so it only ever reads entries 0 and 1 regardless of content.

SM opcode 0x0B05 (`crashdump` in marvel-sm-tools) does not see these frames.
On this machine it only ever returned the synthetic 0x1002 frame described
below and then reported the end of the log, even when the flash log held 12
frames, seven of them real machine checks with full subpackets.

**Persistence.** Frames are written to the MBM flash error log before the CMM
resets the partition. They survive partition resets and MBM reboots (frames
from June 2026 were still readable after an MBM reboot in August). Whether
they survive a full power cycle of the MBM is not verified.

**How frames get there.** The CMM copies each frame out of the EV7's SROM
buffer and sends it to the MBM with SM opcode 0x0B01 before it resets the
partition; see
[cmm-firmware.md](cmm-firmware.md#halted-cpus-and-logout-frames).
The CMM logs that it is throttling after the fifth frame from one CPU; whether
it then drops frames is not known.

**The retrievable window is small and cannot be seeked.** `err_log_count`
(SM 0x0B02) reports a much larger maximum index (808, then 812 after a new
incident) than `err_find_next_logout` walks. From a freshly zeroed search
state the walk wraps back to the first entry's `TIMESTAMP` after about 40
calls and then repeats forever. So `err_log_count` tracks the total ever
logged, and the accessible window is a rolling buffer of about the 40 most
recent entries. Seeding the search state near the reported maximum (at
offsets +0 and +2 of `sp`, written with the shell's `m` command and confirmed
with `d`) had no effect: the walk always starts at the same place. In
practice, walk from a zeroed state and stop at the wrap. The freshest data is
at the start.

**Resolve `EXC_ADDR` against the System.map of the kernel that was running when
the frame was logged.** Frames resolved against the wrong map read as plausible
but unrelated functions. `EXC_ADDR` is where the machine check was taken,
which is often an interrupt-enable point rather than the code that caused the
error: an address just after `call_pal 0x35` (swpipl) means the machine check
was delivered the moment IPL dropped.

## Frame format (at `buf+0x24`)

Offsets are from the frame pointer passed to `cli_plogout`. Verified against
both MBM `cli_plogout` (0x00174b90) and CMM `FUN_03fbb6de`, which use the
same offsets.

| Offset | Size | Field |
|--------|------|-------|
| `+0x00` | 4 | Frame size (bytes) |
| `+0x04` | 4 | Frame flags (bit 31 = RETRY, bit 30 = SECOND ERROR) |
| `+0x10` | 4 | Subpacket list offset (relative to frame base) |
| `+0x1a` | 2 | Type: `0xe` for an EV7 machine check frame |
| `+0x1c` | 2 | Version: `1` |
| `+0x24` | 4 | Subpacket count |
| `+0x28` | 8 | WHAMI |
| `+0x30` | 8 | RBOX_WHOAMI |
| `+0x38` | 8 | RBOX_INT |
| `+0x40` | 8 | EXC_ADDR (PC when the machine check was taken) |
| `+0x48` | 8 | TIMESTAMP (see below) |
| `+0x50` | 8 | HALT_CODE |

**TIMESTAMP decode.** The 8 bytes, read big-endian as `cli_plogout` prints
them (`00 00 YY MM DD hh mm ss`), are plain binary fields, not BCD:
`byte[2] = year - 1980`, `byte[3] = month`, `byte[4] = day`,
`byte[5] = hour`, `byte[6] = minute`, `byte[7] = second`. Bytes 0 and 1 are
zero. Checked by decoding a cluster of frames from a known incident (several
frames minutes apart, all on the right day) and an old reference frame
(`000028060F06052C` is 2020-06-15 06:05:44). Which clock supplies the
timestamp has not been traced in the code; the dates matched real time when
the MBM's RTC was weeks behind. The synthetic 0x1002 frames carry a
constant instead (below).

Subpackets start at `frame + *(uint32_t *)(frame + 0x10)`. Each subpacket:
- `[+0]` (2 bytes): length (used to advance to the next subpacket)
- `[+4]` (2 bytes): type (4 = Processor, 5 = ZBox, 6 = RBox, 7 = IO7)
- `[+6]` (2 bytes): revision

## HALT_CODE values

HALT_CODE is not defined by the Alpha Architecture Reference Manual (the
field is in PALcode-specific space). The values seen on this machine:

| Value | Written by | Meaning | Register state |
|-------|-----------|---------|----------------|
| `0x1000` | UNIX PALcode machine check handler | Machine check while the OS was running | Complete |
| `0x1001` | UNIX PALcode machine check handler | Machine check while the console ran in PHYS mode | Complete |
| `0x1002` | CMM `env_gen_680` | Environmental system event, not a machine check | Empty by design |
| `7` | UNIX PALcode, machine check taken in PAL mode | Halt reason 7; the CPU then halts to the console | Not seen in this machine's log; static reading only |

**0x1000 against 0x1001 (verified).** Linux runs the UNIX PALcode, at file
offset 0x10000 of the inflated SRM V7.3-11 image. Its machine check handler
(file offset 0x17ec0) writes 0x1001 when `p_misc` (PAL temporary t8) is
negative and 0x1000 otherwise. Bit 63 of `p_misc` is the PHYS flag: the
console's 1:1 physical mapping. Console initialization sets it (file offset
0x1af68-0x1af84) and the handoff to the OS clears it (0x1b124). So the code
says whether the console or the OS was running, not how severe the error was.
A cross-check of 48 frames from this machine found no mismatch: 26 frames
with 0x1001 all had SRM console PCs, 14 with 0x1000 all had Linux PCs, and
the other 8 were 0x1002.

An earlier version of this document read the code as "summary bit 63 set,
severe". That reading came from the VMS PALcode at file offset 0, which Linux
does not run.

**Machine checks in PAL mode and double machine checks.** The UNIX PALcode
handler (MCHK vector 0x10500, handler 0x17cc0) checks two cases before the
normal path. If `p_misc<16>` (machine check in progress) is set, 0x19e4c
saves state, records halt reason 6 (double error) and halts through 0x14cc0
without writing a frame. If the machine check came from PAL mode, 0x19e5c
records halt reason 7 in the impure area at `0xc0(r21)`, builds a frame
whose HALT_CODE is copied from that slot (0x19f78/0x19f7c), and then halts.
Such a frame would carry HALT_CODE 7.

### 0x1002 is a CMM-manufactured frame

0x1002 is not a "double error abort" (an early reading from the architecture
manual) and not stale RAM (a later guess). These frames are built by the
**CMM**, not by PALcode. `env_gen_680` (CMM3 0x03fad955, called from
`env_poll` and `env_check_voltages`) builds an EV7-format logout frame for
every environmental system event, the same events that print
`*System Event (Vector 0x680) reported on CPU n` on the console, and
hardcodes the value:

```
0x03fadc1e:  c7 45 d8 02 10 00 00    mov dword [ebp-0x28], 0x1002
```

The block copied into the outgoing SM message starts at `ebp-0x78`, so that
store lands at frame `+0x50`, HALT_CODE. Every other field of the frame is a
constant in the same function, and they match the frames observed exactly:

| Frame offset | Source in `env_gen_680` | Value |
|--------------|------------------------|-------|
| `+0x1a` type | `0x000e0048` @ `ebp-0x60` | `0x000e` |
| `+0x1c` version | `0x00010001` @ `ebp-0x5c` | `1` |
| `+0x24` subpkt count | `ebp-0x54` | `1` |
| `+0x28` WHAMI | CMM global `_DAT_00040e0c` | `0` |
| `+0x40` EXC_ADDR | `ebp-0x38` | `0` |
| `+0x48` TIMESTAMP | CMM global `_DAT_00041aac` | `0xa00000018002d` |
| `+0x50` HALT_CODE | immediate | `0x1002` |

The single subpacket is the event record itself (module type, unit ID,
condition; for example module type `0xc` is a power supply).

**Consequence.** A 0x1002 frame means "an environmental event was logged". It
is not evidence of a machine check or of a halted CPU. A persistent condition
regenerates it: with one power supply unplugged, `env_poll` logged the event
about every 30 minutes. When a drain of the log returns only 0x1002 frames,
the log holds no CPU errors. That is what the ES47 silent hang produced: the
CPU that stops is spinning in a legal PALcode loop, so no machine check
happens and no frame is written (see `linux-smp-hang.md`).

## Subpacket field reference

### Type 4: EV7 Processor
`I_STAT, DC_STAT, C_ADDR, C_SYNDROME_1, C_SYNDROME_0, C_STAT, C_STS,
MM_STAT, EXC_ADDR, IER_CM, ISUM, PAL_BASE, I_CTL, P_CTX, CBOX_CTL,
CBOX_STP_CTL, CBOX_ACC_CTL, CBOX_LCL_SET, CBOX_GBL_SET, BBOX_CTL,
BBOX_ERR_STS, BBOX_ERR_IDX, CBOX_DDP_ERR_STS, BBOX_DAT_RMP`

### Type 5: EV7 ZBox
Per ZBOX0 and ZBOX1:
`DRAM_ERR_STATUS_1/2/3, DRAM_ERROR_CTL, DRAM_ERR_ADR, DIFT_TIMEOUT,
DRAM_MAPPER_CTL, FRC_ERR_ADR, DIFT_ERR_STATUS, ERROR_PA, ORed_SYN, CBOX_CTL`

### Type 6: EV7 RBox
`RBOX_CFG, RBOX_N/S/E/W_CFG, RBOX_N/S/E/W_ERR, RBOX_IO_CFG, RBOX_IO_ERR,
RBOX_L_ERR, RBOX_WHOAMI, RBOX_IMASK, RBOX_INTQ, RBOX_INT`

### Type 7: IO7
`IO_ASIC_REV, IO_SYS_REV, IO7_UPH, HPI_CTL, CRD_CTL, HEI_CTL`

Per port (PO7 faces the CPU, PO0 to PO3 face PCI-X):
`PO7_ERROR_SUM, PO7_UNCRR_SYM, PO7_CRRCT_SYM, PO7_UGBGE_SYM,
PO7_ERR_PKT0, PO7_ERR_PKT1`

Per PO0 to PO3:
`POx_ERR_SUM, POx_TLB_ERR, POx_SPL_COMPLT, POx_TRANS_SUM,
POx_FIRST_ERR, POx_MULT_ERR, POx_HP_MISC, POx_HP_EVNT`

## IO7 machine check interpretation

IO7 uncorrectable errors are a common source of real machine check frames.

| Register | Non-zero means |
|----------|----------------|
| `PO7_ERROR_SUM` | IO7 CPU-port error; bit 60 = fatal |
| `PO7_UNCRR_SYM` | Uncorrectable ECC symbol on IO7 PO7; bit 40 = error |
| `PO7_ERR_PKT0/1` | Raw 128-bit error transaction packet (see below) |
| `PO0_ERR_SUM` | PCI port 0 error; bit 63 = fatal, bits 15:14 = multiple errors |
| `PO0_TRANS_SUM` | Transaction error summary on PO0 |
| `RBOX_S_ERR` | South router errors; the IO7 connects through the south link |
| `RBOX_IO_ERR` | IO router error bits |
| `EXC_ADDR` | PC when the machine check was taken: an OS address for HALT_CODE 0x1000, an SRM console address for 0x1001 |
| `I_STAT[37:32]` | The processor pipeline saw the machine check |

### PO7_ERR_PKT0/1

128-bit raw packet captured by the IO7 on its CPU-facing port. Neither the
CMM nor the MBM firmware has a decode table; both just store and display the
raw value.

Partial decode from the EV7 interconnect packet convention (not verified
against an IO7 specification):
- `PO7_ERR_PKT0[5:0]` = command code (6 bits)
  - `0x06` = a write operation (WrBlk or similar)
- The remaining bits hold routing and address fields.

`PO7_ERR_PKT1` contains further packet fields (flags, high address bits).

## Example frame (HALT_CODE 0x1001, IO7 machine check)

```
EV7 Logout Frame (CPU   0)            Base Addr: 0x154af24
WHAMI:            0000000000000000    RBOX_WHOAMI: 0000000000000000
RBOX_INT:         0000000020008100    EXC_ADDR:    00000000002D9A80
TIMESTAMP:        000028060F06052C    HALT_CODE:   0000000000001001

EV7 Processor Subpacket (rev 1)
I_STAT:    0000002500000000    MM_STAT:   0000000000000290
C_ADDR:    000007FFFF804200    EXC_ADDR:  00000000002D9A80
CBOX_CTL:  160000001004A800    BBOX_ERR_IDX: 0000000000038AC0

EV7 ZBox Subpacket (rev 1)
ZBOX0/1_DRAM_ERR_STATUS_2: 00000080    (correctable ECC)
ZBOX0/1_DRAM_ERROR_CTL:    A100133F
ZBOX0/1_DIFT_TIMEOUT:      84000000

EV7 RBox Subpacket (rev 1)
RBOX_S_ERR:  00000000000000D0    (south link errors)
RBOX_IO_ERR: 0000000000000014

IO7 Subpacket (rev 1)
PO7_ERROR_SUM:  1000000000000000    (IO7 fatal)
PO7_UNCRR_SYM:  0000010000000000    (uncorrectable symbol)
PO7_ERR_PKT0:   03FE181082040806    (cmd=0x06, write op)
PO7_ERR_PKT1:   000014000000002C
PO0_ERR_SUM:    800000000000C000    (PCI port 0 fatal + multi)
PO0_TRANS_SUM:  8A00000000020800
```

**Diagnosis.** An uncorrectable error on the IO7's PO7 port (the CPU to IO7
interconnect): a write transaction (command `0x06`) failed with uncorrectable
ECC, and the error propagated to PCI port 0. HALT_CODE 0x1001 says the SRM
console was running, and `EXC_ADDR` 0x2D9A80 resolves in the console's own
symbol table to `bw_double_block+0x310`, a console routine. The frame's
timestamp is 2020-06-15. `ZBOX_DRAM_ERR_STATUS_2 = 0x80` is a separate
correctable DRAM ECC event.

## MBM function addresses (MBM V2.7-7)

| Function | Address |
|----------|---------|
| `err_find_next_logout` | `0x0011d788` |
| `err_read_log` | `0x00122884` |
| `err_log_count` | `0x00122ef4` |
| `cli_plogout` | `0x00174b90` |
| `cli_getEv7Logout` | `0x00175380` (broken, do not use) |
| `sm_calloc` | `0x00146f88` |
| `sm_free` | `0x001471a8` |
| `malloc` | `0x001e2c80` (`0x001e2c50` in V2.7-6) |

An earlier version of this table listed addresses such as `0x0028_B849` for
`_cli_plogout`. Those are where the symbol name strings sit in the VxWorks
symbol table, not the function entry points.

