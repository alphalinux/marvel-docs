# The PMUS: how the MBM dispatches SM requests

The PMUS is the MBM's SM server for external clients, on UDP port 711 at
10.253.0.1 (the other SM LAN addresses are in
[sm-protocol.md](sm-protocol.md#network-architecture)). It answers some
opcodes itself and forwards the rest to the micro named in the request. This
doc covers its dispatch table, the patches that change it, and the loop a
forwarded request falls into when it is addressed to the PMUS itself.

All addresses are for MBM V2.7-7 as disassembled by
[mbm-decompiler](https://github.com/alphalinux/mbm-decompiler).

## The dispatch table

`pmus_server_task` (`0x001253a0`) dispatches each incoming request through a
static table, `pmuscmdtbl` at `0x00292604`. `lkup_cmd` (`0x00124e70`)
searches it linearly for the first entry whose lower 16 bits match the
incoming opcode and, on a match, calls the function pointer at entry+4. An opcode with no row
is answered with status `0x0005` (by the dispatcher at `0x00125691`) and the
console logs `~SRV-E-(pmus_NN) command XXX is invalid`.

The table has 77 entries and a 12-byte zero sentinel, and `pmustbl` starts
right after it at `0x002929ac`, so it has no spare room. The mbm-decompiler
patches therefore reuse unused or duplicate rows; the image must never
change size (see [mbm-flashing.md](mbm-flashing.md#building-an-image)). To
check whether an opcode is present, read the table at `pmuscmdtbl` in mbm-decompiler's
`output/firmware.nasm`: searching the image for `0x0001<opcode>` misses every
forwarded (class 2) row.

### Entry format

Each entry is 12 bytes, defined with the `PMUS_ENTRY` macro:

```nasm
PMUS_ENTRY opcode_word, handler_fn, 0
; expands to: dd opcode_word, handler_fn, 0
```

The **upper 16 bits** of `opcode_word` encode the handler class; the **lower
16 bits** are the opcode matched by `lkup_cmd`.

### Handler classes

| Upper word | Handler(s) | Behavior |
|------------|-----------|----------|
| `0x0001` | `pmus_direct`, `pmus_cable`, `pmus_get_part_num`, `pmus_get_telnet_port`, `pmus_totrain` | Serviced locally on MBM; `pmus_direct` uses `get_mbm_addr()` (10.0.0.1) for both src and dst |
| `0x0002` | `pmus_forward` | Forwarded to the incoming packet's own `dst_ip` (`[edi+4]`), with src set to `get_mbm_addr()` |
| `0x0003` | `pmus_partcoord` | Partition coordination (multi-step lifecycle operations) |
| `0x0004` | `pmus_gettopology`, `pmus_mverralert`, `pmus_cdl`, `pmus_spray_issue_parallel` | Special-purpose handlers |

### Handler-to-opcode mapping

| Handler | Opcodes |
|---------|---------|
| `pmus_direct` | 0x0323, 0x0335, 0x0418, 0x0907, 0x0d01, 0x0d04, 0x0d05, 0x0b07, 0x0b08, 0x0b09, 0x0e0b |
| `pmus_get_part_num` | 0x041d |
| `pmus_get_telnet_port` | 0x0701 |
| `pmus_cable` | 0x0605-0x0609 |
| `pmus_totrain` | 0x0325, 0x0405, 0x0d02, 0x0e02 |
| `pmus_partcoord` | 0x0401, 0x0402, 0x0403, 0x0404, 0x0406, 0x0407, 0x0408, 0x0409, 0x040a, 0x040e, 0x0410, 0x0419, 0x041a, 0x0420 |
| `pmus_gettopology` | 0x0330 |
| `pmus_mverralert` | 0x0b01 |
| `pmus_cdl` | 0x0b05, 0x0b06 |
| `pmus_spray_issue_parallel` | 0x0e08 |
| `pmus_forward` | 0x0310, 0x0311, 0x0321, 0x0322, 0x0332, 0x0415, 0x0416, 0x0501, 0x0502, 0x0506 (twice), 0x0801-0x0804, 0x0901-0x0906, 0x0903 (second row), 0x0908-0x090E, 0x0A01, 0x0A02, 0x0B02-0x0B04, 0x0E07, 0x0E0A |

Every other opcode has no row and gets status `0x0005`. The `pmus_forward`
list is the stock V2.7-7 table; the mbm-decompiler patches change it as
follows:

| Patch | Change |
|-------|--------|
| 0003 | `0x0903`-`0x0906`, `0x0908`, `0x090D`, `0x090E` become `pmus_direct` |
| 0004 | the duplicate `0x0903` row becomes `0x0503`; the `0x0804` row becomes `0x050A` |
| 0005 | the duplicate `0x0506` row becomes `0x0E05`; the `0x0803` row becomes `0x0E06` |
| 0006 | the `0x0322` row becomes `0x050B`; the `0x0332` row becomes `0x090F` |
| 0007 | the `0x0A02` row becomes `0x0E01` |

### `pmus_totrain`

`pmus_totrain` is not documented in the patent. It handles four opcodes that
modify persistent system state via the "train" subsystem:

| Opcode | Operation |
|--------|-----------|
| `0x0325` | Save All Partition DB |
| `0x0405` | Save Partition Assignment |
| `0x0d02` | Set Base Time |
| `0x0e02` | Set Knob (write SMV) |

### Duplicate entries

`lkup_cmd` returns on the **first** match, so duplicate entries are
unreachable. The stock table has two `0x00020506/pmus_forward` rows and two
`0x00020903/pmus_forward` rows. Patch 0004 reuses the second `0x0903` row for
`0x0503`, and patch 0005 reuses the second `0x0506` row for `0x0E05`.

## The forwarding loop

`pmus_forward` resends a request to the destination written in the request's
own header. When that destination is the PMUS itself, the
forwarded copy comes straight back to the PMUS, which forwards it again. The
console fills with `~SMG-W-(pmus_NN) Timed out` lines and the client gets
nothing.

The best-known case is GetFanRpm (0x0903), which looked like a broken
opcode. The same request addressed to the MBM (10.0.0.1) is forwarded to the
MBM's own SM stack, where `envgrp_task` answers it from the fan data cache.
So every forwarded opcode works on stock firmware as long as the client picks
the right destination. mbm-decompiler patch 0003 removes the trap for the
MBM-only environment opcodes by routing them through `pmus_direct`.

### Call chain

```
External client  ->  PMUS socket (10.253.0.1:711)
  pmus_server_task (0x001253a0)
    pmuscmdtbl lookup for 0x0903: class 0x0002, pmus_forward
    pmus_forward (0x00126070)
      pmus_generic (0x00125f40)
        sm_sendto (0x0012a7b0)  ->  destination taken from the request header
```

`pmus_forward` calls `pmus_generic` with eleven arguments. The seventh, the
new source address, is `get_mbm_addr()` (10.0.0.1). The eighth, the new
destination, is the dword at offset 4 of the incoming packet, which is the
request's own destination field. In V2.7-7:

```
mov  ecx,[ebp-0x10]      ; incoming packet
mov  eax,[ecx+4]         ; its destination address
push eax                 ; argument 8: destination of the forwarded copy
call get_mbm_addr
push eax                 ; argument 7: source of the forwarded copy
...
call pmus_generic
```

A request sent to 10.253.0.1 is therefore forwarded to 10.253.0.1. It arrives
on the PMUS socket, `pmus_server_task` dispatches it as a new 0x0903 request,
and the cycle repeats until the request times out.

An earlier reading of a Ghidra decompilation concluded that `pmus_forward`
passed only seven arguments and that the destination came from uninitialized
stack. The disassembly above shows that this was a decompiler artifact; the
destination is read from the packet.

### Console evidence

```
~SMG-W-(pmus_04) Timed out waiting for response 6104 from 10.253.0.1 /
    10.0.0.1  10.253.0.1  ID: 6104 ENVIRONMENTAL GetFanRpm (C)
~SMG-W-(pmus_01) Timed out waiting for response 6104 from 10.253.0.1 / ...
~SMG-W-(pmus_02) Timed out waiting for response 6104 from 10.253.0.1 / ...
~SMG-W-(pmus_05) Timed out waiting for response 6104 from 10.253.0.1 / ...
~SMG-W-(pmus_06) Timed out waiting for response 6104 from 10.253.0.1 / ...
```

Each line names a different PMUS worker task, all waiting on 10.253.0.1. The
same loop happens for every opcode the table routes through `pmus_forward`
(for example GetErrLogCount, 0x0B02), not only GetFanRpm, and it keeps going
for some time after a single request. A client should never send a forwarded
opcode to 10.253.0.1, and should never retry a request that timed out.

The same loop with GetFwVersion (0x0801):

```
~SMG-W-(pmus_01) Timed out waiting for response 12953 from 10.253.0.1
       10.0.0.1      10.253.0.1   ID: 12953 FW_UPGRADE    GetFwVersion     (C)
~SMG-W-(pmus_02) Timed out waiting for response 12955 from 10.253.0.1
```

The second line is the packet the MBM gave up on: source 10.0.0.1 (the MBM,
because `pmus_forward` rewrites the source), destination 10.253.0.1 (the PMUS,
the MBM's own external address), group FW_UPGRADE, command GetFwVersion (SM
opcode 0x0801), `(C)` for a command.

On an ES47 a single such request kept the console printing a new ID about
every 0.7 s for more than 30 s, and an earlier batch of about 35 probes left
the MBM and CMM needing a reset. While the workers are tied up, even requests
the PMUS answers locally slow down: a GET BASE TIME (0x0D01) that normally
answers at once took 5.1 s.

### Which opcodes loop

Every opcode the stock table routes through `pmus_forward` loops when sent to
10.253.0.1 (see the mapping above). Patch 0003 moves the MBM-only
environment opcodes to `pmus_direct`, so they no longer loop. To avoid the
loop, follow the client rules in
[sm-protocol.md](sm-protocol.md#client-rules).

## Patch 0003: environment opcodes go direct

mbm-decompiler patch 0003 (`0003-pmus-route-env-opcodes-direct.patch`)
changes the `pmuscmdtbl` rows for 0x0903 to 0x0906, 0x0908, 0x090D and 0x090E from class 0x0002
`pmus_forward` to class 0x0001 `pmus_direct`. `pmus_direct` (0x00126aa0)
sets both source and destination to `get_mbm_addr()`, so these opcodes reach
`envgrp_task` whatever destination the client wrote. It is a data-only
change: rows are rewritten in place and nothing moves.

Patch 0003 leaves these rows alone:

| Opcode | Why it stays on `pmus_forward` |
|--------|--------------------------------|
| 0x0901 GetVoltage, 0x0902 GetTemp | Both micros answer them: 10.0.0.1 returns the MBM and backplane values, 10.0.1.0 the CMM's DUO rails and CPU temperatures. Routing them direct would pin them to the MBM. |
| 0x0907 GetSwitchState | Already class 0x0001 `pmus_direct` in the stock table. |
| 0x0909 | Not touched by the patch. |
| 0x090A to 0x090C | `envgrp_task` answers them with result 5 (unsupported). |
| Duplicate 0x0903 row | The table lookup stops at the first match, so the second row is never reached. Patch 0004 reuses it. |

## Related functions

| Address    | Name                     | Notes |
|------------|--------------------------|-------|
| 0x001253a0 | `pmus_server_task`       | PMUS dispatch loop |
| 0x00126070 | `pmus_forward`           | Forwards to the request's own destination |
| 0x00126aa0 | `pmus_direct`            | Sends to `get_mbm_addr()` |
| 0x00125f40 | `pmus_generic`           | Rewrites source and destination, sends, waits for the reply |
| 0x0012a7b0 | `sm_sendto`              | Routes by the packet's destination |
| 0x0012a9e0 | `smprotin_task`          | SM protocol receive task |
| 0x0013dce8 | `mbm_network_start`      | Computes the 10.0.x.x addresses |
| 0x0013c594 | `get_mbm_addr`           | Returns the MBM address, 10.0.0.1 |

## Open questions

- How long a single looping request keeps circulating before it dies out.
- Whether `fwg_verify_fw_compatibility` (0x00120f98) ever times out on its
  own. `mbm_main` and `recTask` call it; it sends 0x0801 through
  `cli_getFwVersion` (0x00171b60) to every address `Members()` (0x00140698)
  returns, a count at offset 0x274 of the member database (reached through
  the pointer at 0x00292b38) followed by u32 SM addresses at 0x278. It was
  once blamed for the `~SMG-W` GetFwVersion timeouts, wrongly: those came
  from clients sending forwarded opcodes to 10.253.0.1.
