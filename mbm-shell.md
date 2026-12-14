# The MBM VxWorks shell and consoles

The MBM's VxWorks C shell gives direct access to the management firmware: raw
flash reads, firmware functions, and the flash partitions as files. This doc
covers getting a shell, reading flash through it or over TFTP, and practical
notes on the MBM's serial and telnet consoles. Reading and rebuilding the SRM
console image is in [srm-console-image.md](srm-console-image.md).

Function names and addresses refer to MBM V2.7-7 as disassembled by
[mbm-decompiler](https://github.com/alphalinux/mbm-decompiler). Live results
are from an ES47 (two EV7z, 8 GB) in June and August 2026.

## Shell access

The serial `MBM>` CLI refuses `shell`:

```
Shell not allowed from this session. Telnet to port 322 for access to the shell.
```

(`cmd_shell` at 0x00190f80 pushes 0x142 = 322 as the port.) Telnet to port
322 on the MBM, at its SM address 10.0.0.1 or at the PMUS address
10.253.0.1, gives the VxWorks C interpreter prompt `->`.

`usrNetAppInit` calls `usrSecurity` (0x00119230) unconditionally at boot, which
installs login authentication (`loginInit`, `shellLoginInstall`,
`loginUserAdd`) with:

- username `target`
- stored encrypted password `bReb99RRed`, produced by VxWorks'
  `loginDefaultEncrypt` (0x001fe538): the decimal string of
  `sum_i(((c_i * (i+1)) ^ (i+1))) * 0x1e3a1d5`, with each digit then mapped
  to a letter or symbol.

Login compares encrypted forms, so any preimage of `bReb99RRed` works. The
required sum is 3081, and an 8-character printable preimage is `!!!!!w~|`
(five `!`, then `w~|`); `loginDefaultEncrypt("!!!!!w~|")` gives `bReb99RRed`.

In June 2026 a session logged in with `target` and that password. Later
sessions (August 2026 onward, including `scripts/mbmsh.py`) got the `->`
prompt with no login prompt at all. What decides whether the login is asked
for has not been worked out.

```
$ telnet 10.0.0.1 322
Username: target          (if asked)
Password: !!!!!w~|
->
```

Function calls take comma-separated arguments: `d 0x08940000,256,1`.

## Reading flash

The flash is memory mapped at 0x08400000 (layout in
[mbm-flash-map.md](mbm-flash-map.md)). The `srmfw` partition is
0x08940000 to 0x08b40000, 2 MB.

- `d adr,nunits,width` displays memory, so `d 0x08940000,256,1` shows the
  head of the `srmfw` partition.
- `memDevCreate "/srmraw", 0x08940000, 0x200000` exposes the window as a
  device. Both read the stored bytes as they are.

The flash partitions are also device nodes (driver 7 in `iosDevShow`), named
`srmfw`, `sromfw`, `mbmfw` and so on with no path prefix, so `open()`, `read()`
and `write()` work on them directly. The MBM has no writable scratch file
system or RAM disk.

The MBM runs a TFTP server (`tftpdInit`, started from `usrNetAppInit`), and it
serves these device nodes as they are. A plain TFTP GET of a partition name
from 10.0.0.1 returns the partition's contents, ending at the end of the
stored image rather than at the end of the partition:

```
$ tftp 10.0.0.1
tftp> binary
tftp> get srmfw srmfw.bin
```

This needs no shell at all.

## Consoles

- `p off` / `p on` is the dependable partition cycle. Bare `reset` has ended in
  `HALT ON ERROR`, and has left CPU1 unstarted (`nproc=1`) even though
  `show duo` lists it.
- On the serial console, `ESC ESC MBM` returns to `MBM>` and `connect` attaches
  the partition console. Multi-word commands are mangled on the partition
  console over serial (`boot dka100` arrives as `boot`), so drive SRM through
  the virtual console on telnet port 323.
- The MBM CLI accepts one telnet session. An abrupt disconnect leaves it wedged
  (`~NET-E-(td23) Waiting for tCLItelnet to finish`); deleting the task does not
  clear it, so reboot the MBM (`reboot` from the VxWorks shell on port 322).

## Open questions

- Why the port 322 shell sometimes asks for a login and sometimes does not.
