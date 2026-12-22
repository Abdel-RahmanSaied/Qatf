"""The episode's thumbnail, for a promo's end card.

This module owns a trust boundary. The picture is uploaded by a caller or
fetched from YouTube, and it ends up in front of Chrome, so the original bytes
are never kept or served: ffmpeg decodes one frame, and what is stored is
qatf's own JPEG.
"""

from __future__ import annotations

import os
import re
import uuid
from collections.abc import Callable
from pathlib import Path

from ..core.constants import MAX_THUMBNAIL_BYTES, THUMBNAIL_BOX
from ..core.errors import CommandFailed, FFmpegNotFound, ThumbnailInvalid, UploadTooLarge
from ..core.utils import log, probe_video, run

#: The one name a stored thumbnail has, next to the job's source video.
NAME = "thumbnail.jpg"

_UNREADABLE = "the thumbnail could not be read as a picture"

#: What `sniff` found -> the demuxer and decoder ffmpeg is held to. Left to guess,
#: ffmpeg would open a playlist or a video hidden behind a picture's first bytes.
_FORMATS = {
    "png": ("png_pipe", "png"),
    "jpeg": ("jpeg_pipe", "mjpeg"),
    "webp": ("webp_pipe", "webp"),
}

#: A few KB can declare a picture of billions of pixels. ffmpeg enforces the limit
#: itself, before it allocates the frame, so there is no second header parser here
#: to disagree with it. 40 MP is above any thumbnail and most phone photos.
MAX_PIXELS = 40_000_000

#: The largest single allocation: room for `MAX_PIXELS` at 16 bits a channel.
#: A compressed text chunk inside a PNG is not bounded by the pixel limit.
_MAX_ALLOC = 400_000_000

#: CPU seconds. A real picture takes well under one.
_TIME_LIMIT = 20


def sniff(data: bytes) -> str | None:
    """`"png"`, `"jpeg"` or `"webp"`, from the first bytes alone.

    Never the file name or the declared content type: a caller writes both."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def normalise_cmd(src: Path, dest: Path, kind: str) -> list[str]:
    """Decode one frame of `src`, a `kind` from `sniff`, into a JPEG at `dest`."""
    demuxer, decoder = _FORMATS[kind]
    width, height = THUMBNAIL_BOX
    return [
        "ffmpeg", "-y", "-nostdin", "-v", "error",
        "-timelimit", str(_TIME_LIMIT), "-max_alloc", str(_MAX_ALLOC),
        "-protocol_whitelist", "file", "-f", demuxer,
        "-c:v", decoder, "-max_pixels", str(MAX_PIXELS),
        "-i", str(src),
        "-frames:v", "1", "-map_metadata", "-1",
        # Multiplying by alpha is the picture over black. Dropping alpha instead
        # would show whatever colour the file keeps under its transparent parts.
        "-vf", (f"format=gbrap,premultiply=inplace=1,"
                f"scale=w='min({width},iw)':h='min({height},ih)'"
                f":force_original_aspect_ratio=decrease,format=yuvj420p"),
        # The raw muxer, not image2: image2 reads a `%d` in the path as a pattern.
        "-c:v", "mjpeg", "-q:v", "3", "-f", "mjpeg", str(dest),
    ]


def _reason(exc: CommandFailed) -> str:
    """One short line from a failed command, for the log: the first thing it wrote,
    without the command itself. ffmpeg's later lines only repeat that it failed."""
    lines = (line.strip() for line in str(exc).splitlines()[1:])
    first = next((line for line in lines if line), "it gave no reason")
    first = re.sub(r"^(\[[^\]]*\]\s*)+", "", first) or first      # "[png @ 0x55d0c8]"
    return "".join(c if c.isprintable() else " " for c in first)[:200]


def store(data: bytes, source_dir: Path, *,
          check: Callable[[Path], None] | None = None) -> Path:
    """Re-encode `data` as `source_dir`'s thumbnail and return its path.

    A failure leaves the thumbnail already there untouched, and no message says
    anything about the bytes or where they were put; ffmpeg's own reason is logged.
    `check` is given the finished file before it takes the old one's place, and can
    still refuse it by raising."""
    if len(data) > MAX_THUMBNAIL_BYTES:
        raise UploadTooLarge(
            f"the thumbnail is over the {MAX_THUMBNAIL_BYTES // 1024 ** 2} MB limit")
    kind = sniff(data)
    if kind is None:
        raise ThumbnailInvalid("the thumbnail must be a PNG, JPEG or WebP picture")

    source_dir.mkdir(parents=True, exist_ok=True)
    # Unique names, so two uploads at once cannot read each other's bytes.
    token = uuid.uuid4().hex
    raw = source_dir / f"thumbnail-{token}.in"
    made = source_dir / f"thumbnail-{token}.out"
    dest = source_dir / NAME
    try:
        raw.write_bytes(data)
        try:
            run(normalise_cmd(raw, made, kind))
            # ffmpeg can exit cleanly having decoded nothing.
            if not made.is_file() or made.stat().st_size == 0:
                raise CommandFailed("\nit decoded no picture")
            if check:
                check(made)
        except CommandFailed as exc:
            log(f"      a {kind} thumbnail was refused by ffmpeg: {_reason(exc)}")
            raise ThumbnailInvalid(_UNREADABLE) from exc
        os.replace(made, dest)
    finally:
        raw.unlink(missing_ok=True)
        made.unlink(missing_ok=True)
    return dest


def store_measured(data: bytes, source_dir: Path) -> dict:
    """`store`, returning the stored picture's `width`, `height` and `size_bytes`.

    Measured before it replaces the old one, so a failure to measure is a failure to
    store."""
    size: dict = {}

    def measure(made: Path) -> None:
        try:
            size.update(probe_video(made), size_bytes=made.stat().st_size)
        except FileNotFoundError as exc:
            raise FFmpegNotFound(f"{exc.filename} not found on PATH") from exc
        except CommandFailed as exc:
            # In the shape `run` gives it: what failed, then a line of its own words.
            _, _, said = str(exc).partition(f"{made}: ")
            raise CommandFailed(f"ffprobe failed\n{said}") from exc

    store(data, source_dir, check=measure)
    return size


def store_file(path: Path, source_dir: Path) -> Path:
    """`store` for a file on this machine, which is only ever read."""
    if path.resolve() == (source_dir / NAME).resolve():
        return source_dir / NAME            # already ours: encoding it again only costs quality
    try:
        with path.open("rb") as f:
            data = f.read(MAX_THUMBNAIL_BYTES + 1)
    except OSError:
        raise ThumbnailInvalid("the thumbnail could not be read") from None
    return store(data, source_dir)


def keep_fetched(picture: Path, source_dir: Path, *, replace: bool = False) -> bool:
    """Store our own copy of the picture stage 0 fetched, and delete the original either
    way. Whether it was stored is returned.

    One already there may have been chosen by a person, and is kept. A caller that knows
    it was not says `replace`: it can be another video's. A promo does without a
    thumbnail, so nothing here is a failure."""
    try:
        if replace or path_for(source_dir) is None:
            store_file(picture, source_dir)
            return True
    except (ThumbnailInvalid, UploadTooLarge, OSError) as exc:
        log(f"      the video's thumbnail was not used: {type(exc).__name__}: {exc}")
    finally:
        try:
            picture.unlink(missing_ok=True)
        except OSError as exc:
            log(f"      the fetched thumbnail was not deleted: {type(exc).__name__}")
    return False


def path_for(source_dir: Path) -> Path | None:
    """The stored thumbnail, or None when there is none."""
    path = source_dir / NAME
    return path if path.is_file() else None
