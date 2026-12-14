# Why the partition powers on by itself, and how to stop it

Observed in December 2026 on an ES47 (two EV7z, 8 GB) running MBM V2.7-7.
After the MBM restarted (micro reset or a full power cycle), the partition
powered itself on. The MBM CLI has no "auto power on" setting. The behavior
comes from the MBM start-up code and the cabinet's front-panel power switch.

## Short answer

Set the cabinet OCP power switch to **O** (Off). With the switch Off, a cold
start left the partition off. With it On (**I**), the same cold start powered
the partition on about five seconds after `MBM Init finished`.

To power the partition on by hand while the switch is Off, run
`set power_switch_override on` and then `p on`. The override is untested here
and may reset at the next MBM start.

## Mechanism (static analysis)

Addresses are for MBM V2.7-7 as disassembled by
[mbm-decompiler](https://github.com/alphalinux/mbm-decompiler). The analysis
was first done on V2.7-6; the V2.7-7 code has the same structure.

`powersw_init` (0x001c6e6c) runs at every MBM start:

1. `powersw_switchWatcher` (0x001c7f3c) decides whether this MBM is the group
   head. If so, it continues.
2. It reads a reset-reason byte and prints `reset_reason now:%x`.
3. If the hidden SMV `_first_start_up` is 1 **and** bit 0 of the reset reason is
   set, it waits up to 120 s for the other micros to join the group.
4. If `ocp_isPwrSwOn()` returns 1 (switch On) and `_first_start_up` is still 1,
   it waits 3 s and calls `powersw_powerAllParallel(1, 0)`, which powers on all
   partitions.
5. Whatever happened above, it then writes `_first_start_up` = `"0"` through
   `cli_setSmvPkt`.

`powersw_task` (task `pwrswtsk`, 0x001c724c) starts afterward. It records the
switch position at task start and acts only on changes. Turning the switch Off
powers all partitions off and sends the PMU alerts `Partition state changed`
and `Power switch state changed`.

`_first_start_up` is a hidden SMV (`show *` does not list it). Its default in
the SMV table is `"1"`, so it is set again on every start.

`power_switch_override` (`setSwitchOverride`, flag `power_override` at
0x002932f0) is read only by `pgp_PowerOnOff` and `pco_hwAction_pkt`, the manual
power-on paths, which otherwise refuse with `Can't power on, Cabinet OCP Switch
0 is in the Off Position`. The start-up path calls `ocp_isPwrSwOn` directly and
ignores the override.

## Evidence

Times are from the MBM's own clock, which does not keep real time (it drifts
by weeks, and after the second power cycle it read just after midnight). Use them only to
order the events.

| Time (MBM clock) | State | Result |
|---|---|---|
| before the first cycle | `show _first_start_up` read `0` | flag was already clear |
| 12:24:12 to 12:24:17 | power removed and restored, switch **I** | `Preparing to power on partition. HP: Default_HP` five seconds after `MBM Init finished` |
| 12:26:16 | switch moved from **I** to **O** | `pco_04 Preparing to power off partition`, the switch watcher acting |
| 00:00:40 and later | power cycled again, switch **O** | no `Preparing to power on`, `Powering on` or `Powered On` line after `MBM Init finished`; MBM stayed at the `MBM>` prompt |

Variables read back after the Off-switch cold start: `power_switch_override`
= `off`, `_first_start_up` = `0`. `show *` listed only `cpu_enabled`,
`diag_mask`, `diag_min_flag`, `esc_sequence`, `halt_on_error`, `mfg_mode`,
`ocp_text`, `part_force_striping` and `srm_auto_connect`.

The first row matters: the flag read 0 and the partition still powered on at
the next start, so `set _first_start_up 0` cannot fix this. It is re-armed at
every MBM start.

## Not verified

- Which reset reasons set bit 0. A full power cycle triggered the power-on with
  the switch On. A plain `reset -micro` was not tested with the switch On.
- Whether `power_switch_override on` survives an MBM reset, and whether manual
  `p on` works with the switch Off. This was not tried.
- The `Can't power on, Cabinet OCP Switch 0 is in the Off Position` message was
  not seen during the Off-switch cold start. The firmware may print it only on a
  manual power-on attempt.
- The Off-switch result is a single cold start.

## Reading the variables

`smctl knob get <name>` (opcode 0x0E01) reads any variable, hidden ones included
(`_first_start_up`, `power_switch_override`), once the MBM has
mbm-decompiler patch 0007, which registers the opcode. On the stock V2.7-7
image it answers `0x0005` and the console logs `~SRV-E-(pmus_02) command e01 is
invalid`; there, read variables with `show <name>` at the `MBM>` prompt on the
serial console (hidden variables are readable by name even though `show *` omits
them).

## Related

- [sm-protocol.md](sm-protocol.md), "Client rules learned from live probing"
  (destination and minimum size rules for SM requests).
- SM opcode 0x0408 (power on partition) is also refused while the cabinet OCP
  switch is Off. This was seen during earlier live work and has not been
  rechecked against the code.
