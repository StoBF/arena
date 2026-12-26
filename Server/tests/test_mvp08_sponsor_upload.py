"""Real PostgreSQL/ASGI upload and review gates; no graphical acceptance claim."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import struct
from uuid import uuid4
import zlib

import pytest
from sqlalchemy import func, select

from app.core.config import settings
from app.database.models.sponsorship import SponsorAdminAction, SponsorCreative
from app.database.models.user import User
from app.routers.sponsorship import limiter
from app.schemas.sponsorship import CreativeIn
from app.services import sponsor_asset_storage as storage
from app.services.sponsorship import asset_catalog
from app.utils.jwt import create_access_token
from tests.test_sponsorship import operator, reset_ads


def chunk(kind, body):
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)


def authored_png(width=400, height=100, *, metadata=True, invalid_pixels=False):
    """Reproducible fictional geometric fixture; this is not an image decoder."""
    rows = b"".join(b"\0" + bytes((22, 64 + y % 96, 142, 255)) * width for y in range(height))
    body = b"bad-deflate" if invalid_pixels else zlib.compress(rows, 9)
    return (storage.PNG_SIGNATURE + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
        + (chunk(b"tEXt", b"Comment\0Fictional owned upload fixture") if metadata else b"")
        + chunk(b"IDAT", body) + chunk(b"IEND", b""))


@pytest.fixture(autouse=True)
def configured_storage(tmp_path, monkeypatch):
    root = tmp_path / "sponsor-owned-assets"
    decoder = Path(__file__).resolve().parents[2] / ".codex-tools/postgresql15/pgAdmin 4/python/python.exe"
    assert decoder.is_file(), "Use the already installed, explicitly configured Pillow runtime"
    monkeypatch.setattr(settings, "SPONSOR_ASSET_DIRECTORY", str(root))
    monkeypatch.setattr(settings, "SPONSOR_IMAGE_DECODER_PYTHON", str(decoder))
    limiter.reset()  # Independent API cases, not a disabled production limiter.
    return root


async def upload(client, headers, body=None, *, media_type="image/png"):
    return await client.post("/sponsorship/admin/assets", headers=dict(headers, **{"Content-Type": media_type}),
        content=authored_png() if body is None else body)


async def draft(client, headers, asset_key, *, creative_status=201):
    code = "upload_" + uuid4().hex
    sponsor = await client.post("/sponsorship/admin/sponsors", headers=headers,
        json={"code": code, "display_name": "Fictional Upload Studio", "category": "demo", "demo": True})
    assert sponsor.status_code == 201, sponsor.text
    now = datetime.now(timezone.utc)
    campaign = await client.post("/sponsorship/admin/campaigns", headers=headers, json={
        "sponsor_id": sponsor.json()["id"], "code": code, "name": "Fictional Upload Campaign",
        "starts_at": (now - timedelta(minutes=1)).isoformat(), "ends_at": (now + timedelta(days=1)).isoformat(),
        "placement_codes": ["prematch_card", "arena_wall", "result_credit", "replay_overlay", "hub_banner"],
        "locales": ["en"], "priority": 100})
    assert campaign.status_code == 201, campaign.text
    creative = await client.post("/sponsorship/admin/creatives", headers=headers, json={
        "campaign_id": campaign.json()["id"], "format": "image", "asset_key": asset_key,
        "alt_text": "Fictional owned blue arena banner", "locale": "en"})
    assert creative.status_code == creative_status, creative.text
    return campaign.json(), creative.json()


@pytest.mark.asyncio
async def test_custom_upload_canonical_hash_private_preview_repeat_and_review(test_client, operator, test_user_token,
        async_session, configured_storage):
    headers = operator[1]
    response = await upload(test_client, headers)
    assert response.status_code == 201, response.text
    first = response.json()
    assert first["canonicalized"] is True and first["duplicate"] is False
    assert (first["width"], first["height"]) == (400, 100)
    assert first["sha256"] == first["asset_key"] and first["source_sha256"] == hashlib.sha256(authored_png()).hexdigest()
    assert first["sha256"] != first["source_sha256"]
    assert not any(key in first for key in ("path", "uploaded_by_admin_user_id"))
    private = await test_client.get(first["preview_url"], headers=headers)
    assert private.status_code == 200 and private.headers["cache-control"] == "no-store"
    assert hashlib.sha256(private.content).hexdigest() == first["sha256"]
    assert b"Fictional owned upload fixture" not in private.content
    player = {"Authorization": "Bearer " + test_user_token}
    assert (await test_client.get(first["preview_url"], headers=player)).status_code == 403
    public_url = "/sponsorship/assets/" + first["sha256"] + ".png"
    assert (await test_client.get(public_url)).status_code == 404
    repeat = await upload(test_client, headers)
    assert repeat.status_code == 201 and repeat.json()["duplicate"] is True
    assert len(list(configured_storage.iterdir())) == 1
    assert repeat.json()["sha256"] == first["sha256"]
    campaign, creative = await draft(test_client, headers, first["asset_key"])
    assert creative["moderation_status"] == "pending_review" and creative["content_hash"] == first["sha256"]
    assert (await test_client.get(public_url)).status_code == 404
    public = await test_client.post("/sponsorship/presentations", headers=player, json={"context": "hub"})
    assert all(item["fallback"] for item in public.json()["placements"])
    failed = await test_client.post(f'/sponsorship/admin/campaigns/{campaign["id"]}/transition', headers=headers,
        json={"expected_version": campaign["version"], "status": "pending_review"})
    assert failed.status_code == 200
    campaign = failed.json()
    failed = await test_client.post(f'/sponsorship/admin/campaigns/{campaign["id"]}/transition', headers=headers,
        json={"expected_version": campaign["version"], "status": "approved"})
    assert failed.status_code == 409
    review = await test_client.post(f'/sponsorship/admin/creatives/{creative["id"]}/review', headers=headers,
        json={"expected_version": creative["version"], "status": "approved", "review_note": "Reviewed fictional local PNG"})
    assert review.status_code == 200
    for status in ("approved", "active"):
        response = await test_client.post(f'/sponsorship/admin/campaigns/{campaign["id"]}/transition', headers=headers,
            json={"expected_version": campaign["version"], "status": status})
        assert response.status_code == 200, response.text
        campaign = response.json()
    public = await test_client.post("/sponsorship/presentations", headers=player, json={"context": "hub"})
    advertised = next(item for item in public.json()["placements"] if item["code"] == "hub_banner")
    assert advertised["creative"]["sha256"] == first["sha256"] and advertised["fallback"] is False
    served = await test_client.get(public_url)
    assert served.status_code == 200 and served.content == private.content
    assert "immutable" in served.headers["cache-control"]
    # Existing review/version rules remain authoritative; there is no update-image endpoint.
    assert (await test_client.patch(f'/sponsorship/admin/creatives/{creative["id"]}', headers=headers,
        json={"asset_key": "nova_circuit"})).status_code in (404, 405)
    assert await async_session.scalar(select(func.count()).select_from(SponsorAdminAction).where(
        SponsorAdminAction.action == "upload_asset")) == 2
    assert (await async_session.get(SponsorCreative, creative["id"])).content_hash == first["sha256"]


@pytest.mark.parametrize("role", ["user", "moderator", "revoked"])
@pytest.mark.asyncio
async def test_upload_and_private_preview_require_current_admin(test_client, operator, async_session, role, configured_storage):
    uid, stale_admin = operator
    current = await async_session.get(User, uid)
    current.role = "user" if role == "revoked" else role
    await async_session.commit()
    # Revoked case intentionally keeps its former admin JWT.
    headers = stale_admin if role == "revoked" else {
        "Authorization": "Bearer " + create_access_token({"sub": str(uid), "role": role})}
    assert (await upload(test_client, headers)).status_code == 403
    assert (await test_client.get("/sponsorship/admin/assets/" + "a" * 64 + ".png", headers=headers)).status_code == 403
    for endpoint, payload in (
        ("/sponsorship/admin/creatives/1/review", {"expected_version": 1, "status": "approved", "review_note": "Unauthorized"}),
        ("/sponsorship/admin/campaigns/1/transition", {"expected_version": 1, "status": "active"}),
        ("/sponsorship/admin/sponsors/1/status", {"expected_version": 1, "status": "paused"}),
    ):
        assert (await test_client.post(endpoint, headers=headers, json=payload)).status_code == 403
    assert not configured_storage.exists()


@pytest.mark.parametrize("case,body,media_type,status", [
    ("html", b"<html>no</html>", "image/png", 422),
    ("svg", b'<svg xmlns="http://www.w3.org/2000/svg"/>', "image/png", 422),
    ("wrong-mime", authored_png(), "image/jpeg", 415),
    ("oversize-body", b"x" * (storage.MAX_UPLOAD_BYTES + 1), "image/png", 413),
    ("oversize-pixels", authored_png(1028, 257), "image/png", 422),
    ("wrong-ratio", authored_png(400, 101), "image/png", 422),
    ("truncated", authored_png()[:-6], "image/png", 422),
    ("bad-deflate", authored_png(invalid_pixels=True), "image/png", 422),
    ("animation", authored_png()[:33] + chunk(b"acTL", struct.pack(">II", 2, 0)) + authored_png()[33:], "image/png", 422),
    ("trailing-script", authored_png() + b"<script>bad</script>", "image/png", 422),
], ids=["html", "svg", "wrong-mime", "oversize-body", "oversize-pixels", "wrong-ratio",
    "truncated", "bad-deflate", "animation", "trailing-script"])
@pytest.mark.asyncio
async def test_unsafe_upload_has_no_registered_or_public_asset(test_client, operator, configured_storage, case, body, media_type, status):
    response = await upload(test_client, operator[1], body, media_type=media_type)
    assert response.status_code == status, (case, response.text)
    assert not configured_storage.exists()
    assert not storage.uploaded_catalog()


@pytest.mark.asyncio
async def test_actual_stream_bound_without_content_length(test_client, operator, configured_storage):
    async def chunks():
        yield b"x" * 131072
        yield b"x" * 131073
    response = await test_client.post("/sponsorship/admin/assets", headers=dict(operator[1], **{"Content-Type": "image/png"}), content=chunks())
    assert response.status_code == 413
    assert not configured_storage.exists()


@pytest.mark.asyncio
async def test_conflicting_immutable_registration_rejected_and_broken_asset_not_creative(test_client, operator, configured_storage):
    response = await upload(test_client, operator[1])
    assert response.status_code == 201
    descriptor = response.json()
    metadata_path = configured_storage / descriptor["sha256"] / "metadata.json"
    metadata = json.loads(metadata_path.read_text(encoding="utf8"))
    metadata["width"] = 800
    metadata_path.write_text(json.dumps(metadata), encoding="utf8")
    response = await upload(test_client, operator[1])
    assert response.status_code == 409 and response.json()["detail"]["code"] == "SPONSOR_UPLOAD_ASSET_CONFLICT"
    assert descriptor["asset_key"] not in asset_catalog()
    assert (await test_client.get(descriptor["preview_url"], headers=operator[1])).status_code == 404
    # No valid-looking public metadata is created for a failed/conflicting pair.
    assert (await test_client.get("/sponsorship/assets/" + descriptor["sha256"] + ".png")).status_code == 404
    _, rejected = await draft(test_client, operator[1], descriptor["asset_key"], creative_status=422)
    assert rejected["detail"]["code"] == "SPONSOR_ASSET_NOT_APPROVED"


@pytest.mark.asyncio
async def test_registration_failure_is_atomic_and_retry_succeeds(test_client, operator, configured_storage, monkeypatch):
    original = Path.rename
    def fail_publish(path, target):
        if path.name.startswith(".upload-"):
            raise OSError("controlled publication failure")
        return original(path, target)
    with monkeypatch.context() as controlled:
        controlled.setattr(Path, "rename", fail_publish)
        response = await upload(test_client, operator[1])
    assert response.status_code == 503
    assert not list(configured_storage.iterdir()) and not storage.uploaded_catalog()
    response = await upload(test_client, operator[1])
    assert response.status_code == 201 and response.json()["duplicate"] is False


@pytest.mark.parametrize("path", ["../escape", "Server/app/sponsor_assets", ".codex-tools/assets"])
@pytest.mark.asyncio
async def test_storage_configuration_cannot_target_source_or_relative_path(test_client, operator, monkeypatch, path):
    value = path if path.startswith("..") else str(Path(__file__).resolve().parents[2] / path)
    monkeypatch.setattr(settings, "SPONSOR_ASSET_DIRECTORY", value)
    response = await upload(test_client, operator[1])
    assert response.status_code == 503


def test_asset_key_has_no_client_path_or_remote_url():
    from pydantic import ValidationError
    for key in ("../banner", "..\\banner", "/tmp/a.png", "https://example.org/a.png", "a.png"):
        with pytest.raises(ValidationError):
            CreativeIn(campaign_id=1, format="image", asset_key=key, alt_text="Demo", locale="en")


@pytest.mark.asyncio
async def test_missing_decoder_and_timeout_fail_closed(test_client, operator, monkeypatch, configured_storage):
    monkeypatch.setattr(settings, "SPONSOR_IMAGE_DECODER_PYTHON", str(configured_storage / "missing-python.exe"))
    assert (await upload(test_client, operator[1])).status_code == 503
    assert not configured_storage.exists()
    monkeypatch.setattr(settings, "SPONSOR_IMAGE_DECODER_PYTHON", str(Path(__file__).resolve().parents[2] / ".codex-tools/postgresql15/pgAdmin 4/python/python.exe"))
    def timeout(*args, **kwargs):
        raise storage.subprocess.TimeoutExpired("owned-fixture", 5)
    monkeypatch.setattr(storage.subprocess, "run", timeout)
    response = await upload(test_client, operator[1])
    assert response.status_code == 503 and not configured_storage.exists()
    assert response.json()["detail"]["code"] == "SPONSOR_UPLOAD_DECODER_TIMEOUT"
    assert response.json()["detail"]["message"] and response.json()["detail"]["action"]


@pytest.mark.parametrize("width,height", [(4, 1), (1024, 256)])
@pytest.mark.asyncio
async def test_exact_minimum_and_maximum_decoded_dimensions(test_client, operator, width, height):
    response = await upload(test_client, operator[1], authored_png(width, height))
    assert response.status_code == 201, response.text
    descriptor = response.json()
    assert (descriptor["width"], descriptor["height"]) == (width, height)
    assert descriptor["bytes"] <= storage.MAX_UPLOAD_BYTES


@pytest.mark.asyncio
async def test_simultaneous_identical_upload_and_new_source_metadata_deduplicate(test_client, operator, configured_storage):
    import asyncio
    left, right = await asyncio.gather(upload(test_client, operator[1]), upload(test_client, operator[1]))
    assert left.status_code == right.status_code == 201, (left.text, right.text)
    assert sorted((left.json()["duplicate"], right.json()["duplicate"])) == [False, True]
    assert left.json()["sha256"] == right.json()["sha256"]
    same_pixels = authored_png(metadata=False)
    response = await upload(test_client, operator[1], same_pixels)
    assert response.status_code == 201 and response.json()["duplicate"] is True
    assert response.json()["submitted_sha256"] == hashlib.sha256(same_pixels).hexdigest()
    assert response.json()["source_sha256"] == hashlib.sha256(authored_png()).hexdigest()
    assert len(list(configured_storage.iterdir())) == 1


@pytest.mark.asyncio
async def test_upload_rate_limit_remains_enabled(test_client, operator, configured_storage):
    responses = [await upload(test_client, operator[1], b"not a png") for _ in range(6)]
    assert [response.status_code for response in responses] == [422, 422, 422, 422, 422, 429]
    assert not configured_storage.exists()


@pytest.mark.asyncio
async def test_console_csp_allows_only_first_party_and_private_blob_images(test_client):
    response = await test_client.get("/sponsorship/admin")
    assert response.status_code == 200
    directives = {parts[0]: parts[1:] for directive in response.headers["content-security-policy"].split(";")
        if (parts := directive.strip().split())}
    assert directives["img-src"] == ["'self'", "blob:"]
    assert directives["script-src"] == directives["connect-src"] == ["'self'"]
    assert directives["frame-ancestors"] == ["'none'"]


@pytest.mark.parametrize("declared", ["-1", "not-a-length", "9" * 5000], ids=["negative", "nonnumeric", "excessive-digits"])
@pytest.mark.asyncio
async def test_invalid_declared_body_length_rejected_before_decode(test_client, operator, configured_storage, declared):
    headers = dict(operator[1], **{"Content-Type": "image/png", "Content-Length": declared})
    response = await test_client.post("/sponsorship/admin/assets", headers=headers, content=b"no")
    assert response.status_code == 413
    assert not configured_storage.exists()
