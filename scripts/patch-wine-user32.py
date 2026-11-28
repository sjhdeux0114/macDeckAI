#!/usr/bin/env python3
"""Backport Wine's IsWindowArranged stub export to Wine 10.0 user32.dll.

Chromium 142 / Electron 39 (e.g., Dub Night Live, Steam App ID 5099290)
delay-loads USER32.dll!IsWindowArranged on initial fullscreen show and aborts
via DelayLoadFailureHook when absent. Upstream Wine 10.17+/11.x exports
IsWindowArranged as a stub returning FALSE (0).

This patcher appends a 3-byte x86_64 (`xor eax, eax; ret`) or 5-byte i386
stdcall (`xor eax, eax; ret 4`) stub in existing `.text` padding and inserts
`IsWindowArranged` in strict ASCII order into existing `.edata` slack space
without moving any sections or altering any existing export RVA/ordinal.
"""
import hashlib
from pathlib import Path
import struct
import sys

WINE_BUILTIN_MARKER = b"Wine builtin DLL"
EXPORT_NAME = b"IsWindowArranged"
X64_STUB = b"\x31\xc0\xc3"           # xor eax, eax; ret
X86_STUB = b"\x31\xc0\xc2\x04\x00"   # xor eax, eax; ret 4 (1 HWND arg, stdcall)


def parse_pe(data: bytes):
    if len(data) < 0x100 or data[:2] != b"MZ":
        raise ValueError("Not a PE file (missing MZ header)")
    if WINE_BUILTIN_MARKER not in data[:1024]:
        raise ValueError("Refusing to patch non-Wine-builtin DLL")
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    if pe + 24 > len(data) or data[pe:pe + 4] != b"PE\x00\x00":
        raise ValueError("Invalid PE signature")
    machine = struct.unpack_from("<H", data, pe + 4)[0]
    if machine not in (0x8664, 0x014C):
        raise ValueError(f"Unsupported PE machine: {machine:#x}")
    nsec = struct.unpack_from("<H", data, pe + 6)[0]
    opt = pe + 24
    optsz = struct.unpack_from("<H", data, pe + 20)[0]
    magic = struct.unpack_from("<H", data, opt)[0]
    if (machine == 0x8664 and magic != 0x20B) or (machine == 0x014C and magic != 0x10B):
        raise ValueError(f"Mismatched PE optional header magic {magic:#x} for machine {machine:#x}")
    dd0 = opt + (112 if magic == 0x20B else 96)
    exp_rva, exp_sz = struct.unpack_from("<II", data, dd0)
    if exp_rva == 0 or exp_sz < 40:
        raise ValueError("PE has no export directory")

    secs = []
    text_sec = None
    edata_sec = None
    for i in range(nsec):
        o = opt + optsz + i * 40
        name = data[o:o + 8].rstrip(b"\x00").decode("ascii", errors="replace")
        vs, va, rs, rp = struct.unpack_from("<IIII", data, o + 8)
        entry = (name, va, vs, rp, rs, o)
        secs.append(entry)
        if name == ".text":
            text_sec = entry
        if va <= exp_rva < va + max(vs, rs):
            edata_sec = entry
    if text_sec is None or edata_sec is None:
        raise ValueError("Missing .text or .edata section")
    return machine, opt, dd0, exp_rva, exp_sz, secs, text_sec, edata_sec


def rva_to_off(rva: int, secs) -> int:
    for _, va, vs, rp, rs, _ in secs:
        if va <= rva < va + max(vs, rs):
            return rp + (rva - va)
    raise ValueError(f"RVA {rva:#x} out of section bounds")


def list_exports(data: bytes):
    _, _, _, exp_rva, exp_sz, secs, _, _ = parse_pe(data)
    eo = rva_to_off(exp_rva, secs)
    chars, ts, maj, minv, name_rva, base, nfuncs, nnames, funcs_rva, names_rva, ords_rva = struct.unpack_from(
        "<IIHHIIIIIII", data, eo
    )
    func_rvas = list(struct.unpack_from(f"<{nfuncs}I", data, rva_to_off(funcs_rva, secs)))
    name_rvas = list(struct.unpack_from(f"<{nnames}I", data, rva_to_off(names_rva, secs)))
    ordinals = list(struct.unpack_from(f"<{nnames}H", data, rva_to_off(ords_rva, secs)))
    names = []
    exports = {}
    for nr, oi in zip(name_rvas, ordinals):
        no = rva_to_off(nr, secs)
        nm = data[no:data.index(b"\x00", no)]
        names.append(nm)
        frva = func_rvas[oi]
        if exp_rva <= frva < exp_rva + exp_sz:
            fo = rva_to_off(frva, secs)
            exports[nm] = ("FWD", data[fo:data.index(b"\x00", fo)], oi)
        else:
            exports[nm] = ("RVA", frva, oi)
    return names, exports


def patch(raw: bytes) -> tuple[bytes, bool, int]:
    """Return (patched_bytes, modified, stub_rva)."""
    machine, opt, dd0, exp_rva, exp_sz, secs, text_sec, edata_sec = parse_pe(raw)
    eo = rva_to_off(exp_rva, secs)
    chars, ts, maj, minv, name_rva, base, nfuncs, nnames, funcs_rva, names_rva, ords_rva = struct.unpack_from(
        "<IIHHIIIIIII", raw, eo
    )
    dll_name_off = rva_to_off(name_rva, secs)
    dll_name = raw[dll_name_off:raw.index(b"\x00", dll_name_off)]

    func_rvas = list(struct.unpack_from(f"<{nfuncs}I", raw, rva_to_off(funcs_rva, secs)))
    name_rvas = list(struct.unpack_from(f"<{nnames}I", raw, rva_to_off(names_rva, secs)))
    ordinals = list(struct.unpack_from(f"<{nnames}H", raw, rva_to_off(ords_rva, secs)))

    name_entries = []
    for nr, oi in zip(name_rvas, ordinals):
        no = rva_to_off(nr, secs)
        nm = raw[no:raw.index(b"\x00", no)]
        if nm == EXPORT_NAME:
            return raw, False, func_rvas[oi]
        name_entries.append((nm, oi))

    forwarders = {}
    for idx, frva in enumerate(func_rvas):
        if exp_rva <= frva < exp_rva + exp_sz:
            fo = rva_to_off(frva, secs)
            forwarders[idx] = raw[fo:raw.index(b"\x00", fo)]

    stub = X64_STUB if machine == 0x8664 else X86_STUB
    _, t_va, t_vs, t_rp, t_rs, t_hdr = text_sec
    stub_off_in_sec = (t_vs + 15) & ~15
    if stub_off_in_sec + len(stub) > t_rs:
        raise ValueError("Insufficient .text padding for IsWindowArranged stub")
    stub_rva = t_va + stub_off_in_sec
    stub_foff = t_rp + stub_off_in_sec
    if any(b != 0 for b in raw[stub_foff:stub_foff + len(stub)]):
        raise ValueError(".text padding at stub target is not zeroed")

    data = bytearray(raw)
    data[stub_foff:stub_foff + len(stub)] = stub
    struct.pack_into("<I", data, t_hdr + 8, stub_off_in_sec + len(stub))

    new_ord = len(func_rvas)
    func_rvas.append(stub_rva)
    name_entries.append((EXPORT_NAME, new_ord))
    name_entries.sort(key=lambda item: item[0])

    _, e_va, _, e_rp, e_rs, e_hdr = edata_sec
    if exp_rva != e_va:
        raise ValueError(f"Expected export directory at section start ({exp_rva:#x} != {e_va:#x})")

    buf = bytearray()
    buf.extend(b"\x00" * 40)
    new_funcs_rva = e_va + len(buf)
    buf.extend(b"\x00" * (4 * len(func_rvas)))
    new_names_rva = e_va + len(buf)
    buf.extend(b"\x00" * (4 * len(name_entries)))
    new_ords_rva = e_va + len(buf)
    buf.extend(b"\x00" * (2 * len(name_entries)))
    if len(buf) % 4:
        buf.extend(b"\x00" * (4 - len(buf) % 4))

    new_dll_name_rva = e_va + len(buf)
    buf.extend(dll_name + b"\x00")

    for idx, fstr in forwarders.items():
        func_rvas[idx] = e_va + len(buf)
        buf.extend(fstr + b"\x00")

    new_name_rvas = []
    new_ords = []
    for nm, oi in name_entries:
        new_name_rvas.append(e_va + len(buf))
        new_ords.append(oi)
        buf.extend(nm + b"\x00")

    if len(buf) > e_rs:
        raise ValueError(f"Rebuilt .edata ({len(buf)} bytes) exceeds section raw size ({e_rs} bytes)")

    struct.pack_into(
        "<IIHHIIIIIII", buf, 0,
        chars, ts, maj, minv, new_dll_name_rva, base,
        len(func_rvas), len(name_entries),
        new_funcs_rva, new_names_rva, new_ords_rva,
    )
    struct.pack_into(f"<{len(func_rvas)}I", buf, new_funcs_rva - e_va, *func_rvas)
    struct.pack_into(f"<{len(new_name_rvas)}I", buf, new_names_rva - e_va, *new_name_rvas)
    struct.pack_into(f"<{len(new_ords)}H", buf, new_ords_rva - e_va, *new_ords)

    data[e_rp:e_rp + e_rs] = buf + b"\x00" * (e_rs - len(buf))
    struct.pack_into("<I", data, e_hdr + 8, len(buf))
    struct.pack_into("<II", data, dd0, e_va, len(buf))
    struct.pack_into("<I", data, opt + 64, 0)  # clear optional PE checksum
    return bytes(data), True, stub_rva


def main():
    if len(sys.argv) < 2:
        print(f"Usage: {sys.argv[0]} <user32.dll> [output.dll]", file=sys.stderr)
        sys.exit(2)
    src = Path(sys.argv[1])
    dst = Path(sys.argv[2]) if len(sys.argv) > 2 else src
    raw = src.read_bytes()
    patched, modified, stub_rva = patch(raw)
    if dst != src or modified:
        dst.write_bytes(patched)
    digest = hashlib.sha256(patched).hexdigest()
    state = "patched" if modified else "already-present"
    print(f"{state}: {dst} (IsWindowArranged @ {stub_rva:#x}, sha256={digest})")


if __name__ == "__main__":
    main()
