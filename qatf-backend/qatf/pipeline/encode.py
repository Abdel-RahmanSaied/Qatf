"""Stage 5b — reframe to 9:16, burn captions, encode.

All three filtergraphs are verified to produce 1080x1920 with correct duration.
`crop` and `blur` are static; `track` takes a solved crop path from stage 4c and
drives it with `sendcmd`. See "Tracking frames a face, not a speaker" in
CLAUDE.md for what that does and does not do.

Performance, measured (4 clips at 1080x1920, captions burned in, 16 cores):
the encoder is the only thing worth tuning here. The filter chain is noise —
the `ass` filter is 2.1% of a render, `flags=lanczos` costs nothing over
bicubic, `+faststart` is free — and running clips concurrently returns only
1.21x, because the encoder already saturates the machine. See `PRESETS`.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path

from ..core.constants import (
    CAPTION_MAX_WORDS,
    DEFAULT_CAPTION_STYLE,
    TARGET_H,
    TARGET_W,
)
from ..core.errors import CommandFailed, InvalidSetting, ReframeNotConfigured
from ..core.types import Clip, Track, Word
from ..core.utils import binary, log, run, slugify
from .captions import build_ass

#: `track` is `crop` with a moving x. It is deliberately a third mode rather
#: than a change to `crop`: every number in docs/quality.md was measured against
#: the two static graphs, and a mode that did not exist cannot invalidate them.
REFRAME_MODES = ("crop", "blur", "track")

#: Named output sizes. `source` is resolved per-video from the crop region, so
#: it is not in this table.
RESOLUTIONS = {
    "1080p": (1080, 1920),      # what every platform actually delivers
    "1440p": (1440, 2560),
    "4k": (2160, 3840),
}

#: Per-codec encoder flags. H.265 needs `-tag:v hvc1` or QuickTime, Safari and
#: iOS refuse to play the file — it is the single most common HEVC mistake, and
#: the failure is silent (the file is valid, it just will not open).
CODECS = {
    "h264": {
        "encoder": "libx264",
        "profile": "high",
        "pix_fmt": "yuv420p",
        "pix_fmt_10bit": "yuv420p10le",
        "profile_10bit": "high10",
        "extra": [],
    },
    "h265": {
        "encoder": "libx265",
        "profile": "main",
        "pix_fmt": "yuv420p",
        "pix_fmt_10bit": "yuv420p10le",
        "profile_10bit": "main10",
        # hvc1 branding for Apple playback; quiet the x265 banner on every clip
        "extra": ["-tag:v", "hvc1", "-x265-params", "log-level=error"],
    },
}

#: H.265: ~40% smaller than H.264 at equal quality, and the better archival
#: choice. It costs encode time — measured 3.06x libx264 at the same preset —
#: which is why `--preset` matters more now than it did.
#:
#: YouTube accepts HEVC. Some Instagram and TikTok upload paths still prefer
#: H.264, so `--codec h264` remains one flag away.
DEFAULT_CODEC = "h265"

#: Encoder speed presets, slowest first. Both x264 and x265 take these names.
#:
#: The one real performance lever in stage 5. Measured at 1080x1920:
#:
#:      preset      h264     h265    h265/h264
#:      medium     2.67s    8.18s      3.06x
#:      fast       2.42s    5.71s      2.36x
#:      faster     2.01s    5.13s      2.55x
#:      veryfast   1.57s    5.09s      3.25x
#:
#: So `veryfast` is 1.61x faster than `medium` on h265 — the lever is worth
#: more now that h265 is the default.
PRESETS = ("veryslow", "slower", "slow", "medium", "fast", "faster",
           "veryfast", "superfast", "ultrafast")

#: `medium` stays the default deliberately: a clip is rendered once and watched
#: many times, so the default should not trade quality for minutes. Reach for a
#: faster preset while iterating on framing, fonts or captions.
DEFAULT_PRESET = "medium"


#: Where stage 5 encodes: `auto` takes the graphics card when its encoder works
#: here and the CPU otherwise, `gpu` refuses to fall back, `cpu` never asks.
#: From `QATF_ENCODER`, like `QATF_FFMPEG`: it describes the host, not a job.
ENCODER_DEVICES = ("auto", "gpu", "cpu")

#: NVENC per codec: the encoder, and the widest or tallest frame it takes. The
#: H.264 one has no 10-bit mode.
GPU_ENCODERS = {"h264": ("h264_nvenc", 4096), "h265": ("hevc_nvenc", 8192)}

#: NVENC's `-cq` is not x264/x265's `-crf`. Measured on 20 s of real 1080x1920
#: speech: cq = crf + 6 gives the same SSIM (0.9911 against libx265's 0.9909) for
#: a file about 17% larger, in 4 s instead of 54 s. Numbers in docs/quality.md.
GPU_CQ_OFFSET = 6

#: The named presets on NVENC's p1 (fast) to p7 scale. Any preset not here is p7:
#: it costs almost nothing extra.
GPU_PRESETS = {"veryfast": "p4", "superfast": "p2", "ultrafast": "p1"}


def encoder_device() -> str:
    device = os.environ.get("QATF_ENCODER", "").strip().lower() or "auto"
    if device not in ENCODER_DEVICES:
        raise InvalidSetting(f"QATF_ENCODER must be one of {', '.join(ENCODER_DEVICES)}")
    return device


@lru_cache(maxsize=1)
def gpu_encoder_works() -> bool:
    """Encode one frame on the graphics card, once per process.

    ffmpeg lists `hevc_nvenc` on a machine with no card at all, and a container
    can see the card without its video library, so only an encode answers this."""
    cmd = [binary("ffmpeg"), "-v", "error", "-f", "lavfi",
           "-i", "color=black:size=640x360:rate=30", "-frames:v", "1",
           "-c:v", "hevc_nvenc", "-f", "null", "-"]
    try:
        return subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              timeout=30).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def resolve_encoder() -> str:
    """`gpu` or `cpu`: what an encode starts on here."""
    device = encoder_device()
    if device == "auto":
        return "gpu" if gpu_encoder_works() else "cpu"
    return device


def gpu_video_args(codec: str, preset: str, crf: int, *, ten_bit: bool = False) -> list[str]:
    """The NVENC counterpart of a `CODECS` row at the same quality."""
    args = ["-c:v", GPU_ENCODERS[codec][0], "-preset", GPU_PRESETS.get(preset, "p7"),
            "-tune", "hq", "-rc", "vbr", "-cq", str(max(1, min(51, crf + GPU_CQ_OFFSET))),
            "-b:v", "0", "-spatial-aq", "1", "-temporal-aq", "1", "-rc-lookahead", "32",
            "-pix_fmt", "p010le" if ten_bit else "yuv420p",
            "-profile:v", CODECS[codec]["profile_10bit" if ten_bit else "profile"]]
    return args + (["-tag:v", "hvc1"] if codec == "h265" else [])


def run_encode(build: Callable[[bool], list[str]], *, codec: str, size: tuple[int, int],
               ten_bit: bool = False,
               on_output: Callable[[str], None] | None = None) -> None:
    """Run the command `build(gpu)` returns, on the card when it can take the job.

    A card that is busy or out of memory fails at encode time, after every check
    said yes. Under `auto` the CPU then makes the same clip and the log says so."""
    kwargs = {} if on_output is None else {"on_output": on_output}
    limit = GPU_ENCODERS[codec][1]
    fits = max(size) <= limit and not (codec == "h264" and ten_bit)
    if fits and resolve_encoder() == "gpu":
        try:
            return run(build(True), **kwargs)
        except CommandFailed as exc:
            if encoder_device() == "gpu":
                raise
            # The first line is the command; ffmpeg's own words follow it.
            why = " | ".join(str(exc).splitlines()[1:][-4:])
            log(f"      WARNING the graphics card could not encode this, using the CPU: {why}")
    run(build(False), **kwargs)


def parse_resolution(value: str) -> tuple[int, int] | None:
    """`1080p` / `4k` / `1216x2160` -> (w, h). `source` -> None (resolve later)."""
    key = value.strip().lower()
    if key == "source":
        return None
    if key in RESOLUTIONS:
        return RESOLUTIONS[key]
    if "x" in key:
        w, _, h = key.partition("x")
        try:
            return even(int(w)), even(int(h))
        except ValueError:
            pass
    # The rejected value is deliberately NOT quoted back. This message reaches
    # the caller through the 422 handler, and "never echo caller input" is a
    # rule the handler cannot enforce on its own: it strips FastAPI's `input`
    # field, but it cannot un-say a value a validator formatted into its own
    # prose. The allowed set is what makes the message actionable anyway.
    raise ValueError(
        f"unknown resolution. Use source, {', '.join(RESOLUTIONS)}, "
        f"or WxH like 1216x2160"
    )


def even(n: int) -> int:
    """H.264/H.265 with 4:2:0 chroma require even dimensions."""
    return n - (n % 2)


def native_size(src_w: int, src_h: int, mode: str) -> tuple[int, int]:
    """The 9:16 output size that resamples the source as little as possible.

    For `crop` that is the crop region itself — a 3840x2160 source yields a
    1215x2160 slice, so 1216x2160 (rounded to even) is every source pixel with
    no scaling at all. For `blur` the constraint is the full frame width, which
    has to fit inside 9/16 of the height, so height drives the size.

    `track` takes the same window as `crop` and only moves it, so it takes the
    same size. Falling through to the `blur` branch here would have asked for a
    3840x6826 output on a 4K source."""
    if mode in ("crop", "track"):
        return even(min(src_w, round(src_h * 9 / 16))), even(src_h)
    # blur: the source must fit within the width, so the frame is as tall as
    # 16/9 of that width
    return even(src_w), even(round(src_w * 16 / 9))


def crop_x_px(cx: float, src_w: int, src_h: int) -> int:
    """Normalised subject centre -> the crop filter's left edge, in pixels.

    `crop`'s x is an edge, not a centre, so the half-width comes off here. The
    result is clamped to the frame and forced even: at 4:2:0 an odd offset
    lands the luma and chroma planes half a chroma sample apart, which shows up
    as colour shimmering along vertical edges while the window pans."""
    out_w = even(min(src_w, round(src_h * 9 / 16)))
    x = int(round(cx * src_w - out_w / 2))
    x = max(0, min(x, src_w - out_w))
    return x - (x % 2)


def write_sendcmd(track: Track, path: Path, src_w: int, src_h: int) -> Path:
    """Write the crop path as an ffmpeg sendcmd script.

    One command per keyframe; sendcmd holds the previous value until the next
    one, so the gaps a shot change leaves are correct rather than missing.

    The values are integers this file computed — nothing from the track reaches
    the script as text — so a hand-edited track cannot inject sendcmd syntax.
    The escaping that does matter is on the *path*, in `filtergraph`."""
    lines = [f"{k.t:.3f} crop x {crop_x_px(k.cx, src_w, src_h)};"
             for k in track.keyframes]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _escape_path(path: Path) -> str:
    """Escape a path for use inside a single-quoted filter argument.

    **libavfilter tokenizes filter arguments twice** — once in the graph parser,
    then again in `av_opt_set_from_string` on the filter's own options — and an
    escape has to survive both passes. That is why the two characters here are
    treated differently, and the asymmetry is not a typo:

      ':'  ->  '\\:'      one backslash. Inside single quotes it is literal at
                          level 1 and consumed as an escape at level 2.
      "'"  ->  "'\\\\\\''"  the close-escape-reopen idiom, with the backslash
                          itself escaped so a backslash survives level 1 and is
                          still there to protect the quote at level 2.

    Writing the shell idiom `'\\''` — correct for one level — passes the graph
    parser and is then re-read as a quote by the second pass, which DELETES the
    apostrophe: `-o "Ahmed's clips/"` became `Ahmeds clips/`, libass failed to
    open the file, and every clip died at stage 5 with exit 234. Verified
    against ffmpeg 7.1.1 in both directions.

    Used by the `ass` filter and by `sendcmd`, so a regression here breaks
    captions and subject tracking together."""
    return (str(path).replace("\\", "/")
            .replace("'", r"'\\\''")
            .replace(":", r"\:"))


def filtergraph(mode: str, ass_path: Path | None,
                width: int = TARGET_W, height: int = TARGET_H,
                cmd_path: Path | None = None, x0: int | None = None) -> str:
    """9:16 reframe. 'crop' for centred talking heads, 'blur' when the subject
    moves or the framing is wide, 'track' to follow the speaker.

    `blur` measured 1.8x the render time of `crop` — `gblur=sigma=32` over a
    full frame is the expense — for a result that also carries ~3x fewer subject
    pixels. It is slower AND softer; pick it only when the framing needs it.

    `track` takes the crop window from stage 4c. Two shapes: with `cmd_path` it
    is driven per-frame by sendcmd; with `x0` alone it is a static crop at a
    measured offset, which is what a single-keyframe track means and costs
    exactly what `crop` costs."""
    if mode == "crop":
        base = (
            f"[0:v]crop=w='min(iw,ih*9/16)':h=ih:x='(iw-out_w)/2':y=0,"
            f"scale={width}:{height}:flags=lanczos,setsar=1[v0]"
        )
    elif mode == "track":
        if cmd_path is None and x0 is None:
            raise ValueError("track mode needs cmd_path or x0")
        # x0 seeds the window so frame 0 is already framed; without it the first
        # frame renders at x=0 until the first command lands.
        start_x = x0 if x0 is not None else 0
        prefix = f"sendcmd=f='{_escape_path(cmd_path)}'," if cmd_path else ""
        base = (
            f"[0:v]{prefix}crop=w='min(iw,ih*9/16)':h=ih:x={start_x}:y=0,"
            f"scale={width}:{height}:flags=lanczos,setsar=1[v0]"
        )
    elif mode == "blur":
        base = (
            "[0:v]split=2[bg][fg];"
            f"[bg]scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height},gblur=sigma=32[bgb];"
            f"[fg]scale={width}:-2:flags=lanczos[fgs];"
            "[bgb][fgs]overlay=(W-w)/2:(H-h)/2,setsar=1[v0]"
        )
    else:
        raise ValueError(f"unknown reframe mode: {mode!r}, expected one of {REFRAME_MODES}")

    if ass_path is None:
        return base + ";[v0]null[v]"
    return base + f";[v0]ass='{_escape_path(ass_path)}'[v]"


def progress_seconds(line: str) -> float | None:
    """Seconds encoded so far, from one line of ffmpeg's `-progress` output.

    ffmpeg writes `key=value` blocks; `out_time_us` is the position reached in
    the OUTPUT, in microseconds (`out_time_ms` is the same number under an older,
    misleading name). Early lines carry `N/A` before the first frame lands.
    Anything else is not a reading."""
    key, _, value = line.strip().partition("=")
    if key not in ("out_time_us", "out_time_ms") or not value.strip().lstrip("-").isdigit():
        return None
    return max(0.0, int(value) / 1_000_000)


def render(video: Path, clip: Clip, ass_path: Path | None,
           out_path: Path, mode: str, crf: int = 20,
           fps: float | None = None,
           width: int = TARGET_W, height: int = TARGET_H,
           codec: str = DEFAULT_CODEC, ten_bit: bool = False,
           preset: str = DEFAULT_PRESET,
           cmd_path: Path | None = None, x0: int | None = None,
           on_progress: Callable[[float], None] | None = None) -> Path:
    """Encode one clip.

    `preset` is the encoder speed/quality trade and the only knob that
    measurably moves render time — see PRESETS. It matters more since h265
    became the default, because libx265 is ~3x libx264 at the same preset.

    `fps=None` preserves the source frame rate, which is the right default.
    Forcing a round 30 on NTSC-rate footage (30000/1001 = 29.97) makes ffmpeg
    duplicate roughly one frame every 33 seconds — invisible in a still, a
    periodic micro-stutter in motion. This used to be hardcoded.

    `ten_bit` keeps 10-bit precision end to end. Worth it from a 10-bit source
    (ProRes is 4:2:2 10-bit): the extra headroom suppresses banding in gradients
    like sky and skin, even though the output chroma is still 4:2:0."""
    if codec not in CODECS:
        raise ValueError(f"unknown codec {codec!r}, expected one of {tuple(CODECS)}")
    if preset not in PRESETS:
        raise ValueError(f"unknown preset {preset!r}, expected one of {PRESETS}")
    spec = CODECS[codec]
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cpu_args = [
        "-c:v", spec["encoder"], "-preset", preset, "-crf", str(crf),
        "-pix_fmt", spec["pix_fmt_10bit"] if ten_bit else spec["pix_fmt"],
        "-profile:v", spec["profile_10bit"] if ten_bit else spec["profile"],
        *spec["extra"],
    ]

    def command(gpu: bool, *tail: str) -> list[str]:
        return [
            "ffmpeg", "-y",
            # -ss BEFORE -i is a fast seek, and resets timestamps to 0 — which is
            # why ASS cue times are written relative to the clip start.
            # No -hwaccel: the frames go back to the CPU for the crop and the
            # captions, and decoding an 8K source that way measured 1.7x SLOWER.
            "-ss", f"{clip.start:.3f}",
            "-i", str(video),
            "-t", f"{clip.duration:.3f}",
            "-filter_complex", filtergraph(mode, ass_path, width, height,
                                           cmd_path=cmd_path, x0=x0),
            "-map", "[v]", "-map", "0:a?",
            *(gpu_video_args(codec, preset, crf, ten_bit=ten_bit) if gpu else cpu_args),
            *(["-r", str(fps)] if fps else []),
            "-c:a", "aac", "-b:a", "160k", "-ar", "48000",
            "-movflags", "+faststart", *tail, str(out_path),
        ]

    where = dict(codec=codec, size=(width, height), ten_bit=ten_bit)
    if on_progress is None:
        run_encode(command, **where)
        return out_path

    def on_output(line: str) -> None:
        seconds = progress_seconds(line)
        if seconds is None:
            return
        # Nothing raised by the reporter may escape: a failure to REPORT how
        # far the encode got must never cost the clip. Same rule as stage 0's
        # download hook.
        try:
            on_progress(min(seconds, clip.duration))
        except Exception as exc:                      # noqa: BLE001
            log(f"render progress report failed, encode continues: "
                f"{type(exc).__name__}: {exc}")

    # The output path stays LAST: it is what callers (and the test fakes) read
    # the destination from.
    run_encode(lambda gpu: command(gpu, "-progress", "pipe:1", "-nostats"),
               on_output=on_output, **where)
    return out_path


def clip_stem(index: int, clip: Clip) -> str:
    return f"{index:02d}-{slugify(clip.title)}"


def _track_args(track: Track | None, cmd_path: Path,
                src: tuple[int, int]) -> tuple[Path | None, int]:
    """(sendcmd file, initial x) for one clip.

    A track with one keyframe or none needs no sendcmd file: a window that never
    moves is a static crop, and rendering it as one costs exactly what `crop`
    costs. That is the common case whenever the detector found nothing, so the
    fallback path is also the cheap path."""
    if track is None or not track.keyframes:
        return None, crop_x_px(0.5, *src)
    x0 = crop_x_px(track.keyframes[0].cx, *src)
    if len(track.keyframes) == 1:
        return None, x0
    return write_sendcmd(track, cmd_path, *src), x0


def render_clip(index: int, clip: Clip, video: Path, words: list[Word],
                out_dir: Path, work: Path, *, total: int = 1,
                mode: str = "crop", font: str | None = None,
                captions: bool = True, per_line: int = CAPTION_MAX_WORDS,
                caption_style: str = DEFAULT_CAPTION_STYLE,
                crf: int = 20, fps: float | None = None,
                width: int = TARGET_W, height: int = TARGET_H,
                codec: str = DEFAULT_CODEC, ten_bit: bool = False,
                preset: str = DEFAULT_PRESET,
                tracks: list[Track] | None = None,
                src: tuple[int, int] | None = None,
                on_progress: Callable[[int, int, float], None] | None = None,
                ) -> Path:
    """Render clip `index` (1-based) of a plan of `total`: its captions, its
    crop path under `track` mode, and the encode. The body of `render_all`'s
    loop, so a caller that drives clips one at a time (the Finished path) gets
    exactly what a whole-plan render gets.

    `tracks` is the plan's list, positional like `render_all`'s: this clip's
    is `tracks[index - 1]`, and a missing one degrades to a centre crop."""
    if mode == "track" and src is None:
        raise ReframeNotConfigured(
            "track mode needs the source dimensions as src=(w, h) — stage 4c "
            "solves in normalised units and this is where they become pixels")
    stem = clip_stem(index, clip)
    ass = (build_ass(clip, words, work / f"{stem}.ass", per_line=per_line,
                     font=font, style=caption_style)
           if captions else None)
    track = tracks[index - 1] if tracks and index <= len(tracks) else None
    cmd_path, x0 = (_track_args(track, work / f"{stem}.cmd", src)
                    if mode == "track" else (None, None))
    clip_progress = ((lambda s: on_progress(index, total, s))
                     if on_progress else None)
    return render(video, clip, ass, out_dir / f"{stem}.mp4", mode,
                  crf=crf, fps=fps, width=width, height=height,
                  codec=codec, ten_bit=ten_bit, preset=preset,
                  cmd_path=cmd_path, x0=x0, on_progress=clip_progress)


def render_all(video: Path, clips: list[Clip], words: list[Word], out_dir: Path,
               work: Path, *, mode: str = "crop", font: str | None = None,
               captions: bool = True, per_line: int = CAPTION_MAX_WORDS,
               caption_style: str = DEFAULT_CAPTION_STYLE,
               crf: int = 20, fps: float | None = None,
               width: int = TARGET_W, height: int = TARGET_H,
               codec: str = DEFAULT_CODEC, ten_bit: bool = False,
               preset: str = DEFAULT_PRESET,
               tracks: list[Track] | None = None,
               src: tuple[int, int] | None = None,
               on_clip: Callable[[int, int, Clip, Path], None] | None = None,
               should_stop: Callable[[], bool] | None = None,
               on_progress: Callable[[int, int, float], None] | None = None,
               ) -> list[Path]:
    """Render a whole plan.

    `on_progress(index, total, seconds)` reports how many seconds of clip
    `index` (1-based) have been encoded, while ffmpeg runs — `on_clip` only
    fires once a clip is finished, which on a 4K source is minutes of nothing.

    Sequential on purpose. Rendering clips concurrently measured 1.21x on 16
    cores — the encoder already saturates them — which does not pay for a pool
    that would fight QATF_WORKERS, GPU memory, and the cancel checkpoint below.

    `should_stop` is checked between clips only — it cannot interrupt an ffmpeg
    call already in flight.

    `tracks` is one solved Track per clip, positionally. It is only read in
    `track` mode, and a missing or empty one degrades to a centre crop for that
    clip alone — one clip where no face was found must not fail the batch.

    `caption_style` is forwarded to `build_ass` as `style=`. Passing it through
    unresolved (rather than a pre-resolved value) is deliberate: `build_ass`
    already carries its own fallback to `pop` when word measurement is
    unavailable, so this stays the single place that decision is made — see
    `captions.resolve_style` for the same decision made a second time, purely
    for the caller's warning and record."""
    if mode == "track" and src is None:
        raise ReframeNotConfigured(
            "track mode needs the source dimensions as src=(w, h) — stage 4c "
            "solves in normalised units and this is where they become pixels")
    outputs: list[Path] = []
    total = len(clips)
    for i, clip in enumerate(clips, 1):
        if should_stop and should_stop():
            break
        out = render_clip(i, clip, video, words, out_dir, work, total=total,
                          mode=mode, font=font, captions=captions,
                          per_line=per_line, caption_style=caption_style,
                          crf=crf, fps=fps, width=width, height=height,
                          codec=codec, ten_bit=ten_bit, preset=preset,
                          tracks=tracks,
                          src=src, on_progress=on_progress)
        outputs.append(out)
        if on_clip:
            on_clip(i, total, clip, out)
    return outputs
