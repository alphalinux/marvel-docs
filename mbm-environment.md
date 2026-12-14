# MBM environment monitoring: voltages, fans and CPU frequency

The MBM's environment monitor (`envmon_task`) polls the board's voltage,
temperature and fan sensors, and `envgrp_task` (0x001b3498) answers the 0x09XX
SM opcodes from what it collected. This doc covers what those replies mean,
how stale they can be, and the MBM functions that read or set fans and CPU
frequency. Functions can be called from the MBM> prompt with
`call <function> <args>`, arguments separated by spaces.

Addresses are for MBM V2.7-7 as disassembled by
[mbm-decompiler](https://github.com/alphalinux/mbm-decompiler); the functions
cited sit at the same addresses in V2.7-6. Live results are from an ES47 (two
EV7z, 8 GB) in August 2026.

## Voltages

### Wire format

SM opcode `0x0901` (GetVoltageReadings). The reply is a `u32` count followed
by 28-byte records. The record is written by `envmon_voltages` (0x001abd38)
and copied out verbatim by `envgrp_getVoltage` (0x001b2328):

```
idx:u16  status:i16  value:i32  nominal:i32  warn_hi:i32  warn_lo:i32  fail_hi:i32  fail_lo:i32
```

All values are in millivolts, signed. Status is 0 normal, 1 warning, 2
failure, 0xfffe unreadable. Every reading observed so far has status 0. A
client that prints the record as seven `u32` columns sees `idx | status << 16`
in the first column, which looks like a bare index for exactly that reason.
Negative rails arrive as two's complement, so -12000 mV printed unsigned is
4294955296. `smctl env voltages` in marvel-sm-tools decodes the record
properly.

`env_PollVoltages` (a VxWorks shell debug printer) confirms the column order
with its header: `ID Reading Status Norminal WarnLimit FailLimit` (sic).

Tolerances are per rail, not global: the twelve MBM rails use warn at ±5% and
fail at ±10%, except `BP -12V`, which uses ±10% and ±15%.

### The reply is cached, refreshed about every ten seconds

`envgrp_getVoltage` does nothing but `memcpy` 28 bytes out of each node of the
list at 0x2cd7e8. That list is written by `envmon_voltages`, which runs from
`envmon_task` (0x001b2f18). The task is a `taskDelay(sysClkRateGet() * 2)`
chain, two seconds between each of psTrays, fans, temperatures, intrusions plus
voltages, ps, and ior, so the loop takes roughly **ten to twelve seconds** and
each rail is sampled once per loop.

The sensor read itself is live when it happens: `env_GetVoltage` (0x00158d90)
takes the device lock and does a one-byte `lseek_and_read` on the I2C sensor,
then scales it as `value = raw * scale / 100`. One byte is the whole
measurement, so resolution is about 0.5% per rail.

Measured on the running machine: **30800 sweeps in 600 seconds** (54/s, 20 ms
per twelve-rail sweep) returned bit-identical values on all twelve rails, with
not one least significant bit changing across roughly sixty refresh cycles.
Polling faster than the envmon loop returns the same cached numbers.

### Which micro answers decides which rails you get

Sent to the MBM (10.0.0.1), 0x0901 reports board and backplane supplies only:

| idx | rail     | idx | rail     |
|-----|----------|-----|----------|
| 0   | MBM 2.5V | 6   | BP 2.5V  |
| 1   | MBM 3.3V | 7   | BP 3.3V  |
| 2   | MBM 5.0V | 8   | BP 5.0V  |
| 3   | MBM 12V  | 9   | BP 12V   |
| 4   | BP 1.5V  | 10  | BP -12V  |
| 5   | BP 1.8V  | 11  | BP 5.0V  |

The CPU rails live on the DUO and are reported by the CMM (10.0.1.0). This is
how `show power -detail` at the MBM prompt gets them: `cli_getVoltage`
(0x00170e00) sends 0x0901 with the CMM as destination. Sample output:

```
EV7  Core 1.575V: 1.600V (P) Limits Warn:< 1.525V > 1.645V Fail:< 0.000V > 1.765V
Term Volt 1.835V: 1.830V (P) Limits Warn:< 1.765V > 1.905V Fail:< 0.000V > 2.340V
RIMM Volt 2.523V: 2.539V (P) Limits Warn:< 2.438V > 2.608V Fail:< 0.000V > 3.186V
CMM  Volt 3.300V: 3.311V (P) Limits Warn:< 3.036V > 3.432V Fail:< 0.000V > 3.564V
```

marvel-sm-tools, reading the CMM firmware (`env_check_voltages`,
`get_voltage_limits`), places a fifth rail between RIMM and CMM, the EV79
daughterboard rail, which reads as unreadable on boards without one (not
checked independently here). The CMM's reply still carries a count of
12; entries past its five real rails are stale buffer contents.

**The failure-low threshold on all four rails shown is 0.000V.** The firmware cannot
declare an undervoltage failure on the EV7 core supply. It can only warn, and
only if the droop is still present when the ten-second poll happens to look.

0x0901 and 0x0902 stay on `pmus_forward` even with mbm-decompiler patch 0003,
because both micros answer them: destination 10.0.0.1 returns the MBM and
backplane rails above, and 10.0.1.0 the CMM's DUO rails (and, for 0x0902, the
CMM's temperature sensors). An earlier experimental image had routed them
through `pmus_direct` as well; on that image every destination returned
byte-identical MBM replies, which is why the CPU rails once looked
unreachable over SM. Never send them to the PMUS (10.253.0.1), where they loop
([mbm-pmus.md](mbm-pmus.md#the-forwarding-loop)).

### What voltage monitoring can and cannot show

During the investigation of the ES47 silent hang, a transient supply droop was
one candidate cause. Voltage sampling could never have tested it: the reply is
a cached copy of a value the firmware sampled up to ten seconds earlier, at
0.5% resolution, so anything shorter than one poll interval is invisible no
matter how fast the query loop runs. A transient fast enough to upset a CPU is
many orders of magnitude shorter than that.

The firmware's own monitoring is also limited to slow events.
`show log -search Volt -brief` returned **no voltage entries at all** across
sixteen recorded hangs, while the same log recorded PS1 POK failures, PS1
failures, cover intrusions and the hang signature itself
(`~CMM-E-(srom_poll) ... EV7 n ... needs to be reset`, logged as an EV7 0 and
EV7 1 pair a minute apart). So no rail ever crossed even a warning threshold
long enough to be seen. That says nothing about short transients; seeing those
needs a scope on the EV7 core rail or the VRM fault outputs, neither of which
the SM path exposes.

The hang turned out to be unrelated to power: see [linux-smp-hang.md](linux-smp-hang.md).

The MBM's real-time clock drifts badly (about 27 days behind in August 2026,
over 60 days behind by November), so MBM log timestamps need an offset before
they can be correlated with anything else.

## Fans

### Querying

| Function | Address | Returns |
|---|---|---|
| `env_GetNumOfFans()` | 0x00157ec0 | Number of fans |
| `env_GetFanName(fan)` | 0x00157ed0 | Pointer to the fan's name |
| `env_GetNumOfFanSpeeds(fan)` | 0x00158570 | Number of speed steps |
| `env_GetCurrFanSpeed(fan)` | 0x001585b0 | Current speed step |
| `env_GetFanRPM(fan)` | 0x00158200 | Fan RPM |
| `cli_getFanRpm()` | 0x00171180 | Prints all fan RPMs |

```
MBM> call env_GetNumOfFans
MBM> call env_GetFanName 0
MBM> call env_GetNumOfFanSpeeds 0
MBM> call env_GetCurrFanSpeed 0
MBM> call cli_getFanRpm
```

Fan names in the image: "Front Fan", "Back Fan", "Front Fan 2",
"Front Fan 3", "Back Fan 0", "Back Fan 1", "PCI Fan", "PS0 Fan", "PS1 Fan",
"Fan Cover" and "CPU Fan Cover". Which ones a system reports depends on the
drawer type.

### Over SM: GetFanRpm (0x0903)

`envgrp_task` (0x001b3498) registers for opcodes 0x0901 to 0x09FF with
`sm_register`. For 0x0903 it calls `envgrp_getFanRpm` (0x001b2598), which
reads a list at 0x002cd988 that the MBM keeps of fan readings. The local CLI
uses the same path: `show power` reaches it through `cli_getFanRpm`
(0x00171180) and `sm_send_request_default_wait`, without going through the
PMUS.

The reply is a u32 entry count followed by 16-byte entries of four u32s.
`smctl env fans` in marvel-sm-tools decodes each entry as index, RPM, warning
threshold and failure threshold, for seven fans: Back Fan 0, Back Fan 1,
Front Fan 2, Front Fan 3, PCI Fan, PS0 Fan and PS1 Fan.

The CMM image (`CMM3_V2_7_5.BIN`) has no GetFanRpm string and no 0x0903
handler; only the MBM answers it.

Ways to read the fan speeds:

- **Address the MBM.** On stock firmware, send 0x0903 with destination
  10.0.0.1. `pmus_forward` then forwards it to the MBM and the reply comes back
  to the client. `smctl` in marvel-sm-tools picks this destination itself.
  Sent to the PMUS (10.253.0.1), the request loops and never gets an answer;
  see [mbm-pmus.md](mbm-pmus.md#the-forwarding-loop).
- **Patch the table.** With mbm-decompiler patch 0003, 0x0903 to 0x0906,
  0x0908, 0x090D and 0x090E reach `envgrp_task` whatever destination the
  client wrote ([mbm-pmus.md](mbm-pmus.md#patch-0003-environment-opcodes-go-direct)).
- **Local CLI.** `show power` at the MBM> prompt prints the fan speeds.

### Setting a fan speed

```
MBM> call env_SetFanSpeed <fan> <speed>
```

`env_SetFanSpeed` (0x00158b60):

- `fan` runs from 0 to `env_GetNumOfFans() - 1`, and `speed` from 0
  (slowest) to `env_GetNumOfFanSpeeds(fan) - 1` (fastest).
- Returns 0 on success, -3 if either index is out of range, and -4 if the
  low-level write fails.
- The fan count is at offset 0x10 of the structure that `env_HW` (0x002cd84c)
  points to, and the fan table at offset 0x14: 0x34-byte entries, with the
  number of speed steps at entry offset 0x24.
- The handler depends on the fan type at entry offset 0x04:

| Type | Handler |
|---|---|
| 0 | `env_SetAirmvSpeed` (0x00158660) |
| 1 | `env_SetSmallFanSpeed` (0x001588a0) |
| other | `env_SetPSFanSpeed` (0x00158a50) |

The environmental monitor task changes fan speeds on its own as temperatures
change, so a manual setting may not last. The variable
`envmon_enableFanCheck` (0x002a2b4c) probably gates that; it has not been
tested. Related functions: `envmon_fanTest` (0x001ac438), `envmon_fanVsTemp`
(0x001ae858) and `envmon_fans` (0x001aea08).

## CPU frequency

### `cli_setFreq` (0x00172d40)

```
MBM> call cli_setFreq <freq> <ip_ratio> <io_ratio> <zbox_ratio>
MBM> call cli_setFreq 1000 15 30 30
```

- `freq`: CPU frequency in MHz.
- The ratios are in tenths (15 means 1.5). The function splits each into its
  integer and fractional parts.
- It walks the system topology for EV7 nodes and sends SM opcode 0x090A to
  them through `sm_AllocDistDesc` and `sm_distribute`.

### `cli_getFreqCommon` (0x001739a0), `cli_getFreq` (0x00173ca0), `cli_getCurrFreq` (0x00173cc0)

`cli_getFreqCommon` takes one argument, the opcode to send. It walks the
topology for EV7 nodes, queries them, and prints a table with the columns
Board, EV7 Freq, IP Ratio, IO Ratio and ZBOX Ratio, the last three converted
to MHz.

- `cli_getFreq` calls it with 0x090C: the settings for the next power-on.
- `cli_getCurrFreq` calls it with 0x0910: the settings in effect now.

All three follow the same pattern: `lstInit`, fill the list with
`cli_getSystemTopology` (0x0016d700), walk it with `lstFirst` and `lstNext`
collecting EV7 nodes (up to 128) into a local array, `lstFree`, then send the
request with `sm_AllocDistDesc` (0x0012d730) and release it with
`sm_FreeDistDesc`.

## Open questions

- Whether `envmon_enableFanCheck` stops the monitor from overriding manual
  fan speeds.
- The meaning of the GetFanRpm entry index field, and whether the seven fan
  names `smctl` prints match the index order on every drawer type.
