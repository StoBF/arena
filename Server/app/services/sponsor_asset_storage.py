"""Bounded immutable first-party PNG storage, separate from campaign approval.

The decoder entry point runs under an already installed Python runtime, using
Pillow or the server Control Center's Qt image codec. It imports no application
or database modules and never creates a Qt application or window.
"""
import hashlib
import io
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile
import zlib

MAX_UPLOAD_BYTES = 256 * 1024
MAX_WIDTH = 1024
MAX_HEIGHT = 256
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
HASH_PATTERN = re.compile(r"[0-9a-f]{64}")
ALLOWED_CHUNKS = {b"IHDR", b"PLTE", b"tRNS", b"IDAT", b"IEND", b"gAMA", b"sRGB", b"pHYs", b"cHRM", b"tEXt"}


class AssetError(ValueError):
    def __init__(self, code, status=422):
        self.code, self.status = code, status
        super().__init__(code)


def decoder_failure_details(code):
    details = {
        "SPONSOR_UPLOAD_DECODER_NOT_CONFIGURED": (
            "У налаштуваннях обрано недоступний обробник PNG.",
            "Перевірте цілісність серверного runtime або SPONSOR_IMAGE_DECODER_PYTHON; перезапустіть API."),
        "SPONSOR_UPLOAD_DECODER_UNAVAILABLE": (
            "Не вдалося запустити обробник PNG із Pillow або Qt.",
            "Перевірте цілісність серверного runtime або задайте наявний SPONSOR_IMAGE_DECODER_PYTHON; перезапустіть API."),
        "SPONSOR_UPLOAD_DECODER_TIMEOUT": (
            "Обробник PNG не завершив перевірку протягом 5 секунд.",
            "Дочекайтеся зменшення навантаження й повторіть завантаження. Якщо помилка повторюється, перевірте серверний runtime та перезапустіть API."),
        "SPONSOR_UPLOAD_DECODE_FAILED": (
            "Обробник PNG завершився з помилкою сервісу.",
            "Перевірте цілісність серверного runtime, перезапустіть API й повторіть завантаження."),
    }
    if code not in details:
        return {}
    message, action = details[code]
    return {"message": message, "action": action}


def png_bounds(body):
    """Cheap envelope/pixel bounds before handing bytes to the real decoder."""
    if not body or len(body) > MAX_UPLOAD_BYTES:
        raise AssetError("SPONSOR_UPLOAD_TOO_LARGE", 413)
    if len(body) < 45 or not body.startswith(PNG_SIGNATURE):
        raise AssetError("SPONSOR_UPLOAD_INVALID_PNG")
    if body[8:16] != b"\x00\x00\x00\rIHDR":
        raise AssetError("SPONSOR_UPLOAD_INVALID_PNG")
    width, height = struct.unpack(">II", body[16:24])
    if not (1 <= width <= MAX_WIDTH and 1 <= height <= MAX_HEIGHT and width == 4 * height):
        raise AssetError("SPONSOR_UPLOAD_DIMENSIONS")
    offset, seen_end, seen_data = 8, False, False
    while offset < len(body):
        if offset + 12 > len(body):
            raise AssetError("SPONSOR_UPLOAD_INVALID_PNG")
        size, kind = struct.unpack(">I4s", body[offset:offset + 8])
        end = offset + 12 + size
        if end > len(body):
            raise AssetError("SPONSOR_UPLOAD_INVALID_PNG")
        if kind in {b"acTL", b"fcTL", b"fdAT"}:
            raise AssetError("SPONSOR_UPLOAD_ANIMATION_FORBIDDEN")
        if kind not in ALLOWED_CHUNKS or (kind == b"tEXt" and size > 4096):
            raise AssetError("SPONSOR_UPLOAD_UNSUPPORTED_PNG_CHUNK")
        if zlib.crc32(body[offset + 4:end - 4]) & 0xFFFFFFFF != struct.unpack(">I", body[end - 4:end])[0]:
            raise AssetError("SPONSOR_UPLOAD_INVALID_PNG")
        if kind == b"IHDR" and offset != 8:
            raise AssetError("SPONSOR_UPLOAD_INVALID_PNG")
        seen_data = seen_data or kind == b"IDAT"
        if kind == b"IEND":
            if size or end != len(body):
                raise AssetError("SPONSOR_UPLOAD_INVALID_PNG")
            seen_end = True
        offset = end
    if not seen_end or not seen_data:
        raise AssetError("SPONSOR_UPLOAD_INVALID_PNG")
    return width, height


def _decode_pillow(body, width, height):
    import warnings
    from PIL import Image

    Image.MAX_IMAGE_PIXELS = MAX_WIDTH * MAX_HEIGHT
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        with Image.open(io.BytesIO(body)) as image:
            if image.format != "PNG" or image.size != (width, height) or getattr(image, "n_frames", 1) != 1:
                raise AssetError("SPONSOR_UPLOAD_INVALID_PNG")
            image.verify()
        with Image.open(io.BytesIO(body)) as image:
            image.load()
            # A fresh image drops all uploader metadata, ICC/text and animation.
            pixels = Image.frombytes("RGBA", image.size, image.convert("RGBA").tobytes())
            output = io.BytesIO()
            pixels.save(output, format="PNG", compress_level=9, optimize=False)
    return output.getvalue()


def _validate_pixel_stream(body, width, height):
    """Reject partial/extra deflate data before Qt's native PNG decoder.

    Bound the inflated scanlines from IHDR, including all seven Adam7 passes.
    A decoder's ability to recover a partial image is never upload validation.
    """
    depth, color, compression, filtering, interlace = body[24:29]
    depths = {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8), 4: (8, 16), 6: (8, 16)}
    if color not in depths or depth not in depths[color] or compression or filtering or interlace not in (0, 1):
        raise AssetError("SPONSOR_UPLOAD_INVALID_PNG")
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[color]
    passes = ((0, 0, 1, 1),) if not interlace else (
        (0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4),
        (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2))
    rows = []
    for x, y, dx, dy in passes:
        w, h = max(0, (width - x + dx - 1) // dx), max(0, (height - y + dy - 1) // dy)
        if w and h:
            rows.extend([1 + (w * channels * depth + 7) // 8] * h)
    expected = sum(rows)  # At most 2 MiB of RGBA16 plus bounded filter bytes.
    compressed, offset = [], 8
    while offset < len(body):
        size, kind = struct.unpack(">I4s", body[offset:offset + 8])
        if kind == b"IDAT":
            compressed.append(body[offset + 8:offset + 8 + size])
        offset += size + 12
    try:
        decoder = zlib.decompressobj()
        pixels = decoder.decompress(b"".join(compressed), expected + 1)
        if len(pixels) != expected or not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
            raise AssetError("SPONSOR_UPLOAD_INVALID_PNG")
    except zlib.error as exc:
        raise AssetError("SPONSOR_UPLOAD_INVALID_PNG") from exc
    offset = 0
    for size in rows:
        if pixels[offset] > 4:
            raise AssetError("SPONSOR_UPLOAD_INVALID_PNG")
        offset += size


def _decode_qt(body, width, height):
    from PySide6.QtCore import QByteArray, QBuffer, QIODevice
    from PySide6.QtGui import QImage, QImageReader, QImageWriter

    QImageReader.setAllocationLimit(8)  # MiB, in this isolated child only.
    data = QByteArray(body)
    source = QBuffer(data)
    source.open(QIODevice.OpenModeFlag.ReadOnly)
    reader = QImageReader(source, b"png")
    reader.setAutoTransform(False)
    image = reader.read()
    if (image.isNull() or reader.error() != QImageReader.ImageReaderError.UnknownError
            or (image.width(), image.height()) != (width, height)):
        raise AssetError("SPONSOR_UPLOAD_INVALID_PNG")
    rgba = image.convertToFormat(QImage.Format.Format_RGBA8888)
    clean = QImage(width, height, QImage.Format.Format_RGBA8888)
    if rgba.isNull() or clean.isNull() or rgba.bytesPerLine() != width * 4:
        raise AssetError("SPONSOR_UPLOAD_INVALID_PNG")
    # Copy only unpremultiplied RGBA pixels; discard uploader text/color/DPI.
    clean.bits()[:] = rgba.constBits()
    encoded = QByteArray()
    destination = QBuffer(encoded)
    destination.open(QIODevice.OpenModeFlag.WriteOnly)
    writer = QImageWriter(destination, b"png")
    writer.setCompression(100)  # Qt's PNG setting is 0..100, not zlib's 0..9.
    if not writer.write(clean):
        raise AssetError("SPONSOR_UPLOAD_INVALID_PNG")
    # Qt adds its own default DPI chunk. Canonical stored output carries only
    # critical pixel chunks, independent of source metadata or device defaults.
    encoded, chunks, offset = bytes(encoded), [], 8
    while offset < len(encoded):
        size, kind = struct.unpack(">I4s", encoded[offset:offset + 8])
        end = offset + size + 12
        if kind in (b"IHDR", b"IDAT", b"IEND"):
            chunks.append(encoded[offset:end])
        offset = end
    return PNG_SIGNATURE + b"".join(chunks)


def _decode_cli():
    body = sys.stdin.buffer.read(MAX_UPLOAD_BYTES + 1)
    width, height = png_bounds(body)
    # Pillow/libpng may recover a PNG whose pixel bytes are complete but its
    # Adler footer is missing. Both providers must enforce the same full stream.
    _validate_pixel_stream(body, width, height)
    try:
        canonical = _decode_pillow(body, width, height)
    except ImportError:
        # Qt is already required by the server operator GUI; no installation,
        # GUI process, network call or source/client dependency is introduced.
        canonical = _decode_qt(body, width, height)
    png_bounds(canonical)
    sys.stdout.buffer.write(canonical)


def decoder_probe_png():
    """Small real PNG for readiness to exercise the exact upload codec path."""
    def chunk(kind, value):
        return struct.pack(">I", len(value)) + kind + value + struct.pack(">I", zlib.crc32(kind + value) & 0xFFFFFFFF)
    return (PNG_SIGNATURE + chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 1, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(b"\0" + b"\x00\x40\x80\xff" * 4)) + chunk(b"IEND", b""))


def _settings():
    from app.core.config import settings
    return settings


def storage_root(*, required=False):
    raw = str(getattr(_settings(), "SPONSOR_ASSET_DIRECTORY", "")).strip()
    if not raw:
        # A normal server installation supports uploads too. Keep persistent
        # mutable assets outside both the application and packaged game source.
        raw = str(Path(__file__).resolve().parents[3] / "data" / "sponsorship")
    root = Path(raw)
    repository = Path(__file__).resolve().parents[3]
    forbidden = ("Server", "client", "scripts", ".git", ".codex-tools", ".codex-venv", ".agents", ".codex")
    if not root.is_absolute() or root.is_symlink():
        raise AssetError("SPONSOR_UPLOAD_STORAGE_REJECTED", 503)
    root = root.resolve()
    if root == repository or any(root == repository / name or root.is_relative_to(repository / name) for name in forbidden):
        raise AssetError("SPONSOR_UPLOAD_STORAGE_REJECTED", 503)
    if root.exists() and not root.is_dir():
        raise AssetError("SPONSOR_UPLOAD_STORAGE_REJECTED", 503)
    return root


def decoder_python():
    raw = str(getattr(_settings(), "SPONSOR_IMAGE_DECODER_PYTHON", "")).strip()
    executable = Path(raw or sys.executable)
    if not executable.is_absolute() or not executable.is_file():
        raise AssetError("SPONSOR_UPLOAD_DECODER_NOT_CONFIGURED", 503)
    return executable


def _entry(root, digest):
    if not HASH_PATTERN.fullmatch(digest):
        return None
    directory = root / digest
    image_path, metadata_path = directory / "image.png", directory / "metadata.json"
    try:
        if directory.is_symlink() or directory.resolve().parent != root or image_path.is_symlink() or metadata_path.is_symlink():
            return None
        if not image_path.is_file() or image_path.stat().st_size > MAX_UPLOAD_BYTES or metadata_path.stat().st_size > 2048:
            return None
        metadata = json.loads(metadata_path.read_text(encoding="utf8"))
        if not isinstance(metadata, dict):
            return None
        body = image_path.read_bytes()
        width, height = png_bounds(body)
        if (metadata.get("schema_version") != 1 or metadata.get("sha256") != digest
                or metadata.get("width") != width or metadata.get("height") != height
                or metadata.get("media_type") != "image/png" or metadata.get("bytes") != len(body)
                or metadata.get("canonicalized") is not True
                or not HASH_PATTERN.fullmatch(str(metadata.get("source_sha256", "")))
                or hashlib.sha256(body).hexdigest() != digest):
            return None
        return dict(metadata, path=image_path, uploaded=True, demo=False)
    except (OSError, ValueError, TypeError, AssetError):
        return None


def uploaded_catalog():
    try:
        root = storage_root()
        if root is None or not root.exists():
            return {}
        # Operator uploads, not client-controlled file paths; keep each read bounded.
        names = sorted(entry.name for entry in root.iterdir() if HASH_PATTERN.fullmatch(entry.name))
        if len(names) > 1000:
            return {}
        return {name: entry for name in names if (entry := _entry(root, name)) is not None}
    except (OSError, AssetError):
        return {}


def register_upload(body, actor_id):
    width, height = png_bounds(body)
    root = storage_root(required=True)
    executable = decoder_python()
    try:
        decoded = subprocess.run([str(executable), "-I", str(Path(__file__).resolve()), "--decode"],
            input=body, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=False)
    except subprocess.TimeoutExpired as exc:
        raise AssetError("SPONSOR_UPLOAD_DECODER_TIMEOUT", 503) from exc
    except OSError as exc:
        raise AssetError("SPONSOR_UPLOAD_DECODER_UNAVAILABLE", 503) from exc
    if decoded.returncode == 3:
        raise AssetError("SPONSOR_UPLOAD_DECODER_UNAVAILABLE", 503)
    if decoded.returncode == 2:
        raise AssetError("SPONSOR_UPLOAD_INVALID_PNG")
    if decoded.returncode != 0:
        raise AssetError("SPONSOR_UPLOAD_DECODE_FAILED", 503)
    canonical = decoded.stdout
    if png_bounds(canonical) != (width, height):
        raise AssetError("SPONSOR_UPLOAD_INVALID_PNG")
    digest = hashlib.sha256(canonical).hexdigest()
    source_digest = hashlib.sha256(body).hexdigest()
    metadata = dict(schema_version=1, sha256=digest, width=width, height=height,
        media_type="image/png", bytes=len(canonical), canonicalized=True,
        source_sha256=source_digest, uploaded_by_admin_user_id=actor_id)
    temporary = None
    try:
        root.mkdir(parents=True, exist_ok=True)
        final = root / digest
        duplicate = final.exists()
        if not duplicate:
            temporary = Path(tempfile.mkdtemp(prefix=".upload-", dir=root))
            for name, content in (("image.png", canonical), ("metadata.json", (json.dumps(metadata, sort_keys=True) + "\n").encode("utf8"))):
                with (temporary / name).open("xb") as stream:
                    stream.write(content)
                    stream.flush()
                    os.fsync(stream.fileno())
            try:
                temporary.rename(final)
                temporary = None
            except FileExistsError:
                duplicate = True
        entry = _entry(root, digest)
        if entry is None or entry["sha256"] != digest or (entry["width"], entry["height"]) != (width, height):
            raise AssetError("SPONSOR_UPLOAD_ASSET_CONFLICT", 409)
    except OSError as exc:
        raise AssetError("SPONSOR_UPLOAD_STORAGE_FAILED", 503) from exc
    finally:
        if temporary is not None:
            # Only the two names created in this positively scoped staging directory.
            for name in ("image.png", "metadata.json"):
                (temporary / name).unlink(missing_ok=True)
            temporary.rmdir()
    return {key: value for key, value in entry.items() if key not in {"path", "uploaded_by_admin_user_id"}} | {
        "asset_key": digest, "duplicate": duplicate, "submitted_sha256": source_digest,
        "preview_url": "/sponsorship/admin/assets/" + digest + ".png"}


if __name__ == "__main__":
    try:
        if sys.argv[1:] != ["--decode"]:
            raise AssetError("SPONSOR_UPLOAD_DECODE_FAILED")
        _decode_cli()
    except ImportError:
        sys.exit(3)
    except Exception:
        # Never copy decoder diagnostics or upload metadata into API logs.
        sys.exit(2)
