# Memory striping on the AlphaServer ES47/ES80/GS1280

## Summary

The MBM firmware can stripe (interleave) memory across pairs of EV7 CPUs in a
hard partition. It is configured at the MBM> prompt with
`modify partition ... -stripe on|off`. The US 6,973,517 patent describes the
feature as "Striping: Interleaving of the NUMA memories": the partition
coordinator builds stripe sets when the partition database asks for them.

Striping is not the "Optional RAID memory support" listed in the user guide.
RAID memory is a fifth RIMM per memory controller that gives redundancy
against the loss of a whole RIMM; striping only interleaves.

Addresses below are from the mbm-decompiler symbol table for MBM V2.7-7. The
functions and strings cited sit at the same addresses in V2.7-6.

## Command syntax

```
MBM> modify partition -hp <partition> -stripe on
MBM> modify partition -hp <partition> -stripe off
```

"On" and "Off" are compared case-insensitively. The command only records the
setting. The firmware validates the CPU and memory configuration when it
next configures the partition, and may turn striping back off (see below).

## `cmd_modifyPart` (0x0017cd10)

Parser for `modify partition`. Its `cli_qscan` format string at 0x0017cc16 is
`%shp %dcpu %sstripe %socla %snorange` (`s` = string, `d` = decimal):

| Qualifier | Type | Meaning |
|---|---|---|
| `-hp` | string | hard partition name |
| `-cpu` | decimal | maximum CPUs, checked against `prtGetNumEv7s` |
| `-stripe` | on/off | memory striping, partition attribute bit 0 |
| `-ocla` | on/off | OCLA, attribute bit 1 |
| `-norange` | on/off | disable memory range checking, attribute bit 3 |

Any other value for `-stripe` gives "invalid striping specification, must be
On or Off" (0x0017cc5f). The attributes are written with
`cli_setPartAttrib`; the diagnostics code reads them back as a 16-bit word at
offset 0x26 of the partition structure.

## `dia_cfg_part_and_stripe` (0x001993e8)

Runs when a partition is configured. If attribute bit 0 is set, or the global
`force_striping` is nonzero (set by `setForceStriping`, a shell-callable
routine; not tested), it:

1. Announces "Striping is enabled for HP %d" (0x00199341) through
   `pco_notify`. This is printed before validation, so it does not mean the
   configuration passed.
2. Collects the partition's EV7 PIDs and sorts them.
3. Walks them in pairs. Each pair must be an even PID followed by that PID
   plus one; otherwise it reports "Can't stripe with PID %d" (0x00199391).
4. For each pair, sums the memory sizes recorded in both CPUs' EV7 scorecards
   (`find_EV7SCORECARD`; entries with a state of 2 or a flag bit set are
   skipped, and what those mean was not traced) and requires the two
   totals to match; otherwise "Can't stripe with PID %d (memory size
   different)" (0x00199360).

On any failure it prints "Disabling striping. Use modify partition to
re-enable." (0x001993aa) and writes the whole attribute word as 0 with
`pco_Set_Attributes`. That clears the OCLA and no-range-check bits along with
the striping bit.

So the hardware requirements are:

- an even number of CPUs, paired as PIDs 0/1, 2/3, 4/5 and so on;
- the same amount of memory behind both CPUs of each pair.

The firmware also contains "Striping not allowed on pass 1 EV7" (0x0019c4c8),
referenced from a diagnostics parameter table rather than from this function.
Where that check runs was not traced.

## `pgp_create_phys_chunks` (0x0015ef70)

Builds the partition's physical memory chunks. Unstriped, it makes two chunks
per CPU: the first 32 MB of the node and the rest. Striped, it requires an
even CPU count ("Illegal CPU count %d for striping." at 0x0015ef37) and makes
three chunks per CPU pair: one 32 MB node-local chunk per CPU and one
interleaved chunk. The layout measured below matches this.

## Observed layout on an ES47 (two EV7z, 8 GB)

Measured in August 2026. Striping off, from the Linux MDDT dump (8 KB pages,
`dmesg | grep memcluster`):

```
memcluster 0, usage 1, start        0, end     1984   ->  0 .. 15.5 MB   RESERVED (console/PAL)
memcluster 1, usage 0, start     1984, end   524288   ->  15.5 MB .. 4 GB
memcluster 2, usage 1, start  2097152, end  2097216   ->  0x4_00000000 .. +512 KB  RESERVED
memcluster 3, usage 0, start  2097216, end  2621440   ->  .. 4 GB
```

Striping on, from `show memory` at the SRM prompt:

```
0  sub-partition 0: start:0            size:0x02000000     PID 0 console memory, 32 MB
1  sub-partition 0: start:0x4_00000000 size:0x02000000     PID 1 console memory, 32 MB
2  sub-partition 0: start:0x10_04000000 size:0x1_fc000000  PID 0, 7.938 GB
```

### Why the layout changes so much

Marvel memory is physically owned per EV7 node, and the node ID is encoded in
the physical address: PID 0 lives at 0 and PID 1 at 0x4_00000000, a **16 GB
node stride**. Striping interleaves cache lines *across* the nodes, so the
striped memory cannot live inside either node's private window: it needs its
own separately decoded aperture. The firmware places that aperture at
0x10_04000000, past the populated node windows (0x10_00000000 is where a
"node 4" would sit).

Only the per-node console and PALcode memory, which must stay node-local and
non-interleaved, is left in the per-node windows. Everything else moves into
the interleaved aperture. The sizes confirm it exactly:

```
8 GB total - 2 x 32 MB per-node console = 8192 - 64 = 8128 MB = 7.938 GB
```

which is the striped region's size.

So low memory is not *reserved* differently under striping, it is
**relocated**. The console reservation stays at the low ~15.5 MB in both
modes; what changes is that the free low window shrinks from 4 GB to
32 MB - 15.5 MB = ~16 MB.

### Consequence for booting Linux

The Alpha kernel links at a fixed `0xfffffc0001010000` (16.06 MB, chosen to
clear the console reservation; see `arch/alpha/kernel/vmlinux.lds.S`). With
striping on, the kernel image must therefore fit in the ~16 MB between
16.06 MB and the 32 MB end of the first cluster. A kernel whose `PT_LOAD`
MemSiz exceeds that runs off the end of the cluster and aboot refuses it:

```
aboot: Can't load kernel.
  Memory at fffffc0001010000 - fffffc00038ddc9f (PHDR 0) is Busy (Reserved)
unzip: invalid exec header
```

That path in aboot is `zip/misc.c:flush_window` -> `is_loadable_elf` ->
`utils.c:check_memory`, which returns `-EBUSY` on *any* overlap with a cluster
whose `usage & 3` is set. It checks `p_filesz`, not `p_memsz`, so a kernel
can pass the check and still write past the cluster with its bss. The same
check covers the netboot path, since net_aboot decompresses through
`flush_window` too.

## Firmware strings

| Address | String |
|---------|--------|
| 0x0015ef37 | "Illegal CPU count %d for striping." |
| 0x0017cc5f | "invalid striping specification, must be On or Off" |
| 0x00199341 | "Striping is enabled for HP %d\n" |
| 0x00199360 | "Can't stripe with PID %d (memory size different)" |
| 0x00199391 | "Can't stripe with PID %d" |
| 0x001993aa | "Disabling striping. Use modify partition to re-enable." |
| 0x0019c4c8 | "Striping not allowed on pass 1 EV7" |

## References

- *AlphaServer ES47/ES80/GS1280 User's Guide*: the RAID memory option (fifth
  RIMM), for contrast.
- US 6,973,517 ([US6973517](https://github.com/alphalinux/US6973517)): "Striping: Interleaving of the NUMA memories" and the stripe
  set creation by the partition coordinator.
