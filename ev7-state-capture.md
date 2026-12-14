# Reading EV7 state out of a GS1280/ES47

This is a reference for the ways to get processor state out of a Marvel
(GS1280/ES80/ES47) system through its service processors and from a running
CPU. It was worked out on an ES47 (two EV7z, 8 GB, called megalith) running
MBM V2.7-7, CMM V2.7-5 and SRM V7.3-11.

The methods are:

| method | gives | works on | section |
|--------|-------|----------|---------|
| logout frames | `EXC_ADDR` and full error subpackets of a machine check | any CPU that took a machine check | 3 |
| EV7 mailbox (SM `0x0E05`/`0x0E06` to an EV7) | IPR, CSR and memory reads and writes | a CPU sitting in SROM after a pulsed reset | 2 |
| OCLA (on-chip logic analyzer) | the last 16384 trace words of each analyzer | any CPU, read from another live CPU | 5 |
| scan dump (SM `0x050A`) | raw scan buffer bits | a halted or wedged CPU only | 4 |
| `cli_dumpEv7` at the MBM> prompt | an OCLA dump or a scan, sent by TFTP | as for the OCLA or scan dump; resets the CPU first for an OCLA dump | 7 |

They were built while chasing a silent SMP hang. That hang is solved: the
console leaves the CPU rendezvous flag at phys `0x140` set, and the UNIX
PALcode's timer handler then parks CPU1 while CPU0 waits for it with
interrupts off. See [linux-smp-hang.md](linux-smp-hang.md). The OCLA was one
of the instruments that found it (section 5.6).

Host tools referred to below live in `scripts/` in this repository, and in the
[marvel-sm-tools](https://github.com/alphalinux/marvel-sm-tools) (`smctl`) and
[mbm-decompiler](https://github.com/alphalinux/mbm-decompiler) repositories.

---

## 1. The SM opcode gate and the MBM patches that open it

### 1.1 `pmuscmdtbl`

SM requests from the host go to the PMUS on the MBM (UDP port 711 at
`10.253.0.1`), which only accepts opcodes listed in its command table,
`pmuscmdtbl`. Its layout, handler classes and per-opcode handlers are in
[mbm-pmus.md](mbm-pmus.md#the-dispatch-table). Address forwarded
opcodes to the node that answers them (`10.0.0.1` for the MBM, `10.0.1.0` for
the CMM, `10.0.1.1`/`10.0.1.2` for EV7 0 and 1), never to the PMUS; see the
client rules in [sm-protocol.md](sm-protocol.md#client-rules).

### 1.2 Opcodes the stock table leaves out

Stock V2.7-7 has no row for `0x0503` (scan enable), `0x050A` (scan dump),
`0x0E05` (READ) or `0x0E06` (WRITE), although the CMM implements all four.
mbm-decompiler patches 0004 and 0005 add them by overwriting rows the host
does not need; the full list of patched rows is in
[mbm-pmus.md](mbm-pmus.md#handler-to-opcode-mapping). Build and flash a
patched image as described in [mbm-flashing.md](mbm-flashing.md).

### 1.3 `0x0E05` against the CMM

`0x0E05` addressed to the CMM reads the CMM's own address space at about
11.3 KiB/s, against about 140 B/s through the MBM CLI's `e cmm0`. A full 832 KB
CMM flash dump takes about 73 seconds (`scripts/cmmread.py`), and the bytes
matched the flashed image.

There is no SM opcode `0x050E` in the CMM. EV7 reads are `0x0E05` addressed to
an EV7 IP (section 2).

---

## 2. The EV7 mailbox

`0x0E05` and `0x0E06` addressed to an EV7 IP are routed by the CMM's `smlan_rx`
to `smlan_ev7_dispatch`, then to `srom_send_cpu_direct` (`0x03fb9199`). That
drops the request in a shared mailbox (`DAT_0000b7e0 + cpu*0x6000 + 0xc`),
rings a doorbell bit at `+8`, and waits for **the EV7 itself** to service it.
Status `0x0004` means nobody answered.

| CPU state | result |
|-----------|--------|
| running the SRM console or Linux | `0x0004`, always |
| across a partition reset and diagnostics (SROM/XSROM running) | `0x0004`, always |
| after `cli_pulsedResetCpu` | works, and keeps working |

So being in SROM is not enough; the pulsed reset is what makes the CPU service
the mailbox. The practical trigger is `cli_dumpEv7(...)` with `scan_flag=0`
from the MBM VxWorks shell, whose first act is that reset.

### 2.1 Request layout

```
0x0E05 read  (body 0x24): +0x10 space, +0x14 addr lo, +0x18 addr hi,
                          +0x1c elem size, +0x20 count
0x0E06 write (body 0x2c): same, plus +0x24 DATA
```

A malformed request leaves the mailbox unresponsive until the next pulsed
reset.

Spaces used by the CMM's own callers: **3 = IPRs** (`I_CTL` at `0x11`),
**4 = Cbox and OCLA CSRs** (`OCLA0_CTL` at `0x26020`), 5 = memory,
6 = Rambus. A request may carry up to `elem * count = 0x400` bytes; the CMM
performs `count` separate reads and returns up to 63 elements per reply, which
is what makes the OCLA burst read in section 5.5 fast.

Read and write were both verified on `OCLA0_CTL`, clearing and restoring bit 63:

```
start   = 0x8000010007a38008
clear bit63 -> 0x0000010007a38008
set   bit63 -> 0x8000010007a38008
```

Tools: `scripts/ev7read.py`, `scripts/ev7write.py` (`read64`/`write64`).

### 2.2 Do not pulse-reset a CPU on a healthy, running box

`cli_dumpEv7` against CPU1 of a live, healthy system was followed about 15
seconds later by a fatal hard error on **CPU0**. This reproduced twice, once
with CPU1 touched in isolation. Pulsing CPU0 alone on a live box never opened
CPU0's mailbox at all. The mailbox path is only safe against a CPU that is
already wedged or halted.

---

## 3. Logout frames

A CPU that takes a machine check leaves a logout frame in the MBM's flash
error log, with `EXC_ADDR` and full Processor, ZBox, RBox and IO7 subpackets.
SM opcode `0x0B05` (`smctl crashdump`) does not return these frames; read them
from the MBM VxWorks shell with `scripts/fetch_logout.py`. The procedure, the
frame layout and the `HALT_CODE` values are in
[ev7-logout-frames.md](ev7-logout-frames.md).

A silent hang leaves no frame: a CPU that spins without taking a machine check
never writes one.

---

## 4. Scan dump

### 4.1 Mechanics

`ev7_scandump` (CMM `0x03fb43ae`) calls `cpu_scan_dump_block` (`0x03fb3efd`)
`nblocks` times (default 4). **Each call is an independent capture of the same
32768-bit buffer.** The `R: NN` index in the output is the loop counter, not a
segment of a longer chain: a "131072-bit dump" is four repeat samples.

Per-block port sequence. The per-CPU port is `0x508` for CPU0 and `0x50a` for
CPU1 (the same numbers as the SM opcodes, by coincidence); the buffer is
bit-addressed with the index at `0x51c` and the data bit at `0x51e`:

```
0x500 |= 2                     buffer-write mode
4096 x 8 writes                zero the whole 32768-bit buffer
0x500: clear bit1, set bit2    arm
port  |= 0x100                 trigger
wait 0x500 bit0 == 1, 500 ms   busy asserts   (on timeout: warn, continue)
wait 0x500 bit0 == 0, 10 s     busy clears    (on timeout: warn, continue)
port  &= ~0x300                release
0x500: clear bit2, set bit1    buffer-read mode
4096 x 8 reads                 read back -> "R: NN xx xx ..."
```

`set_cpu_scan_enable` (`0x03fb3e85`) sets bit 3 (`0x8`) of the same port and
the setting persists. Only SM `0x0503` and the CMM console's `halt` reach it.
Scan enable halts the CPU.

The `0x050A` dump is written by TFTP as `<name>%03d.sd`, ASCII lines of
`R: NN` followed by 4096 hex octets, least significant bit first.

### 4.2 A timed-out scan returns zeros, not an error

Both waits only warn, and the buffer was zeroed first, so a scan that never ran
returns a full-size block of zeros (the "empty" dumps with about 0.3% one-bits);
fills of 17 to 25% are partial completions. `scripts/sdverify.py` rejects a dump
below 10% total one-bits or with any block below 2%, and `scripts/sdcapture`
retries until a dump passes.

### 4.3 The data is not coherent

Repeat captures of a stopped CPU (PAL-halted, nothing executing) disagree by
about 25%, uniformly:

```
5 captures: pairwise differences 23.0% to 25.3% for every pair
bits identical across all five: 68950 / 131072 = 52.6%
per-bit set-rate correlation between disjoint halves: 0.086
```

There is no reproducible per-bit tendency to average toward: majority-of-3
barely beats a single capture (21.9% against 24.7% disagreement). Exact 48-bit
windows from one capture appear nowhere in another, so the captures are not
phase-shifted copies either. Combined with the lack of any bit-to-register map
in the firmware, scan dumps cannot currently be decoded. `smctl scandump
--sd-diff` concatenates the four blocks into one image; compare them per block
instead.

### 4.4 Never scan-dump a running CPU

Scan dumps of a healthy, running box were followed within a minute by a fatal
hard error, a partition reset, and CPU1 being disabled by diagnostics. Only dump
a CPU that is already halted or wedged.

### 4.5 Recipe

```
smctl --yes scandump --scan-on <cpu>      # takes the CPU number, not a boolean
smctl scandump --cpu <cpu> --name <name> --tftp <host>   # CMM TFTPs <name>NNN.sd
smctl --yes scandump --scan-off <cpu>
```

---

## 5. OCLA

Each EV7 has two on-chip logic analyzers that record a rolling window of 16384
trace words. They are read through EV7 CSR space, not the scan chain.

### 5.1 Arming

Arm the OCLA as a partition attribute and let the firmware program it at power
on:

```
MBM> p off                                     # required; "partition is in the Running state" otherwise
MBM> modify partition -hp Default_HP -ocla on  # -hp takes the name, not the number
      Warning: modification to Default_HP might be lost after micro reset
MBM> show partition
      Attributes : max CPUs = 255, SP type = soft, OCLA
MBM> p on
```

The firmware then arms both units with sensible fields, and they run
harmlessly alongside Linux:

```
OCLA0_CTL = 0xc0402300000003a6   enable=1 run=1
OCLA1_CTL = 0xc0002100000013df
```

The attribute is RAM-resident: it survives partition resets and is lost on an
MBM micro reset, so re-check `show partition` after rebooting the MBM.

Do not arm it by hand. Without the attribute, `OCLA0_CTL` on a booted system
holds stale fields (`0x07a3bd000fdbc000`); setting only the enable bit on top of
those corrupted the machine within seconds (EXT4 read illegal blocks, then an
oops on the other CPU). Arming by hand after a pulsed reset does not stick
either, because the next boot clears it.

### 5.2 CSR map (space 4)

Names come from the CSR name table in the SRM console firmware
(`srm_v73-11_csr_tables.tsv`); CMM3 uses the same names for the CTL, MISC and
PC_CTL registers it reads. The table gives names only, not field layouts.

| OCLA1 | OCLA0 | name | notes |
|-------|-------|------|-------|
| `0x24000` | `0x26000` | `OCLAn_TMATCH` | trigger match |
| `0x24010` | `0x26010` | `OCLAn_TMASK` | trigger mask |
| `0x24020` | `0x26020` | `OCLAn_CTL` | bit 63 ENABLE, bit 62 RUN |
| `0x24030` | `0x26030` | `OCLAn_MISC` | |
| `0x24100` | `0x26100` | `OCLAn_SMATCH` | |
| `0x24110` | `0x26110` | `OCLAn_SMASK` | |
| `0x24120` | `0x26120` | `OCLAn_DATA` | trace data port |
| `0x24200` to `0x24240` | | `OCLA1_PC_TMATCH`, `_TMASK`, `_SMATCH`, `_SMASK`, `_CTL` | `OCLA1_PC_CTL` reads `0x3f` |

There are no `OCLA0_PC_*` registers. The 0/1 numbering rests on the SRM table
alone. Tru64's `ev7_ocla_start`, `ev7_ocla_stop` and `dump_ocla_trace` use CTL
and DATA the same way the CMM does (start sets RUN in both CTL registers, stop
clears it, a dump reads each DATA port 16384 times) but never number the
analyzers.

As the XSROM leaves them, the match and mask registers are don't-care values
(`OCLA0_TMATCH = 0x40000002ffffffff`, `OCLA0_TMASK = 0x4000000000000000`,
`OCLA0_SMATCH = 0x02000410ffffffff`, `OCLA0_SMASK = 0x02000000ffffffff`), which
is why the units free-run.

Other register addresses recovered from `srom_ocladump`: `CBOX_CTL 0xe000`,
`CBOX_PRF_CTL 0xe060`, `CBOX_PRF_ADR 0xe070`, `CBOX_PRF_MAT 0xe090` (space 4),
and `I_CTL` (space 3, `0x11`).

### 5.3 Stop and read semantics

The CMM's `srom_ocladump` (`0x03fb9eff`) does this:

```c
/* stop phase, run for BOTH units regardless of which one is dumped */
addr = (unit == 0) ? 0x26020 : 0x24020;             /* OCLA0_CTL / OCLA1_CTL */
smlan_ev7_read (ev7, 4, &addr, 8, 1, buf);
if (buf[1] & 0x40000000)    err_report("OCLA %d was found running. ...");
if (!(buf[1] & 0x80000000)) err_report("OCLA %d was found disabled. ...");
buf[1] = buf[1] & 0xbfffffff | 0x80000000;          /* clear RUN, set ENABLE */
smlan_ev7_write(ev7, 4, &addr, 8, 1, buf);

/* data phase */
addr = (unit == 0) ? 0x26120 : 0x24120;
for (i = 0; i < 0x4000; i += 0x10)
        smlan_ev7_read(ev7, 4, &addr, 8, 0x10, buf);  /* addr NOT incremented */
```

So:

- **Stopping is a CSR write**, `ctl & ~RUN | ENABLE`, not a side effect of a
  reset. Armed by firmware we read `0xc040230000003442`; stopped, `0x8040...3442`.
- **The DATA port is read at a fixed address 16384 times.** There is no index
  register and no windowed readout.
- **Reads of a frozen buffer are deterministic.** Freezing once, reading 16384
  words, running a heavy memory load for 12 seconds and reading again with no
  re-arm returned a byte-identical sequence, with `OCLA1_CTL` unchanged.
- **The low field of CTL is not a read pointer.** It advances with time while
  the unit runs, not with reads.
- **A pulsed reset neither re-arms RUN nor disturbs a frozen buffer**
  (`OCLA0_CTL = 0x8040230000001f0d` before the reset and after 16384 reads).
- **The reset floods an unfrozen buffer.** If the unit is still running when the
  CPU is pulse-reset, the whole buffer fills with the reset's own SROM activity:
  such a capture has 484 distinct words out of 16384 and a period of 9, an SROM
  idle loop. `cli_dumpEv7` resets first and stops second, so on its own it
  always captures the reset, never the state before it.

The CMM's own `srom_ocladump` never transferred a trace in our attempts. Its
failure message is suppressed (it sets the quiet flag `DAT_000093fc = 1`) and
would go to the CMM's serial console anyway. Read the trace from the host or
from Linux instead.

### 5.4 Reading from Linux (preferred)

EV7 CSR space is globally addressable, so a running CPU can freeze and read
**another** EV7's OCLA with no reset, no mailbox and no service processor.
`scripts/ocla/ocla.c` is a kernel module for this. Parameters:

| parameter | effect |
|-----------|--------|
| `pe=N` | target EV7 |
| `unit=0\|1` | which analyzer `stop=`, `arm=` and `proctrig=` act on |
| `stop=1` | freeze: write `ctl & ~RUN \| ENABLE` |
| `arm=1` / `arm=2` | set ENABLE without RUN / set ENABLE and RUN (re-arm in place) |
| `trace=1\|2` | read 16384 words from OCLA0 / OCLA1 into `/proc/ocla_trace` |
| `dump=1` | log every non-zero CSR in both OCLA blocks |
| `wraddr=`, `wrval=` | write one CSR |
| `proctrig=1` | create `/proc/ocla_stop` and `/proc/ocla_trace` |

Writing to `/proc/ocla_stop` freezes the selected unit on **both** EV7s with
interrupts off, then reads 2 x 16384 words. Use it rather than
`insmod ... stop=1`: the buffer holds only microseconds of activity, so a freeze
done by loading a module records mostly the module load itself, and captures
then cluster by when they were taken rather than by what the target was doing.

```
# on a healthy boot, OCLA armed by the partition attribute:
insmod ocla.ko pe=<target> unit=<0|1> proctrig=1
# when a CPU wedges, from the other one:
echo 1 > /proc/ocla_stop
cat /proc/ocla_trace > hang.txt
scripts/oclastate.py hang.txt
```

`arm=2` re-arms in place without a partition reset and was verified to leave
the box up. Setting RUN from the running core did reset the machine once, which
is why the module requires `arm=2` explicitly. The module needs the kernel
tree's `Module.symvers` (one `make modules`), or it fails to load with
"disagrees about version of symbol module_layout".

**Always confirm the unit is running before a capture** (CTL changes between two
reads) **and that the frozen CTL differs from the previous capture's.** Stale
buffers produced several wrong conclusions during this work.

### 5.5 Reading over SM

The mailbox path still works when no CPU is alive: freeze from Linux first if
possible, then `cli_dumpEv7(...)` to pulse-reset and open the mailbox, then read
16384 words from `0x26120` or `0x24120` with burst reads (`scripts/oclafull.py`,
about 15 seconds against about 17 minutes one word at a time).
`scripts/oclacapture.py` logs CTL alongside the data. Mind section 2.2 before
pulse-resetting anything on a live box.

### 5.6 What the trace can and cannot tell you

**It does not locate code.** In the mode the XSROM programs, neither unit yields
a PC or physical address:

- A spin loop that knows its own physical address (`scripts/pcspin.c`) was not
  found in any capture, under five field extractions (whole word, high 32, low
  32, low 40, middle 32) and shifts of 0 to 8 in both directions.
- In OCLA0, the high 32 bits take about 112 distinct values per capture (an
  event or command vocabulary); the low 32 bits look like a counter (about 60%
  non-decreasing, range `0x200..0xa4f7fd`).
- `OCLA0_CTL` and `OCLA1_CTL` differ only in bits 54 and 41 of the
  firmware-programmed value. Copying OCLA0's mode into `OCLA1_CTL` sticks only
  partially (reads back `0xc040200000000000`) and did not produce addresses.

**It does tell you what kind of loop a CPU is in.** How repetitive the window
is separates states reliably when the freeze uses `/proc/ocla_stop`:

```
CPU0 idle              14295, 14558, 14322 distinct / 16384
CPU0 streaming 64 MB     434,   569,   554 distinct / 16384
```

`scripts/oclastate.py` applies this. In the hang investigation, CPU1 at every
wedge showed 5 distinct words with period 6, identical to a `call_pal rduniq`
loop pinned to CPU1, against about 1900 distinct words for a user loop or a
`getpid` loop: a tight PALcode loop, which pointed at the PAL rendezvous spin
(linux-smp-hang.md, sections 4.8 and the evidence table).

### 5.7 How the XSROM programs it

`MVXSROM_V1_0_31.BIN` is the image the CMM loads to `0x3f70000` (see
[cmm-flash-banks.md](cmm-flash-banks.md)). It is not compressed: a 0x40-byte APU header
(magic `0x101`/`0xFFAA0055`, `"V1.0-31"`, `"MARVEL"`, `"XSROMFW"`, body length
`0xfd60`) followed by plain Alpha code.

The OCLA setup is at body offset `0x945c..0x94e8`, a run of
`lda t0,<offset>; bsr ra,<helper>` pairs. The helper at `0xaaa4` clears `v0`
and falls into `0xaaa8`:

```
aaa8:  zap  t0,0xfc,t0      ; keep the low 16 bits, the register offset
aaac:  ldah t0,-63(t0)
aab0:  andnot t0,t8,t0
aab4:  pal1f 0x11000        ; HW_ST
aab8:  mb
```

with a third helper at `0xaac0`. Offsets are relative to a `0x20000` base, and
six blocks are programmed:

```
0x20020 0x20030                     v0 = 0
0x22200 0x22210   v0 = 0xffffffff80000000
0x22220                             v0 = 0
0x24000 0x24010 0x24030   v0 = all ones
0x26010 0x26020 0x26030             v0 = 0
0x28200 0x28210 0x28220   conditional on a mode bit in a4
0x2a000 0x2a010 0x2a030   v0 = all ones
```

These are match-everything defaults and document nothing about field encoding.
The XSROM never writes `OCLA1_PC_CTL`; the `0xf4240` built at `0x9778` and
`0x97a8` is the constant 1000000, not that register. (Read from a disassembly
of the XSROM image, `MVXSROM_V1_0_31.BIN`, which is not included here.)

No OCLA documentation is available. The Alpha architecture reference, the ES47
user guide, the SRM and CLI references and patent US6973517 have nothing on it.
Linux's `core_marvel.h` cites a "Marvel/EV7 System Programmer's Manual
Revision 1.00", which we do not have.

---

## 6. Keeping a wedged box wedged: `ignore_cmm_resets`

When a partition stops responding, the CMM's HALT watchdog resets it about one
second after it notices, which is too fast to capture anything over the
network. Before reproducing a hang, at `MBM>`:

```
MBM> set ignore_cmm_resets on
```

The console then prints `~SRV-W-(pmus_02) Skipping CMM partition reset` where it
would have reset the partition, and the box stays wedged indefinitely. The flag
persists across partition resets and clears when the MBM reboots. It does not
block a partition reset requested over SM, or `set ignore_cmm_resets off`, which
are the ways out. Side effect: a clean Linux reboot leaves the partition parked;
recover with `reset` at `MBM>`.

With the box held, the safe order is: OCLA from the other CPU if one is alive
(section 5.4), logout frames (section 3), then mailbox reads or scan dumps of
the wedged CPU only (sections 2 and 4).

---

## 7. Dumps from the MBM CLI: `cli_dumpEv7`

Three MBM functions ask a CMM to dump an EV7's OCLA, or to scan it, and send
the result to a TFTP server. They are the practical way to pulse-reset a CPU
and open its mailbox (section 2). Mind sections 2.2 and 4.4 first.

### 7.1 `cli_dumpEv7` (0x00175600)

```
MBM> call cli_dumpEv7 "<ev7_ip>" "<filename>" "<dest_ip>" <scan_flag> <scan_count> <ocla_mask>
```

- `ev7_ip`: address of the target EV7.
- `filename`: output name, at most 127 characters.
- `dest_ip`: address the CMM sends the output to, by TFTP.
- `scan_flag`: 0 for an OCLA dump. The function first resets the CPU with
  `cli_pulsedResetCpu` (0x001707b0), then sends opcode 0x0509. Nonzero for a
  scan: opcode 0x050A, with no reset.
- `scan_count`, `ocla_mask`: stored as u16 in the request.

### 7.2 `cli_dumpAllEv7s` (0x00175860) and `cli_dumpPartitionEv7s` (0x001759d0)

```
MBM> call cli_dumpAllEv7s "<prefix>" "<dest_ip>" <scan_flag> <scan_count> <ocla_mask>
MBM> call cli_dumpPartitionEv7s <partition> "<prefix>" "<dest_ip>" <scan_flag> <scan_count> <ocla_mask>
```

`cli_dumpAllEv7s` walks the topology and calls `cli_dumpEv7` for each EV7,
naming the files `<prefix>_ev_0`, `<prefix>_ev_1` and so on.
`cli_dumpPartitionEv7s` does the same for one partition's EV7s
(`prtGetNumEv7s`, `prtGetEv7s`) and names the files `<prefix>_ev_<pid>`.

Example, an OCLA dump of every EV7 (each is reset first):

```
MBM> call cli_dumpAllEv7s "/tffs0/ocla" "10.0.0.1" 0 0 0
```

### 7.3 Output format

The CMM writes the output in `srom_ocladump` (0x03fb9eff). It is plain text,
sent to `dest_ip` by TFTP in pieces: a new TFTP PUT starts about every
100,000 bytes, and the pieces are named `<prefix><ocla_idx>_<segment>`, for
example `/tffs0/ocla_ev_00_0`, `/tffs0/ocla_ev_00_1`.

A scan (`scan_flag` nonzero) starts with a header in the MarvelLab trace
format:

```
E:MarvelLab
EN:CMM
S:ffffffffffffffff
SD:ffffffffffffffff
P:0
G:0 0

CSR:NAME:CMM
CSR:METH:GIO
CSR:VERS:1.00
CSR:O:<addr_hi><addr_lo>:V:<val_hi><val_lo>:N:I_CTL
CSR:O:...:N:CBOX_CTL
CSR:O:...:N:CBOX_PRF_CTL
CSR:O:...:N:CBOX_PRF_MAT
CSR:O:...:N:CBOX_PRF_ADR
CSR:O:...:N:OCLA0_CTL
CSR:O:...:N:OCLA0_MISC
CSR:O:...:N:OCLA1_CTL
CSR:O:...:N:OCLA1_MISC
CSR:O:...:N:OCLA1_PC_CTL
```

Both modes then carry 16,384 64-bit records per OCLA:

```
OC<n>:D:<hi32hex><lo32hex>
```

The CMM reads the OCLA data from EV7 CSR space with `smlan_ev7_read` (OCLA0 at
0x26120, OCLA1 at 0x24120).

---

## Open questions

- **OCLA field semantics.** What the trace words encode, and whether
  `OCLA1_PC_CTL` (`0x24240`) or the match/mask registers can make OCLA1 record
  PCs. Needs the EV7 programmer's manual or deeper hardware RE.
- **The `0x?1000000` OCLA1 records.** In the first capture, nine OCLA1 words
  with high half `0x?1000000` had low halves in the workload's `0x20xxxxxx`
  physical range, where no other record type landed. That capture was taken
  after a reset (section 5.3), the values are not all cache-line aligned, and
  later mode experiments put such records in `0x216a0013..0x216c888c`, outside
  any known target. Unconfirmed as a physical address.
- **`0x26130..0x261f0`.** Consecutive CSR offsets here return values that
  increase by 8 (`0x0080502000b008b8`, `...c0`, `...c8`, `...d0`). Unidentified.
- **The scan ring.** No bit-to-register map exists in the firmware, and repeat
  captures do not agree (section 4.3).
