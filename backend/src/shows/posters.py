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
import struct
import warnings
from collections.abc import AsyncIterable, Awaitable, Callable
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import structlog
from PIL import Image, ImageOps
from sqlalchemy import Engine
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine
from starlette.concurrency import run_in_threadpool

from src.accounts import models as accounts_models
from src.admin import models as admin_models
from src.admin import service as admin_service
from src.core import errors, telemetry
from src.reservations import models as reservations_models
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
# Job 12 (3.14): a younger file may belong to an upload whose row is not written yet.
CLEANUP_AGE = timedelta(days=1)
# The job's name on the Jobs dashboard (low-level 7).
CLEANUP_LABEL = "posters"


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
        _turn_upright(picture)
        picture = _for_webp(picture)
        # Widest first, each size cut from the one before: no second full-size copy in memory.
        return {width: _webp(picture, width) for width in (LARGE_WIDTH, SMALL_WIDTH)}
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as error:
        raise shows_models.PosterRefused("too_many_pixels") from error
    # What Pillow raises for bytes that are no picture, or a broken one.
    except (OSError, SyntaxError, ValueError) as error:
        raise shows_models.PosterRefused("not_a_picture") from error


def _turn_upright(picture: Image.Image) -> None:
    try:
        ImageOps.exif_transpose(picture, in_place=True)
    # What a damaged EXIF block makes it raise, beyond the errors below (it writes the block
    # again); caught here only, so the same errors elsewhere stay bugs.
    except (TypeError, AttributeError, struct.error) as error:
        raise shows_models.PosterRefused("not_a_picture") from error


def _for_webp(picture: Image.Image) -> Image.Image:
    """The picture in RGB, or RGBA when any of it is see-through."""
    if picture.mode.startswith("I"):
        # 16-bit grey: Pillow's own conversion cuts every value over 255 to white.
        picture = picture.convert("I").point(lambda value: value * (1 / 256)).convert("L")
        picture.info.pop("transparency", None)
    mode = "RGBA" if picture.mode == "RGBA" or picture.has_transparency_data else "RGB"
    return picture if picture.mode == mode else picture.convert(mode)


def _webp(picture: Image.Image, width: int) -> bytes:
    """Shrinks `picture` itself to `width` (never enlarged) and writes it."""
    picture.thumbnail((width, WEBP_MAX_SIDE))
    out = io.BytesIO()
    picture.save(out, "WEBP")
    return out.getvalue()


# Writes the new Poster's ID into the Show's row, inside the transaction it is given.
NamePoster = Callable[[AsyncConnection, UUID], Awaitable[None]]


def _check_not_cancelled(show: dict[str, Any]) -> None:
    if show["status"] == shows_models.ShowStatus.CANCELLED:
        # A cancel is final (13-01): nothing is edited after it, the Poster included.
        raise errors.ConflictError(
            reservations_models.ErrorCode.SHOW_CANCELLED, "This show has been cancelled"
        )


async def replace(
    engine: AsyncEngine,
    store: posters_client.PosterStore,
    organizer: accounts_models.Account,
    show_id: UUID,
    chunks: AsyncIterable[bytes],
) -> shows_models.PosterLinks:
    """The Organizer replaces their own Show's Poster (3.18)."""
    # Before the body is read: a Show that is not the caller's costs no upload.
    async with engine.connect() as conn:
        show = await shows_repository.get_owned(conn, show_id=show_id, organizer_id=organizer.id)
    if show is None:
        raise shows_models.show_not_found()
    _check_not_cancelled(show)

    async def name(conn: AsyncConnection, poster_id: UUID) -> None:
        if not await shows_repository.set_poster(
            conn, show_id=show_id, organizer_id=organizer.id, poster_id=poster_id
        ):
            raise shows_models.show_not_found()

    links = await _upload(engine, store, show_id, chunks, name)
    # After the commit (low-level 7).
    log.info("poster_replaced", show_id=str(show_id), organizer_id=str(organizer.id))
    return links


async def replace_any(
    engine: AsyncEngine,
    store: posters_client.PosterStore,
    admin: accounts_models.Account,
    show_id: UUID,
    chunks: AsyncIterable[bytes],
) -> shows_models.PosterLinks:
    """The Admin replaces the Poster of a Show whose Organizer deleted their account (low-level 2,
    13-09); the write and its `admin_action` row are one transaction (low-level 1)."""
    # Before the body is read, as for the Organizer: a refused upload costs nothing.
    async with engine.connect() as conn:
        show = await shows_repository.get_for_admin(conn, show_id=show_id)
    if show is None:
        raise shows_models.show_not_found()
    _check_not_cancelled(show)
    if not show["organizer_deleted"]:
        raise shows_models.organizer_not_deleted()

    async def name(conn: AsyncConnection, poster_id: UUID) -> None:
        found, old = await shows_repository.set_poster_any(
            conn, show_id=show_id, poster_id=poster_id
        )
        if not found:
            raise shows_models.show_not_found()
        await admin_service.record(
            conn,
            admin_id=admin.id,
            action=admin_models.Action.POSTER_REPLACED,
            target_type=admin_models.TargetType.SHOW,
            target_id=show_id,
            changes={
                "posterId": {"old": str(old) if old is not None else None, "new": str(poster_id)}
            },
        )

    links = await _upload(engine, store, show_id, chunks, name)
    log.info(
        admin_models.Action.POSTER_REPLACED.value, show_id=str(show_id), account_id=str(admin.id)
    )
    return links


async def _upload(
    engine: AsyncEngine,
    store: posters_client.PosterStore,
    show_id: UUID,
    chunks: AsyncIterable[bytes],
    name: NamePoster,
) -> shows_models.PosterLinks:
    """Check the file, store it as two WebP files under a new name, then name them in the row
    (3.18). The old files stay for the weekly cleanup: Show copies and open pages still name them.
    """
    try:
        data = await read_capped(chunks)
        async with store.encoding:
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
        await _name_poster(engine, store, poster_id, name)
    except shows_models.PostersUnavailable as error:
        raise errors.ServiceUnavailableError(
            shows_models.ErrorCode.POSTERS_UNAVAILABLE, "Try again later"
        ) from error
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
    engine: AsyncEngine, store: posters_client.PosterStore, poster_id: UUID, name: NamePoster
) -> None:
    """Point the row at the new files; when the row is not updated, delete them (3.18)."""
    updated = False
    try:
        async with engine.begin() as conn:
            await name(conn, poster_id)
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


def delete_unnamed(engine: Engine, store: posters_client.PosterStore, *, now: datetime) -> None:
    """Job 12, one run (3.14): delete each file under `posters/` that no row names and is more than
    a day old, a list page at a time. A store or database that fails ends the run with nothing
    wrong deleted; next week's run repairs. A page whose delete fails is passed over, and the run
    fails at its end."""
    found = deleted = 0
    refused: shows_models.PostersUnavailable | None = None
    for page in store.pages(PREFIX):
        found += len(page)
        old = [item.key for item in page if item.last_modified < now - CLEANUP_AGE]
        ids = {_poster_id(file_key) for file_key in old}
        with engine.connect() as conn:
            named = shows_repository.named_posters(
                conn, poster_ids=[poster_id for poster_id in ids if poster_id is not None]
            )
        # Compared by whole key, so anything else under the prefix is unnamed too.
        kept = {file_key for poster_id in named for file_key in keys(poster_id)}
        unnamed = [file_key for file_key in old if file_key not in kept]
        try:
            store.delete(unnamed)
            deleted += len(unnamed)
        # A key the store will not delete must not keep the later pages from being cleaned.
        except shows_models.PostersUnavailable as error:
            refused = error
    if refused is not None:
        raise refused
    telemetry.record_finder_run(CLEANUP_LABEL, shows_models.CLEANUP_POSTERS_EVERY_SECONDS)
    log.info("posters_cleaned", found=found, deleted=deleted)


def _poster_id(file_key: str) -> UUID | None:
    """The Poster a key belongs to, or None for a file that is not one of our names."""
    try:
        return UUID(file_key.removeprefix(PREFIX).rpartition("-")[0])
    except ValueError:
        return None
