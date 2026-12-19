"""Optional FastAPI helpers for uploaded pictures such as avatars.

The module joins `opendle.pictures` to FastAPI. The host keeps its routes,
access rules, and store: it calls `read_picture_upload` in a `PUT` route and
`picture_response` in a `GET` route.
"""

from fastapi import HTTPException, Request, Response

from opendle.pictures import (
    PICTURE_MAXIMUM_BYTES,
    Picture,
    PictureTooLargeError,
    PictureTypeError,
    picture_cache_control,
    read_picture,
)

__all__ = ["picture_response", "read_picture_upload"]


async def read_picture_upload(
    request: Request, *, maximum_bytes: int = PICTURE_MAXIMUM_BYTES
) -> Picture:
    """Read the raw request body as a PNG, JPEG, or WebP picture.

    Raises:
        HTTPException: 413 when the body is larger than `maximum_bytes`, and
            415 when it is not an accepted picture.

    """
    try:
        return await read_picture(
            request.stream(),
            declared_length=request.headers.get("content-length"),
            maximum_bytes=maximum_bytes,
        )
    except PictureTooLargeError as error:
        raise HTTPException(status_code=413, detail=str(error)) from error
    except PictureTypeError as error:
        raise HTTPException(status_code=415, detail=str(error)) from error


def picture_response(
    content: bytes | None,
    *,
    content_type: str,
    stored_version: str,
    requested_version: str | None,
) -> Response:
    """Return a stored picture with the cache rule of `picture_cache_control`.

    Give None as `content` when the store has no bytes for the picture.

    Raises:
        HTTPException: 404 when `content` is None.

    """
    if content is None:
        raise HTTPException(status_code=404, detail="No picture.")
    return Response(
        content=content,
        media_type=content_type,
        headers={
            "Cache-Control": picture_cache_control(stored_version, requested_version),
            "X-Content-Type-Options": "nosniff",
        },
    )
