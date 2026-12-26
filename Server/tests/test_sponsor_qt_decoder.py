"""Installed default Qt codec: real isolated decoder children and HTTP uploads."""
from pathlib import Path
import struct
import subprocess
import sys
import zlib

import pytest

from app.core.config import settings
from app.routers.sponsorship import limiter
from app.services import sponsor_asset_storage as storage
from app.services.sponsor_readiness import _decoder_ready
from tests.test_mvp08_sponsor_upload import authored_png, chunk, upload
from tests.test_sponsorship import operator, reset_ads


@pytest.fixture(autouse=True)
def default_codec(tmp_path, monkeypatch):
    pytest.importorskip("PySide6.QtGui")
    root = tmp_path / "qt-sponsor-assets"
    monkeypatch.setattr(settings, "SPONSOR_ASSET_DIRECTORY", str(root))
    monkeypatch.setattr(settings, "SPONSOR_IMAGE_DECODER_PYTHON", "")
    limiter.reset()
    _decoder_ready.cache_clear()
    return root


def png(raw, *, width=4, height=1, depth=8, color=6, interlace=0, compressed=None, extra=b""):
    return (storage.PNG_SIGNATURE
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, depth, color, 0, 0, interlace))
        + extra + chunk(b"IDAT", zlib.compress(raw, 9) if compressed is None else compressed)
        + chunk(b"IEND", b""))


def decode(body, *, block_pillow=False, block_qt=False):
    entry = str(Path(storage.__file__).resolve())
    if not block_pillow and not block_qt:
        command = [sys.executable, "-I", entry, "--decode"]
    else:
        # Remove provider imports only; the fallback still runs the actual Qt
        # image reader/writer, PNG validation, and child protocol unchanged.
        source = ("import builtins,runpy,sys; original=builtins.__import__; "
            "blocked=" + repr(tuple(name for name, blocked in (("PIL", block_pillow), ("PySide6", block_qt)) if blocked)) + "; "
            "builtins.__import__=lambda name,*a,**kw: (_ for _ in ()).throw(ImportError(name)) "
            "if name.split('.')[0] in blocked else original(name,*a,**kw); "
            "sys.argv=[" + repr(entry) + ",'--decode']; runpy.run_path(sys.argv[0],run_name='__main__')")
        command = [sys.executable, "-I", "-c", source]
    return subprocess.run(command, input=body, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, timeout=5, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def chunk_types(body):
    offset, kinds = 8, []
    while offset < len(body):
        size, kind = struct.unpack(">I4s", body[offset:offset + 8])
        kinds.append(kind)
        offset += size + 12
    return kinds


def test_real_qt_fallback_strips_metadata_preserves_rgba_and_does_not_need_application():
    from PySide6.QtGui import QImage, QGuiApplication
    source = png(b"\0" + bytes((30, 60, 90, 128)) * 4,
                 extra=chunk(b"tEXt", b"Comment\0private uploader metadata"))
    assert QGuiApplication.instance() is None
    result = decode(source, block_pillow=True)
    assert result.returncode == 0
    assert storage.png_bounds(result.stdout) == (4, 1)
    assert chunk_types(result.stdout) == [b"IHDR", b"IDAT", b"IEND"]
    assert b"private uploader metadata" not in result.stdout
    image = QImage.fromData(result.stdout, "PNG")
    assert image.pixelColor(0, 0).getRgb() == (30, 60, 90, 128)
    assert QGuiApplication.instance() is None


@pytest.mark.parametrize("body", [
    png(b"\0" + b"\x40" * 4, color=0),
    png(b"\0" + b"\x10\x20\x30" * 4, color=2),
    png(b"\0" + b"\x40\x80" * 4, color=4),
    png(b"\0\x50", color=3, depth=1,
        extra=chunk(b"PLTE", b"\x10\x20\x30\x40\x50\x60") + chunk(b"tRNS", b"\x00\xff")),
    png(b"\0" + b"\x40\x40" * 4, color=0, depth=16),
    png(b"\0" + b"\x10\x10\x20\x20\x30\x30\xff\xff" * 4, depth=16),
    png((b"\0" + b"\x10\x20\x30\xff") * 2 + b"\0" + b"\x10\x20\x30\xff" * 2,
        interlace=1),
    authored_png(4, 1), authored_png(1024, 256),
], ids=["gray8", "rgb8", "gray-alpha8", "palette1-transparent", "gray16", "rgba16", "adam7", "minimum", "maximum"])
def test_qt_decodes_supported_static_png_encodings_and_bounds(body):
    result = decode(body, block_pillow=True)
    assert result.returncode == 0
    assert storage.png_bounds(result.stdout) == storage.png_bounds(body)
    assert len(result.stdout) <= storage.MAX_UPLOAD_BYTES
    assert set(chunk_types(result.stdout)) == {b"IHDR", b"IDAT", b"IEND"}


RAW = b"\0" + b"\x10\x20\x30\xff" * 4
COMPRESSED = zlib.compress(RAW, 9)
UNSAFE = [
    ("bad-deflate", png(RAW, compressed=b"bad-deflate")),
    ("truncated-stream", png(RAW, compressed=COMPRESSED[:5])),
    ("truncated-adler", png(RAW, compressed=COMPRESSED[:-1])),
    ("missing-adler", png(RAW, compressed=COMPRESSED[:-4])),
    ("bad-adler", png(RAW, compressed=COMPRESSED[:-1] + bytes((COMPRESSED[-1] ^ 1,)))),
    ("trailing-deflate", png(RAW, compressed=COMPRESSED + b"extra")),
    ("concatenated-deflate", png(RAW, compressed=COMPRESSED + COMPRESSED)),
    ("missing-pixels", png(RAW[:-1])),
    ("extra-pixels", png(RAW + b"\0")),
    ("invalid-filter", png(b"\x05" + RAW[1:])),
    ("inflation-bomb", png(RAW, compressed=zlib.compress(b"\0" * (4 * 1024 * 1024), 9))),
    ("bad-depth", png(RAW, depth=3)),
    ("bad-color", png(RAW, color=5)),
    ("bad-interlace", png(RAW, interlace=2)),
    ("missing-palette", png(b"\0\x50", color=3, depth=1)),
    ("bad-crc", authored_png()[:-1] + b"\x00"),
    ("animation", authored_png()[:33] + chunk(b"acTL", struct.pack(">II", 2, 0)) + authored_png()[33:]),
    ("trailing-script", authored_png() + b"<script>bad</script>"),
    ("unknown-chunk", authored_png()[:33] + chunk(b"eXIf", b"metadata") + authored_png()[33:]),
    ("wrong-ratio", authored_png(400, 101)),
    ("too-wide", authored_png(1028, 257)),
    ("html", b"<html>no</html>"),
    ("svg", b"<svg></svg>"),
]


@pytest.mark.parametrize("body", [body for _, body in UNSAFE], ids=[name for name, _ in UNSAFE])
@pytest.mark.asyncio
async def test_default_runtime_rejects_corruption_without_registering_asset(test_client, operator, default_codec, body):
    response = await upload(test_client, operator[1], body)
    assert response.status_code == 422
    assert not default_codec.exists()


@pytest.mark.asyncio
async def test_default_status_upload_repeat_private_preview_and_storage_persist(test_client, operator, default_codec):
    status = (await test_client.get("/sponsorship/status")).json()
    assert status["upload_available"] and status["decoder_available"] and not status["causes"]
    first = await upload(test_client, operator[1])
    assert first.status_code == 201,first.text
    descriptor = first.json()
    repeated = await upload(test_client, operator[1], authored_png(metadata=False))
    assert repeated.status_code == 201 and repeated.json()["duplicate"]
    assert repeated.json()["sha256"] == descriptor["sha256"]
    preview = await test_client.get(descriptor["preview_url"], headers=operator[1])
    assert preview.status_code == 200 and b"Fictional owned upload fixture" not in preview.content
    assert set(chunk_types(preview.content)) == {b"IHDR", b"IDAT", b"IEND"}
    # A fresh isolated decoder process/runtime catalog reload retains identity.
    assert descriptor["sha256"] in storage.uploaded_catalog()
    assert (default_codec / descriptor["sha256"] / "image.png").read_bytes() == preview.content


@pytest.mark.parametrize("width,height", [(4, 1), (1024, 256)])
@pytest.mark.asyncio
async def test_default_http_minimum_and_maximum_dimensions(test_client, operator, width, height):
    response = await upload(test_client, operator[1], authored_png(width, height))
    assert response.status_code == 201,response.text
    assert (response.json()["width"],response.json()["height"]) == (width,height)
    assert response.json()["bytes"] <= storage.MAX_UPLOAD_BYTES


@pytest.mark.asyncio
async def test_default_http_media_type_and_stream_bounds(test_client, operator, default_codec):
    assert (await upload(test_client, operator[1], media_type="image/jpeg")).status_code == 415
    assert (await upload(test_client, operator[1], b"x" * (storage.MAX_UPLOAD_BYTES + 1))).status_code == 413
    async def oversized_stream():
        yield b"x" * 131072
        yield b"x" * 131073
    response = await test_client.post("/sponsorship/admin/assets", headers=dict(operator[1], **{"Content-Type":"image/png"}), content=oversized_stream())
    assert response.status_code == 413 and not default_codec.exists()


def test_no_decoder_backend_keeps_distinct_unavailable_exit():
    result = decode(storage.decoder_probe_png(), block_pillow=True, block_qt=True)
    assert result.returncode == 3 and not result.stdout


@pytest.mark.parametrize("compressed", [COMPRESSED[:-1], COMPRESSED[:-4], COMPRESSED + b"extra", COMPRESSED + COMPRESSED],
                         ids=["partial-adler", "missing-adler", "trailing-deflate", "concatenated-deflate"])
def test_explicit_installed_pillow_cannot_bypass_strict_pixel_stream(compressed):
    runtime = Path(__file__).resolve().parents[2] / ".codex-tools/postgresql15/pgAdmin 4/python/python.exe"
    assert runtime.is_file(),"Use the already installed isolated Pillow runtime"
    result = subprocess.run([str(runtime),"-I",str(Path(storage.__file__).resolve()),"--decode"],
        input=png(RAW,compressed=compressed),stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=5,
        creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    assert result.returncode == 2 and not result.stdout


@pytest.mark.parametrize("kind,code", [
    ("launch","SPONSOR_UPLOAD_DECODER_UNAVAILABLE"),
    ("timeout","SPONSOR_UPLOAD_DECODER_TIMEOUT"),
    ("crash","SPONSOR_UPLOAD_DECODE_FAILED"),
])
@pytest.mark.asyncio
async def test_decoder_service_failures_are_actionable_503_not_bad_image(test_client,operator,default_codec,monkeypatch,kind,code):
    def broken(*args,**kwargs):
        if kind=="launch":
            raise OSError("private decoder launch path must not be exposed")
        if kind=="timeout":
            raise subprocess.TimeoutExpired("private decoder command",5)
        return subprocess.CompletedProcess(args[0],1,stdout=b"",stderr=b"private native decoder crash")
    monkeypatch.setattr(storage.subprocess,"run",broken)
    response=await upload(test_client,operator[1])
    assert response.status_code==503
    detail=response.json()["detail"]
    assert detail["code"]==code and detail["message"] and detail["action"]
    assert "private" not in response.text and not default_codec.exists()


@pytest.mark.asyncio
async def test_readiness_distinguishes_decoder_timeout_with_recovery_action(test_client,monkeypatch):
    def timeout(*args,**kwargs):
        raise subprocess.TimeoutExpired("private decoder command",5)
    monkeypatch.setattr(storage.subprocess,"run",timeout)
    status=(await test_client.get("/sponsorship/status")).json()
    assert not status["decoder_available"] and not status["upload_available"]
    assert status["causes"][0]["code"]=="SPONSOR_UPLOAD_DECODER_TIMEOUT"
    assert status["causes"][0]["message"] and status["causes"][0]["action"]
