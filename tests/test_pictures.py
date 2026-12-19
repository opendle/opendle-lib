"""Check the picture checks and their FastAPI adapter."""

import asyncio
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from fastapi import FastAPI, Request, Response
from fastapi.testclient import TestClient

from opendle.pictures import (
    Picture,
    PictureTooLargeError,
    PictureTypeError,
    picture_cache_control,
    picture_type,
    picture_version,
    read_picture,
)
from opendle.pictures_fastapi import picture_response, read_picture_upload

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 32
VERSION_LENGTH = 16
WEBP = b"RIFF\x00\x00\x00\x00WEBPVP8 " + b"\x00" * 32


async def _chunks(*parts: bytes) -> AsyncIterator[bytes]:
    for part in parts:
        yield part


def _read(*parts: bytes, declared: str | None = None, limit: int = 64) -> Picture:
    return asyncio.run(
        read_picture(_chunks(*parts), declared_length=declared, maximum_bytes=limit)
    )


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (PNG, "image/png"),
        (JPEG, "image/jpeg"),
        (WEBP, "image/webp"),
        (b"GIF89a" + b"\x00" * 32, None),
        (b"<svg xmlns='http://www.w3.org/2000/svg'/>", None),
        (b"", None),
    ],
)
def test_picture_type_reads_the_first_bytes(
    content: bytes, expected: str | None
) -> None:
    """Accept only PNG, JPEG, and WebP by their signatures."""
    assert picture_type(content) == expected


def test_picture_version_changes_with_the_bytes() -> None:
    """Give a short URL-safe version that follows the content."""
    version = picture_version(PNG)
    assert len(version) == VERSION_LENGTH
    assert version == picture_version(PNG)
    assert version != picture_version(JPEG)
    assert set(version) <= set(
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
    )


def test_read_picture_joins_chunks() -> None:
    """Return the picture with its type and version."""
    picture = _read(PNG[:5], PNG[5:], limit=1024)
    assert picture == Picture(PNG, "image/png", picture_version(PNG))


def test_read_picture_refuses_a_large_declared_length() -> None:
    """Stop before the first chunk when the declared length is too large."""

    async def never() -> AsyncIterator[bytes]:
        raise AssertionError
        yield b""  # pragma: no cover

    with pytest.raises(PictureTooLargeError):
        asyncio.run(read_picture(never(), declared_length="65", maximum_bytes=64))


def test_read_picture_refuses_a_large_body() -> None:
    """Stop when the body passes the limit, whatever the declared length."""
    with pytest.raises(PictureTooLargeError):
        _read(PNG, PNG, declared="10", limit=64)


def test_read_picture_refuses_other_content() -> None:
    """Refuse a body that is not an accepted picture."""
    with pytest.raises(PictureTypeError):
        _read(b"not a picture")


def test_cache_control_keeps_only_the_current_version() -> None:
    """Keep the current version for one year and ask again for others."""
    assert "immutable" in picture_cache_control("abc", "abc")
    assert picture_cache_control("abc", "old") == "private, no-cache"
    assert picture_cache_control("abc", None) == "private, no-cache"


def _client() -> TestClient:
    app = FastAPI()
    stored: dict[str, Picture] = {}

    @app.put("/avatar")
    async def write(request: Request) -> dict[str, str]:  # pyright: ignore[reportUnusedFunction]
        picture = await read_picture_upload(request, maximum_bytes=64)
        stored["avatar"] = picture
        return {"version": picture.version}

    @app.get("/avatar")
    def read(v: str | None = None) -> Response:  # pyright: ignore[reportUnusedFunction]
        picture = stored.get("avatar")
        return picture_response(
            None if picture is None else picture.content,
            content_type="" if picture is None else picture.content_type,
            stored_version="" if picture is None else picture.version,
            requested_version=v,
        )

    return TestClient(app)


def test_fastapi_routes_store_and_serve_a_picture() -> None:
    """Map refusals to 413 and 415, and serve the picture with its cache rule."""
    client = _client()
    assert client.get("/avatar").status_code == HTTPStatus.NOT_FOUND
    assert client.put("/avatar", content=b"x" * 65).status_code == (
        HTTPStatus.REQUEST_ENTITY_TOO_LARGE
    )
    refused = client.put("/avatar", content=b"text")
    assert refused.status_code == HTTPStatus.UNSUPPORTED_MEDIA_TYPE
    assert refused.json() == {"detail": "Use a PNG, JPEG, or WebP picture."}
    version = client.put("/avatar", content=PNG).json()["version"]
    current = client.get("/avatar", params={"v": version})
    assert current.content == PNG
    assert current.headers["content-type"] == "image/png"
    assert current.headers["x-content-type-options"] == "nosniff"
    assert "immutable" in current.headers["cache-control"]
    assert client.get("/avatar").headers["cache-control"] == "private, no-cache"
