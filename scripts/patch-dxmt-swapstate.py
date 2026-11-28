#!/usr/bin/env python3
"""Patch DXMT v0.80 SwapDeviceContextState to return safely instead of calling abort().

Chromium 142 / Electron 39 (e.g., Dub Night Live, Steam App ID 5099290) calls
ID3D11DeviceContext1::SwapDeviceContextState(pState, ppPreviousState) ~5s after
window show during GPU/ANGLE context transitions. DXMT v0.80's implementation
logs an unimplemented error and calls abort() (SIGABRT -> exit code 3).

This patch replaces both x86_64 template instantiations (ContextInternalState
and DeferredContextInternalState) with:
    test r8, r8
    je   +7
    mov  qword ptr [r8], 0
    ret
which safely zeroes *ppPreviousState (when non-null) and returns without aborting.
"""
import hashlib
import json
from pathlib import Path
import struct
import sys

ALLOWED_SHAS = {
    "7ca382af0eb32d8a432f6efb14d594fefb45673663be1f7e6682254bff885c47",  # raw DXMT v0.80 x64 d3d11.dll
    "cafb32ba2b58e2e8decc1d6feabccdc131e1bf186713b34913a98974f94a3f02",  # identity-patched DXMT v0.80 x64 d3d11.dll
}
TARGETS = (
    "_ZN4dxmt29MTLD3D11DeviceContextImplBaseINS_20ContextInternalStateEE22SwapDeviceContextStateEP22ID3DDeviceContextStatePS4_",
    "_ZN4dxmt29MTLD3D11DeviceContextImplBaseINS_28DeferredContextInternalStateEE22SwapDeviceContextStateEP22ID3DDeviceContextStatePS4_",
)
EXPECTED_PROLOGUE = bytes.fromhex("534883ec60")
# test r8, r8; je +7; mov qword ptr [r8], 0; ret
REPLACEMENT = bytes.fromhex("4d85c0740749c70000000000c3")


def find_target_offsets(data: bytes) -> dict[str, int]:
    if len(data) < 0x100 or data[:2] != b"MZ":
        raise ValueError("Invalid PE file")
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    if data[pe:pe + 4] != b"PE\0\0":
        raise ValueError("Invalid PE header")
    machine, count, _, symtable, symbols, optional, _ = struct.unpack_from("<HHIIIHH", data, pe + 4)
    if machine != 0x8664:
        raise ValueError("Only x64 is supported by this patch")
    section_start = pe + 24 + optional
    sections = [struct.unpack_from("<8sIIIIIIHHI", data, section_start + i * 40) for i in range(count)]
    strings = symtable + symbols * 18
    locations: dict[str, int] = {}
    i = 0
    while i < symbols:
        offset = symtable + i * 18
        rawname = data[offset:offset + 8]
        if rawname[:4] == b"\0\0\0\0":
            namepos = strings + struct.unpack_from("<I", rawname, 4)[0]
            name = data[namepos:data.index(0, namepos)].decode(errors="replace")
        else:
            name = rawname.rstrip(b"\0").decode(errors="replace")
        value, section, _, _, aux = struct.unpack_from("<IhHBB", data, offset + 8)
        if name in TARGETS:
            locations[name] = sections[section - 1][4] + value
        i += 1 + aux
    if len(locations) != len(TARGETS):
        raise ValueError(f"Expected both SwapDeviceContextState instantiations, found {len(locations)}")
    return locations


def patch(source: bytes):
    digest = hashlib.sha256(source).hexdigest()
    locations = find_target_offsets(source)
    if all(source[off:off + len(REPLACEMENT)] == REPLACEMENT for off in locations.values()):
        return source, locations, False
    if digest not in ALLOWED_SHAS:
        raise ValueError("Refusing a DLL other than the pinned DXMT v0.80 x64 build")
    data = bytearray(source)
    for name, file_offset in locations.items():
        if data[file_offset:file_offset + len(EXPECTED_PROLOGUE)] != EXPECTED_PROLOGUE:
            raise ValueError(f"Unexpected function prologue in {name}")
        data[file_offset:file_offset + len(REPLACEMENT)] = REPLACEMENT
    return bytes(data), locations, True


if __name__ == "__main__":
    source, destination = map(Path, sys.argv[1:])
    patched, locations, modified = patch(source.read_bytes())
    destination.write_bytes(patched)
    print(json.dumps({
        "modified": modified,
        "patchedSHA256": hashlib.sha256(patched).hexdigest(),
        "functions": locations,
        "scope": "SwapDeviceContextState zeroes *ppPreviousState if non-null and returns instead of abort()",
    }, indent=2))
