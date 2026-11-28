#!/usr/bin/env python3
"""Unit tests for scripts/patch-wine-coreaudio.py."""
import importlib.util
from pathlib import Path
import sys

root = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("patch_coreaudio", root / "scripts/patch-wine-coreaudio.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def verify(raw: bytes, label: str):
    patched, modified, offset = mod.patch(raw)
    assert modified, f"{label}: expected modification"
    assert len(patched) == len(raw), f"{label}: length changed"
    diffs = [i for i, (a, b) in enumerate(zip(raw, patched)) if a != b]
    assert diffs == [offset + 6, offset + 7, offset + 8, offset + 9], f"{label}: unexpected diff offsets {diffs}"
    assert raw[offset + 6:offset + 10] == b" fed" and patched[offset + 6:offset + 10] == b"laha"
    again, mod2, offset2 = mod.patch(patched)
    assert not mod2 and again == patched and offset2 == offset, f"{label}: not idempotent"
    print(f"PASS: {label} (offset={offset:#x}, 4 bytes changed)")


def main():
    # Synthetic: includes both get_audiounit AND a separate MIDI AUGraphAddNode DefaultOutput
    midi_seq = bytes.fromhex("48b8756f756120666564488985c0fdffff")
    synthetic = b"\x00" * 64 + mod.ORIGINAL_SEQ + b"\x90" * 32 + midi_seq + b"\x00" * 32
    verify(synthetic, "synthetic-with-midi")
    patched, _, _ = mod.patch(synthetic)
    assert midi_seq in patched, "MIDI DefaultOutput sequence must remain intact"
    for bad in [b"not-matching", mod.ORIGINAL_SEQ + mod.ORIGINAL_SEQ]:
        try:
            mod.patch(bad)
            raise AssertionError("Expected rejection")
        except ValueError:
            pass
    print("PASS: midi-preserved-and-invalid-rejected")
    for path_arg in sys.argv[1:]:
        p = Path(path_arg)
        verify(p.read_bytes(), str(p))


if __name__ == "__main__":
    main()
