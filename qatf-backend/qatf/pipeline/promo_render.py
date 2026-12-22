"""Stage 5 for a promo — cut, hold, join, describe, draw, deliver.

`render_promo`, at the end, runs it all. Everything above it is command-shaped:
it returns numbers, a manifest or ffmpeg commands, and runs none of them. Two also
write to disk: `piece_cmds` creates the folder its commands write into, and
`join_cmds` that and the two lists ffmpeg joins from.

The pieces of the plan become one muted vertical video and one voice track on the
promo's own timeline, and `build_manifest` describes them to the motion service,
which draws the rest.

`starts_for` is that timeline. Words, cuts, the video and the voice all follow it.
The voice can, to the sample. A video piece is a whole number of frames, so
`piece_cmds` ends each one on the frame nearest to where the timeline says the next
piece starts. The error is then never more than half a frame, at any join: rounding
each piece by itself would let the errors add up instead.
"""

from __future__ import annotations

import errno
import os
import re
import shutil
import statistics
from collections.abc import Callable
from dataclasses import dataclass
from fractions import Fraction
from itertools import pairwise
from pathlib import Path

from ..core import constants as K
from ..core.constants import PROMO_LABELS, PROMO_OUTPUT
from ..core.errors import (
    CommandFailed,
    FinishOptionInvalid,
    MotionFailed,
    MotionNotAvailable,
    MotionStopped,
    PromoNotReady,
)
from ..core.types import Clip, Piece, PromoPlan, Track, Word
from ..core.utils import log, probe_duration, probe_fps, run
from . import detect, emphasis, encode, finish, framing, motion, promo
from .encode import REFRAME_MODES, even, filtergraph

TEMPLATE = "promo"


# -- paths ------------------------------------------------------------------

@dataclass
class PromoPaths:
    """The files one promo reads and writes.

    `motion` and `sfx` are written by the service and `thumb` is the caller's copy
    of the thumbnail; the rest are stage 5d's. `out` is the delivered promo, and
    `part` the file it is while it is being written: `out` is always whole."""

    pieces_video: list[Path]
    pieces_voice: list[Path]
    video: Path
    voice: Path
    first_frame: Path
    thumb: Path
    motion: Path
    sfx: Path
    part: Path
    out: Path


def promo_paths(work: Path, out_dir: Path, count: int) -> PromoPaths:
    """Every intermediate under `<work>/promo`, and only the promo in `out_dir`, where
    any file can be downloaded by its name. Pure: creates nothing."""
    base = Path(work) / "promo"
    numbers = range(1, count + 1)
    return PromoPaths(
        pieces_video=[base / f"piece-{n:02d}.mp4" for n in numbers],
        pieces_voice=[base / f"piece-{n:02d}.wav" for n in numbers],
        video=base / "video.mp4",
        voice=base / "voice.wav",
        first_frame=base / "first.jpg",
        thumb=base / "thumb.jpg",
        motion=base / "motion.mp4",
        sfx=base / "sfx.wav",
        part=base / "delivered.mp4",
        out=Path(out_dir) / PROMO_OUTPUT,
    )


# -- the promo's timeline ------------------------------------------------------

def _clip(piece: Piece) -> Clip:
    return Clip(piece.start, piece.end, "")


def holds_for(pieces: list[Piece]) -> list[float]:
    """Seconds each piece stays frozen, in silence, after its last word."""
    last = len(pieces) - 1
    return [max(K.BEAT_HOLD if p.beat else 0.0, K.LAST_HOLD if i == last else 0.0)
            for i, p in enumerate(pieces)]


def starts_for(pieces: list[Piece], holds: list[float]) -> list[float]:
    """Where each piece starts in the promo."""
    starts, at = [], 0.0
    for piece, hold in zip(pieces, holds, strict=True):
        starts.append(at)
        # Added in the order `piece_cmds` adds them. In another order the sums can
        # differ in their last bit, and a time half way between two frames then
        # rounds to one of them here and to the other there.
        at = at + _clip(piece).duration + hold
    return starts


def frame_marks(pieces: list[Piece], holds: list[float], fps: float) -> list[int]:
    """The frame each piece starts on, and then the one the last piece ends on: what
    `piece_cmds` cuts, by the same rounding."""
    starts = starts_for(pieces, holds)
    end = starts[-1] + _clip(pieces[-1]).duration + holds[-1]
    return [round(t * fps) for t in (*starts, end)]


def _piece_words(words: list[Word], piece: Piece, at: float) -> list[Word]:
    """One piece's words, in promo time, for a piece that starts at `at`."""
    clip, out = _clip(piece), []
    for w in finish.shown_words(clip, words):
        start, end = (at + min(max(t - clip.start, 0.0), clip.duration)
                      for t in (w.start, w.end))
        out.append(Word(w.text, start, max(start, end)))
    return out


def retime(words: list[Word], pieces: list[Piece], holds: list[float]) -> list[Word]:
    """The words of each piece, in playing order and promo time.

    Which words is Finished's rule: a blanked one is left out, a stutter stays. A
    word is kept inside its piece's speech, so none reaches into a hold."""
    return [w for piece, at in zip(pieces, starts_for(pieces, holds), strict=True)
            for w in _piece_words(words, piece, at)]


# -- stage 5d: cut, hold and join ------------------------------------------------

def piece_cmds(video: Path, piece: Piece, i: int, paths: PromoPaths, *, mode: str,
               out_size: tuple[int, int], hold: float, at: float, fps: float,
               x0: int | None, cmd_path: Path | None, gpu: bool) -> list[list[str]]:
    """The two ffmpeg commands for piece `i` (0-based): its video, its voice.

    `at` is where the piece starts in the promo (`starts_for`) and `fps` the
    source's rate. They decide on which frame the video piece ends; the rate itself
    is never forced. `out_size` is the size written, with any room for the
    template's zooms already in it. The voice is not normalised here: that happens
    once, over the joined track, so the pieces keep their levels against each other."""
    clip = _clip(piece)
    speech = clip.duration
    for p in (paths.pieces_video[i], paths.pieces_voice[i]):
        p.parent.mkdir(parents=True, exist_ok=True)

    # The piece takes the frames from `first` on, of a promo counted in frames.
    first = round(at * fps)
    spoken = max(1, round((at + speech) * fps) - first)
    total = max(spoken, round((at + speech + hold) * fps) - first)

    # Seeking gives the first frame at or after a time. Half a frame before the one
    # wanted, that is the nearest one.
    seek = max(0.0, clip.start + (first - 0.5) / fps - at)
    # The seek leaves the first frame up to a frame late: move it to 0. Later than
    # that, it is a gap in a variable-rate source, and the voice runs through it.
    # `fps` at the source's own rate then changes nothing at a constant rate, and
    # fills the gaps of a variable one, so that a count of frames is a length of time.
    rate = Fraction(fps).limit_denominator(1001)
    # The last spoken frame is repeated for as long as it takes, and the second trim
    # ends it. A pad of `hold` seconds is rounded to frames by itself and can come out
    # one short, which moves every later piece. Without a hold it still covers a source
    # whose frames end before the piece does.
    filters = [f"setpts='PTS-if(lt(STARTPTS*TB,{1.5 / fps:.6f}),STARTPTS,0)'",
               f"fps=fps={rate}:start_time=0",
               f"trim=end_frame={spoken}", "tpad=stop_mode=clone:stop=-1",
               f"trim=end_frame={total}"]
    graph = filtergraph(mode, None, *out_size, cmd_path=cmd_path, x0=x0)
    video_cmd = [
        "ffmpeg", "-y", "-ss", f"{seek:.6f}", "-t", f"{speech + 2 / fps:.6f}",
        "-i", str(video),
        "-filter_complex", f"{graph};[v]{','.join(filters)}[piece]",
        "-map", "[piece]", "-an",
        *finish.prep_encode_args(gpu), str(paths.pieces_video[i]),
    ]

    fade = K.JOIN_FADE
    sound = [f"afade=t=in:d={fade:g}",
             f"afade=t=out:st={max(0.0, speech - fade):.6f}:d={fade:g}",
             # to a length, like the video, so that both cover a source that ends early
             f"apad=whole_dur={speech + hold:.6f}"]
    # `-t` limits what is read, not what is written: the hold comes after it.
    voice_cmd = [
        "ffmpeg", "-y", "-ss", f"{clip.start:.6f}", "-t", f"{speech:.6f}",
        "-i", str(video), "-vn", "-map", "0:a:0", "-af", ",".join(sound),
        "-ar", "48000", "-c:a", "pcm_s16le", str(paths.pieces_voice[i]),
    ]
    return [video_cmd, voice_cmd]


def _concat_list(joined: Path, pieces: list[Path]) -> Path:
    """Write the list ffmpeg joins `pieces` from. It sits beside them and holds bare
    file names of our own making, so no path needs escaping."""
    path = joined.with_suffix(".txt")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(f"file '{p.name}'\n" for p in pieces), encoding="utf-8")
    return path


def join_cmds(paths: PromoPaths) -> list[list[str]]:
    """The joined video, the joined voice, and the promo's first frame, which the
    end card shows when there is no thumbnail. Run after every `piece_cmds`."""
    videos = _concat_list(paths.video, paths.pieces_video)
    voices = _concat_list(paths.voice, paths.pieces_voice)
    return [
        ["ffmpeg", "-y", "-f", "concat", "-i", str(videos),
         "-c", "copy", "-movflags", "+faststart", str(paths.video)],
        ["ffmpeg", "-y", "-f", "concat", "-i", str(voices),
         "-af", K.VOICE_LOUDNORM, "-ar", "48000", "-c:a", "pcm_s16le", str(paths.voice)],
        ["ffmpeg", "-y", "-i", str(paths.pieces_video[0]),
         "-frames:v", "1", "-q:v", "2", "-update", "1", str(paths.first_frame)],
    ]


# -- what the service is told ------------------------------------------------------

def search_text(handle: str | None, series: str | None, direction: str) -> str:
    """The end card's hint, or "" with nothing to search for."""
    name = (handle or "").strip() or (series or "").strip()
    if not name:
        return ""
    return f"{PROMO_LABELS['rtl' if direction == 'rtl' else 'ltr']['search']} {name}"


#: `LENGTH_LABEL` in `qatf-motion/src/promo-manifest.mjs`.
_LENGTH_LABEL = re.compile(r"\d{1,2}(:\d{2}){1,2}")


def _check_length(seconds: float) -> None:
    if seconds > K.PROMO_MAX_SECONDS:
        raise PromoNotReady(f"the promo is longer than {K.PROMO_MAX_SECONDS} seconds: "
                            "shorten a piece or leave one out")


#: The longest each text the service is sent may be. The accents have none: what is
#: sent of one is a run of its own text, never longer than that.
_TEXT_LIMITS = {
    "hook": K.PROMO_HOOK_MAX,
    "badge": K.PROMO_BADGE_MAX,
    "cta": K.PROMO_CTA_MAX,
    "episode_title": K.PROMO_TITLE_MAX,
    "series": K.PROMO_SERIES_MAX,
}


def check_plan(plan: PromoPlan, *, series: str | None, handle: str | None) -> None:
    """The part of `check_renderable` that needs no transcript, for a caller that has a
    plan before it has paid for one."""
    if not plan.pieces:
        raise PromoNotReady("the promo has no pieces")
    if len(plan.pieces) > K.PROMO_MAX_PIECES:
        raise PromoNotReady(f"the promo has more than {K.PROMO_MAX_PIECES} pieces")
    if sum(p.beat for p in plan.pieces) > 1:
        raise PromoNotReady("only one piece can be the beat")
    for name, limit in _TEXT_LIMITS.items():
        text = (series or "").strip() if name == "series" else getattr(plan, name)
        if len(text) > limit:
            raise PromoNotReady(f"the promo's {name} is longer than {limit} characters")
    if not plan.badge.strip():
        raise PromoNotReady("the header's label (badge) is empty: it is what says that the "
                            "full episode is on YouTube")
    if not plan.cta.strip():
        raise PromoNotReady("the end card's line (cta) is empty: it is what sends people to "
                            "the full episode")
    if plan.length_label and not _LENGTH_LABEL.fullmatch(plan.length_label):
        raise PromoNotReady("the length label must look like 9:03 or 1:02:03, "
                            "or be left empty")
    if not any((text or "").strip() for text in (plan.episode_title, series, handle)):
        raise PromoNotReady("the end card gives nothing to search for: add a title, "
                            "a show name or a channel handle")


def check_renderable(plan: PromoPlan, words: list[Word], *, series: str | None,
                     handle: str | None) -> None:
    """Raise `PromoNotReady` when the plan cannot become a promo in full. A piece is
    named by its number in playing order, never by its words.

    What the service would refuse is refused here too: its own answer comes after
    every piece has been cut, and names a field instead of the trouble."""
    check_plan(plan, series=series, handle=handle)
    for number, p in enumerate(plan.pieces, 1):
        if p.start is None or p.end is None:
            raise PromoNotReady(f"piece {number} is not placed")
        if not p.end > p.start or not promo.piece_text(p, words):
            raise PromoNotReady(f"piece {number} has no words left in it")
    _check_length(promo.total_seconds(plan.pieces) + sum(holds_for(plan.pieces)))


def build_manifest(plan: PromoPlan, words: list[Word], *, paths: PromoPaths, root: Path,
                   fps: float, holds: list[float], face: dict, series: str,
                   handle: str | None, thumbnail: bool, scale: float, codec: str,
                   crf: int, preset: str, timing_source: str) -> dict:
    """The JSON document the motion service renders a promo from.

    `words` is the whole transcript, in the episode's time. `duration` is speech and
    holds; the template adds the end card's seconds itself.

    It and the cuts are the times of the frames really cut. The template works out
    its own frame from each, and JavaScript rounds a half up where Python rounds it to
    even: sent the exact time, it could change the zoom a frame off the picture."""
    finish.check_encoding(codec, preset)
    marks = frame_marks(plan.pieces, holds, fps)
    for number, (first, after) in enumerate(pairwise(marks), 1):
        if after <= first:
            raise PromoNotReady(f"piece {number} is shorter than one frame")
    *cuts, duration = [round(mark / fps, 3) for mark in marks]
    _check_length(duration)             # again: the last frame can end past the limit
    timed = []
    for piece, at, cut in zip(plan.pieces, starts_for(plan.pieces, holds), cuts, strict=True):
        for w in _piece_words(words, piece, at):
            # A cut can move up to half a frame later than its piece's first word,
            # which the template would then count as the piece before's.
            start, end = max(cut, round(w.start, 3)), round(w.end, 3)
            # Nor may it be over by the cut, which means the same to the template.
            if end <= cut:
                end = round(cut + 0.001, 3)
            timed.append(Word(w.text, start, max(start, end)))
    direction = finish.direction(timed)
    manifest = {
        "version": finish.MANIFEST_VERSION,
        "template": TEMPLATE,
        "fps": float(fps),
        "video": finish.rel_to_root(paths.video, root),
        "audio": finish.rel_to_root(paths.voice, root),
        "output": finish.rel_to_root(paths.motion, root),
        "sfx": finish.rel_to_root(paths.sfx, root),
        "frame": finish.rel_to_root(paths.first_frame, root),
        "duration": duration,
        "words": finish.manifest_words(timed),
        "timing_source": str(timing_source),
        "cuts": [{"at": cut, "beat": bool(p.beat)}
                 for cut, p in zip(cuts, plan.pieces, strict=True)],
        "holds": [round(h, 3) for h in holds],
        "face": {"x": float(face["x"]), "y": float(face["y"]),
                 "source": str(face.get("source", ""))},
        "direction": direction,
        "series": (series or "").strip(),
        "hook": plan.hook,
        "hook_accent": emphasis.accent_run(plan.hook, plan.hook_accent),
        "hook_direction": finish.text_direction(plan.hook, direction),
        "badge": plan.badge,
        "cta": plan.cta,
        "cta_accent": emphasis.accent_run(plan.cta, plan.cta_accent),
        "episode_title": plan.episode_title,
        "title_direction": finish.text_direction(plan.episode_title, direction),
        "length_label": plan.length_label,
        "search": search_text(handle, series, direction),
        "scale": float(scale),
        "codec": codec,
        "crf": int(crf),
        "preset": preset,
    }
    if thumbnail:
        manifest["thumbnail"] = finish.rel_to_root(paths.thumb, root)
    return manifest


# -- stage 5f ------------------------------------------------------------------------

def deliver_cmd(paths: PromoPaths, *, duration: float, codec: str, preset: str,
                crf: int, reencode: bool) -> list[str]:
    """The drawn promo with the voice and the two sounds, as `finish.deliver_cmd`
    makes a clip. `duration` includes the end card. The sounds are not ducked: they
    are meant to be heard over the voice, and there are only two. A limiter keeps
    the sum from clipping."""
    graph = (f"{finish.padded_voice(duration)}[voice];"
             "[voice][2:a]amix=inputs=2:normalize=0:duration=first,"
             f"{K.PROMO_LIMITER}[a]")
    return finish.mux_cmd(paths.motion, [paths.voice, paths.sfx], graph, paths.part,
                          duration=duration, codec=codec, preset=preset, crf=crf,
                          reencode=reencode)


# -- the render ----------------------------------------------------------------------

def check_service(url: str | None) -> None:
    """Raise `MotionNotAvailable` unless the service's last answer was yes."""
    if not motion.probe_ready(url):
        raise MotionNotAvailable("the motion service is not ready, and a promo cannot "
                                 "be made without it")


#: What each piece is drawn at, over the output size: room for the closest zoom.
PROMO_PREP_SCALE = max(K.PREP_SCALE, K.PROMO_ZOOM_MAX)


@dataclass
class PromoOptions:
    """What a promo's render needs to know beyond the plan and the words.

    `src` is the source's width and height. `track_tier` is read under `track` only."""

    mode: str
    codec: str
    preset: str
    crf: int
    resolution: str
    series: str | None
    handle: str | None
    timing_source: str
    src: tuple[int, int]
    track_tier: str = K.DEFAULT_TRACK_TIER


def _halt(should_stop: Callable[[], bool] | None) -> None:
    if should_stop and should_stop():
        raise MotionStopped("the render was stopped")


def _face(video: Path, pieces: list[Piece], work: Path, opts: PromoOptions) -> dict:
    """The one point every zoom goes in on: the middle of the faces found, a piece
    each. A piece where none was found says nothing about where the face is."""
    points = [finish.face_centre(video, _clip(p), work, mode=opts.mode, src=opts.src)
              for p in pieces]
    found = [p for p in points if p["source"] != "default"]
    if not found:
        return points[0]
    return {"x": round(statistics.median(p["x"] for p in found), 3),
            "y": round(statistics.median(p["y"] for p in found), 3),
            "source": found[0]["source"]}


def _tracks(video: Path, pieces: list[Piece], work: Path,
            opts: PromoOptions) -> list[Track | None]:
    """A crop path for each piece under `track`. A missing detector raises, as it does
    for a clip: a centre crop is not what was asked for."""
    if opts.mode != "track":
        return [None] * len(pieces)
    clips = [_clip(p) for p in pieces]
    dets, detector = detect.detections_for(video, clips, work, tier=opts.track_tier)
    width = framing.crop_width(*opts.src)
    return [framing.solve(dets, c, width, detector=detector, tier=opts.track_tier)
            for c in clips]


def _cut_pieces(video: Path, pieces: list[Piece], paths: PromoPaths, *,
                holds: list[float], fps: float, tracks: list[Track | None],
                size: tuple[int, int], opts: PromoOptions,
                should_stop: Callable[[], bool] | None) -> None:
    """Every piece's video and voice."""
    builds: list[Callable[[bool], list[str]]] = []
    on_card: list[bool] = []            # what each piece's video was last tried on
    for i, (piece, at) in enumerate(zip(pieces, starts_for(pieces, holds), strict=True)):
        _halt(should_stop)
        cmd_path, x0 = None, None
        if opts.mode == "track":
            cmd_path, x0 = encode._track_args(
                tracks[i], paths.pieces_video[i].with_suffix(".cmd"), opts.src)

        def commands(gpu: bool, i=i, piece=piece, at=at, cmd_path=cmd_path,
                     x0=x0) -> list[list[str]]:
            return piece_cmds(video, piece, i, paths, mode=opts.mode, out_size=size,
                              hold=holds[i], at=at, fps=fps, x0=x0, cmd_path=cmd_path,
                              gpu=gpu)

        def build(gpu: bool, i=i, commands=commands) -> list[str]:
            on_card[i:] = [gpu]
            return commands(gpu)[0]

        builds.append(build)
        encode.run_encode(build, codec="h264", size=size)
        run(commands(False)[1])
    # The join copies the pieces, and the file it makes opens with one encoder's
    # headers. ffmpeg finds the others further in, but the template's player is a
    # browser's decoder, set up once from the first.
    if len(set(on_card)) > 1:
        for i in [i for i, gpu in enumerate(on_card) if gpu]:
            _halt(should_stop)
            run(builds[i](False))


def _frames_off(path: Path, frames: int, fps: float) -> int:
    """-1 for a video that is empty or shorter than `frames` frames, 1 for a longer
    one, and 0 for one that is right, give or take a frame."""
    off = (probe_duration(path) or 0.0) * fps - frames
    return 0 if abs(off) <= 1.5 else (1 if off > 0 else -1)


def _check_inside(video: Path, pieces: list[Piece], fps: float) -> None:
    """Refuse a piece that starts after the source's last frame. One that only runs
    past the end is fine: it ends frozen and silent. A source that does not say how
    long it is, or says it wrong, is left to `_join`."""
    seconds = probe_duration(video)
    if seconds is None:
        return
    for number, p in enumerate(pieces, 1):
        if p.start > seconds - 1 / fps:
            raise _past_the_end(number)


def _past_the_end(number: int) -> PromoNotReady:
    return PromoNotReady(f"piece {number} is past the end of the video")


def _join(paths: PromoPaths, marks: list[int], fps: float) -> None:
    """Join the pieces, and refuse a result that is not as long as the timeline says.

    ffmpeg cuts a piece that lies past the end of the source into a file with no
    picture in it, and calls that a success. Every piece after it would then play
    under the wrong words. The pieces are looked at first, because only they can say
    which one it is, and a join that opens with such a file fails without saying."""
    for number, (path, (first, after)) in enumerate(
            zip(paths.pieces_video, pairwise(marks), strict=True), 1):
        off = _frames_off(path, after - first, fps)
        if off < 0:
            raise _past_the_end(number)
        if off > 0:
            raise CommandFailed(f"piece {number} was not cut to its length")
    join_video, *rest = join_cmds(paths)
    run(join_video)
    if _frames_off(paths.video, marks[-1], fps):
        raise CommandFailed("the joined pieces are not as long as the promo should be")
    for cmd in rest:
        run(cmd)


def _publish(part: Path, out: Path) -> None:
    """Give the finished file its place, whole or not at all.

    A rename is atomic, but only within one filesystem, and the CLI's output can be on
    another than its work folder. Only then is it copied, to a hidden name beside its
    place, and renamed from there."""
    try:
        os.replace(part, out)
        return
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
    beside = out.with_name(f".{out.name}.part")
    try:
        shutil.copyfile(part, beside)
        os.replace(beside, out)
    except BaseException:
        finish._drop(beside)
        raise


def render_promo(video: Path, plan: PromoPlan, words: list[Word], out_dir: Path,
                 work: Path, *, root: Path, url: str, opts: PromoOptions,
                 thumbnail: Path | None,
                 should_stop: Callable[[], bool] | None = None,
                 on_progress: Callable[[float, float], None] | None = None,
                 on_cleared: Callable[[], None] | None = None) -> Path:
    """Render the whole promo and return its file, or raise.

    There is no captions-only version to fall back to: without its header and its end
    card a promo sends nobody to the episode. So a service that is not ready is an
    error, and what it answers is `motion.probe_ready`'s last reading: a caller off the
    request path should call `motion.prime_probe` first.

    Everything that can be refused is refused before the previous promo is deleted.
    After that a failure or a stop (`MotionStopped`) leaves no promo at all, and either
    way `<work>/promo` is gone. `on_cleared` is called once, when the previous promo
    is gone.

    `on_progress(done, total)` counts seconds of speech and holds. The service counts
    the end card too, so `done` is held to `total`."""
    check_renderable(plan, words, series=opts.series, handle=opts.handle)
    finish.check_encoding(opts.codec, opts.preset)
    if opts.mode not in REFRAME_MODES:
        raise FinishOptionInvalid(f"reframe: one of {', '.join(REFRAME_MODES)}")
    if not 0 <= opts.crf <= 51:
        raise FinishOptionInvalid("crf: 0 to 51")
    check_service(url)
    _halt(should_stop)

    scale, note = finish.finish_scale(opts.resolution)
    if note:
        log(f"      promo: {note}")
    pieces = plan.pieces
    paths = promo_paths(work, out_dir, len(pieces))
    fps = probe_fps(video)
    _check_inside(video, pieces, fps)
    holds = holds_for(pieces)
    reencode = opts.codec == "h265" and finish.FINISH_H265_ROUTE == "reencode"
    manifest = build_manifest(
        plan, words, paths=paths, root=root, fps=fps, holds=holds,
        face=_face(video, pieces, work, opts), series=opts.series or "",
        handle=opts.handle, thumbnail=thumbnail is not None, scale=scale,
        codec="h264" if reencode else opts.codec,
        crf=K.REENCODE_CRF if reencode else opts.crf, preset=opts.preset,
        timing_source=opts.timing_source)
    tracks = _tracks(video, pieces, work, opts)
    _halt(should_stop)

    own = paths.video.parent
    # What a render that died left there. `rmtree` never follows a link.
    shutil.rmtree(own, ignore_errors=True)
    try:
        own.mkdir(parents=True, exist_ok=True)
        if thumbnail is not None:
            try:
                shutil.copyfile(thumbnail, paths.thumb)
            except OSError:
                # Its own message names the file, and where the server keeps it.
                raise PromoNotReady("the thumbnail could not be read") from None
        paths.out.unlink(missing_ok=True)
        if on_cleared:
            on_cleared()
        w, h = (even(round(side * scale)) for side in (K.TARGET_W, K.TARGET_H))
        _cut_pieces(video, pieces, paths, holds=holds, fps=fps, tracks=tracks,
                    size=(even(round(w * PROMO_PREP_SCALE)),
                          even(round(h * PROMO_PREP_SCALE))),
                    opts=opts, should_stop=should_stop)
        _halt(should_stop)
        _join(paths, frame_marks(pieces, holds, fps), fps)
        _halt(should_stop)

        total = manifest["duration"]

        def drawn(seconds: float) -> None:
            if on_progress:
                on_progress(min(seconds, total), total)

        motion.render(url, manifest, on_progress=drawn, should_stop=should_stop)
        if not (paths.motion.is_file() and paths.sfx.is_file()):
            raise MotionFailed("the motion service did not write the promo's video "
                               "and its sounds")
        _halt(should_stop)
        paths.out.parent.mkdir(parents=True, exist_ok=True)
        run(deliver_cmd(paths, duration=total + K.PROMO_END_SECONDS, codec=opts.codec,
                        preset=opts.preset, crf=opts.crf, reencode=reencode))
        _publish(paths.part, paths.out)
    finally:
        shutil.rmtree(own, ignore_errors=True)
    return paths.out
