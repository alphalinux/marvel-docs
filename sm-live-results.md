# smctl: live results for the management opcodes

Results of `smctl` (marvel-sm-tools) against an ES47 (two EV7z, 8 GB; one
partition) running MBM firmware V2.7-7 with `pmuscmdtbl` patches, tested in
December 2026. The opcode layouts are in [sm-protocol.md](sm-protocol.md);
this document records what each opcode did on real hardware.

Every request was sent one at a time with the MBM serial console watched (see the
[client rules](sm-protocol.md#client-rules)). Unless a row says otherwise, the partition was powered off.

## Firmware under test

The `pmuscmdtbl` cannot grow (growing it bricked the MBM), so every patch
reuses an existing row. The image under test was built from an earlier,
differently numbered version of the mbm-decompiler patch series. It serves the
same SM opcodes that patches 0004 to 0007 add, but reuses different rows for
`0x050A`, `0x0E06`, `0x0E07` and `0x0E0B`. With the public patches:

| Gained | Row given up | Patch |
|---|---|---|
| `0x0903`-`0x0906`, `0x0908`, `0x090D`, `0x090E` answered directly | none (row type changed) | 0003 |
| `0x0503` EV7 halt, `0x050A` scan dump | duplicate `0x0903`, `0x0804` | 0004 |
| `0x0E05` read, `0x0E06` write | duplicate `0x0506`, `0x0803` | 0005 |
| `0x050B` EV7 POST status, `0x090F` VRM status | `0x0322`, `0x0332` | 0006 |
| `0x0E01` get knob | `0x0A02` | 0007 |

Host-sent `0x0322`, `0x0332`, `0x0A02`, `0x0803` and `0x0804` therefore
answer `0x0005` on a patched MBM. `0x0803` and `0x0804` are test-firmware
opcodes with no caller in the MBM image, and the MBM CLI is unaffected. The
public patches leave the stock `0x0E07` (echo, forwarded) and `0x0E0B`
(disconnect, direct) rows alone. Flashing is described in
[mbm-flashing.md](mbm-flashing.md).

## Opcode results

Each reply's opcode has bit 15 set (`0x8801` for `0x0801`). "Result" is the SM
`result` field. Header destinations are those `smctl` uses: 10.0.0.1 is the
MBM node, 10.0.1.0 the CMM, 10.0.1.<cpu+1> an EV7, and 10.253.0.1 the PMUS.

| Opcode | smctl command | Header dst | Result |
|---|---|---|---|
| 0B02 error log range | `errlog count` | MBM | Works. Index range and last timestamp; `0xb004` when the log is empty. |
| 0B04 error log entry | `errlog entry <n>`, `errlog dump` | MBM | Works. 100 entries read, paced 0.5 s apart, no console warnings. |
| 0B03 error log clear | `errlog clear --yes` | MBM | Works. Log emptied. |
| 0B07 to 0B09 PMU subscription | `pmu subscribe\|renew\|unsubscribe\|watch` | PMUS | Subscribe returns `0xb00d` every time (slot 0); renew and unsubscribe return 0. A 25 s watch saw no pushes; no alert was pending. |
| 0801 firmware version | `fwver` | MBM | Works. Returns `V2.7-5` plus 4 bytes (`01 00 0a 00`). The MBM banners as V2.7-7 and the CMM image is V2.7-5, so this is probably the CMM's version (unverified). |
| 0503 EV7 halt/scan mode | `ev7 halt <cpu> on\|off --yes` | EV7 | Needs patch 0004. Accepted (result 0); tested in the off direction only. |
| 0501 EV7 reset | `ev7 reset <cpu> on\|off --yes` | EV7 | `0x5003` with the EV7 unpowered. With the partition on: result 0 (CPU number echoed) for on and off on CPU 1. See "EV7 reset". |
| 0502 EV7 pulsed reset | `ev7 pulse <cpu> --yes` | EV7 | `0x5003` with the EV7 unpowered; result 0 on CPU 1 with the partition on. |
| 0E02 set knob | `knob set <name> <value> --yes` | PMUS | Works on stock firmware (`pmus_totrain`). Rewrote `ocp_text` to its current value `ES47`; `show ocp_text` confirmed it. |
| 0E01 get knob | `knob get <name>` | MBM | Needs patch 0007; stock firmware answers `0x0005` and logs `~SRV-E-(pmus_02) command e01 is invalid`. Reply is a LE u16 length including the NUL, then the value. `ocp_text`, `_first_start_up`, `power_switch_override` and `halt_on_error` matched the console. |
| 0310 CMM state | `query cmmstate` | CMM | Works. 52 bytes: two 24-byte records of small 16-bit values, not decoded. |
| 0311 CPU info | `query cpuinfo` | CMM | Works. One 4-byte record per CPU: `ff ff 00 00` with the partition off, `04 07 14 05` with it on. |
| 050B EV7 POST status | `query post` | CMM | Needs patch 0006 (stock: `0x0005`, `command 50b is invalid`). Result 0 with an empty reply, partition off and on. The CMM handler only records failures it is sent, so a zero-body request is an acknowledgement and reads nothing back. |
| 090F VRM status | `vrm` | CMM | Needs patch 0006. Not part of this test run; the reply layout and its live check are in sm-protocol.md. |
| 0321 MBM config | `query mbmcfg` | MBM | Works. 216 bytes, not decoded. |
| 0322 PBM config | `query pbmcfg` | MBM | `0x0005`: patch 0006 reuses its row, and a single-drawer ES47 has no PBM anyway. |
| 0323 partition database | `query partdb` | PMUS | Works. 144 bytes containing `Default_HP`, `Free_Pool`, `Default_SP` and the console port (323). |
| 0A01 FRU/EEROM read | `fru <device> [offset] [len]` | CMM | Works. See "FRU device map". |
| 0E07 echo | `echo [len]` | CMM | Works. Body is a LE u16 length then that many bytes; the CMM returns the same bytes (checked at 32 and 200). |
| 0701 console address | `vcons port [hp sp]` | PMUS | Works. Reply is the host as 4 big-endian bytes then the port as a LE u16 (`0a fd 00 01 43 01` is 10.253.0.1 port 323). |
| 0703 create telnet | none | MBM | `0x0005` and `command 703 is invalid`. Dead code; see "Why 0x0703 answers 0x0005". |
| telnet to the port | `vcons attach [hp sp]` | n/a | Works. The MBM's telnet daemon on port 323 opened a session and sent `WILL ECHO`. With the partition off there was no SRM output. |
| 0E0B disconnect port | `vcons disconnect <port> --yes` | PMUS | Works: result 0, and an open telnet session on port 323 closed at once. |
| 0E0A reset micro | `resetmicro cmm\|mbm\|all\|<ip> --yes` | target micro | Works; see "Reset micro". |

## Reset micro

`smctl resetmicro` sends opcode `0x0E0A` with the header destination set to
the micro to reset. `all` resets the CMM first and the MBM second.

| Target | Result |
|---|---|
| CMM (10.0.1.0) | Acknowledged (`0x8e0a`, result 0). Silent for about 6 s, answering normally 40 s later. |
| MBM (10.0.0.1) | Acknowledged. The MBM restarted on its own (failsafe loader, POST, group formed, `MBM Init finished`) in 75 s to 2 minutes. No partition power-on followed, because the cabinet power switch was off. |

The MBM services `0x0E0A` for itself, so `resetmicro` can replace typing
`reset -micro` on the serial console. A missing acknowledgement is not an
error; the micro may reset before it replies.

## EV7 reset (0501, 0502)

The `0x5003` replies are the CMM refusing, not a bad request. The CMM's
`smlan_handler_ev7_reset` (CMM3_V2_7_5, image base `0x03fa0000`, handler at
`0x03fb5067`):

- takes the CPU from payload[0]. For `0x0501`, payload[4] must be 0 or 1
  (else `0x5001`) and payload[5] must be 0 or 1 (else `0x5002`); payload[5]
  picks the mode (0, or 4 for 1). For `0x0502`, payload[4] alone picks the
  mode.
- calls `ev7_reset(cpu, mode, flag)` (`0x03fb38c9`) and replies `0x5003` when
  it returns 0, which it does when the word at `0x30008` is 0, logging
  `Can't reset EV7 with power off.`

So the body `smctl` sends is accepted, and `0x5003` means the EV7 is
unpowered.

With the partition powered on (it reached `P00>>>`, SRM V7.3-11, both CPUs, in
about 2.5 minutes), these requests to CPU 1 (not the primary) each succeeded,
one at a time: `query cpuinfo` (`04 07 14 05` twice), `fru 2 0 64` (64
bytes), `ev7 reset 1 on`, `ev7 reset 1 off`, `ev7 pulse 1` (result 0 each).
The SRM console printed nothing. Some time later the MBM logged a failed
partition reset (command `0x407`): `~DIA-W-(pco_04) Disabled: cab:00 drw:0
CPU:1` and `~PCO-E-(pco_04) HALT ON ERROR`, with `first fail:10.0.1.2`. The
timing points at the CPU 1 reset as the cause, but that was not proven. A
`p off` from the `MBM>` prompt waited out its five lock retries
(`Waiting for hp_num: 0 lock`) and completed once the failed reset released
the lock. `cpu_enabled` was still all `F` afterwards, so the diagnostic
disable did not persist there.

Resetting a non-primary EV7 under a running SRM is therefore not harmless:
expect the MBM to treat it as a failure.

## FRU device map (0x0A01)

Read from the CMM one device at a time, paced 1 s apart, with no console
warnings and the partition off. `show fru` at the `MBM>` prompt names the
hardware, and the VRM devices carry their part and serial numbers at offset
`0x4b`, so those match `show fru` exactly.

| Devices | Hardware | How it was identified |
|---|---|---|
| 0 | CMM-local image, all zeros | not identified |
| 1 | CMM-local image (`00 00 14 05 00 ee 02 00 27 06 ...`) | not identified |
| 2 to 6 | RIMM00, 10, 20, 30, 40 (CPU 0 side) | **inferred**: five answering slots, and `show fru` lists five RIMMs per side. The modules are all `20-1F18B-01` and read byte-identical, so their order cannot be checked |
| 7 to 11 | absent (`0xa003`) | |
| 12 to 16 | RIMM01, 11, 21, 31, 41 (CPU 1 side) | **inferred**, same caveat |
| 17 to 21 | absent | |
| 22 to 26 | VRM0.CPU to VRM4.CPU | **exact**: part `20-50928-04.C1`, serial numbers match `show fru` |
| 27 to 29 | absent | |
| 30, 31, 32 | VRM2.RIMM, VRM3.RIMM, VRM4.RIMM | **exact**: part `20-50928-05.B3`, serial numbers match `show fru` |
| 33 | VRM0.TERM | **exact**: its serial number appears in the device data (part `20-50928-06.B5` per `show fru`) |

The CMM code computes devices 2 to `0x15` as ten slots per CPU (two CPU
buffers `0x6000` apart), which fits five populated slots for each of the two
CPUs.

## Decoded layouts

- **Log timestamp** (6 bytes): second, minute, hour, day, month, year minus
  2000. `06 01 00 01 01 00` matched a console line stamped 2000/01/01
  00:01:06. The MBM clock was not set (it restarts at 2000/01/01), so entries
  carry 2000 or 2008 dates.
- **0B04 entry reply:** u16 index, 6-byte timestamp, u32 kind (`+0x08`), u16
  text length including the NUL (`+0x0c`), then the message text at `+0x0e`.
  There is no "MERR" magic in the reply. Of 100 entries read, 78 were kind 1
  (text events), 1 kind 3, and 21 kind 4 (no text; probably logout frames). By
  tag: 50 `~ENV-W-`, 22 `~CMM-E-`, 4 `~ENV-I-`, 2 `~ENV-E-`.

## Client rules

`smctl` follows the client rules in
[sm-protocol.md](sm-protocol.md#client-rules): it picks the node itself (MBM
10.0.0.1 by default, CMM 10.0.1.0 with `--to`), refuses the PMUS for forwarded
opcodes (`choose_dst`), pads bodies to 4 bytes and matches replies on opcode.

## Why 0x0703 answers 0x0005

Nothing services it, so no table row can fix it. `cli_createTelnet`
(`0x00172bc0`) builds the packet but has no callers; the MBM has no
`pmuscmdtbl` row for it and registers handlers only for `0x0702` and `0x0704`
in that range; the CMM image never compares against or sends `0x0703`. The
console port comes from `0x0701`, which `smctl vcons port` and `vcons attach`
use. It is assigned when the sub-partition is created (`show partition`
reports `Telnet port = 323`), so `smctl vcons create` is a client-side alias
of the `0x0701` lookup. Servicing `0x0703` would need new firmware code, and
an alias row for `pmus_get_telnet_port` would have to give up a row that is in
use (`0x090A` set frequency, `0x090B` set volts, `0x090C`, which
`pco_checkCPUFreqs` uses at partition power-on, or `0x0802` firmware update).

## Open questions

- **PMU alert pushes** were never observed; no alert fired during the 25 s
  watch.
- **`0x0310` and `0x0321`** replies are undecoded.
- **RIMM FRU devices** (2 to 6, 12 to 16) are mapped by inference only,
  because the modules read identically.
- **Reply codes `0xb00d` (subscribe) and `0xb004` (empty log)** are inferred,
  not documented.
- **`0x0801`** may report the CMM's version rather than the MBM's.
