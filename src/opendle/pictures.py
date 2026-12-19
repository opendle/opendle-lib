"""Check, version, and cache small uploaded pictures such as avatars.

The module has no framework or store. A host keeps the bytes where it wants
(a database row or a blob bucket) and keeps `Picture.version` with them. The
host gives the version in the picture URL (`?v=<version>`), so that a browser
can keep the picture without a new request until the picture changes.
`opendle.pictures_fastapi` joins these functions to FastAPI.
"""

import base64
import hashlib
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import AsyncIterable

__all__ = [
    "PICTURE_MAXIMUM_BYTES",
    "Picture",
    "PictureError",
    "PictureTooLargeError",
    "PictureTypeError",
    "picture_cache_control",
    "picture_type",
    "picture_version",
    "read_picture",
]

PICTURE_MAXIMUM_BYTES = 256 * 1024
"""The default size limit of one picture: 256 KiB."""

_VERSION_LENGTH = 16


class PictureError(ValueError):
    """The upload is not an accepted picture."""


class PictureTooLargeError(PictureError):
    """The upload is larger than the size limit."""

    def __init__(self) -> None:
        """Give the message that a person reads."""
        super().__init__("The picture is too large.")


class PictureTypeError(PictureError):
    """The upload is not a PNG, JPEG, or WebP picture."""

    def __init__(self) -> None:
        """Give the message that a person reads."""
        super().__init__("Use a PNG, JPEG, or WebP picture.")


@dataclass(frozen=True, slots=True)
class Picture:
    """Hold one accepted picture.

    `version` changes when the bytes change. Use it in the picture URL.
    """

    content: bytes
    content_type: str
    version: str


def picture_type(content: bytes) -> str | None:
    """Return the media type of a PNG, JPEG, or WebP picture by its first bytes.

    Return None for other content. The check does not trust a file name or a
    declared media type.
    """
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if content.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "image/webp"
    return None


def picture_version(content: bytes) -> str:
    """Return a 16-character, URL-safe version of the bytes.

    The version is the start of the URL-safe Base64 SHA-256 of the content.
    """
    digest = hashlib.sha256(content).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii")[:_VERSION_LENGTH]


async def read_picture(
    chunks: AsyncIterable[bytes],
    *,
    declared_length: str | None = None,
    maximum_bytes: int = PICTURE_MAXIMUM_BYTES,
) -> Picture:
    """Read an upload body and return it as an accepted picture.

    `declared_length` is the `Content-Length` header, when the request has
    one. A declared length above the limit stops the read before the first
    chunk. The read also stops as soon as the body passes the limit.

    Raises:
        PictureTooLargeError: If the body is larger than `maximum_bytes`.
        PictureTypeError: If the body is not a PNG, JPEG, or WebP picture.

    """
    if (
        declared_length is not None
        and declared_length.isdecimal()
        and int(declared_length) > maximum_bytes
    ):
        raise PictureTooLargeError
    content = bytearray()
    async for chunk in chunks:
        content += chunk
        if len(content) > maximum_bytes:
            raise PictureTooLargeError
    data = bytes(content)
    content_type = picture_type(data)
    if content_type is None:
        raise PictureTypeError
    return Picture(
        content=data, content_type=content_type, version=picture_version(data)
    )


def picture_cache_control(stored_version: str, requested_version: str | None) -> str:
    """Return the `Cache-Control` value of a private picture response.

    A request for the current version can be kept for one year: a new picture
    gets a new URL. Another request must ask again each time.
    """
    if requested_version == stored_version:
        return "private, max-age=31536000, immutable"
    return "private, no-cache"
