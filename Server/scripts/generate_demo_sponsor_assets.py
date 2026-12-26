"""Build owned, static fictional demo artwork; never downloads external assets."""
from pathlib import Path
import hashlib
import json
import struct
import zlib

ROOT = Path(__file__).resolve().parents[1] / "app" / "sponsor_assets"
BRANDS = [
    ("nova_circuit", "NOVA CIRCUIT", "FICTIONAL DEMO // ARENA BROADCAST", (29, 198, 216)),
    ("forgeworks", "FORGEWORKS STUDIO", "FICTIONAL DEMO // CREATE YOUR LEGACY", (222, 176, 92)),
    ("restwell", "RESTWELL LAB", "FICTIONAL DEMO // RECOVERY CENTER", (107, 202, 172)),
]
FONT = dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZ/-", [
    "01110100011000111111100011000110001", "11110100011000111110100011000111110",
    "01111100001000010000100001000001111", "11110100011000110001100011000111110",
    "11111100001000011110100001000011111", "11111100001000011110100001000010000",
    "01111100001000010111100011000101111", "10001100011000111111100011000110001",
    "11111001000010000100001000010011111", "00111000100001000010100101001001100",
    "10001100101010011000101001001010001", "10000100001000010000100001000011111",
    "10001110111010110101100011000110001", "10001110011010110011100011000110001",
    "01110100011000110001100011000101110", "11110100011000111110100001000010000",
    "01110100011000110001101011001001101", "11110100011000111110101001001010001",
    "01111100001000001110000010000111110", "11111001000010000100001000010000100",
    "10001100011000110001100011000101110", "10001100011000110001100010101000100",
    "10001100011000110101101011010101010", "10001100010101000100010101000110001",
    "10001100010101000100001000010000100", "11111000010001000100010001000011111",
    "00001000100001000100010000100010000", "00000000000000011111000000000000000",
]))


def generate():
    ROOT.mkdir(exist_ok=True)
    catalog = {}
    for key, name, subline, accent in BRANDS:
        pixels = bytearray(bytes((16, 23, 32)) * 1024 * 256)
        def rect(x, y, width, height, color):
            for py in range(max(0, y), min(256, y + height)):
                start, end = max(0, x), min(1024, x + width)
                if end > start:
                    pixels[(py * 1024 + start) * 3:(py * 1024 + end) * 3] = bytes(color) * (end - start)
        def label(x, y, value, scale, color):
            for character in value:
                pattern = FONT.get(character, "0" * 35)
                for row in range(7):
                    for col in range(5):
                        if pattern[row * 5 + col] == "1":
                            rect(x + col * scale, y + row * scale, scale, scale, color)
                x += scale * 6
        rect(0, 0, 11, 256, accent)
        rect(38, 207, 947, 1, (48, 62, 76))
        rect(897, 0, 127, 200, (26, 38, 50))
        rect(931, 35, 56, 56, accent)
        rect(937, 41, 44, 44, (16, 23, 32))
        label(43, 35, "ARENA // SPONSORSHIP", 2, accent)
        label(40, 82, name, 6, (235, 242, 248))
        label(43, 164, subline, 2, (162, 180, 197))
        label(43, 222, "ADVERTISEMENT / DEMO - NO COMMERCIAL CAMPAIGN", 2, (173, 186, 200))
        path = ROOT / (key + ".png")
        def chunk(kind, payload):
            return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload) & 0xffffffff)
        raw = b"".join(b"\0" + pixels[row * 3072:(row + 1) * 3072] for row in range(256))
        path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1024, 256, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))
        catalog[key] = {"file": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                        "width": 1024, "height": 256, "media_type": "image/png", "demo": True,
                        "license": "Original geometric artwork and fictional lettering created for this repository"}
    (ROOT / "catalog.json").write_text(json.dumps(catalog, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(catalog, indent=2))


if __name__ == "__main__":
    generate()
