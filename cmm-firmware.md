# CMM firmware (CMM3 V2.7-5) reverse engineering notes

Notes on `CMM3_V2_7_5.BIN`, the firmware of the CMM (CPU Module Manager), the
Intel 386EX management controller on each GS1280/ES47 dual-CPU module (DUO).
Function names are labels assigned during analysis in Ghidra; the image has no
symbols. Addresses are CMM physical addresses, with the image loaded at
`0x03FA0000` (see [cmm-memory-map.md](cmm-memory-map.md)). `DAT_xxxxxxxx`
names are RAM variables.

Every function address below was checked to be a function entry in the image,
and every quoted string was checked against the image. Descriptions of what a
function does come from decompilation unless they say otherwise.

## SM LAN protocol

The CMM speaks the SM LAN protocol to the MBM over a PPP serial link. Opcode
names below are from US patent 6,973,517 ([US6973517](https://github.com/alphalinux/US6973517)) where the patent defines them.

### Request dispatch (`smlan_rx`, `0x03FA77A2`)

`smlan_rx` is the receive handler. Relative to the receive buffer:

- `buf+0x34`: start of the SM packet (passed to the handlers)
- `buf+0x38`: source IP (byte-swapped before comparison)
- `buf+0x3C`: message sequence ID
- `buf+0x40`: opcode (16 bits); bit 15 set marks a response

Responses (bit 15 set) are matched against the outstanding request table (see
below). A response with no outstanding request from the CMM's own address is
logged (`"smlan_rx: No outstanding request for command ID %ld"`) and dropped;
a matched one is canceled and passed to `smlan_ev7_dispatch`, as is any
response from an EV7's address (`DAT_00030028` / `DAT_0003002C`).

Requests go through a compare tree starting at `0x03FA7808`. The table below
was produced by tracing that tree for each opcode:

| Opcode | Handler | Patent name | Notes |
|---|---|---|---|
| `0x0310` | `smlan_handler_get_pll_freqs` (`0x03FA7F93`) | GET CMM STATE | Returns PLL and clock frequencies |
| `0x0311` | `sm_handle_get_cpu_state` (`0x03FA80B7`) | Get CPU Info | Returns CPU state |
| `0x0411` | `ev7_setup` (`0x03FBAB7E`), then `srom_get_delta_time` (`0x03FBCC66`) | CONFIGURE RBOX/CBOX | Stores the EV7 configuration; see below |
| `0x0415` | deferred | POWER ON/OFF | Queued until the DUO is ready |
| `0x0416` | deferred | SYSTEM EVENT | Queued until the DUO is ready |
| `0x0421` | `smlan_handler_check_system_id` (`0x03FA803B`) | (CMM extension) | See below |
| `0x0501` | deferred, then `smlan_handler_ev7_reset` (`0x03FB5067`) | EV7 RESET ON/OFF | |
| `0x0502` | deferred, then `smlan_handler_ev7_reset` | EV7 PULSED RESET | |
| `0x0503` | `smlan_handler_ev7_scan_mode` (`0x03FB518E`) | EV7 HALT ON/OFF | Puts the EV7 in scan mode |
| `0x0506` | `smlan_ev7_dispatch` (`0x03FA8364`) | REQUEST EV7 START TEST | Forwarded to the EV7 |
| `0x0507` | none | LOAD IMAGE | No case; answered as an undecodable command |
| `0x0508` | deferred, then `smlan_handler_ev7_load` (`0x03FBCD19`) | LOAD IMAGE | Loads (and runs) an image in EV7 memory; sub-command 0x03 loads from CMM memory, 0x04 from flash or the TFTP file `srmfw` |
| `0x0509` | deferred, then `srom_ocladump` (`0x03FB9EFF`) | LOAD & RUN SRM | The CMM implements an OCLA dump here, not the patent's operation |
| `0x050A` | deferred, then `ev7_scandump` (`0x03FB43AE`) | | Scan dump to TFTP |
| `0x050B` | `ev7_additional_status` (`0x03FB51F8`) | (CMM extension) | EV7 POST results, see below |
| `0x0702` | `eu_putchar_in` (`0x03FAF76F`) | PUT CHARS TO CONSOLE | Console output to an EV7 COM port |
| `0x0801` | `smlan_get_fwversion` (`0x03FA901D`) | GET FIRMWARE VERSION | See [cmm-flash-banks.md](cmm-flash-banks.md) |
| `0x0802` | deferred | UPGRADE FIRMWARE | |
| `0x0901` | `eu_route_pkt` (`0x03FAF1C7`) | GET VOLTAGE READINGS | Served by `env_smlan` through `sm_handle_get_voltage` (`0x03FAE506`) |
| `0x0902` | `eu_route_pkt` | GET TEMPERATURE READINGS | Served by `env_smlan` |
| `0x0906` | `smlan_set_attn` (`0x03FA8B64`) | SET ATTENTION INDICATOR | Attention LED |
| `0x090A` | deferred | Set Frequency | |
| `0x090B` | deferred | Set Volts | |
| `0x090C` | deferred | Get Frequency | |
| `0x090F` | `smlan_handler_get_ev7_status` (`0x03FB5411`) | (CMM extension) | EV7 presence and VRM faults; see below |
| `0x0910` | deferred | Get Current Frequency | |
| `0x0911` | deferred | | |
| `0x0A01` | `eu_route_pkt` | GET EEROM DATA | Served by `env_smlan` through `smlan_handler_fru_read` (`0x03FB4BEA`) |
| `0x0A02` | `eu_route_pkt` | SET EEROM DATA | Served by `env_smlan` through `smlan_handler_fru_write` (`0x03FB4D5E`) |
| `0x0B02` | `srom_get_logout` (`0x03FBBE17`) | GET ERROR LOG ENTRY | |
| `0x0B04` | `srom_get_logout` | GET ERROR LOG ENTRY | |
| `0x0D03` | deferred | (date/time) | |
| `0x0D04` | deferred | SET BASE TIME | |
| `0x0E05` | `smlan_memread`, or `smlan_ev7_dispatch` when the header destination (offset 4) is an EV7 IP | READ | |
| `0x0E06` | `smlan_memwrite`, or `smlan_ev7_dispatch` when the header destination (offset 4) is an EV7 IP | WRITE | |
| `0x0E07` | `sm_handle_echo` (`0x03FA7E4C`) | Echo | |
| `0x0E0A` | `smlan_reboot` (`0x03FA8DF3`) | Reset Micro | Reboots the CMM |
| other | error response | | `"smlan_rx: Can't decode command: %04x"` |

"Deferred" opcodes share one path at `0x03FA7BC2`: if `DAT_00008EEA` is zero,
the packet is queued on `DAT_00008ED4` for later processing and `DAT_00002260`
is set to 1; otherwise the CMM answers at once with a canned status through
`smlan_response` (`0x03FA71D4`). The queue lets the CMM accept commands
before the DUO hardware is ready and run them once it is.

`eu_route_pkt` puts the packet on one of two queues, chosen by the flag at
`0x2254`, for the task `env_smlan` (`0x03FAF1F9`). That task answers `0x0901`,
`0x0902`, `0x0A01` and `0x0A02` itself; nothing is sent to the EV7.

The stock MBM command table has no `0x0E05` or `0x0E06` row, so a host cannot
reach these handlers until mbm-decompiler patch 0005 adds them.

### Outstanding request tracking

These IDs are message sequence numbers, not opcodes. `smlan_tx` registers the
sequence ID of each request it sends to an EV7; when the response arrives,
`smlan_rx` looks the ID up and cancels it.

- `smlan_req_reg` (`0x03FA73C3`) appends an ID to the table at `DAT_00008F80`
  and increments the count at `DAT_00008EE8`. With 10 entries already in use
  it prints `"smlan_req_reg: no more room for outstanding requests."`.
- `smlan_cmd_id_exists` (`0x03FA74FC`) searches the table and returns 1 if the
  ID is present. The table entries are 32-bit (`cmp 0x8f80(,%edx,4),%esi`);
  the decompiler's 16-bit view of them is wrong.

### `0x0411`: `ev7_setup`

`ev7_setup` receives the full configuration of one EV7 from the MBM. It:

1. stores the RBOX and CBOX routing tables in the CPU's SROM buffer
   (`cpu * 0x6000`);
2. stores the hard and soft partition of the EV7 (`DAT_000012AA`,
   `DAT_000012AB`), its attributes and clock information;
3. computes the cabinet, drawer and slot coordinates with
   `ip_to_micro_coords` and `rack_box_ev7_to_coords`;
4. derives the EV7's IP address with `coords_to_ip` and stores it in
   `DAT_00030028[cpu]`;
5. answers the MBM, then sends a `srom_get_delta_time` request to the EV7 to
   synchronize its time counter with the CMM's.

### CMM extension opcodes

These three opcodes are handled by the CMM but are not described in the
patent.

#### `0x0421`: `smlan_handler_check_system_id` (`0x03FA803B`)

Reads a 4-byte field at offset 4 of the request, byte-swaps it and compares it
with `DAT_00030028` (the first EV7's node address). It answers with
`DAT_00030040` on a match and `DAT_00030041` otherwise. Presumably the MBM
uses it to confirm which DUO it is talking to.

#### `0x050B`: `ev7_additional_status` (`0x03FB51F8`)

Receives the results of the EV7's power-on self test.

Strings: `"zreq->ZboxMask:%x, zreq->RimmFailMask:%x\r\n"`,
`"disable RAID rimm%d on CPU%x\r\n"`, `"disable rimm%d on CPU%x\r\n"`,
`"ev7_additional_status[%x]:%04x\r\n"`.

- `ZboxMask` (request offset `0x14`): failed ZBOXes, two per EV7.
- `RimmFailMask` (request offset `0x18`): individually failed RIMMs.
- For each failed ZBOX the handler sets a fault bit in
  `DAT_00030018[cpu]` and disables all five RIMMs behind that ZBOX in the
  SROM memory map; individually failed RIMMs are disabled one by one.
- It answers status 0 with no data, so a zero-body request from a host is a
  harmless no-op.

No sender was found in the MBM; the EV7's SROM, after POST, is the likely one.

#### `0x090F`: `smlan_handler_get_ev7_status` (`0x03FB5411`)

Returns EV7 presence and VRM fault status. The body is 8 bytes, with fields
at offsets 0, 2 and 6; offset 4 is never written and reads as 0 (observed on
hardware).

1. Offset 0, CPU presence mask: one bit per EV7 slot from
   `DAT_0000ABF4[0..11]`, plus bit 12 (`0x1000`) when `DAT_0000AC20` is
   nonzero.
2. Offset 2, power status: 1 if `DAT_00030008` is nonzero, else 0.
3. Offset 6, VRM OK mask: `~DAT_0003000C & 0x1FFF` when powered,
   `0x1FFF` when not. A set bit means no fault has been reported for that
   slot.

`DAT_0003000C` latches VRM faults that have already been reported:
`ev7_power` clears it at power on, and `env_poll` ORs in a slot's bit (at
`0x03FAE187`) after printing "has faulted" for it. On a healthy machine the
mask therefore reads `0x1FFF`, which matches what the hardware returns.

## Console I/O

### `eu_putchar_in` (`0x03FAF76F`)

Handles opcode `0x0702`: text from the MBM for an EV7 COM port.

Strings: `"eu_putchar_in: EV7:%d COM%d, size: %d, >%*s<"`,
`"Console session is connected via the CMM."`,
`"This EV7 is not a primary CPU."`, `"The DUO is powered down"`.

It checks that the target EV7 is a primary CPU and that the DUO is powered,
drops duplicates by message ID, tracks the console session and queues the
characters to the EV7's serial port. It returns 1 on success and 0 on
failure.

### `eu_putchar_msg` (`0x03FAFB6A`)

Sends console output to the MBM as an SM putchar message: takes a packet from
the free queue (`"eu_putchar_msg -- free queue is empty."` when there is
none), fills it in for the EV7 and COM port and sends it with a 2000 ms
timeout.

## Network

### `show_network_status` (`0x03FA4F86`)

Part of the CMM CLI `show` command. Prints the PPP link state (`"Network Link
State"`, `"LCP state:"`, `"PPP link is %s"`), the CMM and MBM IP addresses
(`"CMM IP address is %d.%d.%d.%d"`, `"MBM IP address is %d.%d.%d.%d"`) and
frame, byte, error and fragment counters (`"PPP rx frames: %u"`,
`"IP rx frames: %u"` and others). LCP states are closed, req_sent,
ack_sent, ack_received and open.

### `tftp_get` (`0x03FA59EC`) and `tftp_continue_get` (`0x03FA5E66`)

A TFTP client over the PPP link, used to download firmware images from the
MBM (see [cmm-flash-banks.md](cmm-flash-banks.md)). `tftp_get` waits for the link
(`"tftp_get: ppp link down"`), uses a 5000 ms timeout with 2 retries
(`"tftp_get: Timeout error reading file %s"`), and `tftp_continue_get`
handles the transfer in progress.

### `icmp_process` (`0x03FA422C`)

Answers ICMP echo requests and logs echo replies and unreachable messages
(`"ICMP: echo req. id: %u seq: %u"`, `"ICMP: Network unreachable."`,
`"ICMP: Host unreachable."`, `"ICMP: Port unavailable."`).

## Serial ports

The CMM has two UARTs, with ring buffers at `DAT_0000BE34 + port * 0x44`:

| UART | Role | Evidence |
|---|---|---|
| Port 0 | PPP link to the MBM | `serial_set_baud()` writes the divisor to `DAT_0000BE8C` and programs the UART 0 registers |
| Port 1 | CMM console (`CMM>`) | `serial_check_input()` is `uart_rx_available(1)`; `serial_putchar()` is `uart_tx_enqueue(1, ...)` |

`show_serial_status` (`0x03FC1679`) prints `"Port 0 %ld baud, Port 1 %ld
baud"`, computing each rate as `25000000 / (divisor << 5)`, and per-port
counters (`"Serial port counters:"`, hardware overruns, errors, last status,
buffer overruns, DMA interrupt counts).

No SM LAN command or PPP-side mechanism that reaches the `CMM>` console was
found; it appears to need a serial connection to the CMM's port 1.

## Firmware update

`smlan_fwupdate` (`0x03FA8C78`) reads the CMM CSR (`"smlan_fwupdate:
cmm_csr=%04x"`), refuses with status `0x8008` when bit 12 shows the
write-protect jumper (`"smlan_fwupdate: Write Protect Jumper installed."`),
maps the firmware type to a flash segment and hands off to
`fw_download_and_verify`. Other status codes it returns include `0x8001`
(invalid firmware type) and `0x8004` (TFTP error). The type and segment
mapping, the download path and the flash driver are in
[cmm-flash-banks.md](cmm-flash-banks.md).

## Halted CPUs and logout frames

### Per-CPU SROM buffer

Each EV7 shares a buffer with the CMM at `DAT_0000B7E0 + cpu * 0x6000`. The
EV7 mailbox ([ev7-state-capture.md](ev7-state-capture.md) section 2) uses
`+0x8` and `+0xc` of the same buffer.

| Offset | Description |
|--------|-------------|
| `+0x12ac` | Logout trigger byte (nonzero: frame available; bit 7: fatal) |
| `+0x12b0` | PALcode logout frame data (up to 0x440 bytes) |
| `+0x12b8` | Frame size |

### `srom_poll` (`0x03FB8980`)

`srom_poll` runs on every tick of the CMM scheduler. For each EV7 on the DUO,
while the partition is in run state 3 or 4, it reads the EV7's HALT line from
an I/O port and checks the logout trigger byte:

| State | Action |
|-------|--------|
| 0 | Idle. Poll the HALT line (`in(port) & 0x10`). If asserted, go to 1. |
| 1 | HALT asserted. Raise the halt interrupt to the CPU, start a timer, go to 2. |
| 2 | Wait for HALT to clear or the timer to expire. If it expires with HALT still set, go to 3. |
| 3 | Log `EV7 %d in hp: %d, sp: %d needs to be reset`. If `ev7_cpu_is_idle()`, call `srom_reset_hp(hp)`. |
| 4 | Entered after `srom_log_logout`. Start a timer; on expiry, take the same path as state 3. |

`srom_reset_hp` (`0x03FBD903`) resets the whole hard partition that holds the
EV7. The MBM then logs `~PCO-I-(pco_01) Resetting partition`.

A reset needs the HALT line to be asserted. A CPU that simply stops making
progress, without a machine check or halt, does not assert it and is not
reset. Nothing else watches the operating system either: the SM opcodes 0x0C01
and up (START OS WATCHDOG, KEEP ALIVE, STOP OS WATCHDOG) appear in the patent
and in the MBM's opcode name table, but no MBM task registers with
`sm_register` for any opcode in 0x0C00 to 0x0CFF.

Example console output, two EV7s in one hard partition:

```
~CMM-E-(srom_poll) DUO 0, cab 0, drw 0, EV7 1 in hp: 0, sp: 0 needs to be reset.
~CMM-E-(srom_poll) DUO 0, cab 0, drw 0, EV7 0 in hp: 0, sp: 0 needs to be reset.
~PCO-I-(pco_01) Resetting partition. HP: Gentoo
```

The two EV7 lines were about 1 minute 43 seconds apart. The reset followed
the second at once.

### `srom_log_logout` (`0x03FBD6C8`)

When the trigger byte is set, `srom_poll` calls `srom_log_logout`. It copies
the frame, up to 0x440 bytes, into an SM message (opcode 0x0B01, type 7,
subtype 4 at message offsets 0x44 and 0x48) with the EV7's cabinet, drawer
and slot, queues it to the MBM with `smlan_enqueue_tx`, and clears the
buffer. The MBM's `errgroup_task` stores the frame in its flash error log, so
frames survive the reset that follows. Reading them back is described in
[ev7-logout-frames.md](ev7-logout-frames.md).

`srom_log_logout` counts frames per CPU; at the fifth it logs
`%s EV7 %d throttle of logout frames started`. The count resets when the CMM
reboots. It still queues the frame after the count passes five, so if frames
are dropped once throttling starts, that happens elsewhere.

Open: the `srom_poll` timer lengths.

## EV7 CSR access

CMM3 (`mbm-decompiler --base-va 0x03fa0000 CMM3_V2_7_x.BIN`) reports many EV7
CSRs, but they reach the code two different ways. Only one is nameable via the
CSR offset and name table (mbm-decompiler's `src/csr.rs`).

### Logout-frame struct fields (NOT CSR offsets)

The bulk of the CSR names (`RBOX_*`, `CBOX_*`, `ZBOX0/1_*`, `PO7_*`, `PO0_*`,
`IO7_UPH`, `HPI_CTL`, `CRD_CTL`, `HEI_CTL`, `MM_STAT`, `EXC_ADDR`, `IER_CM`,
`C_ADDR`, `C_STS`, `C_SYNDROME_*`, `BBOX_*`, etc.) appear only in printf format
strings of the machine-check **logout-frame dumper**. Those values are read from
a logout-frame **struct** received over the SM link, so the field offsets are
struct offsets, not EV7 CSR offsets. They cannot be added to the offset table.

### Direct CSR reads by offset (the nameable class)

The only CSRs CMM3 reads by writing the offset as a 32-bit immediate (into the
`smlan_ev7_read` request, base `0x7ffc0`) are the OCLA dump and two CSRs the
SRM table does not list:

| offset  | register     | basis |
|---------|--------------|-------|
| 0x26020 | OCLA0_CTL    | SRM table; Tru64 start/stop (bit 63 present, bit 62 running) |
| 0x26030 | OCLA0_MISC   | SRM table |
| 0x26120 | OCLA0_DATA   | SRM table; Tru64 reads it 16384 times per trace dump |
| 0x24020 | OCLA1_CTL    | SRM table; same layout as OCLA0_CTL |
| 0x24030 | OCLA1_MISC   | SRM table |
| 0x24120 | OCLA1_DATA   | SRM table |
| 0x24240 | OCLA1_PC_CTL | SRM table |
| 0x28020 | unknown      | not in the SRM table |
| 0x28040 | unknown      | not in the SRM table |

The SRM table is the CSR name table in the SRM console firmware V7.3-11
(`srm_v73-11_csr_tables.tsv`). mbm-decompiler's `src/csr.rs` lists all
of its OCLA registers, including ones CMM3 does not read. Tru64 never
numbers the two analyzers; the OCLA0/OCLA1 names for 0x26000/0x24000 come
from the SRM table. CMM3 itself contains the strings OCLA0_CTL, OCLA0_MISC, OCLA1_CTL,
OCLA1_MISC and OCLA1_PC_CTL, the names of five of the registers it reads.
0x28020 and 0x28040 stay unnamed until a source names them; do not guess.

## RAM variables

The addresses at `0x30000` and above sit in RAM that the startup code never
clears (see [cmm-memory-map.md](cmm-memory-map.md)).

Network:

- `DAT_000026CC`: LCP state (0 closed, 1 req_sent, 2 ack_sent, 3 ack_received,
  4 open)
- `DAT_00008E3E`: PPP link up flag
- `DAT_00002714 - 00002717`: CMM IP address
- `DAT_00008E36 - 00008E39`: MBM IP address
- `DAT_00008E4E`, `DAT_00008E52`: PPP and IP receive frame counts
- `DAT_00008E5E`, `DAT_00008E62`: PPP and IP transmit frame counts
- `DAT_00008E7A`: free queue empty counter

SM LAN:

- `DAT_00008EE8`: outstanding request count (16-bit, at most 10)
- `DAT_00008F80`: outstanding request ID table (10 32-bit entries)

EV7 status:

- `DAT_0000ABF4[0..11]`: per-slot EV7 presence flags
- `DAT_0000AC20`: extra status flag (bit 12 of the presence mask)
- `DAT_00030008`: DUO power status (0 off, nonzero on)
- `DAT_0003000C`: VRM faults already reported (13 bits, one per VRM slot)
- `DAT_00030018[cpu]`: per-CPU RIMM fault mask
- `DAT_00030028[cpu]`: per-EV7 node address (set by `ev7_setup`)
- `DAT_0003002C`: the second EV7's node address
- `DAT_00030040`, `DAT_00030041`: system ID match and mismatch values

Serial:

- `DAT_0000BE8C`, `DAT_0000BE8E`: port 0 and port 1 baud divisors
- `DAT_0000BDF4`, `DAT_0000BDF8`: receive and transmit DMA interrupt counts

TFTP:

- `DAT_00008E80`: state (0 idle, 1 rrq, 2 wrq, 3 data, 4 ack, 5 error)
- `DAT_00008EA6`: block number
- `DAT_00008EAA`: bytes transferred
- `DAT_00008EC6`: retry count

Console session:

- `DAT_0000BDE8`: session active flag
- `DAT_00009406`, `DAT_0000940A`: EV7 number and COM port of the active
  session
- `DAT_00009F18 - 00009F28`: per-port console buffer pointers

Other:

- `DAT_0000BC7C`: system tick counter (units not confirmed)
- `DAT_000093FC`: debug print flag (0 enabled, 1 disabled)
