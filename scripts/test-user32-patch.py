#!/usr/bin/env python3
"""Unit tests for scripts/patch-wine-user32.py."""
import importlib.util
from pathlib import Path
import struct
import sys

root = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("patch_user32", root / "scripts/patch-wine-user32.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def make_synthetic_user32(is_64: bool) -> bytes:
    buf = bytearray(0x4000)
    buf[0:2] = b"MZ"
    buf[0x40:0x40 + len(mod.WINE_BUILTIN_MARKER)] = mod.WINE_BUILTIN_MARKER
    pe = 0x80
    struct.pack_into("<I", buf, 0x3C, pe)
    buf[pe:pe + 4] = b"PE\x00\x00"
    machine = 0x8664 if is_64 else 0x014C
    optsz = 0xF0 if is_64 else 0xE0
    struct.pack_into("<HH", buf, pe + 4, machine, 2)
    struct.pack_into("<HH", buf, pe + 20, optsz, 0x2022)
    opt = pe + 24
    struct.pack_into("<H", buf, opt, 0x20B if is_64 else 0x10B)
    dd0 = opt + (112 if is_64 else 96)

    # .text at va=0x1000 rp=0x1000 vs=0x20 rs=0x1000
    sec0 = opt + optsz
    buf[sec0:sec0 + 8] = b".text\x00\x00\x00"
    struct.pack_into("<IIII", buf, sec0 + 8, 0x20, 0x1000, 0x1000, 0x1000)
    buf[0x1000:0x1004] = b"\x90\x90\x90\xc3"

    # .edata at va=0x2000 rp=0x2000 rs=0x1000
    sec1 = sec0 + 40
    buf[sec1:sec1 + 8] = b".edata\x00\x00"
    e_va, e_rp = 0x2000, 0x2000
    eb = bytearray(40)
    funcs_rva = e_va + len(eb)
    eb.extend(struct.pack("<III", 0x1000, 0x1004, 0))  # 3 funcs, #2 forwarder
    names_rva = e_va + len(eb)
    eb.extend(b"\x00" * 12)
    ords_rva = e_va + len(eb)
    eb.extend(struct.pack("<HHH", 0, 1, 2))
    dll_rva = e_va + len(eb); eb.extend(b"user32.dll\x00")
    fwd_rva = e_va + len(eb); eb.extend(b"NTDLL.DefDlgProcA\x00")
    struct.pack_into("<I", eb, (funcs_rva - e_va) + 8, fwd_rva)
    n0 = e_va + len(eb); eb.extend(b"AlphaFunc\x00")
    n1 = e_va + len(eb); eb.extend(b"DefDlgProcA\x00")
    n2 = e_va + len(eb); eb.extend(b"ZetaFunc\x00")
    struct.pack_into("<III", eb, names_rva - e_va, n0, n1, n2)
    struct.pack_into("<IIHHIIIIIII", eb, 0, 0, 1, 0, 0, dll_rva, 1502, 3, 3, funcs_rva, names_rva, ords_rva)
    buf[e_rp:e_rp + len(eb)] = eb
    struct.pack_into("<IIII", buf, sec1 + 8, len(eb), e_va, 0x1000, e_rp)
    struct.pack_into("<II", buf, dd0, e_va, len(eb))
    return bytes(buf)


def verify_patch(raw: bytes, expected_stub: bytes, label: str):
    orig_names, orig_exports = mod.list_exports(raw)
    patched, modified, stub_rva = mod.patch(raw)
    assert modified, f"{label}: expected modification"
    assert len(patched) == len(raw), f"{label}: file size changed"
    new_names, new_exports = mod.list_exports(patched)
    assert new_names == sorted(new_names), f"{label}: export names not ASCII sorted"
    assert mod.EXPORT_NAME in new_exports, f"{label}: IsWindowArranged missing"
    assert len(new_names) == len(orig_names) + 1
    for k, v in orig_exports.items():
        assert new_exports[k] == v, f"{label}: existing export {k} altered: {v} vs {new_exports[k]}"
    _, _, _, _, _, secs, _, _ = mod.parse_pe(patched)
    off = mod.rva_to_off(stub_rva, secs)
    assert patched[off:off + len(expected_stub)] == expected_stub, f"{label}: unexpected stub bytes"
    again, mod2, stub_rva2 = mod.patch(patched)
    assert not mod2 and again == patched and stub_rva2 == stub_rva, f"{label}: not idempotent"
    print(f"PASS: {label} (exports={len(new_names)}, stub@{stub_rva:#x})")


def main():
    verify_patch(make_synthetic_user32(True), mod.X64_STUB, "synthetic-x64")
    verify_patch(make_synthetic_user32(False), mod.X86_STUB, "synthetic-x86")
    for bad in [b"not a pe", b"MZ" + b"\x00" * 300]:
        try:
            mod.patch(bad)
            raise AssertionError("Expected rejection of invalid PE")
        except ValueError:
            pass
    print("PASS: invalid-input-rejection")
    for path_arg in sys.argv[1:]:
        p = Path(path_arg)
        raw = p.read_bytes()
        machine, *_ = mod.parse_pe(raw)
        verify_patch(raw, mod.X64_STUB if machine == 0x8664 else mod.X86_STUB, str(p))


if __name__ == "__main__":
    main()
