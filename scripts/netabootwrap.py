#!/usr/bin/env python3
"""Build an Alpha network-boot image: net_aboot + kernel + optional initrd.

Reimplementation of aboot's netabootwrap.c, which cannot be built on an x86 host
(it includes <asm/console.h> and aboot's own system.h).  The layout it produces:

    offset 0                       net_aboot.nh, verbatim
    align_512(len(bootloader))     struct header { int header_size, kern_size,
                                                   ird_size; char boot_arg[200]; }
                                   written as header_size bytes
    align_512(after header)        vmlinux.gz
    align_512(after kernel)        initrd (optional)

net_aboot's load_kernel() reads that header to find the kernel and initrd inside
the blob, so SRM fetches one image over BOOTP/TFTP and nothing else is needed at
boot time; in particular, no disk.
"""
import argparse, struct, sys


def align512(v):
    return (v + 511) & ~511


def flatten_elf(path):
    """Build the flat load image from an ELF's PT_LOAD segments, and return
    (image, end_of_bss_offset).

    aboot's tools/objstrip cannot be used here: since the "Split PT_LOAD into
    separate text and data segments" change, net_aboot has two PT_LOAD segments
    and objstrip copies only the first, silently dropping .data (it warns
    "2 program headers (forgot to link with -N?)").  net_aboot::load_kernel()
    finds its header at align_512(&_end), so a truncated image puts the header
    at the wrong offset and the kernel/initrd sizes read as garbage.
    """
    d = open(path, "rb").read()
    if d[:4] != b"\x7fELF":
        return d, len(d)                      # already a flat .nh image
    phoff, phentsize, phnum = struct.unpack_from("<Q", d, 0x20)[0], \
        struct.unpack_from("<H", d, 0x36)[0], struct.unpack_from("<H", d, 0x38)[0]
    segs = []
    for i in range(phnum):
        o = phoff + i * phentsize
        p_type, = struct.unpack_from("<I", d, o)
        if p_type != 1:                        # PT_LOAD
            continue
        p_offset, p_vaddr = struct.unpack_from("<QQ", d, o + 8)
        p_filesz, p_memsz = struct.unpack_from("<QQ", d, o + 0x20)
        segs.append((p_vaddr, p_offset, p_filesz, p_memsz))
    if not segs:
        sys.exit(f"{path}: no PT_LOAD segments")
    base = min(s[0] for s in segs)
    end = max(s[0] + s[3] for s in segs) - base
    img = bytearray(end)
    for vaddr, off, filesz, memsz in segs:
        img[vaddr - base:vaddr - base + filesz] = d[off:off + filesz]
    return bytes(img), end


def main():
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("-b", "--bootloader", default="net_aboot.nh")
    p.add_argument("-k", "--kernel", required=True, help="vmlinux.gz")
    p.add_argument("-i", "--initrd")
    p.add_argument("-a", "--args", default="", help="kernel command line")
    p.add_argument("-t", "--target", default="netboot.img")
    a = p.parse_args()

    boot, boot_end = flatten_elf(a.bootloader)
    kern = open(a.kernel, "rb").read()
    ird = open(a.initrd, "rb").read() if a.initrd else b""

    if len(a.args) >= 200:
        sys.exit("kernel argument list is too long (limit 200)")

    hdr_size = 3 * 4
    barg = b""
    if a.args:
        barg = a.args.encode() + b"\0"
        hdr_size += len(barg)
    hdr = struct.pack("<iii", hdr_size, len(kern), len(ird)) + barg

    out = bytearray(boot)
    # net_aboot looks for its header at align_512(&_end), i.e. past the bss.
    out += b"\0" * (align512(boot_end) - len(out))
    out += hdr
    out += b"\0" * (align512(len(out)) - len(out))
    kern_off = len(out)
    out += kern
    ird_off = None
    if ird:
        out += b"\0" * (align512(len(out)) - len(out))
        ird_off = len(out)
        out += ird

    open(a.target, "wb").write(out)
    print(f"{a.target}: {len(out)} bytes")
    print(f"  bootloader {len(boot)} B, header at 0x{align512(boot_end):x} (align512 of _end)")
    print(f"  header     {hdr_size} B, args={a.args!r}")
    print(f"  kernel     {len(kern)} B at 0x{kern_off:x}")
    if ird:
        print(f"  initrd     {len(ird)} B at 0x{ird_off:x}")


main()
