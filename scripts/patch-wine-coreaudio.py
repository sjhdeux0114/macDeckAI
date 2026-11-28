#!/usr/bin/env python3
"""Patch Wine 10.0 winecoreaudio.so get_audiounit to use kAudioUnitSubType_HALOutput.

WS12WineSikarugir10.0_8's winecoreaudio.so hardcodes kAudioUnitSubType_DefaultOutput
('def ') inside get_audiounit(), which unconditionally fails with
kAudioUnitErr_InvalidProperty (-10879 / 0xffffd581) when enabling input I/O for
microphone capture (eCapture). Upstream Wine 11.0 uses kAudioUnitSubType_HALOutput
('ahal'), which supports both output (eRender) and microphone capture (eCapture)
with explicit kAudioOutputUnitProperty_CurrentDevice selection.

This patch replaces only the exact 21-byte get_audiounit component description
instruction sequence (4 changed bytes: 'def ' -> 'ahal'), leaving the separate
MIDI AUGraphAddNode DefaultOutput intact.
"""
import hashlib
from pathlib import Path
import subprocess
import sys

# movabsq $0x6465662061756f75, %rax ; movq %rax, -0x30(%rbp) ; movl $0x6170706c, -0x28(%rbp)
ORIGINAL_SEQ = bytes.fromhex("48b8756f756120666564488945d0c745d86c707061")
# movabsq $0x6168616c61756f75, %rax ; movq %rax, -0x30(%rbp) ; movl $0x6170706c, -0x28(%rbp)
PATCHED_SEQ = bytes.fromhex("48b8756f75616c616861488945d0c745d86c707061")


def patch(raw: bytes) -> tuple[bytes, bool, int]:
    """Return (patched_bytes, modified, offset)."""
    orig_count = raw.count(ORIGINAL_SEQ)
    patched_count = raw.count(PATCHED_SEQ)
    if orig_count == 0 and patched_count == 1:
        return raw, False, raw.index(PATCHED_SEQ)
    if orig_count != 1:
        raise ValueError(
            f"Expected exactly 1 get_audiounit DefaultOutput sequence (found orig={orig_count}, patched={patched_count})"
        )
    offset = raw.index(ORIGINAL_SEQ)
    out = raw[:offset] + PATCHED_SEQ + raw[offset + len(ORIGINAL_SEQ):]
    return out, True, offset


def main():
    if len(sys.argv) < 2:
        print(f"Usage: {sys.argv[0]} <winecoreaudio.so> [output.so]", file=sys.stderr)
        sys.exit(2)
    src = Path(sys.argv[1])
    dst = Path(sys.argv[2]) if len(sys.argv) > 2 else src
    raw = src.read_bytes()
    patched, modified, offset = patch(raw)
    if dst != src or modified:
        dst.write_bytes(patched)
        subprocess.run(["codesign", "--force", "--sign", "-", str(dst)], check=True)
    digest = hashlib.sha256(patched).hexdigest()
    state = "patched" if modified else "already-present"
    print(f"{state}: {dst} (offset={offset:#x}, sha256={digest})")


if __name__ == "__main__":
    main()
