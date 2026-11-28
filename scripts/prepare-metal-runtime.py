#!/usr/bin/env python3
"""Prepare a private, pinned Wine + DXMT runtime and a real Windows game."""
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess

root = Path(__file__).resolve().parent.parent
cache = root / ".cache/mac-runtime"
cache.mkdir(parents=True, exist_ok=True)
artifacts = [
    ("wine-steam10.tar.xz", "https://github.com/Sikarugir-App/Engines/releases/download/v1.0/WS12WineSikarugir10.0_8.tar.xz", "2a6bcf2a3bf13cddf825599b6bc1e3659cbf71e1282c6d77141a92f6ac8d4c68"),
    ("wine.tar.xz", "https://github.com/Gcenx/macOS_Wine_builds/releases/download/11.0_1/wine-stable-11.0_1-osx64.tar.xz", "b50dc50ec7f41d58b115a6b685d4d1315ba3c797bd3aa0f49213f2703cb82388"),
    ("dxmt.tar.gz", "https://github.com/3Shain/dxmt/releases/download/v0.80/dxmt-v0.80-builtin.tar.gz", "8f260e36b5739e68f3bad613381441385c4dc7b85b78ba8de653d5a6a264529d"),
    ("brogue.zip", "https://github.com/tmewett/BrogueCE/releases/download/v1.15.1/BrogueCE-1.15.1-windows-x86_64.zip", "29dcbae1791156a040c9125d0a28ae97d67a09b22a52266af1c65e2918bede5f")
]
for name, url, digest in artifacts:
    target = cache / name
    if not target.exists():
        temporary = target.with_suffix(target.suffix + ".part")
        subprocess.run(["curl", "-fL", "--retry", "2", "--connect-timeout", "20", "--max-time", "600", url, "-o", str(temporary)], check=True)
        temporary.rename(target)
    if hashlib.sha256(target.read_bytes()).hexdigest() != digest:
        raise RuntimeError(f"Checksum mismatch: {target}")
    print(f"SHA256 verified: {name}", flush=True)

for name, directory, marker in [
    ("wine-steam10.tar.xz", "wine-steam10", "wswine.bundle/bin/wine"),
    ("wine.tar.xz", "wine", "Wine Stable.app/Contents/Resources/wine/lib/libinotify.0.dylib"),
    ("dxmt.tar.gz", "dxmt", "v0.80/x86_64-windows/d3d11.dll"),
    ("brogue.zip", "games", "BrogueCE-windows/brogue.exe")
]:
    destination = cache / directory
    destination.mkdir(exist_ok=True)
    if not (destination / marker).exists():
        command = ["unzip", "-oq", str(cache / name), "-d", str(destination)] if name.endswith(".zip") else ["tar", "-xf", str(cache / name), "-C", str(destination)]
        subprocess.run(command, check=True)

resources = root / "dist/MacDeck.app/Contents/Resources"
runtime = resources / "Runtime"
if runtime.exists():
    shutil.rmtree(runtime)
shutil.copytree(cache / "wine-steam10/wswine.bundle", runtime, symlinks=True)
support = cache / "wine/Wine Stable.app/Contents/Resources/wine/lib"
for path in support.iterdir():
    if path.is_file() and (".dylib" in path.name or path.name.endswith(".so")):
        destination = runtime / "lib" / path.name
        if destination.is_symlink() or destination.exists(): destination.unlink()
        if path.is_symlink(): destination.symlink_to(path.readlink())
        else: shutil.copy2(path, destination)

for vulkan_link in ["libvulkan.1.dylib", "libvulkan.dylib"]:
    target = runtime / "lib" / vulkan_link
    if target.is_symlink() or target.exists():
        target.unlink()
    target.symlink_to("libMoltenVK.dylib")

for arch, expected_size in [("x86_64-windows", 237568), ("i386-windows", 225294)]:
    cached_wine_dxgi = cache / "wine-steam10/wswine.bundle/lib/wine" / arch / "dxgi.dll"
    backup_wine_dxgi = cache / "wine-original-dxgi" / arch / "dxgi.dll"
    if not cached_wine_dxgi.exists() or cached_wine_dxgi.stat().st_size != expected_size:
        if backup_wine_dxgi.exists() and backup_wine_dxgi.stat().st_size == expected_size:
            shutil.copy2(backup_wine_dxgi, cached_wine_dxgi)
        else:
            subprocess.run(["tar", "-xf", str(cache / "wine-steam10.tar.xz"), "-C", str(cache / "wine-steam10"), f"wswine.bundle/lib/wine/{arch}/dxgi.dll"], check=True)
    d3d12_dxgi_dir = runtime / "lib/wine/dxgi-d3d12" / arch
    d3d12_dxgi_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(cached_wine_dxgi, d3d12_dxgi_dir / "dxgi.dll")

dxmt = cache / "dxmt/v0.80"
for directory in ["x86_64-unix", "x86_64-windows", "i386-windows"]:
    for name in ["winemetal.so", "winemetal.dll", "d3d11.dll", "dxgi.dll", "d3d10core.dll"]:
        source = dxmt / directory / name
        if source.exists():
            shutil.copy2(source, runtime / "lib/wine" / directory / name)
            if name == "dxgi.dll" and directory in ("x86_64-windows", "i386-windows"):
                dxmt_dxgi_dir = runtime / "lib/wine/dxgi-dxmt" / directory
                dxmt_dxgi_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, dxmt_dxgi_dir / "dxgi.dll")

wine_bin = runtime / "bin/wine"
if wine_bin.exists():
    wine_bytes = wine_bin.read_bytes()
    plist_start = wine_bytes.find(b"<?xml version=\"1.0\" encoding=\"UTF-8\"?>")
    plist_end = wine_bytes.find(b"</plist>", plist_start)
    if plist_start != -1 and plist_end != -1:
        plist_end += len(b"</plist>\n")
        orig_len = plist_end - plist_start
        import plistlib
        info = plistlib.loads(wine_bytes[plist_start:plist_end])
        for key in ["LSUIElement", "LSBackgroundOnly", "CFBundleSignature", "CFBundleAllowMixedLocalizations", "CFBundleDevelopmentRegion", "CFBundleInfoDictionaryVersion"]:
            info.pop(key, None)
        info.update(
            LSApplicationCategoryType="public.app-category.games",
            LSSupportsGameMode=True,
            GCSupportsGameMode=True,
            NSMicrophoneUsageDescription="MacDeck games use the microphone.",
        )
        compact = plistlib.dumps(info).replace(b"\n", b"").replace(b"\t", b"")
        if len(compact) > orig_len:
            raise RuntimeError("Game Mode plist does not fit in Wine executable")
        patched_plist = compact + b" " * (orig_len - len(compact))
        wine_bin.write_bytes(wine_bytes[:plist_start] + patched_plist + wine_bytes[plist_end:])
        subprocess.run(["codesign", "--force", "--sign", "-", str(wine_bin)], check=True)

spec = importlib.util.spec_from_file_location("identity_patch", root / "scripts/patch-dxmt-identity.py")
patcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(patcher)
patched, functions = patcher.patch((dxmt / "x86_64-windows/d3d11.dll").read_bytes())
swap_spec = importlib.util.spec_from_file_location("swapstate_patch", root / "scripts/patch-dxmt-swapstate.py")
swap_patcher = importlib.util.module_from_spec(swap_spec)
swap_spec.loader.exec_module(swap_patcher)
patched, swap_functions, _ = swap_patcher.patch(patched)
(runtime / "lib/wine/x86_64-windows/d3d11.dll").write_bytes(patched)
u32_spec = importlib.util.spec_from_file_location("user32_patch", root / "scripts/patch-wine-user32.py")
u32_patcher = importlib.util.module_from_spec(u32_spec)
u32_spec.loader.exec_module(u32_patcher)
user32_patches = {}
for arch in ["x86_64-windows", "i386-windows"]:
    u32_path = runtime / "lib/wine" / arch / "user32.dll"
    u32_patched, _, u32_rva = u32_patcher.patch(u32_path.read_bytes())
    u32_path.write_bytes(u32_patched)
    user32_patches[arch] = {"export": "IsWindowArranged", "stubRVA": hex(u32_rva), "sha256": hashlib.sha256(u32_patched).hexdigest()}
ca_spec = importlib.util.spec_from_file_location("coreaudio_patch", root / "scripts/patch-wine-coreaudio.py")
ca_patcher = importlib.util.module_from_spec(ca_spec)
ca_spec.loader.exec_module(ca_patcher)
ca_path = runtime / "lib/wine/x86_64-unix/winecoreaudio.so"
ca_patched, ca_mod, ca_off = ca_patcher.patch(ca_path.read_bytes())
ca_path.write_bytes(ca_patched)
subprocess.run(["codesign", "--force", "--sign", "-", str(ca_path)], check=True)
coreaudio_patch = {"subtype": "kAudioUnitSubType_HALOutput", "offset": hex(ca_off), "sha256": hashlib.sha256(ca_patched).hexdigest()}
shutil.copytree(cache / "games/BrogueCE-windows", resources / "Games/BrogueCE-windows", dirs_exist_ok=True)
licenses = resources / "Licenses"
licenses.mkdir(exist_ok=True)
for source, name in [(cache / "games/BrogueCE-windows/LICENSE.txt", "Brogue-LICENSE.txt"),
                     (cache / "games/BrogueCE-windows/assets/LICENSE.txt", "Brogue-assets-LICENSE.txt"),
                     (root / "licenses/DXMT-MIT.txt", "DXMT-LICENSE.txt"),
                     (root / "licenses/Wine-LGPL-2.1.txt", "Wine-LGPL-2.1.txt"),
                     (root / "LICENSE", "MacDeck-GPL-3.0.txt")]:
    shutil.copy2(source, licenses / name)
shutil.copy2(root / "patches/dxmt-0.80-identity-rotation.patch", licenses / "DXMT-source-change.patch")
manifest = {"artifacts": [{"file": n, "url": u, "sha256": h} for n, u, h in artifacts],
            "dxmtSource": "https://github.com/3Shain/dxmt/tree/589adb780354b461645b29999cefaf533594ee99",
            "identityPatch": {"functions": functions, "sha256": hashlib.sha256(patched).hexdigest()},
            "swapContextStatePatch": {"functions": swap_functions, "sha256": hashlib.sha256(patched).hexdigest()},
            "user32IsWindowArrangedPatch": user32_patches,
            "coreAudioHALOutputPatch": coreaudio_patch,
            "d3d12Bridge": {
                "vulkan": "libvulkan.1.dylib -> libMoltenVK.dylib",
                "dxgi": "lib/wine/dxgi-d3d12/x86_64-windows/dxgi.dll",
                "sha256": hashlib.sha256((runtime / "lib/wine/dxgi-d3d12/x86_64-windows/dxgi.dll").read_bytes()).hexdigest()
            },
            "gameMode": True,
            "supportedTest": "Global DX11 Mode (DXMT to Metal) and DX12 Mode (VKD3D + MoltenVK to Metal)"}
(resources / "runtime-manifest.json").write_text(json.dumps(manifest, indent=2))
subprocess.run(["/usr/bin/python3", str(root / "scripts/prepare-gstreamer.py"), str(runtime)], check=True)
print("Prepared bundled Metal runtime and Windows game", flush=True)
