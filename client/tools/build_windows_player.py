"""Build the ordinary Windows x64 release into a new directory, without a QA profile."""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile

PROJECT = Path(__file__).resolve().parents[1]
TOOLS = PROJECT.parent / ".codex-tools"
EDITOR = TOOLS / "godot-4.5-stable/Godot_v4.5-stable_win64_console.exe"
TEMPLATE = TOOLS / "godot-4.5-windows-release/windows_release_x86_64.exe"
EXE = "ArenaTheGrid.exe"
PCK = "ArenaTheGrid.pck"
EXCLUDED = {"server", "tests", "tools", "experiments", "debug_fixtures", "docs"}
MUST_LOAD = (
    "project.binary", "scenes/Main.tscn", "autoload/ServerConfig.gd",
    "scenes/auth/LoginScene.tscn", "scenes/auth/NetworkSettingsDialog.gd",
    "scenes/hub/PlayerHubScene.tscn", "scenes/arena/ArenaScene.tscn",
    "scripts/arena/ArenaLobbyPanel.gd", "scripts/arena/ArenaPlanningPanel.gd",
    "scripts/arena/ArenaTacticMoments.gd", "scenes/debug/CombatReplayScene.tscn",
    "scripts/combat_replay/CombatReplayController.gd", "scripts/combat_replay/ReplayCombatant3D.gd",
)


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def windows_manifest(path, *, restore=None):
    """Keep the official 4.5 RT_MANIFEST when Godot rewrites the icon and version.

    Only the new, unsigned export is eligible for restoration. Verification of
    an extracted build is read-only. Do not invent a manifest or request elevation.
    """
    from ctypes import c_void_p, c_wchar_p, c_uint, c_ushort, c_int
    dll = ctypes.WinDLL("kernel32", use_last_error=True)

    def api(name, result, *args):
        fn = getattr(dll, name)
        fn.argtypes, fn.restype = args, result
        return fn

    def checked(value):
        if not value:
            raise ctypes.WinError(ctypes.get_last_error())
        return value

    # Read as data, never execute a module from the destination.
    handle = checked(api("LoadLibraryExW", c_void_p, c_wchar_p, c_void_p, c_uint)(str(path), None, 2))
    try:
        resource = api("FindResourceW", c_void_p, c_void_p, c_void_p, c_void_p)(handle, 1, 24)
        if resource:
            size = checked(api("SizeofResource", c_uint, c_void_p, c_void_p)(handle, resource))
            loaded = checked(api("LoadResource", c_void_p, c_void_p, c_void_p)(handle, resource))
            data = ctypes.string_at(checked(api("LockResource", c_void_p, c_void_p)(loaded)), size)
            if b"Microsoft.Windows.Common-Controls" not in data or b"longPathAware" not in data:
                raise ValueError("Unexpected Windows activation manifest")
            return data
        if restore is None or ctypes.get_last_error() not in (1813, 1814):
            raise ValueError("Missing Windows activation manifest")
    finally:
        checked(api("FreeLibrary", c_int, c_void_p)(handle))
    update = checked(api("BeginUpdateResourceW", c_void_p, c_wchar_p, c_int)(str(path), False))
    end = api("EndUpdateResourceW", c_int, c_void_p, c_int)
    try:
        put = api("UpdateResourceW", c_int, c_void_p, c_void_p, c_void_p, c_ushort, c_void_p, c_uint)
        checked(put(update, 24, 1, 0, restore, len(restore)))
    except BaseException:
        end(update, True)
        raise
    checked(end(update, False))
    return windows_manifest(path)


def read_index(stream):
    # Standard standalone Godot 4.5 PCK v3; no encrypted, sparse or patch packs.
    magic, version, major, minor, _, flags, base, directory = struct.unpack("<4s5I2Q", stream.read(40))
    if (magic, version, major, minor) != (b"GDPC", 3, 4, 5) or flags & ~2:
        raise ValueError("Expected standalone, unencrypted Godot 4.5 PCK v3")
    stream.seek(directory)
    count, = struct.unpack("<I", stream.read(4))
    index = {}
    for _ in range(count):
        length, = struct.unpack("<I", stream.read(4))
        if not 0 < length < 65536:
            raise ValueError("Invalid resource path length")
        path = stream.read(length).rstrip(b"\0").decode().removeprefix("res://")
        offset, size, _, entry_flags = struct.unpack("<QQ16sI", stream.read(36))
        parts = path.lower().split("/")
        if (parts[0] in EXCLUDED or {"", "..", "."}.intersection(parts) or "\\" in path
                or ":" in path or parts[-1].startswith(".env") or path in index
                or path.lower().endswith((".log", ".pfx", ".key", ".pem", ".sql", ".py", ".bat", ".exe"))
                or entry_flags or base + offset + size > directory):
            raise ValueError(f"Forbidden or invalid player resource: {path}")
        index[path] = (base + offset, size)
    return index


def verify(out):
    exe, pck = out / EXE, out / PCK
    manifest = windows_manifest(exe)
    with exe.open("rb") as stream:
        stream.seek(60)
        stream.seek(struct.unpack("<I", stream.read(4))[0])
        if stream.read(6) != b"PE\0\0\x64\x86":
            raise ValueError("Not an x86_64 Windows executable")
    with pck.open("rb") as stream:
        entries = read_index(stream)
        # Raw FileAccess assets cannot rely on scene dependency discovery.
        registry = "assets/icons/catalog_registry.json"
        raw = {registry, "config/dev.json", "locales/uk.json", "locales/en.json", "locales/pl.json"}
        raw.update(p.relative_to(PROJECT).as_posix() for p in (PROJECT / "generated/arenas").glob("*.json"))
        if raw != {name for name in entries if name.lower().endswith(".json")}:
            raise ValueError("PCK has missing or unapproved JSON: " + str(raw ^ {p for p in entries if p.lower().endswith(".json")}))
        for path in raw:
            offset, length = entries[path]
            stream.seek(offset)
            data = (PROJECT / path).read_bytes()
            if length != len(data) or stream.read(length) != data:
                raise ValueError(f"PCK does not reflect current {path}")
            json.loads(data)
        catalog = json.loads((PROJECT / registry).read_bytes())
        icons = {p.removeprefix("res://") for section in catalog.values() if isinstance(section, dict)
                 for p in section.values()}
        for name in {*MUST_LOAD, *icons}:
            if not any(name + suffix in entries for suffix in ("", ".remap", ".import")):
                raise ValueError(f"Missing scene, script or icon: {name}")
    return {"files": {p.name: sha(p) for p in (exe, pck)}, "resources": len(entries),
            "json": sorted(raw), "catalog_icons": len(icons),
            "windows_manifest_sha256": hashlib.sha256(manifest).hexdigest()}


def export(out):
    if out.exists() or PROJECT in out.parents:
        raise ValueError("Choose a new output directory outside client/")
    source = json.loads(TEMPLATE.with_name("provenance.json").read_bytes())
    expected = next(m["sha256"] for m in source["members"] if Path(m["path"]).name == TEMPLATE.name)
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="arena-export-", dir=out.parent) as temp:
        work = Path(temp)
        env = dict(os.environ, APPDATA=str(work / "profile"), LOCALAPPDATA=str(work / "local"))
        env.pop("ARENA_DEMO_CONFIG", None)
        target = work / "profile/Godot/export_templates/4.5.stable" / TEMPLATE.name
        target.parent.mkdir(parents=True)
        shutil.copyfile(TEMPLATE, target)
        if sha(target) != expected:
            raise ValueError("Godot Windows release template failed provenance check")
        stage = work / "player"
        stage.mkdir()
        subprocess.run([EDITOR, "--headless", "--path", PROJECT, "--export-release",
                        "Windows Desktop", stage / EXE], env=env, check=True, timeout=1800)
        if {p.name for p in stage.iterdir()} != {EXE, PCK}:
            raise ValueError("Expected only the release executable and adjacent PCK")
        original = windows_manifest(target)
        if windows_manifest(stage / EXE, restore=original) != original:
            raise ValueError("Export changed the official Windows manifest")
        receipt = verify(stage)
        stage.rename(out)
        return receipt


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="New player directory, or extracted copy to verify")
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    print(json.dumps((verify if args.verify_only else export)(args.out.resolve()), indent=2))
