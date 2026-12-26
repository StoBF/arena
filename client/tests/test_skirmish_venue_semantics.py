"""Appearance repair cannot rewrite geometry, authoring or authoritative JSON."""
import hashlib
from pathlib import Path
import re
import unittest

WORKSPACE = Path(__file__).resolve().parents[2]


class SkirmishVenueSemantics(unittest.TestCase):
    def test_all_nonappearance_scene_properties_preserved(self):
        path = WORKSPACE / "client/scenes/combat/arenas/Arena_Skirmish_V2.tscn"
        keep = []
        for block in re.split(r"(?=^\[)", path.read_text(encoding="utf-8"), flags=re.M):
            header = block.split("\n", 1)[0]
            if header.startswith("[gd_scene"):
                continue  # Resource count changes; scene UID stays checked below.
            if header.startswith("[ext_resource") and 'type="Shader"' in header:
                continue
            if header.startswith("[sub_resource") and re.search(r'type="(?:\w*Material\w*|Shader|Environment)"', header):
                continue
            if header.startswith("[node") and 'type="WorldEnvironment"' in header:
                continue
            keep.append(block.strip())
        digest = hashlib.sha256("\n\n".join(keep).encode()).hexdigest()
        self.assertEqual(len(keep), 84)
        self.assertEqual(digest, "7da355da00c20550e5629941f4d0a6d0f361c33c4a75cbd7fa79a921e2f6873e")
        self.assertIn('uid="uid://0wnp6jdomwh4"', path.read_text(encoding="utf-8").splitlines()[0])

    def test_existing_arena_json_files_not_rewritten(self):
        for relative, expected in {
            "Server/data/combat_v2/arenas/arena_skirmish_v2.json": "d673c7211e9d792ae089fd92c629a7f715df91ce31d91c04052be7953e3a5d54",
            "client/generated/arenas/arena_skirmish_v2.json": "9950412840396cf65f34242a22393148de93263e06bff52023092c0e8c897e2b",
        }.items():
            with self.subTest(path=relative):
                self.assertEqual(hashlib.sha256((WORKSPACE / relative).read_bytes()).hexdigest(), expected)


if __name__ == "__main__":
    unittest.main()
