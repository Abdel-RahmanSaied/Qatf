"""Stages 5d and 5f for a promo — cut, hold, join, describe, deliver.

Command-shaped: every function returns numbers, a manifest or ffmpeg commands, and
runs none of them. Two also write to disk: `piece_cmds` creates the folder its
commands write into, and `join_cmds` that and the two lists ffmpeg joins from.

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

from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from ..core import constants as K
from ..core.constants import PROMO_LABELS, PROMO_OUTPUT
from ..core.errors import PromoNotReady
from ..core.types import Clip, Piece, PromoPlan, Word
from . import emphasis, finish, promo
from .encode import filtergraph

TEMPLATE = "promo"


# -- paths ------------------------------------------------------------------

@dataclass
class PromoPaths:
    """The files one promo reads and writes.

    `motion` and `sfx` are written by the service and `thumb` is the caller's copy
    of the thumbnail; the rest are stage 5d's. `out` is the delivered promo."""

    pieces_video: list[Path]
    pieces_voice: list[Path]
    video: Path
    voice: Path
    first_frame: Path
    thumb: Path
    motion: Path
    sfx: Path
    out: Path


def promo_paths(work: Path, out_dir: Path, count: int) -> PromoPaths:
    """Every intermediate under `<work>/promo`. Pure: creates nothing."""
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
        at += _clip(piece).duration + hold
    return starts


def retime(words: list[Word], pieces: list[Piece], holds: list[float]) -> list[Word]:
    """The words of each piece, in playing order and promo time.

    Which words is Finished's rule: a blanked one is left out, a stutter stays. A
    word is kept inside its piece's speech, so none reaches into a hold."""
    out = []
    for piece, at in zip(pieces, starts_for(pieces, holds), strict=True):
        clip = _clip(piece)
        for w in finish.shown_words(clip, words):
            start, end = (at + min(max(t - clip.start, 0.0), clip.duration)
                          for t in (w.start, w.end))
            out.append(Word(w.text, start, max(start, end)))
    return out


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


def check_renderable(plan: PromoPlan, words: list[Word], *, series: str | None,
                     handle: str | None) -> None:
    """Raise `PromoNotReady` when the plan cannot become a promo in full. A piece is
    named by its number in playing order, never by its words."""
    if not plan.pieces:
        raise PromoNotReady("the promo has no pieces")
    for number, p in enumerate(plan.pieces, 1):
        if p.start is None or p.end is None:
            raise PromoNotReady(f"piece {number} is not placed")
        if not p.end > p.start or not promo.piece_text(p, words):
            raise PromoNotReady(f"piece {number} has no words left in it")
    if not any((text or "").strip() for text in (plan.episode_title, series, handle)):
        raise PromoNotReady("the end card gives nothing to search for: add a title, "
                            "a show name or a channel handle")


def build_manifest(plan: PromoPlan, words: list[Word], *, paths: PromoPaths, root: Path,
                   fps: float, holds: list[float], face: dict, series: str,
                   handle: str | None, thumbnail: bool, scale: float, codec: str,
                   crf: int, preset: str, timing_source: str) -> dict:
    """The JSON document the motion service renders a promo from.

    `words` is the whole transcript, in the episode's time. `duration` is speech and
    holds; the template adds the end card's seconds itself."""
    finish.check_encoding(codec, preset)
    starts = starts_for(plan.pieces, holds)
    timed = [Word(w.text, round(w.start, 3), round(w.end, 3))
             for w in retime(words, plan.pieces, holds)]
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
        "duration": round(promo.total_seconds(plan.pieces) + sum(holds), 3),
        "words": finish.manifest_words(timed),
        "timing_source": str(timing_source),
        "cuts": [{"at": round(at, 3), "beat": bool(p.beat)}
                 for at, p in zip(starts, plan.pieces, strict=True)],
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
    are meant to be heard over the voice, and there are only two."""
    graph = (f"{finish.padded_voice(duration)}[voice];"
             "[voice][2:a]amix=inputs=2:normalize=0:duration=first[a]")
    return finish.mux_cmd(paths.motion, [paths.voice, paths.sfx], graph, paths.out,
                          duration=duration, codec=codec, preset=preset, crf=crf,
                          reencode=reencode)
