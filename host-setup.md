# Host setup

How to attach a Linux host to the management LAN so it can reach the PMUS,
the MBM's shells, and serve TFTP to the MBM and CMM. The addresses are those
of the single-drawer ES47 the documents describe.

## Addresses

The management LAN is one L2 segment carrying several subnets:

| Address | What | Notes |
|---|---|---|
| 10.253.0.1 | PMUS (SM server on the MBM) | SM requests, UDP 711 |
| 10.253.0.0/24 | the host's management address | scripts write 10.253.0.254 as the SM source; change `SRC` to match yours |
| 10.0.0.1 | MBM on the SM LAN (fixed) | TFTP from the MBM comes from here |
| 10.0.1.0 | CMM | SM requests through the PMUS |
| 10.0.1.1, 10.0.1.2 | EV7 0 and 1 | SM requests through the PMUS |
| 10.0.0.200 | the host's TFTP server (a convention) | |

The MBM also listens on TCP 23 (the `MBM>` CLI, one session at a time), 322
(the VxWorks shell, at both 10.253.0.1 and 10.0.0.1) and 323 (the partition
virtual console); see [mbm-shell.md](mbm-shell.md).

The 10.0.x.x addresses are fixed by the firmware from each micro's physical
position ([sm-protocol.md](sm-protocol.md#network-architecture)). The host
reaches the CMM and EV7s by sending SM requests to the PMUS with the target in
the header's `dst_ip`.

## SM clients

The MBM always replies to UDP port 711, so an SM client must bind port 711 on
the host. That needs root (or `CAP_NET_BIND_SERVICE`), and only one client
can run at a time: `smctl` and the Python scripts in `scripts/` cannot share
the port.

## TFTP server

Firmware updates, scan dumps and OCLA dumps all move by TFTP. The MBM's
`update` client sends its requests from 10.0.0.1, so put the TFTP server on
10.0.0.0/24. Stock MBM firmware binds the TFTP socket to `INADDR_ANY` and has
no route to a 10.0.0.x server, so the download fails before a packet is sent,
with a misleading `0x320001` (`S_hostLib_UNKNOWN_HOST`) error. mbm-decompiler
patch 0001 binds the socket to 10.0.0.1 and fixes this.

The replies must leave the host on the management LAN. If the TFTP host also
has 10.0.0.1 (or 10.0.0.0/24) on some other interface, its replies to the
MBM are routed there instead and the transfer fails with `TFTP failure`. One
way to avoid that is to run the TFTP server in its own network namespace on a
macvlan of the management LAN interface (`eth0` here):

```bash
ip netns add mgmt
ip link add macvlan-mgmt link eth0 type macvlan mode bridge
ip link set macvlan-mgmt netns mgmt
ip netns exec mgmt ip addr add 10.0.0.200/24 dev macvlan-mgmt
ip netns exec mgmt ip link set macvlan-mgmt up
ip netns exec mgmt ip route add 10.0.1.0/24 dev macvlan-mgmt
ip netns exec mgmt in.tftpd -L -R 4096:32767 -s /tftproot
```

`-L` keeps `in.tftpd` in the foreground; leave it running while transferring.
Allow UDP port 69 in on that interface. None of this survives a reboot of the
host.

- **Reads** (`update`): image files in `/tftproot` must be world readable.
- **Writes** (scan dumps, OCLA dumps, `cli_dumpEv7`): these come from the CMM
  at 10.0.1.0, hence the 10.0.1.0/24 route above, without which the server's
  acknowledgements never reach the CMM. `in.tftpd` without `-c` only accepts
  a write to a file that already exists and is world writable, so create the
  files first (`scripts/sdcapture` does).

The FSL has its own network settings and was tested with a server at
10.253.0.200; see [mbm-flashing.md](mbm-flashing.md#bootline).
