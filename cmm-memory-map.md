# CMM firmware memory map

Derived from `CMM3_V2_7_5.BIN`, the CMM (CPU Module Manager) firmware: its
reset stub, startup code, the ROM GDT at `0x03FC8068` and the GDT/IDT setup
routine at `0x03FC1874`. The CMM's processor is an Intel 386EX: the startup
code enables the 386EX expanded I/O space through ports 0x22/0x23, then
programs the interrupt controllers at 0xF020/0xF0A0 and the chip-select units
at 0xF400-0xF43E.

All addresses are physical. The flash image (header included) is mapped at
`0x03FA0000`, so file offset N is address `0x03FA0000 + N`.

## Physical address space

| Region | Address range | Size | Description |
|---|---|---|---|
| RAM | `0x00000000 - 0x0007FFFF` (at least) | at least 512 KB | General RAM (layout below) |
| ROM | `0x03FA0000 - 0x03FC9FFF` | 168 KB | CMM firmware flash (the 172032-byte image file) |

The firmware update path stages images of up to 0x30000 bytes at `0x50000`
(see [cmm-flash-banks.md](cmm-flash-banks.md)), so RAM extends to at least `0x7FFFF`.
Its true size was not determined.

## RAM layout

| Sub-region | Address range | Size | Purpose |
|---|---|---|---|
| GDT | `0x0000 - 0x0FFF` | 4 KB | RAM copy of the GDT (GDTR base 0x0, limit 0x0FFF) |
| IDT | `0x1000 - 0x17FF` | 2 KB | RAM copy of the IDT (IDTR base 0x1000, limit 0x07FF, 256 entries) |
| (unused by startup) | `0x1800 - 0x1FFF` | 2 KB | Not touched by the startup code |
| Persistent data | `0x2000 - 0x21FF` | 512 B | Preserved across a warm reset (see below) |
| Data, BSS, stack | `0x2200 - 0x2FFFF` | ~184 KB | Zeroed on every startup, then filled from the ROM initialization table (below); initial stack pointer 0x168D0 |
| RAM flash driver | `0x16914 - 0x16E16` | 0x503 B | Copied from ROM `0x03FC96A8` by the initialization table |
| RAM TSS | `0x16E20 - 0x16E87` | 104 B | Task state for selector `0x0118` |
| Persistent variables | `0x30000 -` | at least 0x70 bytes | Never cleared by startup (see below) |
| Firmware staging buffer | `0x50000 - 0x7FFFF` | 192 KB | TFTP download target during firmware updates |

### Cold versus warm reset

The startup code reads the 386EX `PORT92` register at I/O 0xF092 (the
expanded-I/O copy of the PC's port 0x92). Bit 0 is the CPU-reset bit, which
stays set after a software-initiated reset:

```
bit 0 clear (cold reset):  zero 0x2000 .. 0x2FFFF
bit 0 set   (warm reset):  zero 0x2200 .. 0x2FFFF, keep 0x2000 .. 0x21FF
```

What the firmware keeps in the 512 bytes at `0x2000` was not traced.

### Variables above `0x30000`

The firmware reads and writes variables at `0x30000`, `0x30004`, `0x30008`,
`0x3000C` and onward with ordinary `mov` instructions, and startup never
clears them, so their values survive a CMM reset. Analysis in Ghidra labeled
`0x30008` as DUO/EV7 power status and `0x3000C` as a VRM fault bitmask; those
meanings are unverified. Whether this RAM is battery-backed or plain DRAM is
unknown.

## ROM layout

| Sub-region | Address range | Notes |
|---|---|---|
| Image header | `0x03FA0000 - 0x03FA003F` | 64 bytes: magic `0x101`/`0xFFAA0055`, "V2.7-5", "CPQ", "CMM3", "X86", body length 0x29EBF, "CMMFW" |
| 386EX setup entry | `0x03FA00BC` | Target of the reset stub's far jump |
| C runtime start | `0x03FA0220` | Runs the RAM initializer at 0x03FC2A04, then `main` (0x03FA0814), then exit (0x03FC2274) |
| Firmware code and data | `0x03FA0040 - 0x03FC8067` | Main 32-bit firmware |
| ROM GDT (38 entries) | `0x03FC8068 - 0x03FC8197` | Copied to RAM at startup |
| ROM IDT (45 entries) | `0x03FC8198 - 0x03FC82FF` | Copied to RAM at startup |
| ROM TSS | `0x03FC8300 - 0x03FC8367` | Initial state of the main task (EIP 0x03FA0220) |
| RAM initialization table | `0x03FC8368 - 0x03FC9EBB` | Compressed records copied or filled into RAM by the routine at 0x03FC2A04 |
| Startup descriptors | `0x03FC9EBC - 0x03FC9EC7` | ROM GDTR (limit 0x012F, base 0x03FC8068) and IDTR (limit 0x0167, base 0x03FC8198) |
| Reset stub | `0x03FC9EC8 - 0x03FC9EEC` | 16-bit real-mode entry (below) |
| Reset vector | `0x03FC9EFC` | `jmp short` back to the reset stub; the last bytes of the image body |
| Padding | `0x03FC9F00 - 0x03FC9FFF` | Zero |

In real mode the reset stub addresses the startup descriptors as `CS:0xFFB0`
and the reset vector sits at `CS:0xFFF0`, so the end of the image body is also
what the CPU sees at its reset address.

## Segment and memory model

The firmware runs in **32-bit flat protected mode**. The GDT selectors:

| Selector | Base | Limit | Type | Role |
|---|---|---|---|---|
| `0x0000` | | | Null | Null descriptor |
| `0x0008` | `0x03FC8068` | 304 B | Data | Alias of the ROM GDT; after setup, of the RAM GDT |
| `0x0010` | `0x03FC8198` | 360 B | Data | Alias of the ROM IDT; after setup, of the RAM IDT |
| `0x0018` | `0x00000000` | 4 KB | Data 32-bit | RAM GDT region |
| `0x0020` | `0x00001000` | 2 KB | Data 32-bit | RAM IDT region |
| **`0x0100`** | `0x00000000` | **4 GB** | **Code 32-bit** | **Main CS** |
| **`0x0108`** | `0x00000000` | **4 GB** | **Data 32-bit** | **Main DS, ES, SS** |
| `0x0110` | `0x03FC8300` | 104 B | 32-bit TSS (available) | Main task, initial state in ROM |
| `0x0118` | `0x00016E20` | 104 B | 32-bit TSS (available) | Startup task, loaded with `ltr` |
| `0x0120` | `0x00000000` | 4 KB | LDT | Covers the RAM GDT region |
| `0x0128` | `0x00001000` | 2 KB | LDT | Covers the RAM IDT region |

## RAM initialization table

The routine at `0x03FC2A04` (named `apply_seg_fixups_impl` in the original
Ghidra project) walks the table at `0x03FC8368 - 0x03FC9EBB` before `main`
runs. Each record starts with a tag byte whose low two bits select the
record type:

- Type 0 sets the current ES and, optionally, a base address added to later
  destinations.
- Type 1 is a data record: a destination address, a repeat count and a length,
  followed by that many bytes, which are copied to the destination the given
  number of times. A one-byte record with a large repeat count is a fill.
- Type 2 stores the current CS or ES into a far pointer at a given address.
  The interpreter supports it, but this image's table contains no type 2
  records.

The V2.7-5 table holds 338 data records, all inside `0x2200 - 0x16E16`. The
first fills `0x2200 - 0x118CE` with zero; the rest load initialized data and,
in the largest record, the 0x503-byte flash driver at `0x16914` (see
[cmm-flash-banks.md](cmm-flash-banks.md)). So the table is the image's
initialized-data loader, not a relocation table.

## Reset and boot sequence

The reset vector jumps back to the 16-bit stub at `0x03FC9EC8`:

```
cli
mov   bx, 0xffb0           ; ROM GDTR/IDTR pair at 0x03FC9EBC
lgdt  cs:[bx]              ; ROM GDT, 38 entries at 0x03FC8068
lidt  cs:[bx+6]            ; ROM IDT at 0x03FC8198
mov   eax, cr0
or    eax, 1               ; set PE
mov   cr0, eax
jmp   far 0x0100:0x03FA00BC
```

At `0x03FA00BC` the firmware enables the 386EX expanded I/O space, initializes
the two interrupt controllers and the chip selects, loads DS and SS with
`0x0108`, sets ESP to `0x168D0` and jumps to `0x03FC196E`, which:

1. Reads PORT92 and clears RAM from `0x2000` (cold) or `0x2200` (warm) up to
   `0x30000`.
2. Calls the GDT/IDT setup routine at `0x03FC1874`, which zeroes the RAM
   GDT and IDT regions, copies the ROM tables into them, reloads GDTR and IDTR,
   and repoints selectors `0x0008`/`0x0010` at the RAM copies.
3. Loads the task register with `0x0118` (the RAM TSS at `0x16E20`).
4. Calls through the TSS selector `0x0110`, a task switch into the main task
   whose ROM TSS starts it at `0x03FA0220` with ESP `0x168D0`.

A second entry at `0x03FC19DD` repeats steps 1 and 2 after reloading the ROM
GDT and IDT and then calls `0x03FA0220` directly, without the task switch.
What uses it was not traced.

## Notes for disassembly

- Load the whole image at `0x03FA0000` as 32-bit x86, with a RAM block of at
  least `0x0 - 0x7FFFF`.
- Only the reset stub at `0x03FC9EC8` is 16-bit code.
- Code at `0x16914 - 0x16E16` is real: it is the flash driver, copied there
  from ROM `0x03FC96A8` at startup. Load that ROM range a second time at
  `0x16914` (or add a RAM overlay) so that calls such as `call 0x16CAC`
  resolve.
- Selector `0x0118` describes a TSS at `0x16E20`, just past the driver, not
  code.
