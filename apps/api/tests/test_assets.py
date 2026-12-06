"""P0-03 T4: private asset upload, sanitization and protected serving (SEC-04, SEC-07)."""

import io
import stat
import uuid
from pathlib import Path
from typing import Any

import httpx2
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image, PngImagePlugin
from starlette.routing import Mount

from tests.helpers import csrf, signed_in
from tests.world import SECRET_MARKER, World

API = "/api/v1"
MARKER = f"{SECRET_MARKER}-METADATA"


def png(width: int = 8, height: int = 6, *, text: str | None = None, mode: str = "RGB") -> bytes:
    image = Image.new(mode, (width, height))
    info = PngImagePlugin.PngInfo()
    if text:
        info.add_text("Comment", text)
    out = io.BytesIO()
    image.save(out, format="PNG", pnginfo=info)
    return out.getvalue()


def jpeg_rotated() -> bytes:
    """A 10x20 JPEG whose EXIF says "rotate 90° clockwise to display" (orientation 6)."""
    exif = Image.Exif()
    exif[0x0112] = 6
    out = io.BytesIO()
    Image.new("RGB", (10, 20), "blue").save(out, format="JPEG", exif=exif)
    return out.getvalue()


def jpeg_with_gps(marker: str) -> bytes:
    image = Image.new("RGB", (10, 10), "red")
    exif = Image.Exif()
    exif[0x010E] = marker  # ImageDescription
    exif[0x8825] = {1: "N", 2: (52.0, 13.0, 0.0), 3: "E", 4: (21.0, 0.0, 0.0)}  # GPSInfo
    out = io.BytesIO()
    image.save(out, format="JPEG", exif=exif, comment=marker.encode())
    return out.getvalue()


def upload(
    client: TestClient,
    token: str,
    campaign: uuid.UUID,
    data: bytes,
    *,
    label: str = "Map",
    content_type: str = "image/png",
) -> httpx2.Response:
    return client.post(
        f"{API}/campaigns/{campaign}/assets",
        params={"label": label},
        content=data,
        headers={**csrf(token), "Content-Type": content_type},
    )


def uploaded(app: FastAPI, campaign: uuid.UUID, data: bytes | None = None) -> dict[str, Any]:
    gm, token = signed_in(app, "gm")
    r = upload(gm, token, campaign, data or png())
    assert r.status_code == 201, r.text
    out: dict[str, Any] = r.json()
    return out


def publish_with_asset(
    app: FastAPI, world: World, asset_id: str, membership: uuid.UUID
) -> dict[str, Any]:
    gm, token = signed_in(app, "gm")
    a = world.campaign_a
    entry = gm.post(
        f"{API}/campaigns/{a}/lore", json={"title": "Map handout"}, headers=csrf(token)
    ).json()
    r = gm.post(
        f"{API}/campaigns/{a}/publications",
        json={
            "source_id": entry["id"],
            "expected_source_revision": 1,
            "audience": "selected",
            "membership_ids": [str(membership)],
            "asset_id": asset_id,
        },
        headers=csrf(token),
    )
    assert r.status_code == 201, r.text
    out: dict[str, Any] = r.json()
    return out


# --- upload validation ---------------------------------------------------------------------


def test_gm_upload_returns_sniffed_metadata(app: FastAPI, world: World) -> None:
    asset = uploaded(app, world.campaign_a, png(8, 6))
    assert asset["media_type"] == "image/png"
    assert (asset["width"], asset["height"], asset["label"]) == (8, 6, "Map")
    assert asset["byte_size"] > 0


@pytest.mark.parametrize(
    "data",
    [
        b"<html><script>alert(1)</script></html>",  # HTML claiming to be a PNG
        b"\x89PNG\r\n\x1a\n" + b"<script>alert(1)</script>" * 4,  # PNG magic, garbage body
        b"GIF89a\x01\x00\x01\x00\x00\x00\x00;",  # real-ish GIF: not an allowed type
        b"",
    ],
)
def test_non_images_and_unsupported_types_are_rejected(
    app: FastAPI, world: World, data: bytes
) -> None:
    gm, token = signed_in(app, "gm")
    r = upload(gm, token, world.campaign_a, data)
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "invalid_image"
    assert gm.get(f"{API}/campaigns/{world.campaign_a}/assets").json() == []


def test_declared_content_type_is_ignored_in_favour_of_sniffing(app: FastAPI, world: World) -> None:
    gm, token = signed_in(app, "gm")
    r = upload(gm, token, world.campaign_a, png(), content_type="text/html")
    assert r.status_code == 201
    assert r.json()["media_type"] == "image/png"


def test_metadata_is_stripped_by_reencoding(app: FastAPI, world: World) -> None:
    gm, token = signed_in(app, "gm")
    for data in (jpeg_with_gps(MARKER), png(text=MARKER)):
        assert MARKER.encode() in data  # the fixture really carries the metadata
        asset = upload(gm, token, world.campaign_a, data).json()
        stored = gm.get(f"{API}/campaigns/{world.campaign_a}/assets/{asset['id']}/content")
        assert stored.status_code == 200
        assert MARKER.encode() not in stored.content
        with Image.open(io.BytesIO(stored.content)) as image:
            assert dict(image.getexif()) == {}
            assert "Comment" not in image.info
            assert "comment" not in image.info


def test_exif_orientation_is_applied_before_it_is_stripped(app: FastAPI, world: World) -> None:
    gm, token = signed_in(app, "gm")
    asset = upload(gm, token, world.campaign_a, jpeg_rotated()).json()
    assert (asset["width"], asset["height"]) == (20, 10)


def test_player_upload_is_refused_before_the_body_is_read(app: FastAPI, world: World) -> None:
    """Authorization precedes reading up to 10 MiB, so players cannot tie up the server."""
    alice, token = signed_in(app, "alice")
    r = upload(alice, token, world.campaign_a, b"\x00" * (11 * 1024 * 1024))
    assert r.status_code == 403  # not 413: the body size is never considered


def test_oversized_upload_is_rejected(app: FastAPI, world: World) -> None:
    gm, token = signed_in(app, "gm")
    too_big = png() + b"\x00" * (10 * 1024 * 1024)
    r = upload(gm, token, world.campaign_a, too_big)
    assert r.status_code == 413
    assert r.json()["error"]["code"] == "asset_too_large"


def test_decompression_bomb_is_rejected_before_decoding(app: FastAPI, world: World) -> None:
    gm, token = signed_in(app, "gm")
    bomb = png(8000, 6000, mode="1")  # 48 MP; compresses to a few kB
    assert len(bomb) < 1024 * 1024
    r = upload(gm, token, world.campaign_a, bomb)
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "invalid_image"


def test_label_is_validated(app: FastAPI, world: World) -> None:
    gm, token = signed_in(app, "gm")
    assert upload(gm, token, world.campaign_a, png(), label="").status_code == 422
    assert upload(gm, token, world.campaign_a, png(), label="x" * 201).status_code == 422


# --- authorization and serving --------------------------------------------------------------


@pytest.mark.parametrize(("name", "expected"), [("alice", 403), ("oscar", 404), ("carol", 404)])
def test_only_the_gm_can_upload_list_or_fetch_raw_assets(
    app: FastAPI, world: World, name: str, expected: int
) -> None:
    asset = uploaded(app, world.campaign_a)
    client, token = signed_in(app, name)
    a = world.campaign_a
    assert upload(client, token, a, png()).status_code == expected
    assert client.get(f"{API}/campaigns/{a}/assets").status_code == expected
    content = client.get(f"{API}/campaigns/{a}/assets/{asset['id']}/content")
    assert content.status_code == expected


def test_player_fetches_asset_only_through_a_publication_visible_to_them(
    app: FastAPI, world: World
) -> None:
    a = world.campaign_a
    asset = uploaded(app, a)
    pub = publish_with_asset(app, world, asset["id"], world.membership_alice)
    assert pub["player_view"]["has_asset"] is True
    path = f"{API}/campaigns/{a}/handouts/{pub['id']}/asset"

    alice, _ = signed_in(app, "alice")
    r = alice.get(path)
    assert r.status_code == 200
    assert r.headers["Content-Type"] == "image/png"
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["Content-Disposition"].startswith("inline")
    assert r.headers["Cache-Control"] == "no-store"
    assert "default-src 'none'" in r.headers["Content-Security-Policy"]
    with Image.open(io.BytesIO(r.content)) as image:
        assert image.size == (8, 6)

    bob, _ = signed_in(app, "bob")
    carol, _ = signed_in(app, "carol")
    assert bob.get(path).status_code == 404
    assert carol.get(path).status_code == 404

    gm, token = signed_in(app, "gm")
    gm.post(
        f"{API}/campaigns/{a}/publications/{pub['id']}/unpublish",
        json={"expected_revision": 1},
        headers=csrf(token),
    )
    assert alice.get(path).status_code == 404


def test_handout_asset_is_denied_to_outsiders_revoked_members_and_wrong_ids(
    app: FastAPI, world: World
) -> None:
    a = world.campaign_a
    asset = uploaded(app, a)
    pub = publish_with_asset(app, world, asset["id"], world.membership_alice)
    alice, _ = signed_in(app, "alice")
    oscar, _ = signed_in(app, "oscar")
    base = f"{API}/campaigns/{a}/handouts"
    assert oscar.get(f"{base}/{pub['id']}/asset").status_code == 404
    assert alice.get(f"{base}/{asset['id']}/asset").status_code == 404  # asset ID as handout ID
    assert alice.get(f"{base}/{pub['source_id']}/asset").status_code == 404
    gm, token = signed_in(app, "gm")
    gm.post(f"{API}/campaigns/{a}/members/{world.membership_alice}/revoke", headers=csrf(token))
    assert alice.get(f"{base}/{pub['id']}/asset").status_code == 404


def test_handout_without_asset_has_no_asset_route(app: FastAPI, world: World) -> None:
    gm, token = signed_in(app, "gm")
    a = world.campaign_a
    entry = gm.post(f"{API}/campaigns/{a}/lore", json={"title": "T"}, headers=csrf(token)).json()
    pub = gm.post(
        f"{API}/campaigns/{a}/publications",
        json={"source_id": entry["id"], "expected_source_revision": 1, "audience": "all_players"},
        headers=csrf(token),
    ).json()
    alice, _ = signed_in(app, "alice")
    assert alice.get(f"{API}/campaigns/{a}/handouts/{pub['id']}/asset").status_code == 404


def test_asset_from_another_campaign_cannot_be_attached(app: FastAPI, world: World) -> None:
    asset_b = uploaded(app, world.campaign_b)
    gm, token = signed_in(app, "gm")
    a = world.campaign_a
    entry = gm.post(f"{API}/campaigns/{a}/lore", json={"title": "T"}, headers=csrf(token)).json()
    r = gm.post(
        f"{API}/campaigns/{a}/publications",
        json={
            "source_id": entry["id"],
            "expected_source_revision": 1,
            "audience": "all_players",
            "asset_id": asset_b["id"],
        },
        headers=csrf(token),
    )
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "invalid_asset"


# --- storage -----------------------------------------------------------------------------------


def test_storage_is_private_and_never_statically_served(
    app: FastAPI, world: World, asset_dir: Path
) -> None:
    asset = uploaded(app, world.campaign_a)
    assert not any(isinstance(route, Mount) for route in app.routes)
    files = [p for p in asset_dir.rglob("*") if p.is_file()]
    assert [p.name for p in files] == [asset["id"]]
    assert stat.S_IMODE(files[0].stat().st_mode) == 0o600
    assert stat.S_IMODE(files[0].parent.stat().st_mode) == 0o700
    leftovers = [p for p in asset_dir.rglob("*.tmp")]
    assert leftovers == []
