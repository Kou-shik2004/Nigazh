"""A Show's Poster: the upload (read with its cap, checked, re-saved, stored, named in the row),
the names of the two stored files and the links Buyers load (10-08; 3.18, low-level 10 H3). Part of
the shows service; a file of its own because Pillow is used on this path only.

Read in Pillow 13.0.0's source and tried in a scratch run (28 Nov):

- `Image.open` is lazy: it reads the header, so the pixel cap is checked before a pixel is decoded.
  Above `MAX_IMAGE_PIXELS` (about 89 million) it warns, above twice that it raises. H3 makes the
  warning an error. The filter is set once, here, and never inside a request: our Python has no
  context-aware warnings, so a filter changed in one thread would be changed for all of them.
- A save to WebP carries no EXIF, XMP or colour profile unless it is passed one, so re-encoding
  drops them all. A phone stores its rotation in EXIF, so that is applied to the pixels first.
"""

import io
import warnings
from collections.abc import AsyncIterable
from uuid import UUID, uuid4

import structlog
from PIL import Image, ImageOps
from sqlalchemy.ext.asyncio import AsyncEngine
from starlette.concurrency import run_in_threadpool

from src.accounts import models as accounts_models
from src.core import errors
from src.shows import client as posters_client
from src.shows import models as shows_models
from src.shows import repository as shows_repository

log = structlog.get_logger(__name__)

warnings.filterwarnings("error", category=Image.DecompressionBombWarning)

# 3.18: at most 5 MB, counted while the stream is read (Nginx and the body limit stop at 6 MB).
MAX_UPLOAD_BYTES = 5 * 1024 * 1024
# H3: 5,000 x 5,000, far above any Poster and far below what Pillow would decode by itself.
MAX_PIXELS = 25_000_000
# Found by the file's own bytes; the name and `Content-Type` are never read.
FORMATS = ("JPEG", "PNG", "WEBP")
# 3.18: the Show page's and the lists' widths.
LARGE_WIDTH = 1200
SMALL_WIDTH = 400
# WebP's own limit on a side: a very tall picture is fitted inside it.
WEBP_MAX_SIDE = 16_383
CONTENT_TYPE = "image/webp"
# A new name on every upload, so a browser may keep a file for a year (3.18).
CACHE_CONTROL = "public, max-age=31536000, immutable"
PREFIX = "posters/"


def key(poster_id: UUID, width: int) -> str:
    return f"{PREFIX}{poster_id}-{width}.webp"


def keys(poster_id: UUID) -> list[str]:
    return [key(poster_id, LARGE_WIDTH), key(poster_id, SMALL_WIDTH)]


def links(
    store: posters_client.PosterStore, poster_id: UUID | None
) -> shows_models.PosterLinks | None:
    if poster_id is None:
        return None
    large, small = (store.url(file_key) for file_key in keys(poster_id))
    return shows_models.PosterLinks(large=large, small=small)


async def read_capped(chunks: AsyncIterable[bytes]) -> bytes:
    """The upload, never more of it than the cap and one chunk in memory."""
    body = bytearray()
    async for chunk in chunks:
        body += chunk
        if len(body) > MAX_UPLOAD_BYTES:
            raise shows_models.PosterRefused("too_large")
    return bytes(body)


def encode(data: bytes) -> dict[int, bytes]:
    """The upload as two WebP files, by width; a picture narrower than a width is not enlarged.
    Blocking and CPU bound: the caller runs it in the thread pool (low-level 3)."""
    try:
        picture: Image.Image = Image.open(io.BytesIO(data), formats=FORMATS)
        if picture.width * picture.height > MAX_PIXELS:
            raise shows_models.PosterRefused("too_many_pixels")
        picture.load()
        picture = ImageOps.exif_transpose(picture)
        if picture.mode not in ("RGB", "RGBA"):
            picture = picture.convert("RGBA" if picture.has_transparency_data else "RGB")
        return {width: _webp(picture, width) for width in (LARGE_WIDTH, SMALL_WIDTH)}
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as error:
        raise shows_models.PosterRefused("too_many_pixels") from error
    # What Pillow raises for bytes that are no picture, or a broken one.
    except (OSError, SyntaxError, ValueError) as error:
        raise shows_models.PosterRefused("not_a_picture") from error


def _webp(picture: Image.Image, width: int) -> bytes:
    sized = picture.copy()
    sized.thumbnail((width, WEBP_MAX_SIDE))
    out = io.BytesIO()
    sized.save(out, "WEBP")
    return out.getvalue()


async def replace(
    engine: AsyncEngine,
    store: posters_client.PosterStore,
    organizer: accounts_models.Account,
    show_id: UUID,
    chunks: AsyncIterable[bytes],
) -> shows_models.PosterLinks:
    """Check the file, store it as two WebP files under a new name, then name them in the row
    (3.18). The old files stay for the weekly cleanup: Show copies and open pages still name them.
    """
    # Before the body is read: a Show that is not the caller's costs no upload.
    async with engine.connect() as conn:
        if (
            await shows_repository.get_owned(conn, show_id=show_id, organizer_id=organizer.id)
            is None
        ):
            raise shows_models.show_not_found()
    try:
        data = await read_capped(chunks)
        files = await run_in_threadpool(encode, data)
    except shows_models.PosterRefused as error:
        # A security event (low-level 7); the account, IP and request ID are already bound.
        log.warning("poster_refused", reason=error.reason, show_id=str(show_id))
        raise _refusal(error.reason) from error
    poster_id = uuid4()
    try:
        # A put that fails leaves at most one file no row names; the weekly cleanup removes it.
        # Nothing is deleted here: a hung store would double the time to our 503.
        for width, body in files.items():
            await run_in_threadpool(
                store.put,
                key(poster_id, width),
                body,
                content_type=CONTENT_TYPE,
                cache_control=CACHE_CONTROL,
            )
        await _name_poster(engine, store, organizer, show_id, poster_id)
    except shows_models.PostersUnavailable as error:
        raise errors.ServiceUnavailableError(
            shows_models.ErrorCode.POSTERS_UNAVAILABLE, "Try again later"
        ) from error
    # After the commit (low-level 7).
    log.info("poster_replaced", show_id=str(show_id), organizer_id=str(organizer.id))
    large, small = (store.url(file_key) for file_key in keys(poster_id))
    return shows_models.PosterLinks(large=large, small=small)


def _refusal(reason: shows_models.PosterRefusal) -> errors.AppError:
    if reason == "too_large":
        return errors.ContentTooLargeError()
    message = {
        "not_a_picture": "must be a JPEG, PNG or WebP picture",
        "too_many_pixels": "must be at most 25 million pixels",
    }[reason]
    return errors.invalid_fields([errors.FieldError(field="file", error=message)])


async def _name_poster(
    engine: AsyncEngine,
    store: posters_client.PosterStore,
    organizer: accounts_models.Account,
    show_id: UUID,
    poster_id: UUID,
) -> None:
    """Point the row at the new files; when the row is not updated, delete them (3.18)."""
    updated = False
    try:
        async with engine.begin() as conn:
            if not await shows_repository.set_poster(
                conn, show_id=show_id, organizer_id=organizer.id, poster_id=poster_id
            ):
                raise shows_models.show_not_found()
            updated = True
    except Exception:
        # A failed commit may still have happened, so its files stay: a row must never name a
        # missing file, and the cleanup removes them if no row names them.
        if not updated:
            await _delete_new_files(store, poster_id)
        raise


async def _delete_new_files(store: posters_client.PosterStore, poster_id: UUID) -> None:
    # Best effort: the failure that brought us here is the one to report, and the weekly cleanup
    # removes whatever stays.
    try:
        await run_in_threadpool(store.delete, keys(poster_id))
    except shows_models.PostersUnavailable:
        log.warning("poster_files_left", poster_id=str(poster_id))
