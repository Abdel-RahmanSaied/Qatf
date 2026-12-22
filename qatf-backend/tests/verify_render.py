"""Render-and-measure checks for stages 4b, 4c and 5b.

    python tests/verify_render.py

NOT one of the dependency-free suites. `smoke_pipeline.py`, `smoke_llm.py` and
`smoke_api.py` deliberately need no ffmpeg, GPU, key or network; this one needs
**ffmpeg**, and its second fixture needs **OpenCV** and one **network fetch**
(cached afterwards). It exists because of the working agreement that a change to
a filtergraph must be verified by rendering a clip and looking at a frame — this
automates the looking, so the check survives into the next refactor.

Six fixtures, deliberately different in what they can prove:

  A. synthetic   a red bar on a known path, detections hand-built.
                 Exercises framing + sendcmd + the filtergraph with NO detector,
                 so a failure here is geometry, never the model.
  B. real face   a public-domain headshot composited onto a known path.
                 Exercises YuNet as well, and scores detection against a
                 ground truth known in closed form.
  C. pill        `youtube` caption style over a flat background, one frame
                 per word. Measures where the capsule actually lands rather
                 than trusting the `.ass` file — the same discipline as the
                 RTL sweep measurement below, applied to the newer feature
                 that can fail the exact same invisible way.
  D. punctuation  a full stop at the end of an Arabic line. Measures which side
                 of the text it was drawn on; needs no fontconfig or uharfbuzz.
  E. finished    a Finished clip through the motion service: its tags, length and
                 frame rate, the caption pill's sweep and the zoom on a pause.
                 Skipped unless `QATF_MOTION_URL` answers ready.
  F. promo       a promo of three flat colours through the motion service: its tags
                 and length, that the pieces play in the plan's order, that picture
                 and zoom change on the cut's own frame, the header's label and the
                 end card. Skipped as E is.

And, with ffmpeg alone, that the limits on an uploaded thumbnail hold.

Fixtures A and B both render `crop` alongside `track` as a control, and both
ASSERT THE CONTROL FAILS to hold the subject. That is not decoration: the first
version of fixture A produced a source with no subject in it at all (ffmpeg's
`drawbox` evaluates `x` once at init, where `t` is undefined, so the expression
silently yields NaN). Track and crop both reported "subject absent" and it read
exactly like a broken feature. A control that cannot fail is measuring nothing.
Fixture C's control is the `pop` style, which draws no capsule at all — if
`pill_centre` finds one there, it is matching something else.
Fixture D's control is the same caption file with its direction marks removed,
which must put the full stop back on the wrong side.
Fixture E's control is the captions-only render of the same clip, which must
fail the zoom check and show no pill.
Fixture F's control asks for the pieces in the source's order, which must fail.

Measure position, never pixel equality — see the RTL section in CLAUDE.md for
what byte-for-byte frame diffs did to a caption test.
"""

from __future__ import annotations

import http.client
import json
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
import uuid
import zlib
from pathlib import Path

import score_transcript
from _harness import check, report, section

from qatf.core.config import Settings
from qatf.core.constants import (
    DEFAULT_FONT,
    END_SECONDS,
    FACE_DEFAULT,
    PILL_FILL,
    PROMO_END_SECONDS,
    SNAP_TAIL,
    THUMBNAIL_BOX,
)
from qatf.core.errors import CommandFailed, FFmpegNotFound, ThumbnailInvalid
from qatf.core.types import Clip, Detection, Piece, PromoPlan, Word
from qatf.core.utils import binary, check_ffmpeg, probe_video
from qatf.pipeline import (
    audio,
    captions,
    detect,
    encode,
    finish,
    framing,
    motion,
    promo,
    promo_render,
    thumbnail,
)

WORK = Path(__file__).resolve().parent / ".render-check"
SRC_W, SRC_H = 1280, 720
OUT_W, OUT_H = 1080, 1920
DUR = 12.0
PROBES = (0.5, 3.0, 6.0, 9.0, 11.5)

#: Ginger Kerrick's NASA headshot. A US federal work, so public domain. Fetched
#: rather than committed: the repo has no business carrying a photo of a person
#: to test a crop with.
FACE_URL = ("https://commons.wikimedia.org/wiki/"
            "Special:FilePath/Ginger_Kerrick_NASA_Headshot.jpg?width=600")
FACE_CACHE = Path.home() / ".cache" / "qatf" / "face-test.jpg"


def ff(*args: str) -> None:
    # binary(), not the bare name: QATF_FFMPEG exists for hosts where ffmpeg is
    # installed and not on PATH, and the pipeline honours it. A suite that does
    # not resolve it the same way skips itself on exactly those hosts.
    subprocess.run([binary("ffmpeg"), "-y", "-v", "error", *args], check=True)


def raw_frame(video: Path, t: float) -> bytes | None:
    out = subprocess.run(
        [binary("ffmpeg"), "-v", "error", "-ss", f"{t}", "-i", str(video),
         "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"],
        capture_output=True, check=True).stdout
    return out if len(out) >= OUT_W * OUT_H * 3 else None


def red_centre(video: Path, t: float) -> float | None:
    """Horizontal centre of the red pixels, 0..1 of output width.

    `raw_frame` yields **bgr24** — OpenCV's order, which `face_centre` needs —
    so red is the THIRD byte of each pixel, not the first. Reading it as rgb24
    here searches for blue, finds none, and reports the subject absent from both
    the tracked render and the control. That is what it did on the first run."""
    raw = raw_frame(video, t)
    if raw is None:
        return None
    total = weighted = 0
    for y in range(0, OUT_H, 8):
        row = y * OUT_W * 3
        for x in range(OUT_W):
            i = row + x * 3
            blue, green, red = raw[i], raw[i + 1], raw[i + 2]
            if red > 150 and green < 90 and blue < 90:
                total += 1
                weighted += x
    return None if not total else weighted / total / OUT_W


#: PILL_FILL as (r, g, b), 0-255 each. Derived from the constant rather than
#: hardcoded so this test cannot silently drift from the colour production
#: actually paints — see `captions.ass_bgr` for the same hex string read the
#: other direction (into ASS's BGR literal).
_PILL_RGB = tuple(int(PILL_FILL[i:i + 2], 16) for i in (1, 3, 5))

#: Minimum consecutive matching pixels in one scanline to count as capsule
#: rather than an antialiased glyph edge.
#:
#: NOT A HYPOTHETICAL — a real false positive, found by rendering fixture C in
#: a container with real fonts. `pop`'s per-word highlight (`captions.HILITE`,
#: `&H00E0FF&` = RGB 255/224/0) sweeps across the same flat grey background
#: (`0x4a4a4a`) this fixture uses, and the ANTIALIASED EDGE between that
#: yellow and the grey passes through a narrow band of colours that genuinely
#: ARE within `tol` of PILL_FILL and genuinely DO satisfy `red > green >
#: blue` — solving the blend fraction against the highlight gives roughly
#: [0.337, 0.38], and a second window opens around 0.50-0.55 against the dark
#: outline colour. Confirmed independently by rendering words through ffmpeg
#: `drawtext` at the same crf and running this exact colour test: 4, 10 and 4
#: matching pixels on three different probe words, whose centroid swept LEFT
#: TO RIGHT with the highlight — the false "pill" this constant exists to
#: reject. Neither `tol` nor the `red > green > blue` ordering can exclude
#: these pixels on colour alone, because they are not an approximation of
#: orange, they ARE a genuinely orange blend.
#:
#: Density is what actually separates a capsule from an edge: capsule radius
#: is half its height, so a capsule's minimum possible width equals its
#: height — on the order of ~88px at this file's real font metrics — while an
#: antialiased edge is 1-3px wide. 20 sits comfortably below the narrowest
#: real capsule and far above any edge, so counting a pixel only when it is
#: part of a horizontal run at least this long keeps the capsule and drops
#: the edge.
#:
#: Do NOT "fix" a future false positive by narrowing `tol` instead of raising
#: this. `tol` is already load-bearing for surviving yuv420p drift on the
#: REAL capsule; tightening it trades a false positive here for a false
#: negative on the sweep checks, which is the direction this test can least
#: afford to be wrong in.
PILL_MIN_RUN = 20

#: A second, independent guard: the total matching pixel count across every
#: sampled row. A handful of runs that individually happen to clear
#: PILL_MIN_RUN — unlikely, but not provably impossible on a busier render —
#: still cannot alone produce a centroid. A real capsule, sampled every 4
#: rows, contributes on the order of thousands of matching pixels; this floor
#: sits far below that and comfortably above anything edge noise could
#: plausibly accumulate.
PILL_MIN_PIXELS = 200


def pill_centre(video: Path, t: float) -> float | None:
    """Horizontal centre of pill-coloured pixels, 0..1 of frame width, or None.

    Same decode path and **bgr24** gotcha as `red_centre` — read it as rgb24
    and this reports the capsule absent from every frame, the same false
    "feature broken" result that reading order produced once already in this
    file.

    PILL_FILL (`#B4560A` -> RGB 180/86/10) round-trips through yuv420p and a
    lossy h264 encode with some drift, so this matches a band around the fill
    rather than the exact triple. That band is deliberately NOT tight enough
    on its own to be the only line of defence — see `PILL_MIN_RUN` for the
    real false positive that produced (matching `pop`'s own highlight, at an
    antialiased edge) and why a density requirement, not a tighter tolerance,
    is the fix. A pixel only counts toward the centroid when it is part of a
    horizontal run of at least `PILL_MIN_RUN` consecutive matches; the whole
    frame is then held to a `PILL_MIN_PIXELS` floor as a second guard."""
    raw = raw_frame(video, t)
    if raw is None:
        return None
    r0, g0, b0 = _PILL_RGB
    tol = 45
    total = weighted = 0
    for y in range(0, OUT_H, 4):
        row = y * OUT_W * 3
        run_start = None
        # Scan one past the last column so a run touching the frame edge is
        # flushed by the same code path as an interior one — `matched` is
        # forced False on that extra iteration, closing any open run.
        for x in range(OUT_W + 1):
            matched = False
            if x < OUT_W:
                i = row + x * 3
                blue, green, red = raw[i], raw[i + 1], raw[i + 2]
                matched = (abs(red - r0) <= tol and abs(green - g0) <= tol
                          and abs(blue - b0) <= tol and red > green > blue)
            if matched:
                if run_start is None:
                    run_start = x
                continue
            if run_start is not None:
                run_len = x - run_start
                if run_len >= PILL_MIN_RUN:
                    total += run_len
                    # sum of x in [run_start, x-1]; (a+b)*n is always even
                    # for a run of consecutive integers, so // 2 is exact.
                    weighted += (run_start + x - 1) * run_len // 2
                run_start = None
    return None if total < PILL_MIN_PIXELS else weighted / total / OUT_W


def face_centre(video: Path, t: float) -> float | None:
    """Where a detector finds the face in a RENDERED frame, 0..1 of width.

    A second, independent detector run — the track is not consulted, so this
    cannot confirm itself."""
    import cv2
    import numpy as np
    raw = raw_frame(video, t)
    if raw is None:
        return None
    frame = np.frombuffer(raw, dtype=np.uint8).reshape(OUT_H, OUT_W, 3)
    det = cv2.FaceDetectorYN.create(str(detect.yunet_model()), "",
                                    (OUT_W, OUT_H), detect.YUNET_SCORE, 0.3, 5000)
    _, faces = det.detect(frame)
    if faces is None or not len(faces):
        return None
    f = max(faces, key=lambda f: f[2] * f[3])
    return float((f[0] + f[2] / 2) / OUT_W)


def render_pair(video: Path, clip: Clip, track, stem: str) -> tuple[Path, Path]:
    for mode in ("track", "crop"):
        encode.render_all(
            video, [clip], [], WORK / stem / mode, WORK / stem,
            mode=mode, captions=False, codec="h264", preset="veryfast",
            width=OUT_W, height=OUT_H,
            tracks=[track] if mode == "track" else None,
            src=(SRC_W, SRC_H) if mode == "track" else None)
    name = encode.clip_stem(1, clip) + ".mp4"
    return WORK / stem / "track" / name, WORK / stem / "crop" / name


def score(label: str, tracked: list, control: list) -> None:
    """The three assertions every fixture makes, in one place."""
    seen = [v for v in tracked if v is not None]
    ctrl = [v for v in control if v is not None]
    check(f"{label}: track holds the subject in every frame",
          len(seen) == len(tracked), f"{len(seen)}/{len(tracked)}")
    check(f"{label}: track keeps it near centre",
          bool(seen) and max(abs(v - 0.5) for v in seen) < 0.12,
          f"worst offset {max((abs(v - 0.5) for v in seen), default=float('nan')):.3f}")
    # If the control also passes, the fixture is not exercising anything.
    check(f"{label}: CONTROL — static crop loses the subject, proving the "
          f"measurement is real",
          len(ctrl) < len(control), f"crop held it in {len(ctrl)}/{len(control)}")


def spoken(tokens: tuple[str, ...], spans: tuple[tuple[float, float], ...]) -> list[Word]:
    """One `Word` per token, timed by `spans` — (start, end) pairs, positional."""
    return [Word(tok, s, e) for tok, (s, e) in zip(tokens, spans, strict=True)]


def render_pill(video: Path, clip: Clip, words: list[Word], style: str,
                font: str, work: Path, stem: str) -> Path:
    """Build one `style`-caption track and burn it onto `video`.

    `mode="crop"` on a source already at OUT_W x OUT_H is a no-op reframe —
    `crop`'s width is `min(iw, ih*9/16)`, which is `iw` here — so a flat
    background stays exactly the colour ffmpeg was asked for; nothing in this
    path scales or resamples it."""
    ass = captions.build_ass(clip, words, work / f"{stem}.ass", font=font, style=style)
    return encode.render(video, clip, ass, work / f"{stem}.mp4", "crop",
                         codec="h264", preset="veryfast")


try:
    # check_ffmpeg, not shutil.which: it honours QATF_FFMPEG and it actually
    # RUNS the binary. `which` reported nothing on a host where ffmpeg was
    # configured by env, and this suite — the only one that catches what a
    # dimension check misses — exited 0 without rendering anything.
    check_ffmpeg()
except FFmpegNotFound as exc:
    print(f"{exc}\nthis suite renders, so there is nothing to do")
    raise SystemExit(0) from None

if WORK.exists():
    shutil.rmtree(WORK)
WORK.mkdir(parents=True)

# ---------------------------------------------------------------- fixture A
section("fixture A — synthetic bar, solver and filtergraph only")
# overlay, not drawbox: drawbox evaluates x once at init where `t` is undefined,
# so an expression there silently draws nothing at all. See the module docstring.
bar = WORK / "a.mp4"
ff("-f", "lavfi", "-i", f"color=c=0x303030:s={SRC_W}x{SRC_H}:d={DUR}:r=30",
   "-f", "lavfi", "-i", f"color=c=red:s=90x160:d={DUR}:r=30",
   "-filter_complex", "[0][1]overlay=x='300+t*60':y=280:eval=frame",
   "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", str(bar))

bar_true = lambda t: (300.0 + 60.0 * t + 45) / SRC_W          # noqa: E731
clip_a = Clip(0.0, DUR, "bar")
crop_w = framing.crop_width(SRC_W, SRC_H)
dets_a = [Detection(t=i / 3.0, cx=bar_true(i / 3.0), cy=0.5, w=90 / SRC_W,
                    h=160 / SRC_H, score=0.95)
          for i in range(int(DUR * 3) + 1)]
track_a = framing.solve(dets_a, clip_a, crop_w, detector="synthetic", tier="balanced")
check("solver produced a moving path", not track_a.fallback and len(track_a.keyframes) > 1,
      f"{len(track_a.keyframes)} keyframes")
t_a, c_a = render_pair(bar, clip_a, track_a, "a")
score("synthetic", [red_centre(t_a, t) for t in PROBES],
      [red_centre(c_a, t) for t in PROBES])

# --------------------------------------------------------------- the decoder
section("stage 4b decode — ffmpeg only, no detector")
# Between fixture A (no ffmpeg subprocess of its own) and fixture B (needs
# OpenCV) sat the one function with neither: `_frames` drives ffmpeg directly
# rather than through `core.utils.run`, so it re-implements the failure handling
# that module owns. On a host without OpenCV — which is most of them until
# someone installs the extra — none of this was exercised at all.
_span, _fps = (2.37, 5.0), 3.0
_got = [t for t, _ in detect._frames(bar, _span, _fps, 160, 90)]
check("decode lands on the zero-anchored grid, not on the span edge",
      _got and _got[0] == 2.667, f"first instant {_got[0] if _got else None}")
# The bug this catches is invisible in one run: labelling by accumulation from a
# rounded start gave 3.334 here and 3.333 for the same instant in the span
# below, so `framing._observations` saw one moment as two.
_wider = [t for t, _ in detect._frames(bar, (2.0, 5.0), _fps, 160, 90)]
check("a re-sampled span reproduces the same instants exactly",
      all(t in _wider for t in _got if t >= 2.0),
      f"{sorted(set(_got) - set(_wider))} drifted")
check("every decoded frame is the size the detector was configured for",
      all(len(b) == 160 * 90 * 3
          for _, b in detect._frames(bar, (0.0, 1.0), _fps, 160, 90)))

# A failed decode must RAISE. Returning [] reads as "no faces here", and
# `detections_for` writes that span to the cache as covered — so one bad decode
# permanently convinces every later run that the footage holds no subject.
_corrupt = WORK / "not-a-video.mp4"
_corrupt.write_bytes(b"this is not a video" * 100)
try:
    list(detect._frames(_corrupt, (0.0, 2.0), _fps, 160, 90))
    check("a failed decode raises rather than reading as 'no faces'", False,
          "returned empty")
except CommandFailed:
    check("a failed decode raises rather than reading as 'no faces'", True)

# No timeout and no kill() in here means a hang, not a failure.
_gen = detect._frames(bar, (0.0, DUR), 8.0, 160, 90)
next(_gen)
_gen.close()
check("abandoning the decode mid-span does not deadlock on wait()", True)

_saved = os.environ.get("QATF_FFMPEG")
os.environ["QATF_FFMPEG"] = str(WORK / "no-such-ffmpeg.exe")
try:
    list(detect._frames(bar, (0.0, 1.0), _fps, 160, 90))
    _typed = False
except FFmpegNotFound:
    _typed = True
except FileNotFoundError:
    _typed = False          # raw OSError escaping the pipeline is the bug
finally:
    if _saved is None:
        os.environ.pop("QATF_FFMPEG", None)
    else:
        os.environ["QATF_FFMPEG"] = _saved
check("a missing ffmpeg is FFmpegNotFound, not a raw FileNotFoundError", _typed)

# ------------------------------------------------------- score_transcript.py
section("score_transcript.speech_intervals — a failed ffmpeg must raise")
# speech_intervals used to trust silencedetect's stderr unconditionally: no
# silence_start/silence_end lines parses as ZERO silences, so a failed ffmpeg
# call (bad path, unsupported codec, missing binary) read as the WHOLE file
# being speech — a failed measurement rendering as a clean result, on exactly
# the metric that exists to catch that shape of bug (uncovered_speech leans on
# this being honest). Lives here, not in smoke_pipeline.py, because it needs a
# real ffmpeg to actually fail against.
_bad_audio = WORK / "not-audio.wav"
_bad_audio.write_bytes(b"not a real wav file, just plain bytes" * 200)
# probe_duration is checked first in speech_intervals and already raises on
# its own failure — a garbage file usually fails there too, which would make
# this check pass for the WRONG reason (the pre-existing duration guard, not
# the silencedetect-returncode check this is actually verifying). Fake a
# valid duration so the run reaches the real ffmpeg silencedetect call, which
# then genuinely fails on non-audio bytes.
_real_probe_duration = score_transcript.probe_duration
score_transcript.probe_duration = lambda *a, **k: 5.0
try:
    score_transcript.speech_intervals(_bad_audio)
    check("speech_intervals raises rather than reporting a full-file speech span",
          False, "returned a speech list instead of raising")
except CommandFailed:
    check("speech_intervals raises rather than reporting a full-file speech span", True)
finally:
    score_transcript.probe_duration = _real_probe_duration

# ------------------------------------------------------------- the thumbnail
section("thumbnail — the limits hold on a real ffmpeg")


def grey_png(width: int, height: int, rows: int | None = None) -> bytes:
    """A black PNG of one bit a pixel: a few KB, however large it says it is.
    `rows` is how many are really there."""
    def chunk(kind: bytes, body: bytes) -> bytes:
        return (len(body).to_bytes(4, "big") + kind + body
                + zlib.crc32(kind + body).to_bytes(4, "big"))
    size = width.to_bytes(4, "big") + height.to_bytes(4, "big")
    pixels = bytes(((width + 7) // 8 + 1) * (height if rows is None else rows))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", size + b"\x01\x00\x00\x00\x00")
            + chunk(b"IDAT", zlib.compress(pixels, 9)) + chunk(b"IEND", b""))


def stored(data: bytes, folder: Path) -> tuple[int, int] | None:
    """The stored picture's width and height, or None when it was refused."""
    try:
        size = probe_video(thumbnail.store(data, folder))
    except ThumbnailInvalid:
        return None
    return size["width"], size["height"]


t_dir = WORK / "thumb"
t_dir.mkdir()
for t_ext, t_args in (("png", ()), ("jpg", ("-q:v", "2")), ("webp", ("-c:v", "libwebp"))):
    t_src = t_dir / f"in.{t_ext}"
    ff("-f", "lavfi", "-i", "testsrc2=s=1920x1080", "-frames:v", "1", *t_args, str(t_src))
    t_size = stored(t_src.read_bytes(), t_dir / t_ext)
    check(f"a real {t_ext} picture is stored, scaled into the box",
          t_size == THUMBNAIL_BOX, str(t_size))
# The same picture on both sides of the limit, whole both times: only its size can be
# what refuses the second.
t_wide = 8000
t_most = thumbnail.MAX_PIXELS // t_wide
t_size = stored(grey_png(t_wide, t_most - 1), t_dir / "png")
check("CONTROL — a picture just under the pixel limit is stored", t_size is not None,
      str(t_size))
t_kept = (t_dir / "png" / thumbnail.NAME).read_bytes()
check("the same picture just over the pixel limit is refused",
      stored(grey_png(t_wide, t_most + 1), t_dir / "png") is None)
check("a few KB that say 3.6 billion pixels are refused",
      stored(grey_png(60000, 60000, rows=100), t_dir / "png") is None)
t_left = sorted(p.name for p in (t_dir / "png").iterdir())
check("a refused picture leaves the earlier thumbnail, and nothing of its own",
      t_left == [thumbnail.NAME]
      and (t_dir / "png" / thumbnail.NAME).read_bytes() == t_kept, str(t_left))

# ---------------------------------------------------------------- fixture B
section("fixture B — real face, full stage 4b chain")
try:
    import cv2  # noqa: F401
    have_cv2 = True
except ImportError:
    have_cv2 = False

if not have_cv2:
    print("  SKIP  OpenCV not installed — `pip install -e \".[track]\"` to run this")
elif detect.yunet_model() is None:
    print("  SKIP  no YuNet weights found")
else:
    if not FACE_CACHE.exists():
        FACE_CACHE.parent.mkdir(parents=True, exist_ok=True)
        try:
            req = urllib.request.Request(FACE_URL, headers={
                "User-Agent": "qatf-tests/0.1 (render verification; +https://example.invalid)"})
            with urllib.request.urlopen(req, timeout=30) as resp:
                body = resp.read()
            # Validate BEFORE it reaches the permanent cache. A 200 carrying a
            # rate-limit page or a captive-portal interception is still a 200,
            # and writing it here poisons ~/.cache/qatf for good: every later
            # run takes the exists() fast path, ffmpeg rejects the HTML, and the
            # suite dies with a traceback instead of the SKIP below. Nothing
            # re-fetches.
            if len(body) < 4096 or not body.startswith(b"\xff\xd8\xff"):
                print(f"  SKIP  the fetched test face is not a JPEG "
                      f"({len(body)} bytes, starts {body[:8]!r})")
            else:
                FACE_CACHE.write_bytes(body)
        except (urllib.error.URLError, TimeoutError, OSError,
                http.client.HTTPException) as exc:
            # HTTPException, not just OSError: http.client.IncompleteRead — a
            # truncated read part-way through the download — derives from
            # HTTPException and would otherwise escape as a traceback rather
            # than the intended skip.
            print(f"  SKIP  could not fetch the test face ({exc})")

    if not FACE_CACHE.exists():
        # A skip here means the ONLY fixture that exercises YuNet, the
        # detection-against-ground-truth score and the face-cache-key checks
        # did not run — and `report()` counts passes and failures, not skips,
        # so the suite exits 0 and reads as a clean run. Offline that is the
        # right behaviour; on CI it is the job silently not testing the feature
        # it exists for, so CI sets QATF_REQUIRE_FIXTURES and gets a failure.
        if os.environ.get("QATF_REQUIRE_FIXTURES"):
            check("fixture B ran (QATF_REQUIRE_FIXTURES is set)", False,
                  f"the test face is unavailable at {FACE_CACHE} and could not "
                  f"be fetched — the whole stage-4b detection path was skipped")
    else:
        FACE_W = 300
        # the detector put the face centre at 0.4729 of the headshot's width
        face_true = lambda t: (250.0 + 55.0 * t + FACE_W * 0.4729) / SRC_W   # noqa: E731
        face_vid = WORK / "b.mp4"
        ff("-f", "lavfi", "-i", f"color=c=0x203040:s={SRC_W}x{SRC_H}:d={DUR}:r=30",
           "-loop", "1", "-i", str(FACE_CACHE),
           "-filter_complex",
           f"[1:v]scale={FACE_W}:-1[f];"
           f"[0:v][f]overlay=x='250+55*t':y=120:eval=frame:shortest=1",
           "-t", str(DUR), "-c:v", "libx264", "-preset", "veryfast",
           "-pix_fmt", "yuv420p", str(face_vid))

        clip_b = Clip(0.0, DUR, "face")
        dets_b, detector = detect.detections_for(face_vid, [clip_b], WORK / "b",
                                                 tier="balanced")
        check("the detector found the face", len(dets_b) > 0, f"{len(dets_b)} detections")
        if dets_b:
            worst = max(abs(d.cx - face_true(d.t)) for d in dets_b if d.t <= DUR)
            check("detected position matches ground truth", worst < 0.02,
                  f"worst error {worst:.4f} of frame width")

        # The cache is keyed to the video, so a second call must not re-detect.
        # Counting detections cannot show that — detection is deterministic, so
        # the counts match whether the cache was consulted or ignored. Count the
        # calls instead: this check has to be able to fail, which is the same
        # rule the crop control in `score` is held to.
        _real_detect_span = detect.detect_span
        _calls = []
        detect.detect_span = lambda *a, **k: (_calls.append(1)
                                              or _real_detect_span(*a, **k))
        try:
            again, _ = detect.detections_for(face_vid, [clip_b], WORK / "b",
                                             tier="balanced")
        finally:
            detect.detect_span = _real_detect_span
        check("the face cache is reused rather than recomputed",
              not _calls and len(again) == len(dets_b),
              f"{len(_calls)} detector runs on the second call")

        # A different video must NOT inherit these detections. Same work dir,
        # same tier — only the footage differs, which is exactly the collision
        # the cache key was missing.
        other = WORK / "b-other.mp4"
        ff("-f", "lavfi", "-i", f"color=c=0x101010:s={SRC_W}x{SRC_H}:d=2:r=30",
           "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", str(other))
        check("a second video in the same work directory gets its own cache",
              detect.cache_key(other, detector, "balanced")
              != detect.cache_key(face_vid, detector, "balanced"))

        track_b = framing.solve(dets_b, clip_b, crop_w, detector=detector,
                                tier="balanced")
        check("the solved track covers the clip",
              not track_b.fallback and track_b.coverage > 0.8, str(track_b.coverage))
        t_b, c_b = render_pair(face_vid, clip_b, track_b, "b")
        score("real face", [face_centre(t_b, t) for t in PROBES],
              [face_centre(c_b, t) for t in PROBES])

# ---------------------------------------------------------------- fixture C
section("fixture C — pill captions: sweep direction (LTR vs RTL) and the "
        "no-pill control")
# `resolve_style` is the ONE place that decides whether a real Measurer is
# available (fontconfig resolving the font to a file, uharfbuzz shaping it) —
# `build_ass` falls through to the same decision when asked for "youtube" and
# gets none. Trust that decision rather than re-deriving it: a host missing
# either dependency returns "pop" here, silently, and rendering anyway would
# measure a `pop` file while believing it was testing `youtube`.
_style_used, _style_warning = captions.resolve_style("youtube", DEFAULT_FONT)
if _style_used != "youtube":
    print(f"  SKIP  pill captions unavailable on this host: {_style_warning}")
else:
    PILL_DUR = 3.0
    # (start, end) for three words, spaced so each has an unhurried, unambiguous
    # active window — see the comment on PILL_PROBES below.
    _spans = ((0.3, 0.9), (1.2, 1.8), (2.1, 2.7))

    # Three words is enough to prove a monotonic sweep and short enough to sit
    # on one caption line (CAPTION_MAX_WORDS=5, and none of these six words is
    # remotely close to the per-line width budget) — one chunk, one pill
    # sweeping across it, no line break to reset the x position partway through.
    en_words = spoken(("yellow", "pizza", "rocket"), _spans)
    ar_words = spoken(("الطقس", "اليوم", "جميل"), _spans)   # "the weather today [is] beautiful"
    clip_c = Clip(0.0, PILL_DUR, "pill")

    # Each word's ACTIVE window (start of one word to the start of the next,
    # per `build_ass_youtube`) covers its own midpoint, so probing there always
    # lands on that word's pill and never on a neighbour's.
    PILL_PROBES = tuple((s + e) / 2 for s, e in _spans)

    # A flat, neutral grey background — NOT testsrc2. A busy test pattern hid
    # the highlight entirely on the first pass of the original RTL sweep
    # measurement (see CLAUDE.md's RTL section); this is that same measurement
    # applied to the pill, so it gets the same background.
    bg = WORK / "c-bg.mp4"
    ff("-f", "lavfi",
       "-i", f"color=c=0x4a4a4a:s={OUT_W}x{OUT_H}:d={PILL_DUR}:r=25",
       "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", str(bg))

    en_video = render_pill(bg, clip_c, en_words, "youtube", DEFAULT_FONT, WORK, "c-en")
    ar_video = render_pill(bg, clip_c, ar_words, "youtube", DEFAULT_FONT, WORK, "c-ar")
    # The control: same words, `pop` style, which draws no capsule at all.
    pop_video = render_pill(bg, clip_c, en_words, "pop", DEFAULT_FONT, WORK, "c-pop")

    en_centres = [pill_centre(en_video, t) for t in PILL_PROBES]
    ar_centres = [pill_centre(ar_video, t) for t in PILL_PROBES]
    pop_centres = [pill_centre(pop_video, t) for t in PILL_PROBES]

    # `and` short-circuits, so the ordering comparisons never run against a
    # None when a pill went missing — that failure surfaces as "not found in
    # every frame" rather than a TypeError.
    check("english: the pill sweeps left to right",
          all(v is not None for v in en_centres)
          and all(b > a for a, b in zip(en_centres, en_centres[1:], strict=False)),
          str(en_centres))
    # THE POINT OF THE FEATURE. If this sweeps left to right, the bidi
    # handling is wrong and the feature is broken in exactly the way the
    # original RTL bug was — invisible in the .ass file, invisible in a
    # dimension check, visible only here.
    check("arabic: the pill sweeps RIGHT TO LEFT",
          all(v is not None for v in ar_centres)
          and all(b < a for a, b in zip(ar_centres, ar_centres[1:], strict=False)),
          str(ar_centres))
    # If the control also finds a "pill", `pill_centre` is matching something
    # other than the capsule and neither check above proves anything — the
    # same rule fixtures A and B hold their crop control to.
    check("CONTROL — the pop style has no pill at all, proving the "
          "measurement is finding the capsule and not some other artefact",
          all(c is None for c in pop_centres), str(pop_centres))

# ---------------------------------------------------------------- fixture D
section("fixture D — punctuation lands on the correct side of an Arabic line")


class _FlatMeasurer:
    """Fixed advances. Only WHICH SIDE the full stop falls on is measured here,
    so this fixture runs on a host with no fontconfig and no uharfbuzz."""

    line_height, ascender = 118.0, 86.0

    def advance(self, text: str) -> float:
        return 45.0 * len(text)

    def ink_extents(self, text: str) -> tuple[float, float]:
        return 80.0, -20.0


def stop_side(video: Path, t: float) -> str | None:
    """Where the full stop is: "left", "right", "middle" or None if not found.

    The fixture's words are all tall letters, so the full stop is the one short
    stretch of ink. Caption text is white or yellow — bright red AND green —
    which the grey background and the dark line box are not."""
    raw = raw_frame(video, t)
    if raw is None:
        return None
    ink: dict[int, list[int]] = {}
    for y in range(OUT_H // 2, OUT_H):
        row = y * OUT_W * 3
        for x in range(OUT_W):
            i = row + x * 3
            if raw[i + 2] > 190 and raw[i + 1] > 170:
                ink.setdefault(x, []).append(y)
    runs: list[list[int]] = []                    # unbroken stretches of columns
    for x in sorted(ink):
        if runs and x - runs[-1][-1] == 1:
            runs[-1].append(x)
        else:
            runs.append([x])
    if len(runs) < 2:
        return None
    heights = []
    for run in runs:
        ys = [y for x in run for y in ink[x]]
        heights.append(max(ys) - min(ys) + 1)
    short = [h < 0.45 * max(heights) for h in heights]
    if sum(short) != 1:
        return None
    return "left" if short[0] else "right" if short[-1] else "middle"


d_bg = WORK / "d-bg.mp4"
ff("-f", "lavfi", "-i", f"color=c=0x4a4a4a:s={OUT_W}x{OUT_H}:d=2:r=25",
   "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", str(d_bg))
clip_d = Clip(0.0, 2.0, "stop")
for d_style in ("box", "pop"):
    for d_label, d_tokens in (("arabic word", ("اااا.",)),
                              ("latin word ending an arabic line", ("ااا", "HHH."))):
        stem = f"d-{d_style}-{len(d_tokens)}"
        d_words = [Word(tok, 0.1 + 0.6 * i, 0.7 + 0.6 * i)
                   for i, tok in enumerate(d_tokens)]
        d_ass = captions.build_ass(clip_d, d_words, WORK / f"{stem}.ass",
                                   style=d_style, measurer=_FlatMeasurer())
        plain = WORK / f"{stem}-control.ass"
        plain.write_text(d_ass.read_text(encoding="utf-8").translate(
            dict.fromkeys((0x202A, 0x202B, 0x202C))), encoding="utf-8")
        sides = [stop_side(encode.render(d_bg, clip_d, a, WORK / f"{a.stem}.mp4", "crop",
                                         codec="h264", preset="veryfast"), 0.5)
                 for a in (d_ass, plain)]
        check(f"{d_style}: {d_label} — the full stop is on the LEFT",
              sides[0] == "left", str(sides[0]))
        check(f"{d_style}: {d_label} — CONTROL without direction marks draws it "
              "to the right of its word", sides[1] in ("right", "middle"), str(sides[1]))

# ---------------------------------------------------------------- fixture E
section("fixture E — a Finished clip: tags, length, caption sweep, zoom")
#: The template's saffron (`SAFFRON` in `qatf-motion/src/look.ts`) as (r, g, b).
_SAFFRON = (245, 169, 30)
E_FPS = "30000/1001"
E_DUR = 6.0
#: The fixture's own pauses, in the tone as well as here: the opening window
#: opens in the first, the camera punches in during the second.
E_PAUSES = ((2.2, 2.6), (3.8, 4.2))
#: In the full frame, before and after the second pause.
E_ZOOM_PROBES = (3.5, 4.7)
#: One caption line after the second pause. The pill takes 4 frames to arrive,
#: so each word is probed 0.3s in.
E_LINE = ((4.3, 4.8), (4.8, 5.3), (5.3, 5.8))
E_PILL_PROBES = tuple(s + 0.3 for s, _ in E_LINE)


def saffron_pill(video: Path, t: float) -> float | None:
    """Horizontal centre of the caption pill, 0..1 of frame width, or None.

    Only the rows the template's caption box sits in, and only runs of at least
    `PILL_MIN_RUN`: the word is drawn dark ON the pill, so the capsule's own
    flat areas are what is counted, never a glyph edge (see `PILL_MIN_RUN`)."""
    raw = raw_frame(video, t)
    if raw is None:
        return None
    r0, g0, b0 = _SAFFRON
    total = weighted = 0
    for y in range(1270, 1430, 2):
        row = y * OUT_W * 3
        run = 0
        for x in range(OUT_W + 1):
            i = row + x * 3
            if (x < OUT_W and abs(raw[i + 2] - r0) <= 30 and abs(raw[i + 1] - g0) <= 30
                    and abs(raw[i] - b0) <= 45):
                run += 1
                continue
            if run >= PILL_MIN_RUN:
                total += run
                weighted += (2 * x - run - 1) * run // 2
            run = 0
    return None if total < PILL_MIN_PIXELS else weighted / total / OUT_W


def green_area(video: Path, t: float) -> float:
    """Share of the frame the fixture's face box covers.

    By ratio, not by level: the template's vignette darkens the box but keeps
    its hue, and everything else in the frame is grey, saffron or near-black."""
    raw = raw_frame(video, t)
    if raw is None:
        return 0.0
    n = 0
    for y in range(0, OUT_H, 4):
        row = y * OUT_W * 3
        for i in range(row, row + OUT_W * 3, 12):
            blue, green, red = raw[i], raw[i + 1], raw[i + 2]
            n += green > 60 and green > 1.6 * red and green > 1.6 * blue
    return n / ((OUT_H // 4) * (OUT_W // 4))


def zooms_in(video: Path) -> tuple[bool, float]:
    """Whether the box grows across the second pause, and by how much.

    The template goes from 1.0x to 1.17x there, so the area from 1 to about
    1.37; its slow push alone moves it by under 3%."""
    before, after = (green_area(video, t) for t in E_ZOOM_PROBES)
    ratio = after / before if before else 0.0
    return 1.2 < ratio < 1.6, ratio


def stream(video: Path, kind: str, *fields: str) -> list[str]:
    out = subprocess.run(
        [binary("ffprobe"), "-v", "error", "-select_streams", f"{kind}:0",
         "-show_entries", f"stream={','.join(fields)}", "-of", "json", str(video)],
        capture_output=True, text=True, check=True).stdout
    got = (json.loads(out).get("streams") or [{}])[0]
    return [str(got.get(f, "")) for f in fields]


_motion = Settings.from_env()
_no_service = (
    "QATF_MOTION_URL is not set; start the motion service to run this"
    if not _motion.motion_url else
    "the motion service at QATF_MOTION_URL is not ready"
    if not motion.ready(_motion.motion_url) else
    "QATF_MOTION_ROOT is not set; it names the folder the service shares"
    if _motion.motion_root is None else "")
if _no_service:
    print(f"  SKIP  {_no_service}")
else:
    # Inside the shared folder, because the service reads and writes there. The
    # clips are copied to WORK and this folder is removed, whatever happens.
    e_work = _motion.motion_root / f".render-check-{uuid.uuid4().hex[:12]}"
    e_work.mkdir()
    try:
        # testsrc2 with its colour removed, so the box is the only green thing in
        # frame and the pill the only saffron one. The box sits where the
        # template zooms when no face is found (FACE_DEFAULT), so it grows in place.
        e_src = e_work / "src.mp4"
        e_gate = "+".join(f"between(t,{a},{b})" for a, b in E_PAUSES)
        e_x = round(SRC_W / 2 + (FACE_DEFAULT[0] - 0.5) * SRC_H * 9 / 16) - 60
        e_y = round(SRC_H * FACE_DEFAULT[1]) - 60
        ff("-f", "lavfi", "-i", f"testsrc2=s={SRC_W}x{SRC_H}:r={E_FPS}:d={E_DUR}",
           "-f", "lavfi", "-i", f"sine=f=220:r=48000:d={E_DUR}",
           "-filter_complex",
           f"[0:v]hue=s=0,drawbox=x={e_x}:y={e_y}:w=120:h=120:color=0x00c040:t=fill[v];"
           f"[1:a]volume=enable='{e_gate}':volume=0[a]",
           "-map", "[v]", "-map", "[a]", "-t", str(E_DUR),
           "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
           "-c:a", "aac", str(e_src))
        audio.extract_audio(e_src, audio.audio_path(e_work))
        clip_e = Clip(0.0, E_DUR, "finished", emphasis=[])

        def finished(words: list[Word], name: str) -> Path:
            """One clip through stages 5d-5f, delivered as H.265."""
            got = finish.finish_all(
                e_src, [clip_e], words, e_work / name, e_work,
                root=_motion.motion_root, url=_motion.motion_url,
                opts=finish.FinishOptions(
                    mode="crop", codec="h265", preset="veryfast", crf=20,
                    resolution="1080p", music=True, source_title="Fixture",
                    handle=None, timing_source="whisper", tracks=None,
                    src=(SRC_W, SRC_H), ten_bit=False, captions=True,
                    fallback={"codec": "h265", "preset": "veryfast"}))
            # Without this every check below would be measuring the captions path.
            check(f"{name}: the template rendered it, no fallback",
                  not got.fell_back and len(got.outputs) == 1, got.note)
            return Path(shutil.copy(got.outputs[0], WORK / f"{name}.mp4"))

        e_spans = ((0.3, 1.0), (1.2, 2.0), *E_LINE)
        ar_words = spoken(("أهلا", "وسهلا", "الطقس", "اليوم", "جميل"), e_spans)
        en_words = spoken(("hello", "there", "yellow", "pizza", "rocket"), e_spans)
        ar_e = finished(ar_words, "e-ar")
        en_e = finished(en_words, "e-en")
        ctl_e = encode.render_clip(1, clip_e, e_src, en_words, e_work / "control", e_work,
                                   codec="h265", preset="veryfast")
        ctl_e = Path(shutil.copy(ctl_e, WORK / "e-control.mp4"))

        e_want = E_DUR + END_SECONDS
        w_h = stream(ar_e, "v", "width", "height")
        check("finished clip is 1080x1920", w_h == ["1080", "1920"], str(w_h))
        rates = stream(ar_e, "v", "r_frame_rate", "avg_frame_rate")
        check("finished clip keeps the source's 30000/1001", set(rates) == {E_FPS}, str(rates))
        tag = stream(ar_e, "v", "codec_name", "codec_tag_string")
        check("finished clip is H.265 tagged hvc1", tag == ["hevc", "hvc1"], str(tag))
        # The raw stream, not the .mp4: the container can carry the colour tags
        # while the bitstream says nothing, and a player may read either.
        e_raw = WORK / "e-ar.hevc"
        ff("-i", str(ar_e), "-map", "0:v:0", "-c", "copy", "-f", "hevc", str(e_raw))
        colour = stream(e_raw, "v", "color_space", "color_transfer", "color_primaries",
                        "color_range")
        check("BT.709 is in the H.265 stream itself, not only the container",
              colour == ["bt709", "bt709", "bt709", "tv"], str(colour))
        for kind, what in (("v", "picture"), ("a", "sound")):
            length = float(stream(ar_e, kind, "duration")[0] or 0)
            check(f"finished {what} lasts the clip plus the end card",
                  abs(length - e_want) < 0.06, f"{length:.3f}s, wanted {e_want:.3f}s")

        ar_pill = [saffron_pill(ar_e, t) for t in E_PILL_PROBES]
        en_pill = [saffron_pill(en_e, t) for t in E_PILL_PROBES]
        check("arabic: the finished pill sweeps RIGHT TO LEFT",
              None not in ar_pill and ar_pill[0] > ar_pill[1] > ar_pill[2], str(ar_pill))
        check("english: the finished pill sweeps left to right",
              None not in en_pill and en_pill[0] < en_pill[1] < en_pill[2], str(en_pill))
        ctl_pill = [saffron_pill(ctl_e, t) for t in E_PILL_PROBES]
        check("CONTROL — the captions-only render has no saffron pill to find",
              ctl_pill == [None] * 3, str(ctl_pill))

        grew, ratio = zooms_in(ar_e)
        check("the face box grows across the pause", grew, f"area x{ratio:.3f}")
        grew, ratio = zooms_in(ctl_e)
        check("CONTROL — the captions-only render FAILS the zoom check, and its box "
              "stays the same size", not grew and abs(ratio - 1) < 0.02, f"area x{ratio:.3f}")
    finally:
        shutil.rmtree(e_work, ignore_errors=True)

# ---------------------------------------------------------------- fixture F
section("fixture F — a promo: tags, length, order, cuts and end card")
F_FPS = 30000 / 1001
F_FRAMES = 120
#: One flat colour for every F_FRAMES of the source, in the source's order.
F_SOURCE = {"red": "0xc02020", "green": "0x20a030", "blue": "0x2030c0"}
#: The order the plan plays them in. Not the source's, or a promo that ignored the plan
#: would pass.
F_PLAYED = ("green", "blue", "red")
#: The first three `ZOOMS` in `qatf-motion/src/promo-schedule.mjs`.
F_ZOOMS = (1.15, 1.3, 1.12)
#: The white square in the source's middle, and its width in an unzoomed promo.
F_SQUARE = 90
F_SQUARE_OUT = F_SQUARE * OUT_H / SRC_H


def flat_colour(raw: bytes) -> str | None:
    """Which segment is on screen, read left of the square, where the template draws
    nothing: under the header's shade and over the captions."""
    sums = [0, 0, 0]                     # blue, green, red
    for y in range(850, 1000, 10):
        for x in range(60, 300, 10):
            i = (y * OUT_W + x) * 3
            for c in range(3):
                sums[c] += raw[i + c]
    top = max(range(3), key=sums.__getitem__)
    if any(sums[top] < 1.6 * sums[c] for c in range(3) if c != top):
        return None
    return ("blue", "green", "red")[top]


def square_zoom(raw: bytes) -> float:
    """How far the template is zoomed in, from the width of the white square."""
    row = 900 * OUT_W * 3
    white = sum(min(raw[i:i + 3]) > 180 for i in range(row, row + OUT_W * 3, 3))
    return white / F_SQUARE_OUT


def share(raw: bytes, test, rows: range) -> float:
    """Share of the pixels in `rows` for which `test(red, green, blue)` holds."""
    n = 0
    for y in rows:
        row = y * OUT_W * 3
        n += sum(test(raw[i + 2], raw[i + 1], raw[i])
                 for i in range(row, row + OUT_W * 3, 12))
    return n / (len(rows) * (OUT_W // 4))


def plays(video: Path, starts: list[float], colours: tuple[str, ...]) -> tuple[bool, list]:
    """Whether each colour is on screen 0.1 s after its piece starts."""
    seen = [flat_colour(raw_frame(video, at + 0.1)) for at in starts]
    return seen == list(colours), seen


if _no_service:
    print(f"  SKIP  {_no_service}")
else:
    f_work = _motion.motion_root / f".render-check-{uuid.uuid4().hex[:12]}"
    f_work.mkdir()
    try:
        # Encoded without colour tags, so the BT.709 below can only be ours.
        f_src = f_work / "src.mp4"
        f_box = (f"drawbox=x={(SRC_W - F_SQUARE) // 2}:y=240:w={F_SQUARE}:h={F_SQUARE}"
                 ":color=white:t=fill")
        ff(*(a for c in F_SOURCE.values() for a in (
                "-f", "lavfi", "-i", f"color=c={c}:s={SRC_W}x{SRC_H}:r={E_FPS}")),
           "-f", "lavfi", "-i", "sine=f=220:r=48000",
           "-filter_complex",
           "".join(f"[{i}:v]trim=end_frame={F_FRAMES},{f_box}[s{i}];" for i in range(3))
           + "[s0][s1][s2]concat=n=3[v]",
           "-map", "[v]", "-map", "3:a", "-t", f"{3 * F_FRAMES / F_FPS:.3f}",
           "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
           "-c:a", "aac", str(f_src))
        f_colour = ("color_space", "color_transfer", "color_primaries")
        f_tags = stream(f_src, "v", *f_colour)
        check("fixture: the source says nothing about its colour",
              set(f_tags) <= {"", "unknown"}, str(f_tags))
        f_png = f_work / "thumb.png"
        ff("-f", "lavfi", "-i", "color=c=0xff00ff:s=1280x720", "-frames:v", "1", str(f_png))

        # Two words in the middle of each segment, far from the next segment's.
        f_from = {c: i * F_FRAMES / F_FPS + 1.0 for i, c in enumerate(F_SOURCE)}
        f_words = [Word(text, at + a, at + b)
                   for at, texts in zip(f_from.values(), (
                       ("أهلا", "وسهلا"), ("الطقس", "جميل"), ("السيرفر", "وقع")), strict=True)
                   for text, (a, b) in zip(texts, ((0.0, 0.5), (0.5, 1.1)), strict=True)]
        f_pieces = [Piece(*promo.cut(f_from[c], f_from[c] + 1.1, f_words, SNAP_TAIL),
                          beat=i == 1) for i, c in enumerate(F_PLAYED)]
        f_plan = PromoPlan(f_pieces, hook="تطبيق بـ2000 جنيه؟", hook_accent="بـ2000 جنيه؟",
                           episode_title="الحلقة الأولى", length_label="9:03",
                           **promo.default_texts("rtl"))
        motion.prime_probe(_motion.motion_url)
        f_out = promo_render.render_promo(
            f_src, f_plan, f_words, f_work / "out", f_work,
            root=_motion.motion_root, url=_motion.motion_url,
            opts=promo_render.PromoOptions(
                mode="crop", codec="h265", preset="veryfast", crf=20, resolution="1080p",
                series="</> السوفتوير فين؟ #1", handle=None, timing_source="whisper",
                src=(SRC_W, SRC_H)),
            thumbnail=thumbnail.store_file(f_png, f_work))
        f_out = Path(shutil.copy(f_out, WORK / "f-promo.mp4"))

        f_holds = promo_render.holds_for(f_pieces)
        f_starts = promo_render.starts_for(f_pieces, f_holds)
        tag = stream(f_out, "v", "codec_name", "codec_tag_string", "width", "height",
                     "r_frame_rate", "avg_frame_rate")
        check("promo is H.265 tagged hvc1, 1080x1920 at the source's 30000/1001",
              tag == ["hevc", "hvc1", "1080", "1920", E_FPS, E_FPS], str(tag))
        f_raw = WORK / "f-promo.hevc"
        ff("-i", str(f_out), "-map", "0:v:0", "-c", "copy", "-f", "hevc", str(f_raw))
        for name, path in (("file", f_out), ("H.265 stream itself", f_raw)):
            colour = stream(path, "v", *f_colour)
            check(f"BT.709 is in the promo's {name}, from a source that did not say",
                  colour == ["bt709"] * 3, str(colour))
        f_speech = promo.total_seconds(f_pieces) + sum(f_holds)
        f_want = f_speech + PROMO_END_SECONDS
        for kind, what in (("v", "picture"), ("a", "sound")):
            length = float(stream(f_out, kind, "duration")[0] or 0)
            check(f"promo {what} lasts the speech, its holds and the end card, to a frame",
                  abs(length - f_want) <= 1 / F_FPS, f"{length:.3f}s, wanted {f_want:.3f}s")

        ok, seen = plays(f_out, f_starts, F_PLAYED)
        check("each piece is on screen 0.1 s after its cut, in the plan's order", ok, str(seen))
        ok, seen = plays(f_out, f_starts, tuple(F_SOURCE))
        check("CONTROL — the same check FAILS for the source's order", not ok, str(seen))

        # A frame is asked for by the time half way to the one before it.
        for k in (1, 2):
            n = round(f_starts[k] * F_FPS)
            before, after = (raw_frame(f_out, (f - 0.5) / F_FPS) for f in (n - 1, n))
            got = [(flat_colour(f), round(square_zoom(f), 2)) for f in (before, after)]
            check(f"cut {k}: picture and zoom change together, on the cut's own frame",
                  [c for c, _ in got] == list(F_PLAYED[k - 1:k + 1])
                  and all(abs(z - want) < 0.03
                          for (_, z), want in zip(got, F_ZOOMS[k - 1:k + 1], strict=True)),
                  str(got))

        def is_label(r: int, g: int, b: int) -> bool:
            return r > 220 and g < 70 and b < 110

        def is_picture(r: int, g: int, b: int) -> bool:
            return r > 190 and b > 190 and g < 90

        labels = [share(raw_frame(f_out, at + 1.2), is_label, range(0, 520, 4))
                  for at in f_starts]
        check("the red YouTube label is in the header over every piece",
              all(v > 0.04 for v in labels), str([round(v, 3) for v in labels]))
        card = share(raw_frame(f_out, f_speech + 2.5), is_picture, range(0, OUT_H, 4))
        check("the end card shows the thumbnail", 0.15 < card < 0.3, f"{card:.3f} of the frame")
        card = share(raw_frame(f_out, f_starts[2] + 0.5), is_picture, range(0, OUT_H, 4))
        check("CONTROL — no thumbnail is found while a piece plays", card == 0, f"{card:.3f}")
    finally:
        shutil.rmtree(f_work, ignore_errors=True)

print(f"\nartifacts left in {WORK} — open the two .mp4 pairs to look at them")
sys.exit(report())
