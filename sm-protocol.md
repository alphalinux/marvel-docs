# AlphaServer GS1280 Server Management (SM) Protocol

## Overview

The **Server Management (SM) protocol** is the UDP protocol the management
microprocessors of a Marvel (EV7) AlphaServer (GS1280, ES80, ES47) use to talk
to each other. The MBM (Backplane Manager, one per drawer) uses it to distribute commands to
the CMMs (one per dual-CPU module) and through them to the EV7 CPUs, and to collect their replies. A host on the
management LAN can speak it too: requests go to the PMUS (Platform Management
Utility Server) on the MBM, which services some opcodes itself and forwards the
rest (see [mbm-pmus.md](mbm-pmus.md)).

This document combines the opcode tables in US patent 6,973,517 B1 (Figures
97 to 110; a searchable transcription is in [US6973517](https://github.com/alphalinux/US6973517)) with reverse engineering of the MBM firmware (V2.7-6 in Ghidra, and V2.7-7 as
disassembled by [mbm-decompiler](https://github.com/alphalinux/mbm-decompiler))
and the CMM firmware (`CMM3_V2_7_5.BIN`). The command line client `smctl` in
the marvel-sm-tools repository implements the layouts given here. Results
labeled "verified live" were checked on an ES47 (two EV7z CPUs, 8 GB) running
MBM firmware V2.7-7 with the mbm-decompiler patches applied. MBM addresses
given here match the V2.7-7 disassembly.

**Key characteristics:**
- **Transport:** UDP over IPv4
- **Port:** 711 (`0x02C7`). The MBM always sends replies to port 711, so a host
  client must bind it.
- **Architecture:** request and response, matched by a message identifier
- **Distribution:** the MBM can send one request to many targets at once
- **Reliability:** timeouts, retries and response tracking at the application
  layer

## Network Architecture

```
host (management LAN)
  | UDP 711
  v
PMUS on the MBM (10.253.0.1)
  |-- MBM node (10.0.0.1)
  |-- CMM (10.0.1.0 in a single-drawer system)
  |     `-- EV7 n (10.0.1.<n+1>), reached through its CMM
  `-- PBM (PCI Backplane Manager), one per PCI I/O drawer
```

The addresses are the ones the firmware assigns on the SM LAN of a
single-drawer system: the second EV7 is 10.0.1.2. `mbm_network_start`
(`0x0013dce8`) computes each 10.0.x.x address with
`phys2addr(type, cabinet, drawer, slot)` from the physical position of the
micro, so they cannot be configured. The MBM acts as the coordinator, sending
one command to several targets and collecting the replies.

## Packet Structure

### Header

Requests and replies share one 16-byte header:

```
Offset  Size  Field       Byte order     Description
------  ----  ----------  -------------  ------------------------------------
0x00    4     src_ip      big-endian     Sender's IPv4 address
0x04    4     dst_ip      big-endian     Target's IPv4 address
0x08    4     identifier  little-endian  Message identifier (see below)
0x0C    2     opcode      little-endian  Command code; bit 15 set in a reply
0x0E    2     result      little-endian  0 in a request; status in a reply
0x10    n     payload                    Opcode-specific
```

**Field details:**

- **src_ip, dst_ip:** network byte order. The MBM fills `src_ip` with
  `get_mbm_addr()` when it builds a request. Each target of a distribution gets
  its own `dst_ip`. In a host request to the PMUS, `dst_ip` selects where a
  forwarded opcode goes (see [mbm-pmus.md](mbm-pmus.md)).
- **identifier:** `sm_AllocDistDesc` initializes it to `0xFEEDFACE`, and
  `sm_send_request` then overwrites it with a message ID that the reply echoes,
  which is how the MBM matches replies to requests (see "Message ID
  Tracking"). Host tools send the constant `0xFEEDFACE`, stored little-endian,
  so the wire bytes are `CE FA ED FE`.
- **opcode:** x86 byte order, like the rest of the application fields (the MBM
  and CMM are x86 VxWorks systems). A reply carries the request's opcode with
  bit 15 set (`0x0801` is answered by `0x8801`).
- **result:** the reply status, `0x0000` for success. See "Opcode Response
  Status Codes".
- **payload:** request parameters or reply data, laid out per opcode. Most
  "request size" figures below include the 16-byte header, so the payload is
  the request size minus 16.

The PMUS drops requests shorter than 20 bytes without a reply, so a request
with no parameters still needs a 4-byte payload of zeros.

## Known Opcodes

The following opcodes are documented from two sources:
- **Patent**: US 6,973,517 B1, Figures 97-110 (complete opcode tables)
- **RE**: Reverse engineering of the MBM V2.7-6 and V2.7-7 firmware (confirmed opcodes and discovered extensions)

### Opcode Organization

Opcodes are organized by functional groups in the high byte:
- **`0x01XX`**: LAN Formation
- **`0x02XX`**: Reliable Messaging (Train Protocol)
- **`0x03XX`**: System Discovery and Topology
- **`0x04XX`**: Partition Control
- **`0x05XX`**: EV7 CPU Setup and Operations
- **`0x06XX`**: Cable Testing and Configuration
- **`0x07XX`**: Virtual Console
- **`0x08XX`**: Firmware Management
- **`0x09XX`**: Environmental Monitoring (and CPU Frequency - firmware extension)
- **`0x0AXX`**: FRU Data (Field Replaceable Unit)
- **`0x0BXX`**: Error Logging
- **`0x0CXX`**: OS Watchdog Timer
- **`0x0DXX`**: Date/Time Management
- **`0x0EXX`**: Miscellaneous (SMV/Knobs)

---

### LAN Formation Group (`0x01XX`)

| Opcode | Name | Description | Source |
|--------|------|-------------|--------|
| `0x0101` | NEW GROUP | Initiate new group formation | Patent (FIG. 97) |
| `0x0102` | ACCEPT GROUP OFFER | Accept group membership offer | Patent (FIG. 97) |
| `0x0103` | REJECT GROUP OFFER | Reject group membership offer | Patent (FIG. 97) |
| `0x0104` | JOIN GROUP | Join existing group | Patent (FIG. 97) |
| `0x0105` | PROBE MICROPROCESSOR | Probe for microprocessor presence | Patent (FIG. 97) |
| `0x0106` | I-AM-ALIVE | Heartbeat/keepalive message | Patent (FIG. 97) |
| `0x0107` | REPORT CONFLICTING ADDRESS | Report IP address conflict | Patent (FIG. 97) |
| `0x0108` | SET MEMBERSHIP CONFIGURATION | Configure group membership | Patent (FIG. 97) |

**Notes:**
- Used for UDP port 710 group messaging
- Implements distributed membership protocol
- Not directly observed in CLI functions (handled at lower protocol layer)

---

### Reliable Message Group (`0x02XX`)

| Opcode | Name | Description | Source |
|--------|------|-------------|--------|
| `0x0201` | FULL TRAIN MESSAGE | Train message with payload | Patent (FIG. 98) |
| `0x0202` | EMPTY TRAIN MESSAGE | Empty train for token passing | Patent (FIG. 98) |

**Notes:**
- Implements "train protocol" for guaranteed ordered delivery
- Messages circulate around ring of group members
- Empty train = available for next command
- Full train = contains command/update packet

---

### System Discovery Group (`0x03XX`)

| Opcode | Name | Description | Function | Source |
|--------|------|-------------|----------|--------|
| `0x0310` | GET CMM STATE | Get CMM state and configuration | `cli_getCmmState` (`0x0016d8e0`) | Patent (FIG. 99), RE ✓ |
| `0x0311` | **Get CPU Info** | **Get CPU information** | **`cli_getCpuInfo` (`0x00177640`)** | **RE (extension)** |
| `0x0321` | GET MBM CONFIGURATION | Get MBM configuration data | `cli_getMbmConfig` (`0x0016d960`) | Patent (FIG. 99), RE ✓ |
| `0x0322` | GET PBM CONFIGURATION | Get PBM configuration data | `cli_getPbmConfig` (`0x0016daa0`) | Patent (FIG. 99), RE ✓ |
| `0x0323` | GET PARTITION DATABASE | Get partition database | `cli_getPartDB` (`0x0016dba0`) | Patent (FIG. 99), RE ✓ |
| `0x0324` | DISTRIBUTE PARTITION DATABASE | Distribute partition DB to members | - | Patent (FIG. 99) |
| `0x0325` | **Save All Partition DB** | **Save all partition databases** | **`cli_saveAllPartDB` (`0x0016ebe0`)** | **RE (extension)** |
| `0x0326` | **Record Database Clear** | **Clear record database** | **`recDBClear`** | **RE (extension)** |
| `0x0330` | GET SYSTEM TOPOLOGY | Get list of all system components | `cli_getSystemTopology` (`0x0016d700`) | Patent (FIG. 99), RE ✓ |
| `0x0331` | STORE PCI SLOT INFO | Store PCI slot configuration | - | Patent (FIG. 99) |
| `0x0332` | GET PCI SLOT INFO | Get PCI slot configuration | - | Patent (FIG. 99) |
| `0x0333` | GET OWN PARTITION NUMBER | Get this processor's partition number | - | Patent (FIG. 99) |
| `0x0334` | **Set Membership** | **Set membership configuration** | **`sd_SetMembership` (`0x001a8734`)** | **RE (extension)** |
| `0x0335` | **Get PMUS Address** | **Get PMUS (Platform Management Utility Server) address** | **`getPmusAddress` (`0x00129dcc`)** | **RE (extension)** |
| `0x0336` | **Time Sync** | **Synchronize time across members** | **`sd_TimeSync` (`0x001a80d4`)** | **RE (extension)** |

**GetSystemTopology (`0x0330`):**
- Request size: 20 bytes (`0x14`)
- Response size: 32 bytes (`0x20`) per component
- Iterates until opcode `0x3003` (end of list) received
- May return `0x3002` (discovery change) requiring restart
- **Confirmed**: Patent and RE match

**GetCmmState (`0x0310`):**
- Request size: 16 bytes (`0x10`)
- Response size: 68 bytes (`0x44`)
- Returns CMM state structure (52 bytes = `0x34`)
- **Confirmed**: Patent and RE match

**GetCpuInfo (`0x0311`):**
- Request size: 16 bytes (`0x10`)
- Response size: 24 bytes (`0x18`)
- Returns two 32-bit CPU info fields

**GetMbmConfig (`0x0321`):**
- Request size: 16 bytes (`0x10`)
- Response size: 232 bytes (`0xe8`)
- Returns 4 × 52-byte MBM config structures plus status fields

**GetPbmConfig (`0x0322`):**
- Request size: 16 bytes (`0x10`)
- Response size: 24 bytes (`0x18`)
- Returns 4 bytes of PBM status (power, type, IOR count, etc.)

**GetPartDB (`0x0323`):**
- Request size: 16 bytes (`0x10`)
- Response size: up to 12000 bytes (variable)
- Returns full partition database

**SaveAllPartDB (`0x0325`):**
- Request size: 16 bytes (`0x10`)
- Response size: 16 bytes (`0x10`)

**SetMembership (`0x0334`):**
- Broadcast only via `sm_sendto` (no response)
- Packet size: variable (`0x18` + max(1, count) × 4 bytes)
- Sent to 255.255.255.10 (limited broadcast)

**GetPmusAddress (`0x0335`):**
- Request size: 16 bytes (`0x10`)
- Response size: 20 bytes (`0x14`)
- Returns 4-byte PMUS IP address

**TimeSync (`0x0336`):**
- Broadcast only via `sm_sendto` (no response)
- Packet size: 24 bytes (`0x18`)
- Sent to 255.255.255.10 (limited broadcast)
- Contains 6-byte time value (sec, min, hour, day, month, year)

---

### Partition Control Group (`0x04XX`)

| Opcode | Name | Description | Function | Source |
|--------|------|-------------|----------|--------|
| `0x0401` | CREATE PARTITION | Create new partition | `cli_createPart` (`0x0016f4b0`) | Patent (FIG. 100), RE ✓ |
| `0x0402` | SET PARTITION ATTRIBUTES | Set partition attributes | `cli_setPartAttrib` (`0x0016f590`) | Patent (FIG. 100), RE ✓ |
| `0x0403` | MOVE EV7S TO PARTITION | Move EV7s to partition | `cli_moveEV7sToPart` (`0x0016edf0`) | Patent (FIG. 100), RE ✓ |
| `0x0404` | REMOVE EV7S FROM PARTITION | Remove EV7s from partition | - | Patent (FIG. 100) |
| `0x0405` | SAVE PARTITION ASSIGNMENT | Save partition assignment | `cli_savePart` (`0x0016f7c0`) | Patent (FIG. 100), RE ✓ |
| `0x0406` | START PARTITION | Start partition | - | Patent (FIG. 100) |
| `0x0407` | RESET PARTITION | Reset partition | `cli_resetPart` (`0x0016fa90`) | Patent (FIG. 100), RE ✓ |
| `0x0408` | POWER ON PARTITION | Power on partition | `cli_powerOnPart` (`0x0016fd10`) | Patent (FIG. 100), RE ✓ |
| `0x0409` | POWER OFF PARTITION | Power off partition | `cli_powerOffPart` (`0x0016feb0`) | Patent (FIG. 100), RE ✓ |
| `0x040A` | HALT PARTITION | Halt partition | `cli_haltSp` (`0x0016f880`) | Patent (FIG. 100), RE ✓ |
| `0x040B` | ADD EV7S TO RUNNING PARTITION | Hot-add EV7s to running partition | - | Patent (FIG. 100) |
| `0x040C` | DELETE EV7S FROM RUNNING PARTITION | Hot-remove EV7s from partition | - | Patent (FIG. 100) |
| `0x040D` | SWITCH PRIMARY EV7 | Switch primary EV7 processor | - | Patent (FIG. 100) |
| `0x040E` | DESTROY PARTITION | Destroy partition | `cli_destroyPart` (`0x0016f640`) | Patent (FIG. 100), RE ✓ |
| `0x040F` | CONTINUE PARTITION | Continue halted partition | - | Patent (FIG. 100) |
| `0x0410` | COMPUTE ROUTING | Compute routing tables / test partition | `cli_testPart` (`0x00170480`) | Patent (FIG. 100), RE ✓ |
| `0x0411` | CONFIGURE RBOX/CBOX | Configure RBOX/CBOX | `ev7_setup` (CMM, `0x03fbab7e`) | Patent (FIG. 100), CMM RE ✓ |
| `0x0412` | SET PARTITION STATE | Set partition state | - | Patent (FIG. 100) |
| `0x0413` | GET STATE OF OCP SWITCHES | Get operator control panel switches | - | Patent (FIG. 100) |
| `0x0414` | OCP SWITCH ASSIGNMENT | Assign OCP switches to partition | - | Patent (FIG. 100) |
| `0x0415` | POWER ON/OFF | Power on/off hardware component | `cli_powerComp` (`0x00170660`) | Patent (FIG. 100), RE ✓ |
| `0x0416` | SYSTEM EVENT | System event notification | `err_send_sysEvent` (`0x0011d238`) | Patent (FIG. 100), RE ✓ |
| `0x0417` | ASSIGN SUB PARTITIONS TO COMMUNITY¹ | Assign subpartitions to community | - | Patent (FIG. 100) |
| `0x0418` | GET HARD PARTITION MEMORY ASSIGNMENTS | Get HP memory assignments | `cli_getHpMem` (`0x0016f1e0`) | Patent (FIG. 100), RE ✓ |
| `0x0419` | ASSIGN MEMORY BLOCK TO SUB PARTITION | Assign memory to subpartition | `cli_assignMemToSubPart` (`0x0016f050`) | Patent (FIG. 100), RE ✓ |
| `0x041A` | ASSIGN IO7 TO SUB PARTITION | Assign I/O to subpartition | `cli_assignIo7ToSubPart` (`0x0016ef40`) | Patent (FIG. 100), RE ✓ |
| `0x041B` | STORE ENVIRONMENT VARIABLES | Store environment variables | - | Patent (FIG. 100) |
| `0x041C` | GET ENVIRONMENT VARIABLES | Get environment variables | `recGetNodeEnv` (`0x001bbea8`) | Patent (FIG. 100), RE ✓ |
| `0x041D` | **Get Partition Number** | **Get partition number by name** | **`cli_getPartNum` (`0x0016ecf0`)** | **RE (extension)** |
| `0x0420` | **Abort Partition** | **Abort partition operation** | **`cli_abortPartition` (`0x0016ec50`)** | **RE (extension)** |
| `0x0421` | **Check System ID** | **Check if node address matches this CMM's DUO** | **`smlan_handler_check_system_id` (CMM, `0x03fa803b`)** | **CMM RE (extension)** |

**¹Note:** Patent states "COMMUNITIES ARE TO BE IMPLEMENTED AT A LATER PHASE OF DEVELOPMENT"

**Notes:**
- The partition control functions were identified in the MBM firmware; the
  opcode names come from the patent
- Functions like `pco_PowerOn_Partition_pkt` build their packets internally

**Host reachability:** the MBM's `pmuscmdtbl` registers only `0x0401`-`0x040A`,
`0x040E`, `0x0410`, `0x0415`, `0x0416`, `0x0418`-`0x041A`, `0x041D` and
`0x0420`. A host-sent request for any other 0x04XX opcode (`0x040B`-`0x040D`,
`0x040F`, `0x0411`-`0x0414`, `0x0417`, `0x041B`, `0x041C`, `0x0421`) returns
status `0x0005` (verified live for `0x0413`). `0x0411` and `0x0421` are
CMM-side handlers that only the MBM sends.

In `smctl`, `part reset|poweron|poweroff|halt|test|abort` covers `0x0407`-`0x040A`,
`0x0410` and `0x0420`; `sysevent` covers `0x0416`; and the other `part`
actions (`hpmem`, `partnum`, `create`, `setattr`, `move`, `remove`, `save`,
`start`, `destroy`, `power`, `assignmem`, `assignio7`, `raw`) cover the rest of
the reachable set. Only `0x041D` and `0x0418` are verified live. The layouts
for the state-changing requests below come from the patent and the request
sizes in the firmware, and `0x0404` and `0x0406` have no documented layout
(`smctl` guesses).

**Verified live:** `0x041D` with `Default_HP`/`Default_SP` returns a 4-byte
payload `00 00 00 00` (hp number, sp number, then two bytes). `0x0418` with hp
0, sp 0 returns 92 bytes of memory chunk assignments; `smctl part hpmem`
hex-dumps them, and the record format is not decoded yet.

**CreatePartition (`0x0401`):**
- Request size: 44 bytes (`0x2c`)
- Response size: 20 bytes (`0x14`)
- Payload: hp (1B), sp (1B), name (20B), max_sps (1B), flags (2B)

**SetPartitionAttributes (`0x0402`):**
- Request size: 24 bytes (`0x18`)
- Response size: 16 bytes (`0x10`)
- Payload: hp (1B), sp (1B), attributes (2B)

**MoveEV7sToPart (`0x0403`):**
- Request size: variable (22 + count × 2 bytes)
- Response size: 16 bytes (`0x10`)
- Payload: hp (1B), sp (1B), count (1B), then pairs of (cabinet, drawer) per CPU

**SavePartitionAssignment (`0x0405`):**
- Request size: 20 bytes (`0x14`)
- Response size: 16 bytes (`0x10`)
- Payload: hp (1B)

**ResetPartition (`0x0407`):**
- Request size: 20 bytes (`0x14`)
- Response size: 16 bytes (`0x10`)
- Payload: hp (1B), sp (1B), flags (1B)
- Uses extended timeout (long-running operation)

**PowerOnPartition (`0x0408`):**
- Request size: 20 bytes (`0x14`)
- Response size: 16 bytes (`0x10`)
- Payload: hp (1B), sp (1B), flags (1B)
- Uses extended timeout (long-running operation)

**PowerOffPartition (`0x0409`):**
- Request size: 20 bytes (`0x14`)
- Response size: 16 bytes (`0x10`)
- Payload: hp (1B), sp (1B)

**HaltPartition (`0x040A`):**
- Request size: 20 bytes (`0x14`)
- Response size: 16 bytes (`0x10`)
- Payload: hp (1B), sp (1B), halt_state (1B)

**DestroyPartition (`0x040E`):**
- Request size: 20 bytes (`0x14`)
- Response size: 16 bytes (`0x10`)
- Payload: hp (1B), sp (1B)

**ComputeRouting / TestPartition (`0x0410`):**
- Request size: 36 bytes (`0x24`)
- Response size: 2068 bytes (`0x814`)
- Payload: hp (1B), sp (1B), test_id (1B), 4 × 32-bit test parameters

**ConfigureRboxCbox (`0x0411`):** *(CMM handler: `ev7_setup`, `0x03fbab7e`)*
- Request: variable length; key payload fields (relative to SM packet start):
  - `+0x10` (1B): cpu_num, the EV7 index (0-11)
  - `+0x14` (1B): delta_time[0]
  - `+0x15` (1B): delta_time[1]
  - `+0x16` (1B): SCID (system component ID)
  - `+0x17` (1B): clock config flag
  - `+0x18` (4B): EV7 attributes bitmask
  - `+0x1c`-`+0x54` (15 × 4B): fixed RBOX/CBOX routing parameters
  - `+0x58` (2B): RBOX routing entry count
  - `+0x5a` (2B): CBOX routing entry count
  - `+0x5c` (variable): routing table, `(rbox_count + cbox_count)` × 4B entries
- Response: acknowledgement including cpu_num byte
- CMM also derives the EV7's physical coordinates and IP address from the CMM's
  own IP (`DAT_00002714`) and stores them; immediately follows with a
  `srom_get_delta_time` request back to the EV7

**PowerOnOff (`0x0415`):**
- Request size: 20 bytes (`0x14`)
- Response size: 16 bytes (`0x10`)
- Payload: component (1B), state (1B)

**SystemEvent (`0x0416`):**
- Request size: 40 bytes (`0x28`)
- Response size: 16 bytes (`0x10`)
- Contains event type, severity, and error data fields
- Can be sent to a single SP or distributed to all running partitions

**GetHardPartitionMemoryAssignments (`0x0418`):**
- Request size: 20 bytes (`0x14`)
- Response size: up to 12000 bytes (variable)
- Payload: hp (1B), sp (1B)
- Returns memory chunk assignments for each SP and community

**AssignMemoryToSubPartition (`0x0419`):**
- Request size: 28 bytes (`0x1c`)
- Response size: 16 bytes (`0x10`)
- Payload: hp (1B), sp (1B), mem_sp (1B), 2 × 32-bit memory address fields

**AssignIO7ToSubPartition (`0x041A`):**
- Request size: 24 bytes (`0x18`)
- Response size: 24 bytes (`0x18`)
- Payload: hp (1B), sp (1B), io7_slot (1B), cabinet (1B), drawer (1B)

**GetEnvironmentVariables (`0x041C`):**
- Request size: 20 bytes (`0x14`)
- Response size: up to 12000 bytes (variable, 2048 bytes of env data used)
- Payload: hp (1B), sp (1B)

**GetPartitionNumber (`0x041D`):**
- Request size: 56 bytes (`0x38`)
- Response size: 20 bytes (`0x14`)
- Payload: hp_name (20B), sp_name (20B), two NUL-terminated name strings
- Returns hp number (1B) and sp number (1B)

**AbortPartition (`0x0420`):**
- Request size: 20 bytes (`0x14`)
- Response size: 16 bytes (`0x10`)
- Payload: hp (1B), sp (1B)

**CheckSystemID (`0x0421`):** *(CMM extension, sent by the MBM to the CMM)*
- CMM handler: `smlan_handler_check_system_id` (`0x03fa803b`)
- Payload: node address to verify (4B, network byte order, at SM packet offset +`0x04`)
- Response: a single byte, `DAT_00030040` if the node address matches this CMM's
  DUO (`DAT_00030028`), `DAT_00030041` if it does not
- Purpose: MBM confirms it is communicating with the intended DUO/partition

---

### EV7 Setup Group (`0x05XX`)

| Opcode | Name | Description | Function | Source |
|--------|------|-------------|----------|--------|
| `0x0501` | EV7 RESET ON/OFF | Turn EV7 reset on or off | `cli_resetCpu` (`0x00170830`) | Patent (FIG. 101), RE ✓ |
| `0x0502` | EV7 PULSED RESET | Pulsed reset of EV7 | `cli_pulsedResetCpu` (`0x001707b0`) | Patent (FIG. 101), RE ✓ |
| `0x0503` | EV7 HALT ON/OFF | Halt EV7 and set the JTAG scan-clock enable (bit 0x8 of I/O port 0x508/0x50a); prerequisite for a `0x050A` scan dump | `cli_haltCpu` (`0x00170710`); CMM `smlan_handler_ev7_scan_mode` (`0x03fb518e`) → `set_cpu_scan_enable` (`0x03fb3e85`) | RE ✓; **the stock PMUS rejects it** (`~SRV-E-(pmus) command 503 is invalid`); mbm-decompiler patch 0004 adds a forward row |
| `0x0504` | EV7 QUIESCE | Quiesce EV7 for maintenance | - | Patent (FIG. 101) |
| `0x0505` | EV7 RBOX/CBOX CONFIG. | Configure RBOX/CBOX | - | Patent (FIG. 101) |
| `0x0506` | REQUEST EV7 START TEST | Request EV7 start diagnostics | `cli_cpuTest` (`0x001708e0`) | Patent (FIG. 101), RE ✓ |
| `0x0507` | LOAD IMAGE (patent) | **Not implemented** in the CMM `smlan_ev7` dispatcher; it falls through to "can't decode command". The actual load handler is `0x0508`. | - | Patent (FIG. 101); CMM RE: unhandled |
| `0x0508` | LOAD IMAGE | **Load (and run) an image into EV7 memory.** body+0x14 sub-cmd: `0x03` = load 0x10000B from CMM addr `0x3f70000` → EV7 `0x8000`; `0x04` = `ev7_load_from_flash_or_tftp(cpu,…,"srmfw")` → load SRM, flash-if-valid else TFTP, then **jump to it (run)**. (Patent calls this slot "LOAD & RUN SRM".) | CMM `smlan_handler_ev7_load` (`0x03fbcd19`) → `ev7_load_from_flash_or_tftp` (`0x03fb94f0`) / `ev7_tftp_stream_load` (`0x03fb98c4`) / `smlan_load_image` (`0x03fbd2c2`) | CMM RE ✓ |
| `0x0509` | Dump OCLA | Dump EV7 OCLA trace buffer → TFTP | CMM `smlan_ev7` case → `srom_ocladump`; CLI `cli_dumpEv7` (`0x00175600`) | CMM RE ✓ |
| `0x050A` | Scan Dump | JTAG scan dump of EV7 latch state → TFTP (works on a halted CPU; needs `0x0503` scan-enable first) | CMM `ev7_scandump` (`0x03fb43ae`) → `cpu_scan_dump_block` (`0x03fb3efd`) | CMM RE ✓; not in the stock PMUS table, patch 0004 adds a forward row |
| `0x050B` | **EV7 POST Status** | **Report EV7 POST results: ZBOX and RIMM failures** | **`ev7_additional_status` (CMM, `0x03fb51f8`)** | **CMM RE (extension)**; not in the stock PMUS table, patch 0006 adds a forward row |

**EV7Reset (`0x0501`) and EV7PulsedReset (`0x0502`):**
- Request size: 24 bytes (`0x18`)
- Response size: 20 bytes (`0x14`)
- The CMM handler `smlan_handler_ev7_reset` (`0x03fb5067`) reads the CPU
  number at payload byte 0. For `0x0501`, payload byte 4 must be 0 or 1
  (deassert or assert reset; otherwise status `0x5001`) and payload byte 5
  must be 0 or 1 (otherwise `0x5002`) and selects the reset mode. For `0x0502`
  payload byte 4 alone picks the mode.
- It calls `ev7_reset(cpu, mode, flag)` and replies `0x5003` when that fails,
  which it does (printing "Can't reset EV7 with power off.") when the EV7 is
  not powered.
- The patent lists cabinet and drawer coordinates as the payload; that matches
  how the MBM addresses the CMM, not what the CMM handler reads.

**EV7Halt / scan-mode (`0x0503`):**
- Request size: 24 bytes (`0x18`)
- Response size: 20 bytes (`0x14`)
- CMM handler `smlan_handler_ev7_scan_mode` reads: EV7 num @ body+0x10, mode @ body+0x14 (1 = enable/halt-scan, 0 = disable+un-halt). Enable sets bit 0x8 of I/O port 0x508 (cpu0) / 0x50a (cpu1) = the JTAG scan clock.
- **Required before a `0x050A` scan dump** (otherwise the scan engine produces a 0-byte file).
- **The stock MBM does not forward this opcode** (the PMUS command table has no `0x0503` row, so the console logs `command 503 is invalid`). mbm-decompiler patch 0004 adds the row.

**RequestEV7StartTest (`0x0506`):**
- Request size: 36 bytes (`0x24`)
- Response size: 124 bytes (`0x7c`)
- Payload: test_id (1B), 4 × 32-bit test parameters

**LoadImage (`0x0508`):** *(load, and run, an image in EV7 memory; the load-without-flash path)*
- CMM handler `smlan_handler_ev7_load` (`0x03fbcd19`); sub-command at body+0x14:
  - `0x03`: `smlan_load_image(cpu, CMM src=0x3f70000, EV7 dst=0x8000, start=0x8000, size=0x10000, wait)`: loads 64 KB from a fixed CMM buffer to the EV7 and jumps to it (a small loader, not the full SRM). Stage the image at CMM `0x3f70000` first (for example with a `0x0E06` write).
  - `0x04`: `ev7_load_from_flash_or_tftp(cpu, …, "srmfw")`: loads the full SRM (about 0x30000 bytes) and **runs it** ("Load image complete -- jumping to …"). Uses **flash** (`0x3e00000`) if the APU image validates, **else falls back to TFTP** of file `srmfw` via `ev7_tftp_stream_load` (`0x03fb98c4`).
- `ev7_tftp_stream_load` (forced TFTP load+run) is also reachable directly from the CMM console `load` command (`cmm_cli`).
- **Use:** run a *modified* SRM/PALcode over the network without flashing (no brick risk: flash is untouched, and a reset recovers). To force the TFTP path over SM, either invalidate the flash SRM image, or stage the image in CMM memory and use sub-command 0x03.
- Not exercised live; the `0x0508` description is from the CMM disassembly only.

**Dump OCLA / Scan Dump (`0x0509` / `0x050A`):**
- Request size: 156 bytes (`0x9C`); response size: 20 bytes (`0x14`).
- CMM `smlan_ev7` payload: EV7 num @ body+0x44, block count @ +0x48 (s16), TFTP host IP @ +0x4c (byte-swapped), base filename @ +0x50.
- `0x0509` → `srom_ocladump` (on-chip logic-analyzer trace). `0x050A` → `ev7_scandump` (`0x03fb43ae`): JTAG scan of EV7 latch state, default 4 blocks × 4096 octets, TFTP'd as `<name>NNN.sd`. Works on a halted CPU but needs `0x0503` scan-enable first.
- Not in the patent tables (firmware extension). The stock PMUS table has no `0x0509` row either.

**EV7PostStatus (`0x050B`):** *(CMM extension; a report sent to the CMM after EV7 POST)*
- CMM handler: `ev7_additional_status` (`0x03fb51f8`), called from the CMM's
  main SM dispatcher
- Direction: a report into the CMM, inferred to come from the EV7 after its
  power-on self test. It is not a query.
- Payload (at SM packet offsets):
  - `+0x10` (1B): cpu_num, the reporting EV7
  - `+0x14` (4B): ZboxMask, bitmask of failed ZBOXes (2 ZBOXes per EV7)
  - `+0x18` (4B): RimmFail, bitmask of individual failed RIMMs
- Effect: for each bit set in ZboxMask the handler ORs it into
  `(&DAT_00030018)[cpu_num]`, and for each bit set in RimmFail it clears the
  matching RIMM entry in the memory map (around `0x4040c`). Partition setup
  reads both later.
- Response: status 0 and no data. **The handler returns nothing it has
  stored**, so a host request with a zero body (what `smctl query post`
  sends) changes nothing and gets only an empty acknowledgement. No SM opcode
  was found that reads the recorded POST failures back.

---

### Cable Test Group (`0x06XX`)

| Opcode | Name | Description | Function | Source |
|--------|------|-------------|----------|--------|
| `0x0601` | SET CABLE TEST SIGNAL STATE | Set cable test signal state | - | Patent (FIG. 102) |
| `0x0602` | GET CABLE TEST SIGNAL STATE | Get cable test signal state | - | Patent (FIG. 102) |
| `0x0603` | SEND CABLE ID | Send cable identification | - | Patent (FIG. 102) |
| `0x0604` | RECEIVE CABLE ID | Receive cable identification | - | Patent (FIG. 102) |
| `0x0605` | GET MBM IP CABLING | Get MBM IP cable configuration | - | Patent (FIG. 102) |
| `0x0606` | GET PBM IO CABLING | Get PBM I/O cable configuration | - | Patent (FIG. 102) |
| `0x0607` | GET CABLING CONFIGURATION | Get complete cable configuration | `cli_getCableConfig` (`0x00172900`) | Patent (FIG. 102), RE ✓ |
| `0x0608` | RECONFIGURE CABLING | Reconfigure cabling | `cli_reconfigCabling` (`0x00172850`) | Patent (FIG. 102), RE ✓ |
| `0x0609` | **Show Grid** | **Display powerup grid for partition(s)** | **`cli_showGrid` (`0x00177760`)** | **RE (extension)** |

**GetCableConfig (`0x0607`):**
- Request size: 16 bytes (`0x10`)
- Response size: Up to 12000 bytes (variable)
- Returns list of IP cables and I/O cables
- Each IP cable entry: 26 bytes (`0x1A`)
- Each I/O cable entry: 18 bytes (`0x12`)
- **Confirmed**: Patent and RE match

**ReconfigCabling (`0x0608`):**
- Request size: 16 bytes (`0x10`)
- Response size: 16 bytes (`0x10`)

---

### Virtual Console Group (`0x07XX`)

| Opcode | Name | Description | Function | Source |
|--------|------|-------------|----------|--------|
| `0x0701` | GET TELNET IP ADDRESS/PORT | Get the virtual console's IP address and port | PMUS `pmus_get_telnet_port` | Patent (FIG. 103), verified live |
| `0x0702` | PUT CHARS FROM KEYBOARD TO VIRTUAL CONS | Send keyboard chars to console | CMM `eu_putchar_in` | Patent (FIG. 103), CMM RE ✓ |
| `0x0703` | Create Telnet | Request a console port (never serviced; see below) | `cli_createTelnet` (`0x00172bc0`, no callers) | RE (extension) |

**GetTelnetAddress (`0x0701`):** *(verified live)*
- Payload: hp (1B), sp (1B), padded to 4 bytes
- The PMUS answers it itself (it has its own `pmuscmdtbl` handler).
- Reply payload: the console host as four big-endian IP bytes, then the port
  as a little-endian u16. `0a fd 00 01 43 01 00 00` is 10.253.0.1 port 323.
- `smctl vcons port` and `smctl vcons attach` use it.

**Port assignment:**
- The MBM assigns the port when the sub-partition is created:
  `pco_Create_Partition` and `pco_Create_Partition_pkt` call
  `assign_telnet_port` (`0x001ca444`), which takes the first unused port from
  323 up and stores it in the partition attributes.
- `get_telnet_port` (`0x001ca694`) only reads it back (`prtGetSPAttr`) and
  checks it against `0x243`.
- Valid range: 323-579 (`0x143`-`0x243`). The patent specifies UDP ports
  323-335 for virtual console traffic; the firmware allows up to 579, so at
  most 256 simultaneous consoles.

**CreateTelnet (`0x0703`) is dead code.** `cli_createTelnet` builds a 20-byte
request (hp, sp and a flags byte in the payload) but nothing in the MBM image
calls it, `pmuscmdtbl` has no `0x0703` row (a host request gets status
`0x0005`), and the CMM has no handler for it. Asking `0x0701` for the port is
the whole job; `smctl vcons create` is an alias for `vcons port`.

---

### Firmware Load and Upgrade Group (`0x08XX`)

| Opcode | Name | Description | Function | Source |
|--------|------|-------------|----------|--------|
| `0x0801` | GET FIRMWARE VERSION | Get firmware version string | `cli_getFwVersion` (`0x00171b60`) | Patent (FIG. 104), RE ✓ |
| `0x0802` | UPGRADE FIRMWARE | Upgrade firmware | `cli_upgradeFw` (`0x00171cd0`) | Patent (FIG. 104), RE ✓ |
| `0x0803` | LOAD TEST VERSION | Load test firmware version | `cli_loadTestVersion` (`0x00172540`) | Patent (FIG. 104), RE ✓ |
| `0x0804` | DISABLE TEST VERSION | Disable test firmware version | `cli_disableTestVersion` (`0x00172600`) | Patent (FIG. 104), RE ✓ |

**GetFwVersion (`0x0801`):**
- Request size: 20 bytes (`0x14`)
- Response size: 36 bytes (`0x24`)
- Includes cabinet and drawer coordinates
- Returns version string or error code (`0x8003` = checksum failure, `0x8004` = wrong arguments)
- **Confirmed**: Patent and RE match

**UpgradeFirmware (`0x0802`):**
- Request size: 152 bytes (`0x98`)
- Response size: 16 bytes (`0x10`)
- Payload: cabinet (1B), flags (1B), source_ip (4B), 128-byte firmware path string

**LoadTestVersion (`0x0803`):**
- Request size: 152 bytes (`0x98`)
- Response size: 16 bytes (`0x10`)
- Payload: cabinet (1B), flags (1B), source_ip (4B), 128-byte firmware path string

**DisableTestVersion (`0x0804`):**
- Request size: 20 bytes (`0x14`)
- Response size: 16 bytes (`0x10`)
- Payload: cabinet (1B)

Neither `cli_loadTestVersion` nor `cli_disableTestVersion` has a caller in
the MBM image. mbm-decompiler patches 0005 and 0004 reuse their `pmuscmdtbl`
rows for `0x0E06` and `0x050A`, so on a patched MBM a host-sent `0x0803` or
`0x0804` gets status `0x0005`.

---

### Environmental Retrieval Group (`0x09XX`)

| Opcode | Name | Description | Function | Source |
|--------|------|-------------|----------|--------|
| `0x0901` | GET VOLTAGE READINGS | Get voltage sensors readings | `cli_getVoltage` (`0x00170e00`) | Patent (FIG. 105), RE ✓ |
| `0x0902` | GET TEMPERATURE READINGS | Get temperature sensors readings | `cli_getTemperature` (`0x00170fc0`) | Patent (FIG. 105), RE ✓ |
| `0x0903` | GET FAN RPM READINGS | Get fan RPM readings | `cli_getFanRpm` (`0x00171180`) | Patent (FIG. 105), RE ✓ |
| `0x0904` | SET FAN RPM SPEED | Set fan speed | - | Patent (FIG. 105) |
| `0x0905` | SET OCP DISPLAY DATA | Set operator control panel display | - | Patent (FIG. 105) |
| `0x0906` | SET ATTENTION INDICATOR | Set attention LED state | `cli_setAttnLed` (`0x001716f0`) | Patent (FIG. 105), RE ✓ |
| `0x0907` | GET SWITCH STATE | Get switch state | `cli_getSwitchState` (`0x00171680`) | Patent (FIG. 105), RE ✓ |
| `0x0908` | GET POWER SUPPLY STATE | Get power supply state | `cli_getPsState` (`0x00171340`) | Patent (FIG. 105), RE ✓ |
| `0x0909` | **Get Attention LED** | **Get attention LED state** | **`cli_getAttnLed` (`0x00171780`)** | **RE (extension)** |
| `0x090A` | **Set Frequency** | **Set EV7 CPU frequency and clock ratios** | **`cli_setFreq` (`0x00172d40`)** | **RE (extension)** |
| `0x090B` | **Set Volts** | **Set CPU/IO, Term, RIMM, and EV7 Core voltages** | **`cli_setVolts` (`0x00172fc0`)** | **RE (extension)** |
| `0x090C` | **Get Frequency** | **Get configured (next power-on) frequency** | **`cli_getFreqCommon` (`0x001739a0`)** | **RE (extension)** |
| `0x090D` | **Get Intrusion** | **Get chassis intrusion state** | **`envgrp_getIntrusion` (inferred)** | **RE (extension)** |
| `0x090E` | **Get PS Tray** | **Get power supply tray information** | **`cli_getPsTray` (`0x00171500`)** | **RE (extension)** |
| `0x090F` | **Get VRM Status** | **Get Voltage Regulator Module status** | **CMM `smlan_handler_get_ev7_status` (`0x03fb5411`); MBM `cli_getVRMStatus` (`0x001776c0`) serves only the MBM CLI** | **RE (extension)**, verified live |
| `0x0910` | **Get Current Frequency** | **Get currently active frequency** | **`cli_getFreqCommon` (`0x001739a0`)** | **RE (extension)** |

**GetVoltageReadings (`0x0901`):**
- Request size: 16 bytes (`0x10`)
- Response size: up to 12000 bytes (variable)
- Each voltage entry: 28 bytes (`0x1c`): coordinates, voltage value, thresholds

**GetTemperatureReadings (`0x0902`):**
- Request size: 16 bytes (`0x10`)
- Response size: up to 12000 bytes (variable)
- Each temperature entry: 16 bytes (`0x10`), 4 × 32-bit fields

**GetFanRpmReadings (`0x0903`):**
- Request size: 16 bytes (`0x10`)
- Response size: up to 12000 bytes (variable)
- Each fan entry: 16 bytes (`0x10`), 4 × 32-bit fields

**SetAttentionIndicator (`0x0906`):**
- Request size: 20 bytes (`0x14`)
- Response size: 16 bytes (`0x10`)
- Payload: cabinet (1B), drawer (1B), led_state (1B), flags (1B)

**GetSwitchState (`0x0907`):**
- Request size: 16 bytes (`0x10`)
- Response size: 20 bytes (`0x14`)
- Returns switch state byte

**GetPowerSupplyState (`0x0908`):**
- Request size: 16 bytes (`0x10`)
- Response size: up to 12000 bytes (variable)
- Each PS entry: 16 bytes (`0x10`), 4 × 32-bit fields

**GetAttentionLED (`0x0909`):**
- Request size: 20 bytes (`0x14`)
- Response size: 20 bytes (`0x14`)
- Payload: cabinet (1B), drawer (1B), flags (1B)
- Returns LED state byte

**SetFrequency (`0x090A`):**
- Request size: 24 bytes (`0x18`)
- Response size: 16 bytes (`0x10`)
- Payload: opcode (2B) + freq_mhz (2B) + ip_ratio×10 (2B) + io_ratio×10 (2B) + zbox_ratio×10 (2B)
- Distributed to all EV7 CPUs via `sm_AllocDistDesc`

**SetVolts (`0x090B`):**
- Request size: 32 bytes (`0x20`)
- Response size: 16 bytes (`0x10`)
- Payload: cpu_io_voltage (4B), term_voltage (4B), rimm_voltage (4B), ev79_core_voltage (4B)
- Distributed to all EV7 CPUs via `sm_AllocDistDesc`

**GetFrequency (`0x090C`) / GetCurrentFrequency (`0x0910`):**
- Request size: 16 bytes (`0x10`)
- Response size: 24 bytes (`0x18`)
- Returns: freq_mhz (2B), ip_divisor (2B), io_divisor (2B), zbox_divisor (2B)
- Distributed to all EV7 CPUs via `sm_AllocDistDesc`
- `0x090C` = configured (next boot), `0x0910` = currently active

**GetPSTray (`0x090E`):**
- Request size: 16 bytes (`0x10`)
- Response size: up to 12000 bytes (variable)
- Each PS tray entry: 12 bytes (`0x0c`), 3 × 32-bit fields

**GetVRMStatus (`0x090F`):**
- Request size: 16 bytes (`0x10`)
- Response size: 24 bytes (`0x18`)
- CMM handler: `smlan_handler_get_ev7_status` (`0x03fb5411`)
  - 8-byte response body, little-endian u16 fields (verified live):
    - `+0` CPU presence mask (bits 0-11 = EV7 slot present, bit 12 = extra CPU flag)
    - `+2` power status (0=off, 1=on)
    - `+4` never written by the handler, reads as 0
    - `+6` VRM ok mask (`~DAT_0003000c & 0x1fff`): a set bit means no fault, so `0x1fff`
      is the healthy value (also what it reads when power is off)
  - `DAT_0003000c` is a latch of VRM faults already reported (CMM3 V2.7-5):
    `ev7_power` clears it at power on, and `env_poll` sets a slot's bit
    (`03fae187`) right after it prints "<slot> has faulted" and sends the
    alert, so each fault is reported once. The hardware fault word it tests is
    read over I2C each poll.
  - Observed on the test ES47 (megalith): `1f 1f 00 00 00 00 ff 1f` powered off, and
    `1f 1f 01 00 00 00 ff 1f` powered on and healthy.
  - The first word has nine bits set (0-4 and 8-11), matching nine VRMs, so it
    may be a VRM presence mask rather than a CPU mask.
- Stock MBM firmware has no PMUS table entry for `0x090F`, so a host-sent
  request returns status `0x0005`. mbm-decompiler patch 0006 adds a
  `pmus_forward` row (in place of the unused `0x0332` row). Send it to the PMUS
  with the SM destination set to the CMM (10.0.1.0); `smctl vrm` does this.

**Environmental monitoring commands:**
- All Get* commands: request size 16 bytes (`0x10`), response up to 12000
  bytes (variable)
- They return lists of sensor readings with component coordinates
- The frequency opcodes (`0x090A`, `0x090C`, `0x0910`) are not in the patent
- On the MBM, `envgrp_task` is registered for `0x0901`-`0x09FF`. It answers
  `0x090A`-`0x090C` with status `0x0005` (unsupported).

**Which micro answers:** `0x0901` (voltages) and `0x0902` (temperatures) are
answered by both micros. Destination 10.0.0.1 gets the MBM and backplane rails
and the board temperatures; 10.0.1.0 gets the CMM's DUO rails (EV7 core, Term,
RIMM, CMM) and the per-CPU temperatures, which is how `show power -detail`
obtains them. `0x0903`-`0x0906`, `0x0908`, `0x090D` and `0x090E` are served
only by the MBM. In the stock `pmuscmdtbl` all of these are `pmus_forward`
rows, so a host must address them to 10.0.0.1 or 10.0.1.0, never to the PMUS
(10.253.0.1), or the PMUS loops (see [mbm-pmus.md](mbm-pmus.md)). mbm-decompiler patch
0003 makes the MBM-only ones `pmus_direct`, so they answer whatever the
destination.

---

### FRU Data Group (`0x0AXX`)

| Opcode | Name | Description | Function | Source |
|--------|------|-------------|----------|--------|
| `0x0A01` | GET EEROM DATA | Get EEROM/EEPROM data | `cli_getEeromData` (`0x001718a0`) | Patent (FIG. 106), RE ✓ |
| `0x0A02` | SET EEROM DATA | Set EEROM/EEPROM data | `cli_setEeromData` (`0x001719e0`) | Patent (FIG. 106), RE ✓ |

**GetEEROMData (`0x0A01`):** *(verified live)*
- Request size: 24 bytes (`0x18`)
- Response size: variable (19 + data_size bytes)
- The CMM serves it (`smlan_handler_fru_read`, `0x03fb4bea`); the cabinet and
  drawer are selected by the destination IP. Payload: three little-endian u16
  values, device, offset and length.
- Length must be under `0x200` (otherwise status `0x000F`). Device 0 and 1 are
  CMM-local images, `0x02`-`0x15` the per-slot FRUs and `0x16`-`0x21` a third
  group. An invalid device gets `0xA002` and an absent one `0xA003`.
- Reply: the data length (2B), then the data bytes. `smctl fru` sends it to
  the CMM.

**SetEEROMData (`0x0A02`):**
- Request size: variable (23 + data_size bytes)
- Response size: 16 bytes (`0x10`)
- Payload: eerom_type (2B), eerom_offset (2B), data_length (2B), then data bytes
- Uses extended timeout
- mbm-decompiler patch 0007 reuses its `pmuscmdtbl` row for `0x0E01`, so on a
  patched MBM a host-sent `0x0A02` gets status `0x0005`. The MBM CLI is not
  affected.

**Notes:**
- FRU = Field Replaceable Unit
- EEROM = Electrically Erasable ROM
- Used for storing component serial numbers, part numbers, etc.

---

### Error Logging Group (`0x0BXX`)

Handler: `errgroup_task` (`0x0011b728`), registered `sm_register(0xb01, 0xb09, 0x1e, ...)`.

| Opcode | Name | Description | Function | Source |
|--------|------|-------------|----------|--------|
| `0x0B01` | ERROR REPORTING | CMM→MBM push: error event or logout frame | `errgroup_task` | Patent (FIG. 107), RE ✓ |
| `0x0B02` | GET ERROR LOG COUNT | Get entry index range of error log | `errgroup_task` | Patent (FIG. 107), RE ✓ |
| `0x0B03` | ERROR LOG CLEAR | Clear error log | `errgroup_task` | Patent (FIG. 107), RE ✓ |
| `0x0B04` | GET ERROR LOG ENTRY | Read error log entry by sequential index | `errgroup_task` / `cli_getErrLogEntry` (`0x00175d30`) | Patent (FIG. 107), RE ✓ |
| `0x0B05` | FIND NEXT LOGOUT FRAME | Iterate flash log for next EV7 machine check frame | `errgroup_task` / `err_find_next_logout` (`0x0011d788`) | RE (extension) |
| `0x0B06` | CLEAR CDL FLAGS | Clear Correctable Data Loss flags | `errgroup_task` | RE (extension) |
| `0x0B07` | PMU SUBSCRIBE | Register for PMU alert notifications | `errgroup_task` | RE (extension) |
| `0x0B08` | PMU RENEW | Renew PMU subscription TTL | `errgroup_task` | RE (extension) |
| `0x0B09` | PMU UNSUBSCRIBE | Cancel PMU subscription | `errgroup_task` | RE (extension) |

**`0xB01`: CMM→MBM push (unsolicited):**

Sent by CMM `srom_log_logout` (`0x03FBD6C8`) when EV7 PALcode halts and
transmits a logout frame over the SROM/UART serial link.

`+0x10` = subtype:

| Subtype | Description |
|---------|-------------|
| `1` | PMU alert, forwarded to PMU subscribers |
| `2`, `6` | OCP display message |
| `7` | EV7 machine check logout frame |
| `8` | IPMI SEL log entry |

Subtype `7` fields:
- `+0x14` = data_type: `4` = EV7 machine check, other = generic error
- `+0x1a/+0x1c/+0x1e` = DUO / cabinet / drawer coordinates
- Frame queued to internal message queue if partition state == 4
- `DAT_00292164` counter incremented per data_type==4 entry
- CMM throttles: stops pushing after 5 frames per CPU

**`0xB02`: Get error log count:**
- Request: no parameters
- Response `+0x10` (uint16): minimum entry index; `+0x12` (uint16): maximum index
- Response `+0x14` (6 bytes): timestamp of last entry

**`0xB03`: Clear error log:**
- Calls `err_log_clear()`. Resets unread count and last-known index to 0.

**`0xB04`: Read error log entry by index:**
- Request `+0x10` (uint16): sequential log entry index, padded to 4 bytes
- Response (verified live): u16 index, six-byte timestamp, u32 kind (1 for
  the environmental events seen), u16 text length including the NUL at
  `+0x0C`, then the message text at `+0x0E` (offsets relative to the payload)
- Log timestamps are six bytes: second, minute, hour, day, month, year since
  2000 (`06 01 00 01 01 00` matched a console line stamped 2000/01/01
  00:01:06). `0xB02` uses the same format.
- Reads from persistent flash log (magic `0x4D455252` "MERR" per entry)
- **⚠ Bug in `cli_getEv7Logout`:** passes CPU index (0 or 1) as entry index,
  so only ever reads entries #0 and #1. Use `0xB05` to find logout frames.

**`0xB05`: Find next logout frame (iterate flash log):**
- Request `+0x10` (8 bytes): search state struct
  - `[+2]` (uint16): current search index (0 = start from beginning; advances each call)
  - `[+4]` (uint32): unix timestamp of last found frame (output)
- Request `+0x18` (uint32): hard partition identifier (HP filter via `err_check_hp`)
- Response on success: `+0x18` (uint32) = frame data size; `+0x1c`+ = frame data
- Response on failure: `+0x10/+0x14/+0x18` = 0; status = error code
- **Guard:** only runs if `DAT_00292164 > 0` (unread logout count)
- Filter criteria (entry must match ALL):
  - `data_type == 4` (EV7 machine check)
  - flag byte bit 0 set
  - `err_check_hp(hp, entry) == 0`
  - frame size > 0x24

**Direct invocation from the VxWorks shell** (MBM TCP port 322, no login;
`err_find_next_logout` is at `0x0011d788` and `cli_plogout` at `0x00174b90`).
Arguments are comma-separated; space-separated arguments give
`syntax error`. Each call prints `value = <dec> = <hex>`.
```
-> malloc 0x10                          (returns <sp>, the search state)
-> malloc 0x1020                        (returns <buf>)
-> malloc 4                             (returns <sz>)
-> memset <sp>,0,0x10
-> err_find_next_logout <sp>,0,<buf>,<sz>
                                        (0 = frame found)
-> cli_plogout 0,<buf+0x24>
```
Repeat `err_find_next_logout` with the same `<sp>` to advance to the next
frame.

**`0xB07`-`0xB09`: PMU subscribe/renew/unsubscribe:**
- Up to 5 subscriber slots, each with a 300s TTL
- `0xB07` returns the assigned slot ID; `0xb00d` = already subscribed, `0xb00e` = new slot (these two meanings are inferred from the code, not observed)
- `0xB08` extends TTL; `0xb00f` = subscription not found
- `0xB09` removes subscription by address match

**PALcode logout frame delivery path (CMM → MBM):**
```
EV7 PALcode: machine check → save frame to scratch pad
  → transmit frame bytes over SROM/UART serial link (I/O ports 0xF000–0xF087)
CMM UART receive ring (DAT_0000be90, 8KB)
  uart_rx_dequeue_ch0: srom_read_base() reads hardware write pointer,
  manages ring; srom_reset()/srom_enable() on ring-empty condition
CMM logout buffer: DAT_0000b7e0 + cpu*0x6000 + 0x12b0 (max 0x440 bytes)
  trigger byte at +0x12ac, size at +0x12b8
srom_poll() [CMM scheduler tick]: detects trigger, calls srom_log_logout(cpu)
srom_log_logout (CMM 0x03FBD6C8):
  copies frame → SM opcode 0xb01/subtype 7 → smlan_enqueue_tx → MBM
  clears CMM buffer; throttles at 5 frames/CPU
MBM errgroup_task / 0xb01 / subtype 7:
  validates partition state == 4
  sm2msgQSend → _DAT_002cec78; DAT_00292164++
MBM persistent flash error log (fd DAT_002921c4)
  magic "MERR" entries; indexed sequentially
err_find_next_logout (0x0011d788):
  iterates entries, filters data_type==4+flag+hp, returns frame
```

**CMM-side `0xb04` handler** (in `FUN_03fbbe17`): reads from volatile CMM buffer
`DAT_000012b0` which is cleared by `srom_log_logout` immediately after pushing.
Querying CMM directly post-reset returns empty data. Always use MBM `0xb05`.

---

### OS Watchdog Timer (`0x0CXX`)

| Opcode | Name | Description | Function | Source |
|--------|------|-------------|----------|--------|
| `0x0C01` | START OS WATCH DOG | Start OS watchdog timer | - | Patent (FIG. 108) |
| `0x0C02` | KEEP ALIVE | Watchdog keepalive heartbeat | - | Patent (FIG. 108) |
| `0x0C03` | STOP OS WATCHDOG | Stop OS watchdog timer | - | Patent (FIG. 108) |

**Notes (from the patent; no handler was found in the MBM or CMM firmware):**
- Monitors operating system health
- Requires periodic keepalive messages
- Can trigger a partition reset if the OS hangs

---

### Date/Time Group (`0x0DXX`)

| Opcode | Name | Description | Function | Source |
|--------|------|-------------|----------|--------|
| `0x0D01` | GET BASE TIME | Get system base time (date/time) | `cli_getBaseTime` (`0x00170a10`) | Patent (FIG. 109), RE ✓ |
| `0x0D02` | SET BASE TIME | Set system base time (date/time) | `cli_setBaseTime` (`0x00170b10`) | Patent (FIG. 109), RE ✓ |
| `0x0D03` | DISTRIBUTE BASE TIME CHANGE | Distribute time change to members | - | Patent (FIG. 109); not externally dispatchable (verified live) |
| `0x0D04` | SET PARTITION DELTA TIME | Set partition time offset | `pmus_direct` via `pmuscmdtbl` | Patent (FIG. 109), verified live |
| `0x0D05` | GET PARTITION DELTA TIME | Get partition time offset | `cli_getPartDeltaTime` (`0x00170c20`) | Patent (FIG. 109), RE ✓ |
| `0x0D06` | **Get Micro Uptime** | **Get microprocessor uptime** | **`cli_getMicroUptime` (`0x00170cf0`)** | **RE (extension); not externally dispatchable, see below** |

**GetBaseTime (`0x0D01`):**
- Request size: 16 bytes (`0x10`)
- Response size: 24 bytes (`0x18`)
- Returns: second, minute, hour, day, month, year (6 × 1B)
- **Confirmed**: Patent and RE match

**SetBaseTime (`0x0D02`):**
- Request size: 24 bytes (`0x18`)
- Response size: 16 bytes (`0x10`)
- Payload: second, minute, hour, day, month, year (6 × 1B)
- **Confirmed**: Patent and RE match

**GetPartitionDeltaTime (`0x0D05`):**
- Request size: 20 bytes (`0x14`)
- Response size: 24 bytes (`0x18`)
- Payload: hp (1B), sp (1B)
- Response payload (verified live): second, minute, hour (signed 1B each), one
  unused byte, then the day count as a little-endian signed 16-bit value. This
  is not a seconds count; it matches the MBM console's `show time` delta
  (`+7725 -01:-49:-19` is `ed cf ff ec 2d 1e`). Partition time is base time
  plus this delta.

**DistributeBaseTimeChange (`0x0D03`):** not in `pmuscmdtbl`, so a host-sent
request (body = the 6 base-time bytes) returns status `0x0005`, same as `0x0D06`.
It is an internal MBM-to-member fan-out. `smctl rtc distribute` sends it
(re-sending the current base time, which is harmless) and gets the rejection.

**SetPartitionDeltaTime (`0x0D04`)** (verified live):
- Payload: hp (1B), sp (1B), then the same 6-byte delta structure that
  `0x0D05` returns (second, minute, hour, unused, day count LE16)
- Response result 0 with an empty payload; read back with `0x0D05`
- Only way found to clear the delta from the management side. `set time` at
  `MBM>` re-bases the delta to keep the OS time unchanged, so after changing
  the base time on a fresh MBM the partition still sees the old wrong time
  until the delta is zeroed. `smctl rtc setdelta <hp> <sp> <days> <hours> <minutes> <seconds>`
  sends it.

**GetMicroUptime (`0x0D06`):**
- Request size: 16 bytes (`0x10`)
- Response size: 20 bytes (`0x14`)
- Returns 4-byte uptime value (seconds; `difftime(now, boot)`)
- **A host-sent `0x0D06` returns status `0x0005` on stock firmware; it is not
  externally dispatchable.** The handler exists (`tmgrp_getMicroUptime` at
  `0x001c48dc`, reached through the time task's jump table, which covers index
  5 = `0x0D06`), and the console command `cli_getMicroUptime` invokes it with a
  locally originated request. But the master command table `pmuscmdtbl`
  (`0x00292604`, searched by `lkup_cmd` at `0x00124e70`) registers only
  `0x0D01`, `0x0D02`, `0x0D04` and `0x0D05`. A packet whose opcode has no row
  hits the dispatcher's reject path (`0x00125691`: `mov word [ecx+0xe],5`), so
  the reply status is `0x0005`, "unregistered opcode".
- A `PMUS_ENTRY 0x00010d06, pmus_direct` row (the same type 1 path as
  `0x0D01`/`0x0D05`) should make it reachable, but no mbm-decompiler patch adds
  one yet, so `smctl rtc uptime` gets status `0x0005`.
- `0x0D01`/`0x0D02` (get/set base time) and `0x0D05` (get partition delta
  time) are registered and verified live (`smctl rtc`).

---

### Miscellaneous Group (`0x0EXX`)

| Opcode | Name | Description | Function | Source |
|--------|------|-------------|----------|--------|
| `0x0E01` | GET KNOB | Read Server Management Variable (SMV) | `cli_getSmvPkt` (`0x00173740`) | Patent (FIG. 110), RE ✓ |
| `0x0E02` | SET KNOB | Write Server Management Variable (SMV) | `cli_setSmvPkt` (`0x00173840`) | Patent (FIG. 110), RE ✓ |
| `0x0E03` | UNRECOGNIZED RESPONSE | Unrecognized command response | - | Patent (FIG. 110) |
| `0x0E04` | DISTRIBUTE DHCP LEASE DATA | Distribute DHCP lease information | `recSetDhcp` (`0x0013a0fc`) | Patent (FIG. 110), RE ✓ |
| `0x0E05` | READ | Generic read operation | `cli_smRead` (`0x001734d0`) | Patent (FIG. 110), RE ✓ |
| `0x0E06` | WRITE | Generic write operation | `cli_smWrite` (`0x00173650`) | Patent (FIG. 110), RE ✓ |
| `0x0E07` | **Echo** | **Echo/ping test for connectivity verification** | **`send_echo` (`0x0013e310`), `pmus_spray_issue_parallel` (`0x00126e50`)** | **RE (extension)** |
| `0x0E08` | **Spray** | **Broadcast/multicast spray distribution** | **`send_spray` (`0x0013e4c0`)** | **RE (extension)** |
| `0x0E09` | **Get Node DHCP** | **Retrieve node DHCP lease information** | **`recGetNodeDhcp` (`0x001bbd08`)** | **RE (extension)** |
| `0x0E0A` | **Reset Micro** | **Reset microprocessor by IP address** | **`cli_resetMicro` (`0x00173140`)** | **RE (extension)** |
| `0x0E0B` | **Disconnect Port** | **Disconnect virtual console port** | **`cli_disconnectPort` (`0x00177bb0`)** | **RE (extension)** |

**Notes:**
- "KNOB" = Server Management Variable (SMV) in patent terminology
- SMVs are configuration parameters stored in NVRAM
- Examples: console baud rate, boot device, network settings

**ReadSMV/GET KNOB (`0x0E01`):**
- Request size: 48 bytes (`0x30`)
- Response size: up to 10260 bytes (`0x2814`)
- Payload: 32-byte NUL-padded SMV name
- Reply (verified live): a little-endian u16 length including the NUL, then the
  value text (`05 00 45 53 34 37 00` is "ES47")
- The stock `pmuscmdtbl` has no `0x0E01` row, so a host request gets status
  `0x0005` and the console logs `command e01 is invalid`. mbm-decompiler patch
  0007 adds a forward row; address the request to the MBM (10.0.0.1), whose
  miscellaneous group task is registered for all of `0x0E00`-`0x0EFF`.
  `smctl knob get` does this.
- **Confirmed**: Patent and RE match

**WriteSMV/SET KNOB (`0x0E02`):**
- Request size: 176 bytes (`0xB0`)
- Response size: 16 bytes (`0x10`)
- Payload: 32-byte SMV name, then 128-byte SMV value
- Validates the SMV before writing
- Registered in the stock `pmuscmdtbl` (`pmus_totrain`, so the write is
  distributed through the train protocol)
- **Confirmed**: Patent and RE match

**DistributeDhcpLeaseData (`0x0E04`):**
- Request size: variable (20 + count × 16 bytes, max count = 200)
- Response size: 16 bytes (`0x10`)
- Payload: count (1B), then count × 16-byte DHCP lease records

**SMRead (`0x0E05`):**
- Request size: 36 bytes (`0x24`)
- Response size: variable (16 + data_size bytes, max `0x2ee0`)
- Payload (as `cli_smRead` builds it): access_size (1B), address (8B), count
  (1B), data_size (1B), flags (3B)

**SMWrite (`0x0E06`):**
- Request size: 44 bytes (`0x2c`)
- Response size: 16 bytes (`0x10`)
- Payload (as `cli_smWrite` builds it): access_size (1B), address (8B),
  data_size (1B), data (8B), flags (3B)

The CMM's `smlan_rx` dispatches `0x0E05` to `smlan_memread` and `0x0E06` to
`smlan_memwrite` for CMM-local addresses, and both to `smlan_ev7_dispatch`
when the destination is an EV7 IP, which gives EV7 IPR, CSR and memory access.
Neither opcode has a stock `pmuscmdtbl` row (status `0x0005`); mbm-decompiler
patch 0005 adds forward rows.

**Echo (`0x0E07`):**
- Payload: a little-endian u16 length `n` (0 to `0x9D0`), then `n` bytes
  (layout from the CMM's `sm_handle_echo`, `0x03fa7e4c`)
- Reply: the same `n + 2` bytes; a length out of range gets status `0x0E01`
- `send_echo` on the MBM fills the bytes with an ASCII pattern and checks the
  reply. The stock `pmuscmdtbl` forwards it, so address it to the CMM
  (`smctl echo`).

**Spray (`0x0E08`):**
- Request size: variable (20 + message_len bytes)
- Response size: up to 12000 bytes (variable)
- Payload: spray_count (2B), msg_length (2B), message string

**GetNodeDhcp (`0x0E09`):**
- Request size: 16 bytes (`0x10`)
- Response size: up to 12000 bytes (variable)
- Returns count (1B) + count × 16-byte DHCP lease records

**ResetMicro (`0x0E0A`):**
- Request size: 16 bytes (`0x10`)
- Response size: 16 bytes (`0x10`)
- Destination IP = the microprocessor to reset (the packet's `dst_ip`); the
  CMM handles it in `smlan_reboot`

**DisconnectPort (`0x0E0B`):**
- Request size: 20 bytes (`0x14`)
- Response size: 16 bytes (`0x10`)
- Payload: port (2B, little-endian), the telnet port to disconnect, padded to
  4 bytes
- Serviced by the PMUS itself (`pmus_direct`)

**SetFreq payload (`0x090A`):**
```
Offset  Size  Field       Description
------  ----  ----------  ----------------------------------
0x00    2     freq_mhz    CPU frequency in MHz (e.g., 1000)
0x02    2     ip_ratio    IP clock ratio × 10 (e.g., 15 = 1.5×)
0x04    2     io_ratio    IO clock ratio × 10 (e.g., 30 = 3.0×)
0x06    2     zbox_ratio  ZBOX clock ratio × 10 (e.g., 30 = 3.0×)
```

Example SetFreq payload (1000 MHz, 1.5× IP, 3.0× IO/ZBOX); the opcode is
`0A 09` at header offset `+0x0C`:
```
E8 03  0F 00  1E 00  1E 00
^1000  ^15    ^30    ^30
```

---

## Opcode Response Status Codes

Status codes seen in the firmware or in live replies. Several values are reused
with different meanings by different handlers, so read a code together with
the opcode it answers.

| Code | Meaning | Where |
|------|---------|-------|
| `0x0000` | Success | all |
| `0x0005` | Unregistered or unsupported opcode | PMUS reject path (`0x00125691`); `envgrp_task` for `0x090A`-`0x090C` |
| `0x000A` | Inoperative device | MBM |
| `0x000F` | Communication timeout or error; also "length too large" from the CMM FRU read | MBM; CMM `0x0A01` |
| `0x0E01` | Echo length out of range | CMM `0x0E07` |
| `0x3002` | Discovery change occurred (topology changed) | `0x03XX` |
| `0x3003` | End of list (topology enumeration) | `0x03XX` |
| `0x4018` | Semaphore timeout | MBM |
| `0x5001` | Bad reset flag (payload byte 4 not 0 or 1) | CMM `0x0501` |
| `0x5002` | Bad mode flag (payload byte 5 not 0 or 1) | CMM `0x0501` |
| `0x5003` | EV7 not powered ("Can't reset EV7 with power off") | CMM `0x0501`/`0x0502` |
| `0x8003` | Checksum failure | MBM |
| `0x8004` | Wrong arguments | MBM |
| `0xA002` | Invalid FRU device | CMM `0x0A01` |
| `0xA003` | FRU device absent | CMM `0x0A01` |
| `0xB004` | Error log empty (inferred) | MBM `0x0B02` |
| `0xB00D` | PMU subscriber already registered (inferred; seen on every subscribe) | MBM `0x0B07` |
| `0xB00E` | PMU subscriber given a new slot (inferred) | MBM `0x0B07` |

---

## Protocol Implementation

### Core Functions

The SM protocol is implemented through several key functions in the MBM firmware:

**Distribution management:**
- `sm_AllocDistDesc()`: allocate a distribution descriptor for multi-target requests
- `sm_FreeDistDesc()`: free a distribution descriptor and all its buffers
- `sm_distribute()`: send requests to all targets and collect responses
- `sm_distribute_sub()`: internal distribution worker

**Request/response handling:**
- `sm_send_request()`: send a single request and optionally wait for the response
- `sm_sendto()`: low-level UDP send
- `sm_put_message_to_process()`: receive and route incoming responses
- `sm_wake_up_requester()`: signal that a response has arrived
- `sm_response_status()`: check the status of a pending response
- `sm_wait_on_id()`: block waiting for a specific response

**Registration:**
- `sm_register()`: register a handler for incoming requests
- `sm_deregister()`: unregister a handler

### Distribution Descriptor (DIST_DESC) Structure

The `DIST_DESC` structure manages multi-target distributions:

```c
struct DIST_DESC {
    int     num_targets;        // +0x00: Number of targets
    short   cmd_size;           // +0x04: Command packet size
    short   rsp_size;           // +0x06: Response packet size
    int**   cmd_ptr_array;      // +0x08: Array of command packet pointers
    int**   rsp_ptr_array;      // +0x0C: Array of response packet pointers
    short*  rsp_size_array;     // +0x10: Array of actual response sizes
    int*    exchange_status;    // +0x14: Array of exchange status codes
    int*    target_array;       // +0x18: Array of target IP addresses
    int     retry_count;        // +0x1C: Number of retries (default: 5)
    int     timeout_sec;        // +0x20: Timeout in seconds (default: 128)
    int     delay_ticks;        // +0x28: Delay between sends (default: 0)
    void*   pre_send_hook;      // +0x30: Optional pre-send callback
    int*    abort_flag;         // +0x34: Pointer to abort flag
};
```

**Exchange status codes:**
- `0`: not yet sent
- `1`: success (response received)
- `3`: pending (waiting for a response)
- `4`: timeout (no response received)
- `5`: send error
- `6`: no match (invalid message ID)

### Usage Example (cli_setFreq)

Simplified pseudocode for how `cli_setFreq` uses the SM protocol:

```c
// 1. Build the command template (opcode, then the SetFreq fields)
local_packet[0] = 0x090A;          // Opcode: SetFreq
local_packet[1] = freq_mhz;        // Frequency in MHz
local_packet[2] = ip_ratio;        // IP ratio × 10
local_packet[3] = io_ratio;        // IO ratio × 10
local_packet[4] = zbox_ratio;      // ZBOX ratio × 10

// 2. Get the list of target EV7 processors
lstInit(&topology_list);
cli_getSystemTopology(&topology_list);

// Build an array of target IPs (type 0x02 = EV7 CPU)
int targets[128];
int count = 0;
for (node = lstFirst(&topology_list); node != NULL; node = lstNext(node)) {
    if (node->type == 0x02) {
        targets[count++] = node->ip_address;
    }
}
lstFree(&topology_list);

// 3. Allocate a distribution descriptor
dist_desc = sm_AllocDistDesc(
    targets,              // Target IP array
    count,                // Number of targets
    local_packet,         // Command template
    0x18,                 // Command size (24 bytes)
    0x10                  // Response size (16 bytes)
);

// 4. Distribute to all targets
status = sm_distribute(dist_desc);

// 5. Check results and free the descriptor
pco_report_error(dist_desc, "SetFreq");
sm_FreeDistDesc(dist_desc);
```

### Virtual Console Connection (cmd_connect)

The MBM `connect` command does not send an SM request to obtain the console
port. The port is assigned when the sub-partition is created and stored in the
partition attributes, and `connect` reads it from there:

```c
// User types: connect -hp 0 -sp 0

// 1. cmd_connect validates the partition name and converts it to numbers
cli_verifyPartName(partition_name);
cli_getPartNum(partition_name, &hp, &sp);

// 2. usr_virtual_console(hp, sp):
port = get_telnet_port(hp, sp);    // prtGetSPAttr; no SM traffic
printf("Connecting to partition. Use the escape sequence to return.");
ip_address = get_pmus_addr();
telnet_sub(ip_address, port);      // built-in telnet client
```

**Key functions:**
- `cmd_connect` (`0x0018bd60`): parse the connect command arguments
- `usr_virtual_console` (`0x001d3654`): calls `get_telnet_port`,
  `get_pmus_addr` and `telnet_sub`
- `get_telnet_port` (`0x001ca694`): read the assigned port from the partition
  attributes
- `assign_telnet_port` (`0x001ca444`): pick the first free port from 323 up;
  called only from `pco_Create_Partition` and `pco_Create_Partition_pkt`
- `telnet_sub` (`0x001d30c4`): built-in telnet client
- `cli_createTelnet` (`0x00172bc0`): builds an opcode `0x0703` request but has
  no callers (see "Virtual Console")

A host gets the same port with opcode `0x0701` (`smctl vcons port`).

## Message ID Tracking

Each request is assigned a unique message ID to track responses:

1. **Request Sent:**
   - `sm_send_request()` assigns a unique ID from a global counter
   - ID is stored at offset `+0x08` in the request packet
   - A `SM_RESP` structure is created and added to a global list

2. **Response Received:**
   - Incoming packets are matched by message ID
   - `sm_put_message_to_process()` wakes up the waiting requester
   - Response data is copied to the caller's buffer

3. **Timeout Handling:**
   - Each request has a timeout (default: 128 seconds)
   - `sm_response_status()` checks for timeouts and retries
   - Failed requests are retried up to 5 times by default

## Reliability Mechanisms

### Timeouts and Retries

The protocol implements reliability at the application layer:

**Default Settings:**
- **Timeout:** 128 seconds per attempt
- **Retries:** 5 attempts
- **Delay:** Configurable delay between sends (default: 0 ticks)

**Retry Logic:**
```
For each target:
    1. Send request
    2. Wait for response (up to timeout)
    3. If timeout:
        - Decrement retry counter
        - If retries remain: resend
        - Else: mark as failed
    4. If response received: mark as success
```

### Distribution Modes

The `DIST_DESC.mode` field (offset `0x2C`) controls distribution behavior:

- **Mode 0:** Send all, no retries
- **Mode 2:** Retry failed sends (default for important operations)

### Error Reporting

After distribution, `pco_report_error()` checks each target's exchange status:

```c
for (i = 0; i < dist_desc->num_targets; i++) {
    switch (dist_desc->exchange_status[i]) {
        case 1:  // Success
            break;
        case 4:  // Timeout
            printf("Target %s timed out\n",
                   ip_to_string(dist_desc->target_array[i]));
            break;
        case 5:  // Send error
            printf("Failed to send to %s\n",
                   ip_to_string(dist_desc->target_array[i]));
            break;
    }
}
```

## Related Documentation

- **Patent:** US 6,973,517 B1, "Partition Formation Using Microprocessors"
  (Figures 97 to 110 hold the opcode tables), transcribed in
  [US6973517](https://github.com/alphalinux/US6973517)
- **MBM firmware:** disassembly, symbol names and the `pmuscmdtbl` patches in
  [mbm-decompiler](https://github.com/alphalinux/mbm-decompiler)
- **Client:** `smctl` in the marvel-sm-tools repository
- **Live results:** [sm-live-results.md](sm-live-results.md)

## Differences Between the Patent and the Firmware

The group tables above list every opcode with its source. This section
collects the two sets that differ between the patent (Figures 97 to 110) and
the firmware.

### Firmware Extensions Not in the Patent

These opcodes were found in the firmware but are not in the patent. Entries
marked **(CMM)** were found only in the CMM firmware (`CMM3_V2_7_5.BIN`); the
others are in the MBM firmware.

| Opcode | Group | Name | Function | Address |
|--------|-------|------|----------|---------|
| `0x0311` | Discovery | Get CPU Info | `cli_getCpuInfo` | `0x00177640` |
| `0x0325` | Discovery | Save All Partition DB | `cli_saveAllPartDB` | `0x0016ebe0` |
| `0x0326` | Discovery | Record Database Clear | `recDBClear` | - |
| `0x0334` | Discovery | Set Membership | `sd_SetMembership` | `0x001a8734` |
| `0x0335` | Discovery | Get PMUS Address | `getPmusAddress` | `0x00129dcc` |
| `0x0336` | Discovery | Time Sync | `sd_TimeSync` | `0x001a80d4` |
| `0x041D` | Partition Ctrl | Get Partition Number | `cli_getPartNum` | `0x0016ecf0` |
| `0x0420` | Partition Ctrl | Abort Partition | `cli_abortPartition` | `0x0016ec50` |
| `0x0421` | Partition Ctrl | **(CMM)** Check System ID | `smlan_handler_check_system_id` | CMM `0x03fa803b` |
| `0x0508` | EV7 Ops | Load Image (& run) without flashing | CMM `smlan_handler_ev7_load` | CMM `0x03fbcd19` |
| `0x0509` | EV7 Ops | Dump OCLA | CMM `srom_ocladump`; CLI `cli_dumpEv7` | `0x00175600` |
| `0x050A` | EV7 Ops | Scan Dump (JTAG latch dump) | CMM `ev7_scandump` | CMM `0x03fb43ae` |
| `0x050B` | EV7 Ops | **(CMM)** EV7 POST Status | `ev7_additional_status` | CMM `0x03fb51f8` |
| `0x0609` | Cable Test | Show Grid | `cli_showGrid` | `0x00177760` |
| `0x0703` | Virtual Console | Create Telnet (dead code: no callers, never serviced) | `cli_createTelnet` | `0x00172bc0` |
| `0x0909` | Environment | Get Attention LED | `cli_getAttnLed` | `0x00171780` |
| `0x090A` | Environment | Set Frequency | `cli_setFreq` | `0x00172d40` |
| `0x090B` | Environment | Set Volts | `cli_setVolts` | `0x00172fc0` |
| `0x090C` | Environment | Get Frequency | `cli_getFreqCommon` | `0x001739a0` |
| `0x090D` | Environment | Get Intrusion | `envgrp_getIntrusion` (inferred) | - |
| `0x090E` | Environment | Get PS Tray | `cli_getPsTray` | `0x00171500` |
| `0x090F` | Environment | Get VRM Status | MBM: `cli_getVRMStatus`; CMM: `smlan_handler_get_ev7_status` | MBM `0x001776c0`; CMM `0x03fb5411` |
| `0x0910` | Environment | Get Current Frequency | `cli_getFreqCommon` | `0x001739a0` |
| `0x0D06` | Time Mgmt | Get Micro Uptime | `cli_getMicroUptime` | `0x00170cf0` |
| `0x0E07` | Miscellaneous | Echo | `send_echo`, `pmus_spray_issue_parallel` | `0x0013e310`, `0x00126e50` |
| `0x0E08` | Miscellaneous | Spray | `send_spray` | `0x0013e4c0` |
| `0x0E09` | Miscellaneous | Get Node DHCP | `recGetNodeDhcp` | `0x001bbd08` |
| `0x0E0A` | Miscellaneous | Reset Micro | `cli_resetMicro` | `0x00173140` |
| `0x0E0B` | Miscellaneous | Disconnect Port | `cli_disconnectPort` | `0x00177bb0` |

**Notes:**
- Frequency management opcodes (`0x090A`, `0x090C`, `0x0910`) extend Environmental Retrieval Group
- Voltage management opcode (`0x090B`) extends Environmental Retrieval Group
- Additional environmental opcodes (`0x0909`, `0x090D`, `0x090E`, `0x090F`) for LED, chassis intrusion, PS tray, and VRM monitoring
- Virtual console opcode `0x0703` is built by `cli_createTelnet`, which has no callers; nothing services it
- EV7 dump opcodes (`0x0509`, `0x050A`) extend the EV7 Setup group
- Discovery extensions (`0x0311`, `0x0325`, `0x0326`, `0x0334`, `0x0335`, `0x0336`) for CPU info, partition DB operations, record database clearing, membership management, PMUS address lookup, and time synchronization
- Cable test extension (`0x0609`) for displaying powerup grid topology
- Partition control extensions (`0x041D`, `0x0420`, `0x0421`) for partition number lookup, aborting partition operations, and CMM system ID verification
- EV7 extension `0x050B` (CMM-only): reports ZBOX/RIMM POST failures to the CMM; the sender is inferred to be the EV7 (SROM) after POST
- Time management extension (`0x0D06`) for microprocessor uptime (console only; no `pmuscmdtbl` row)
- Miscellaneous extensions (`0x0E07`, `0x0E08`, `0x0E09`, `0x0E0A`, `0x0E0B`) for echo/ping testing, spray distribution, DHCP retrieval, microprocessor reset, and port disconnection

### Patent-Only Opcodes

The patent lists further opcodes that were not found in the firmware: all of
the LAN Formation (`0x01XX`), Reliable Message (`0x02XX`) and OS Watchdog
(`0x0CXX`) groups, and some opcodes in most other groups (see the group
tables above, where they have no function or handler). The Environmental
(`0x09XX`) and FRU Data (`0x0AXX`) groups have no patent-only opcodes.

## MBM-Side Dispatch

The PMUS answers some opcodes itself and forwards the rest with
`pmus_forward`. Its dispatch table, which opcodes each handler takes, and the
rows the mbm-decompiler patches change are in [mbm-pmus.md](mbm-pmus.md).

## Client rules


- **Destination for forwarded opcodes.** Address every `pmus_forward` opcode
  to the node that answers it, never to 10.253.0.1, where it loops (the
  console prints a new `~SMG-W` timeout about every 0.7 s, long after the
  client gave up): 10.0.0.1 (MBM) for
  `0x0801`, `0x0B02`, `0x0B04`, `0x0E01`; 10.0.1.0 (CMM) for `0x0310`,
  `0x0311`, `0x050B`, `0x0A01`, `0x090F`, `0x0E07`; 10.0.1.<cpu+1> (EV7) for
  `0x0501`-`0x0503`. `smctl` enforces this (`pmus_handles_locally` and
  `choose_dst` in `src/mgmt.rs`).
- **Minimum request size.** Requests shorter than 20 bytes (16-byte header
  plus 4) are never answered; pad short bodies with zeros.
- **One request at a time.** Send one request, wait for its reply or timeout,
  and do not retry a timeout blindly; watch the MBM console for
  `Timed out waiting` storms.
- **Late replies.** A reply that arrives after the client timed out lands in
  whichever process next holds UDP port 711 and looks like the answer to the
  wrong request. Replies carry the request opcode with bit 15 set (`0x8801`
  for `0x0801`); match on it. Before `smctl` did, stale replies were taken
  for answers to other requests (a `0x0311` reply read as the `0x050B`
  answer, among others).
- **Patched opcodes.** `0x0E01` (Get Knob) needs patch 0007 and `0x050B`
  (EV7 POST Status) and `0x090F` (Get VRM Status) need patch 0006; see
  [sm-live-results.md](sm-live-results.md) for the live results.

## CMM-Side SMLAN Behavior

How the CMM receives and dispatches the opcodes the MBM forwards to it,
including the deferred-command queue and the CMM-only opcodes `0x0421`,
`0x050B` and `0x090F`, is in
[cmm-firmware.md](cmm-firmware.md#request-dispatch-smlan_rx-0x03fa77a2).

---

## Open Questions

- **Reply layouts not decoded:** `0x0310` (Get CMM State, 52 bytes on the test
  ES47) and `0x0321` (Get MBM Configuration, 216 bytes).
- **Partition layouts from the patent only:** the `0x0404` and `0x0406`
  payloads and the `0x0418` record format have not been checked against the
  firmware.
- **`0x050B` sender:** the EV7 is inferred, not observed.
- **Status codes `0xB004`, `0xB00D` and `0xB00E`:** meanings inferred from the
  code and from replies, not documented.
- **PMU alert pushes (`0x0B01` subtype 1 to subscribers):** never observed
  live; no alert fired while a subscription was open.
- **`0x0508` Load Image:** described from the CMM disassembly only, not
  exercised.
- **Patent-only opcodes:** the LAN Formation, Reliable Message and OS Watchdog
  groups have no handler in the MBM or CMM images that were examined.
