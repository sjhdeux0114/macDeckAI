#!/usr/bin/env python3
"""Unit tests for scripts/patch-dxmt-swapstate.py."""
import hashlib
import importlib.util
from pathlib import Path
import sys

root = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("dxmt_swap_patch", root / "scripts/patch-dxmt-swapstate.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

id_spec = importlib.util.spec_from_file_location("dxmt_id_patch", root / "scripts/patch-dxmt-identity.py")
id_mod = importlib.util.module_from_spec(id_spec)
id_spec.loader.exec_module(id_mod)

raw = Path(sys.argv[1]).read_bytes()
id_patched, _ = id_mod.patch(raw)

for label, base in [("raw-dxmt-0.80", raw), ("identity-patched-dxmt-0.80", id_patched)]:
    patched, locations, modified = mod.patch(base)
    assert modified, f"{label}: expected modification"
    assert len(patched) == len(base), f"{label}: size changed"
    allowed = {off + i for off in locations.values() for i in range(len(mod.REPLACEMENT))}
    diffs = [i for i, (a, b) in enumerate(zip(base, patched)) if a != b]
    assert diffs and all(i in allowed for i in diffs), f"{label}: unexpected diff offsets"
    for off in locations.values():
        assert patched[off:off + len(mod.REPLACEMENT)] == mod.REPLACEMENT
    again, locations2, modified2 = mod.patch(patched)
    assert not modified2 and again == patched and locations2 == locations, f"{label}: not idempotent"
    print(f"PASS: {label} (functions={locations}, sha256={hashlib.sha256(patched).hexdigest()})")

try:
    mod.patch(b"not-a-pe")
    raise AssertionError("Expected rejection of non-PE")
except ValueError:
    pass
print("PASS: invalid-input-rejection")
