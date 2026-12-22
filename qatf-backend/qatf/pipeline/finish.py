"""Stages 5d-5f — Finished clips: prepare, render through the service, deliver.

The motion service (`qatf-motion/`) renders a clip from one JSON document, the
manifest. Everything in it is data qatf already has: the corrected words and
Whisper's timings for them, the pauses `silencedetect` measured, the source's
probed frame rate, where the face is, the end card text and the emphasis
phrases. Nothing here invents a timing — the core invariant holds on this path
exactly as on the captions path.

The other side of the contract is `qatf-motion/src/manifest.mjs`
(`validateManifest`) and `qatf-motion/server/request.mjs` (`prepare`). Every
rule they enforce that a Python value could break is checked here too, so a
refusal happens before an ffmpeg prepare pass rather than after it.

An orchestrating module, like `encode.py`: it may import other stages
(`audio`, `captions`, `detect`, `edits`, `emphasis`, `encode`, `enhance`,
`framing`, `motion`). They do not import it, and it knows nothing about jobs:
`prepare_texts` and `finish_all` return what happened and the caller records it.
"""

from __future__ import annotations

import shutil
import statistics
import traceback
import unicodedata
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path

from ..core import constants as K
from ..core.constants import END_CARD_LABELS, FACE_DEFAULT, FINISH_SCALES, FINISH_TEMPLATES
from ..core.errors import (
    FinishOptionInvalid,
    FrameRateUnsupported,
    ModelRefused,
    ModelResponseError,
    MotionFailed,
    MotionNotAvailable,
    MotionRootMismatch,
    MotionStopped,
    ProviderNotConfigured,
    QatfError,
    ThinkingRequired,
    TranscriptTooLong,
)
from ..core.types import Clip, Detection, Track, Word
from ..core.utils import log, probe_fps, run
from . import audio, detect, edits, emphasis, encode, enhance, framing, motion
from .captions import is_rtl
from .encode import CODECS, PRESETS, REFRAME_MODES, even, filtergraph

#: A module global that `finish_scale` reads at call time, so a test can patch
#: it here. The value itself is set in `core/constants.py`.
FINISH_MAX_SCALE = K.FINISH_MAX_SCALE

#: The same arrangement for how H.265 reaches the delivered file.
FINISH_H265_ROUTE = K.FINISH_H265_ROUTE

MANIFEST_VERSION = 1

#: What `qatf-motion/server/request.mjs` accepts — `X264_PRESETS` there. Every
#: name in `encode.PRESETS` is in it; `placebo` is the service's addition.
MOTION_PRESETS = ("ultrafast", "superfast", "veryfast", "faster", "fast", "medium",
                  "slow", "slower", "veryslow", "placebo")
#: What `validateManifest` accepts for `codec`.
MOTION_CODECS = ("h264", "h265")

#: Matches `emphasis.TATWEEL`: a word ending in one is YouTube's mark for a
#: cut-off stutter. It keeps its timing and is not captioned.
TATWEEL = emphasis.TATWEEL


# -- paths ------------------------------------------------------------------

@dataclass
class ClipPaths:
    """The files one Finished clip reads and writes.

    `prep`, `voice` and `last` are written by stage 5d and read by the service;
    `motion` and `bed` are written by the service; `out` is the delivered clip,
    named as today's render names it."""

    prep: Path
    voice: Path
    last: Path
    motion: Path
    bed: Path
    out: Path


def clip_paths(work: Path, out_dir: Path, stem: str) -> ClipPaths:
    """Every intermediate under `<work>/finish`. Pure: creates nothing.

    The service insists `motion` ends `.mp4` and `bed` ends `.wav`, and that no
    written file is also one it reads — distinct suffixes per name keep that."""
    base = Path(work) / "finish"
    return ClipPaths(
        prep=base / f"{stem}-prep.mp4",
        voice=base / f"{stem}-voice.wav",
        last=base / f"{stem}-last.jpg",
        motion=base / f"{stem}-motion.mp4",
        bed=base / f"{stem}-bed.wav",
        out=Path(out_dir) / f"{stem}.mp4",
    )


def clear_leftovers(work: Path) -> None:
    """Remove what a render that died left in this job's own `<work>/finish`.

    Each clip's files are dropped as its turn ends, so whatever is there when a
    render starts belongs to one that a crash or a restart cut off, and a 4K job
    leaves hundreds of megabytes a time. `rmtree` unlinks a link instead of
    following it, and refuses one standing where the folder should be."""
    shutil.rmtree(Path(work) / "finish", ignore_errors=True)


def rel_to_root(path: Path, root: Path) -> str:
    """`path` relative to the motion root, with forward slashes.

    Resolve first, then check: resolving is what turns a link inside the root
    that points out of it into the path it really names. The message names
    `QATF_MOTION_ROOT`, never the path — a path is caller content. The root
    itself is refused too: the service refuses an empty relative path."""
    real, base = Path(path).resolve(), Path(root).resolve()
    try:
        rel = real.relative_to(base)
    except ValueError:
        rel = None
    if rel is None or not rel.parts:
        raise MotionRootMismatch(
            "a Finished clip's files must sit inside QATF_MOTION_ROOT, the folder "
            "the motion service shares with this server; set it to a folder that "
            "contains the job's work and output folders")
    return rel.as_posix()


# -- what the template is told ----------------------------------------------

def _strong(text: str) -> str | None:
    """`rtl` / `ltr` for a word holding a strong-direction letter, else None.

    Digits and punctuation have no direction of their own, so `2024` or `؟`
    alone casts no vote — otherwise an Arabic talk full of years would read
    left to right."""
    if is_rtl(text):
        return "rtl"
    if any(unicodedata.bidirectional(ch) == "L" for ch in text):
        return "ltr"
    return None


def _votes(texts: Iterable[str]) -> list[str]:
    return [v for v in map(_strong, texts) if v is not None]


def _majority(votes: list[str], tie: str) -> str:
    rtl = votes.count("rtl")
    ltr = len(votes) - rtl
    if rtl == ltr:
        return tie
    return "rtl" if rtl > ltr else "ltr"


def direction(words: list[Word]) -> str:
    """The clip's reading direction, by counting words, not by its first letter.

    Only words with a strong-direction letter vote: one English brand name
    opening an Arabic clip must not flip the whole layout, and neither must its
    numbers. A tie goes to the first word that voted — Unicode's own rule for a
    paragraph — and a clip with no letters at all reads left to right."""
    votes = _votes(w.text for w in words)
    return _majority(votes, tie=votes[0] if votes else "ltr")


def text_direction(text: str, fallback: str) -> str:
    """The reading direction of a title, by the vote `direction` takes on words.

    A title is not always in the clip's language: an English title on an Arabic
    clip must be set left to right. With no vote (digits only) or a tie, the
    title says nothing about itself and reads as the clip does.

    Decided here and carried in the manifest, so the template never needs a
    second copy of the rule in JavaScript."""
    return _majority(_votes(text.split()), fallback)


def end_card(direction: str, source_title: str, handle: str | None) -> dict | None:
    """The closing card, or None when it would show nothing but the label.

    With no title and no handle the clip ends when the speech ends. Every
    field is a string, empty when absent — the service requires them all. The
    source's title has its own direction, like the clip's title."""
    title = (source_title or "").strip()
    handle = (handle or "").strip()
    if not title and not handle:
        return None
    label = END_CARD_LABELS["rtl" if direction == "rtl" else "ltr"]
    return {"label": label, "title": title,
            "title_direction": text_direction(title, direction), "handle": handle}


def _named_size(size: str) -> str | None:
    """The `FINISH_SCALES` name of a size written out, or None."""
    try:
        wanted = encode.parse_resolution(size)
    except (QatfError, ValueError):
        return None
    return next((name for name in FINISH_SCALES
                 if wanted and encode.parse_resolution(name) == wanted), None)


def finish_scale(resolution: str) -> tuple[float, str]:
    """(scale over the 1080x1920 layout, a note for the job message or "").

    `source` and a custom WxH are rendered at 1080p and say so; the note never
    quotes the size asked for. A size that IS a named one, written out
    (`1080x1920`), is that one. A scale above `FINISH_MAX_SCALE` is capped."""
    key = str(resolution or "").strip().lower()
    if key not in FINISH_SCALES:
        key = _named_size(key) or key
    if key not in FINISH_SCALES:
        what = "source resolution" if key == "source" else "a custom output size"
        return 1.0, (f"Finished clips do not support {what}; rendered at 1080p")
    scale = FINISH_SCALES[key]
    cap = FINISH_MAX_SCALE
    if scale > cap:
        names = {v: k for k, v in FINISH_SCALES.items()}
        return cap, (f"Finished clips are capped at "
                     f"{names.get(cap, f'{cap:g}x 1080p')}; rendered at that size")
    return scale, ""


# -- face --------------------------------------------------------------------

def face_from(dets: list[Detection], clip: Clip, *, mode: str,
              src: tuple[int, int]) -> tuple[float, float] | None:
    """Where the face sits in the 9:16 frame the template draws, or None.

    Detections are normalised to the SOURCE frame; the template zooms around a
    point in the reframed 1080x1920 frame, so each is mapped through the same
    geometry `encode.filtergraph` applies:

    - `crop`: a centred `min(iw, ih*9/16)`-wide window, full height;
    - `blur`: the full frame scaled to the output width, centred vertically;
    - `track`: the window follows the subject, so it sits mid-frame.

    One subject per sampled instant (`framing.subject`: the speaker when known,
    else the largest face), then the median over the clip — robust to the odd
    instant that picked the listener. Held inside the frame.

    Stage 5d prepares the video at 1.2x the output size, a uniform scale at the
    same 9:16 aspect, so a share of the output frame is the same share of the
    prepared one: no adjustment is needed for it."""
    if mode not in REFRAME_MODES:
        raise FinishOptionInvalid(f"reframe: one of {', '.join(REFRAME_MODES)}")
    by_time: dict[float, list[Detection]] = defaultdict(list)
    for d in dets:
        if clip.start <= d.t <= clip.end:
            by_time[d.t].append(d)
    chosen = [s for s in (framing.subject(v) for _, v in sorted(by_time.items()))
              if s is not None]
    if not chosen:
        return None
    cx = statistics.median(d.cx for d in chosen)
    cy = statistics.median(d.cy for d in chosen)
    src_w, src_h = src
    if mode == "blur":
        band = (K.TARGET_W * src_h / src_w) / K.TARGET_H
        x, y = cx, 0.5 + (cy - 0.5) * band
    elif mode == "track":
        x, y = 0.5, cy
    else:
        win = min(1.0, (src_h * 9 / 16) / src_w)
        x, y = (cx - (1 - win) / 2) / win, cy
    return min(1.0, max(0.0, x)), min(1.0, max(0.0, y))


def _cached(video: Path, clip: Clip, work: Path) -> list[Detection]:
    """Cached detections for this clip, from the densest tier whose cache
    covers the WHOLE clip, or [].

    Coverage, not mere presence: a neighbouring clip's detection margin can
    reach a second or two into this one, and a face found there says nothing
    about the rest of it. A partly covered clip goes to the detector instead."""
    wanted = [(clip.start, clip.end)]
    for tier in reversed(K.TRACK_TIERS):
        key = detect.cache_key(video, detect.TIER_DETECTOR[tier], tier)
        covered, dets = detect.read_cache(work, key)
        if covered and not detect.missing(covered, wanted):
            return [d for d in dets if clip.start <= d.t <= clip.end]
    return []


def face_centre(video: Path, clip: Clip, work: Path, *, mode: str,
                src: tuple[int, int]) -> dict:
    """`{x, y, source}` for the template's zooms, never an exception for a
    missing detector.

    Cached stage 4b detections first (`source: "cached"`); else the detector at
    the `fast` tier when OpenCV loads (`"detected"`); else `FACE_DEFAULT`
    (`"default"`). A missing OpenCV, ffmpeg or ffprobe, or an undecodable
    video, all land on the default — a zoom around a fixed point is a worse
    clip, not a failed one.

    `mode` (the job's reframe) and `src` (the source's width and height) are
    required: the same face sits at a different point of the frame under
    `crop` and `blur`, and a silent default would zoom every blur clip on the
    wrong place. An unknown `mode` raises rather than defaulting."""
    if mode not in REFRAME_MODES:
        raise FinishOptionInvalid(f"reframe: one of {', '.join(REFRAME_MODES)}")
    default = {"x": FACE_DEFAULT[0], "y": FACE_DEFAULT[1], "source": "default"}
    try:
        dets, source = _cached(video, clip, work), "cached"
        if not dets:
            found, _ = detect.detections_for(video, [clip], work, tier="fast")
            dets, source = found, "detected"
        if not dets:
            return default
        point = face_from(dets, clip, mode=mode, src=src)
    except (QatfError, OSError, ValueError) as exc:
        log(f"      finish: face centre falls back to the default point "
            f"({type(exc).__name__})")
        return default
    if point is None:
        return default
    return {"x": round(point[0], 3), "y": round(point[1], 3), "source": source}


# -- the manifest --------------------------------------------------------------

def _clip_no(paths: ClipPaths) -> str:
    """The clip's number from its file stem (`encode.clip_stem`: `NN-slug`).
    The slug is the title's, so only the number is logged."""
    head = paths.out.stem.split("-", 1)[0]
    return head if head.isdigit() else "?"


def _seconds(value: float, duration: float) -> float:
    return round(min(max(value, 0.0), duration), 3)


def place_phrases(words: list[Word],
                  phrases: list[str] | None) -> tuple[list[dict], list[str]]:
    """Where each big line sits in `words`, and why each one left out was.

    A phrase is found by its text alone, so one whose words were corrected away has
    no place any more (`words`), and one sharing a word with a line already placed
    cannot be drawn beside it (`overlap`)."""
    spans: list[dict] = []
    lost: list[str] = []
    for phrase in phrases or []:
        span = emphasis.find_phrase(words, phrase)
        if span is None:
            lost.append("words")
        elif any(span[0] <= s["to"] and s["from"] <= span[1] for s in spans):
            lost.append("overlap")
        else:
            spans.append({"from": span[0], "to": span[1]})
    return spans, lost


def shown_words(clip: Clip, words: list[Word]) -> list[Word]:
    """The clip's own words, blanks (a removed word) left out."""
    return [w for w in emphasis.clip_words(clip, words) if w.text.strip()]


def manifest_words(words: list[Word], *, captions: bool = True) -> list[dict]:
    """Words as a manifest carries them. A stutter keeps its place, uncaptioned."""
    return [{"text": w.text, "start": w.start, "end": w.end,
             "caption": captions and not w.text.rstrip().endswith(TATWEEL)}
            for w in words]


def check_encoding(codec: str, preset: str) -> None:
    """Refuse a codec or preset the motion service would refuse."""
    if codec not in MOTION_CODECS:
        raise FinishOptionInvalid(
            f"codec: Finished clips render {' or '.join(MOTION_CODECS)}")
    if preset not in MOTION_PRESETS:
        raise FinishOptionInvalid(
            f"preset: Finished clips take one of {', '.join(MOTION_PRESETS)}")


def build_manifest(clip: Clip, words: list[Word], *, paths: ClipPaths, root: Path,
                   fps: float, timing_source: str, pauses, face: dict,
                   end_card: dict | None, scale: float, codec: str, crf: int,
                   preset: str, music: bool, captions: bool = True,
                   template: str = FINISH_TEMPLATES[0]) -> dict:
    """The JSON document the motion service renders one clip from.

    Pure apart from resolving paths. `words` are the corrected caption words
    for the whole transcript; the clip's own are taken with the inclusion rule
    the captions path uses, blank words skipped, and re-timed clip-relative.
    `emphasis` indexes point into THIS manifest's `words` list: each stored
    phrase is matched again here (text is the authority), and one that no
    longer matches is skipped and logged — never moved. `title_accent` is the
    title's own text, or "" when the words to colour are not in it.

    `captions=False` (the job's own option) marks every word as not captioned.
    The words stay: the big lines are drawn from them, and are not captions."""
    check_encoding(codec, preset)
    if template not in FINISH_TEMPLATES:
        raise FinishOptionInvalid(f"template: one of {', '.join(FINISH_TEMPLATES)}")
    duration = round(clip.end - clip.start, 3)
    rel: list[Word] = []
    for w in shown_words(clip, words):
        start = _seconds(w.start - clip.start, duration)
        rel.append(Word(w.text, start, max(start, _seconds(w.end - clip.start, duration))))
    out_words = manifest_words(rel, captions=captions)

    spans, lost = place_phrases(rel, clip.emphasis)
    for reason in lost:
        log(f"      finish: clip {_clip_no(paths)}: a big line was skipped: "
            f"{_LINE_REASONS[reason]}")

    out_pauses = []
    for a, b in pauses:
        a, b = float(a), float(b)
        if a >= duration or b <= 0:
            continue
        out_pauses.append([_seconds(a, duration), _seconds(max(a, b), duration)])

    clip_direction = direction(rel)
    manifest = {
        "version": MANIFEST_VERSION,
        "template": template,
        "fps": float(fps),
        "video": rel_to_root(paths.prep, root),
        "audio": rel_to_root(paths.voice, root),
        "output": rel_to_root(paths.motion, root),
        "duration": duration,
        "words": out_words,
        "timing_source": str(timing_source),
        "direction": clip_direction,
        "pauses": out_pauses,
        "face": {"x": float(face["x"]), "y": float(face["y"]),
                 "source": str(face.get("source", ""))},
        "title": clip.title,
        "title_accent": emphasis.accent_run(clip.title, clip.title_accent),
        "title_direction": text_direction(clip.title, clip_direction),
        "emphasis": spans,
        "zoom": clip.zoom,
    }
    if end_card is not None:
        manifest["end_card"] = {k: str(end_card.get(k, ""))
                                for k in ("label", "title", "title_direction", "handle")}
    manifest.update({
        "scale": float(scale),
        "codec": codec,
        "crf": int(crf),
        "preset": preset,
        "music": bool(music),
        "last_frame": rel_to_root(paths.last, root),
        "bed": rel_to_root(paths.bed, root),
    })
    return manifest


def with_word_gaps(pauses: list[tuple[float, float]], clip: Clip, words: list[Word],
                   timing_source: str) -> list[tuple[float, float]]:
    """The measured silences, plus Whisper's gaps where none was measured.

    `silencedetect` needs the room to fall below `PAUSE_DB`. Speech recorded in a
    moving car never does: a real four-minute recording had no pause at all, and
    a template that moves on pauses then never zooms. A gap of `PAUSE_MIN` between
    one word's end and the next one's start is the same beat, and as much a
    measurement as any word edge `snap` uses. A measured silence wins where the
    two overlap. A caption track has no word ends (each is the next word's start),
    so it has no gaps to offer. Clip-relative, like `audio.pauses`."""
    if timing_source == "captions":
        return pauses
    kept = emphasis.clip_words(clip, words)
    gaps = [(round(a.end - clip.start, 3), round(b.start - clip.start, 3))
            for a, b in zip(kept, kept[1:], strict=False)
            if b.start - a.end >= K.PAUSE_MIN]
    return sorted([*pauses, *(g for g in gaps
                              if not any(g[0] < b and a < g[1] for a, b in pauses))])


# -- stages 5d and 5f: prepare and deliver ---------------------------------------

def prep_encode_args(gpu: bool) -> list[str]:
    """How a video the service reads is encoded: near-lossless H.264 at a short
    GOP, because Remotion seeks, tagged BT.709."""
    return [
        *(encode.gpu_video_args("h264", "veryfast", K.PREP_CRF) if gpu else
          ["-c:v", "libx264", "-preset", "veryfast", "-crf", str(K.PREP_CRF),
           "-pix_fmt", "yuv420p"]),
        "-g", str(K.PREP_GOP),
        "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
        "-movflags", "+faststart",
    ]


def prepare_cmds(video: Path, clip: Clip, paths: ClipPaths, *, mode: str,
                 out_size: tuple[int, int], cmd_path: Path | None = None,
                 x0: int | None = None, gpu: bool = False) -> list[list[str]]:
    """The three ffmpeg commands of stage 5d, in the order they run.

    1. the clip cut and reframed at `PREP_SCALE` x `out_size` (1296x2304 for
       1080x1920), no captions, muted: the template draws those. H.264 at a
       short GOP because Remotion seeks. The source's frame rate is kept
       (never `-r`), and `-ss` sits before `-i` as everywhere else.
    2. the voice alone as a 48 kHz WAV, loudness-normalised.
    3. the prepared video's last frame as a JPEG, which the end card holds.
       It reads command 1's output, so it must run after it.

    `cmd_path` and `x0` are `track` mode's, passed to `filtergraph` as `render`
    does. Every command ends with its output path."""
    w, h = out_size
    size = (even(round(w * K.PREP_SCALE)), even(round(h * K.PREP_SCALE)))
    cut = ["-ss", f"{clip.start:.3f}", "-i", str(video), "-t", f"{clip.duration:.3f}"]
    for p in (paths.prep, paths.voice, paths.last):
        Path(p).parent.mkdir(parents=True, exist_ok=True)
    video_cmd = [
        "ffmpeg", "-y", *cut,
        "-filter_complex", filtergraph(mode, None, *size, cmd_path=cmd_path, x0=x0),
        "-map", "[v]", "-an",
        *prep_encode_args(gpu), str(paths.prep),
    ]
    voice_cmd = [
        "ffmpeg", "-y", *cut, "-vn", "-map", "0:a:0",
        "-af", K.VOICE_LOUDNORM, "-ar", "48000", "-c:a", "pcm_s16le", str(paths.voice),
    ]
    # `-update 1` without a frame limit writes every frame of the last 0.2 s
    # over one file, so what is left is the true last frame.
    last_cmd = [
        "ffmpeg", "-y", "-sseof", "-0.2", "-i", str(paths.prep),
        "-q:v", "2", "-update", "1", str(paths.last),
    ]
    return [video_cmd, voice_cmd, last_cmd]


def deliver_cmd(paths: ClipPaths, *, duration: float, codec: str, preset: str,
                crf: int, reencode: bool, music: bool) -> list[str]:
    """Stage 5f: the motion video plus the sound, tagged for iPhone.

    `duration` is the length of `paths.motion`: the clip's duration PLUS the end
    card's seconds when there is one (`qatf-motion`'s `totalSeconds`). The caller
    passes it; it is not derivable here.

    The video is stream-copied, or re-encoded with `CODECS[codec]` at
    `preset`/`crf` when `reencode` (the H.264-then-re-encode H.265 route).
    The voice is padded with silence to exactly `duration` (`apad=whole_dur`),
    so the voice is never cut and the audio never outruns the video; `-t` pins
    the file to `duration` as well. That holds with `music=False` too: the voice
    alone is padded the same way, so the file's audio always ends with its video.
    With `music` the bed (`BED_GAIN`) is ducked by the voice (`DUCK`) and mixed
    under it; `normalize=0` keeps the voice at the level `loudnorm` set.

    H.265 is tagged `hvc1` whether copied or re-encoded: without it QuickTime,
    Safari and iOS refuse a valid file. BT.709 colour is tagged always. The
    output path is last."""
    voice = padded_voice(duration)
    sounds = [paths.voice]
    if music:
        sounds.append(paths.bed)
        graph = (f"{voice},asplit=2[vsc][vmix];"
                 f"[2:a]volume={K.BED_GAIN}[bed];"
                 f"[bed][vsc]{K.DUCK}[ducked];"
                 "[vmix][ducked]amix=inputs=2:normalize=0:duration=first[a]")
    else:
        graph = f"{voice}[a]"
    return mux_cmd(paths.motion, sounds, graph, paths.out, duration=duration,
                   codec=codec, preset=preset, crf=crf, reencode=reencode)


def padded_voice(duration: float) -> str:
    """The start of a delivery graph: the voice, input 1, padded with silence to
    exactly `duration`."""
    return f"[1:a]apad=whole_dur={duration:.3f},aformat=channel_layouts=stereo"


def mux_cmd(motion_video: Path, sounds: list[Path], graph: str, out: Path, *,
            duration: float, codec: str, preset: str, crf: int,
            reencode: bool) -> list[str]:
    """The delivery command under any mix: `graph` turns `sounds`, inputs 1 and
    up, into `[a]`. What it does to the video is in `deliver_cmd`."""
    if codec not in CODECS:
        raise ValueError(f"unknown codec, expected one of {tuple(CODECS)}")
    if preset not in PRESETS:
        raise ValueError(f"unknown preset, expected one of {PRESETS}")
    cmd = ["ffmpeg", "-y", "-i", str(motion_video)]
    for sound in sounds:
        cmd += ["-i", str(sound)]
    if reencode:
        # An encoder writes the colour tags of the FRAMES it is given, and the
        # motion video's carry none, so the output flags alone leave the
        # primaries and transfer "unknown". Setting them on the frames is what
        # reaches the stream. A stream copy has no frames: its flags land as is.
        graph = ("[0:v:0]setparams=color_primaries=bt709:color_trc=bt709:"
                 "colorspace=bt709[v];" + graph)
        cmd += ["-filter_complex", graph, "-map", "[v]", "-map", "[a]"]
    else:
        cmd += ["-filter_complex", graph, "-map", "0:v:0", "-map", "[a]"]
    if reencode:
        spec = CODECS[codec]
        cmd += ["-c:v", spec["encoder"], "-preset", preset, "-crf", str(crf),
                "-pix_fmt", spec["pix_fmt"], "-profile:v", spec["profile"]]
        cmd += [a for a in spec["extra"] if a != "-tag:v" and a != "hvc1"]
    else:
        cmd += ["-c:v", "copy"]
    if codec == "h265":
        cmd += ["-tag:v", "hvc1"]
    cmd += [
        "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
        "-c:a", "aac", "-b:a", "160k", "-ar", "48000",
        "-t", f"{duration:.3f}", "-movflags", "+faststart", str(out),
    ]
    return cmd


# -- the job's words and big lines ------------------------------------------------

@dataclass
class TextsReport:
    """What `prepare_texts` did.

    `spelling` is None when the pass did not run this time, so a caller keeps
    whatever report it already has. `notes` are for the job record."""

    spelling: dict | None
    clips: list[Clip]
    words: list[Word]
    notes: list[str]


#: Why a model pass gave nothing, in words for the job record. The exception's
#: own text is never used there: it can quote the model's reply, and the reply
#: quotes the transcript.
_MODEL_REASONS = (
    (ProviderNotConfigured, "no model provider is set up"),
    (ThinkingRequired, "the configured model needs thinking turned on"),
    (ModelRefused, "the model declined to answer"),
    (TranscriptTooLong, "the transcript is too long for the model"),
    (ModelResponseError, "the model's answer could not be used"),
)


#: Top-level packages whose exceptions are a provider's doing. Matched by name
#: because an SDK is an optional extra and may not be importable here.
_SDK_PACKAGES = frozenset({"anthropic", "openai", "httpx", "httpcore"})


def _text_pass_failed(what: str, exc: Exception) -> str:
    """Log a failed text pass and return its reason for the job record.

    Anything that is neither ours nor an SDK's is a bug in this code. It still
    must not cost the render, so the traceback in the log is all that says so."""
    log(f"      {what} pass failed, the render goes on without it: "
        f"{type(exc).__name__}: {exc}")
    for kind, reason in _MODEL_REASONS:
        if isinstance(exc, kind):
            return reason
    if isinstance(exc, QatfError) or any(
            c.__module__.split(".")[0] in _SDK_PACKAGES for c in type(exc).__mro__):
        return "the model call failed"
    log("".join(traceback.format_exception(exc)))
    return "it stopped on an unexpected error"


def spelling_pass(baseline: list[Word], work: Path, scope: str, settings) -> dict:
    """Ask for spelling fixes and store the ones the guard kept.

    Any exception is a note: provider SDKs raise classes of their own, and
    nothing that goes wrong here is worth a render. A failed pass is NOT marked
    done, so the next render tries again. One that ran is, even with nothing
    kept — otherwise a fix a person undid would come back."""
    try:
        kept, refused = enhance.spell(baseline, settings=settings)
        fixed = 0
        if kept:
            fixed = edits.add_spelling(
                work, scope,
                [edits.Edit(s.index, s.was, s.text, by="spelling") for s in kept],
                mark_done=True)
        else:
            edits.mark_spelling_done(work, scope)
    except Exception as exc:                          # noqa: BLE001
        return {"fixed": 0, "refused": 0, "note": _text_pass_failed("spelling", exc)}
    return {"fixed": fixed, "refused": len(refused), "note": ""}


def prepare_texts(baseline: list[Word], clips: list[Clip], *, work: Path, scope: str,
                  settings, reload_words: Callable[[], list[Word]],
                  on_spelling: Callable[[dict], None] | None = None) -> TextsReport:
    """The two text-only model passes of a Finished job: spelling, then emphasis.

    Two calls, so one failing cannot lose the other, and spelling first, so a
    phrase is quoted the way the caption will read. Neither can move a cut, and
    neither failing is ever an exception. Safe to call again: spelling runs once
    per `scope`, and only a clip whose `emphasis` is None is asked about. `[]`
    means asked and none, or cleared by a person, and stays.

    `reload_words` gives the caption words with the new edits applied.
    `on_spelling` gets the spelling report as soon as there is one. The pass is
    already marked done by then and never runs again, so a caller that waited out
    the emphasis call could lose the report to a restart."""
    spelling = None
    if not edits.spelling_done(work, scope):
        spelling = spelling_pass(baseline, work, scope, settings)
        if on_spelling:
            on_spelling(spelling)
    words = reload_words()
    clips = list(clips)
    notes: list[str] = []
    unasked = [i for i, c in enumerate(clips) if c.emphasis is None]
    if unasked:
        try:
            picks = emphasis.ask([clips[i] for i in unasked], words, settings=settings)
            # an accent a person typed outranks the model's
            asked = {i: replace(clips[i], emphasis=pick.phrases,
                                title_accent=clips[i].title_accent or pick.title_accent)
                     for i, pick in zip(unasked, picks, strict=True)}
            clips = [asked.get(i, c) for i, c in enumerate(clips)]
        except Exception as exc:                      # noqa: BLE001 — as for spelling
            notes.append(f"no big lines were chosen: {_text_pass_failed('emphasis', exc)}")
    return TextsReport(spelling=spelling, clips=clips, words=words, notes=notes)


# -- the render loop -----------------------------------------------------------------

@dataclass
class FinishOptions:
    """What a Finished render needs to know beyond the plan and the words.

    `fallback` is the keywords the captions-only path would have passed to
    `encode.render_clip` for this job, so a clip that falls back is exactly the
    clip that path would have made."""

    mode: str
    codec: str
    preset: str
    crf: int
    resolution: str
    music: bool
    source_title: str
    handle: str | None
    timing_source: str
    tracks: list[Track] | None
    src: tuple[int, int]
    ten_bit: bool
    captions: bool
    fallback: dict
    template: str = FINISH_TEMPLATES[0]
    brand_color: str | None = None
    brand_logo: str | None = None
    brand_font: str = "Alexandria"


@dataclass
class FinishReport:
    """`fell_back` holds 1-based clip numbers. `note` is for the job record."""

    outputs: list[Path]
    fell_back: list[int]
    note: str


#: Why a clip fell back, for the errors whose class alone says it.
_CLIP_REASONS = (
    (MotionNotAvailable, "the motion service could not be reached"),
    (MotionRootMismatch, "its files are outside the folder shared with the motion service"),
    (MotionFailed, "the motion service could not render it"),
    (FrameRateUnsupported, "the source has more than the 120 frames a second the "
                           "template supports"),
    (FinishOptionInvalid, "the template does not support the chosen codec, encoder "
                          "preset or reframe"),
)


@contextmanager
def _step(reason: str) -> Iterator[None]:
    """Name the step an ffmpeg failure happened in. Its class is the same at every
    step, and its message is a command line full of paths, fit for the log only."""
    try:
        yield
    except QatfError as exc:
        exc.finish_reason = reason
        raise


def _clip_reason(exc: QatfError) -> str:
    """Why one clip fell back, in words for the job record."""
    for kind, reason in _CLIP_REASONS:
        if isinstance(exc, kind):
            return reason
    return getattr(exc, "finish_reason", "the finished version could not be made")


def _fell_back_note(reasons: dict[str, list[int]]) -> str:
    parts = []
    for reason, numbers in reasons.items():
        were = "were" if len(numbers) > 1 else "was"
        parts.append(f"{_numbers(numbers)} {were} rendered without the finished look: {reason}")
    return ". ".join(parts)


#: Why a big line is not in the video. The first two are decided here, the others
#: by the service, which alone knows how long each line and caption is on screen.
_LINE_REASONS = {
    "words": "its words are no longer in the clip",
    "overlap": "it shares words with the clip's other big line",
    "title": "spoken while the opening title was on screen",
    "captions": "the captions beside it would have been too quick to read",
}


def _numbers(numbers: list[int]) -> str:
    *head, last = [str(n) for n in numbers]
    return f"clips {', '.join(head)} and {last}" if head else f"clip {last}"


def _left_out_note(lost: dict[str, list[int]]) -> str:
    """Which clips lost a big line and why. Never the line itself: it is caption
    text, and this note is shown and logged where the transcript is not."""
    if not lost:
        return ""
    return "some big lines were left out: " + "; ".join(
        f"{_numbers(numbers)} ({_LINE_REASONS[reason]})"
        for reason, numbers in lost.items())


def _drop(*paths: Path) -> None:
    """Best effort: on Windows the service may still hold a file it just wrote."""
    for path in paths:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


def _speech_wav(work: Path) -> Path:
    """The audio stage 1 extracted, whichever of the two a job has."""
    denoised = audio.audio_path(work, denoise=True)
    return denoised if denoised.exists() else audio.audio_path(work)


def _finish_clip(index: int, clip: Clip, video: Path, words: list[Word],
                 paths: ClipPaths, work: Path, *, root: Path, url: str,
                 opts: FinishOptions, scale: float, on_progress, should_stop) -> list[str]:
    """Stages 5d, 5e and 5f for one clip. Raises a typed error, or delivers and
    returns a `_LINE_REASONS` key for each big line that is not in the video."""
    # Both first: they cost nothing, and the prepare commands do.
    rel_to_root(paths.prep, root)
    with _step("the source's frame rate could not be read"):
        fps = probe_fps(video)
    cmd_path, x0 = None, None
    if opts.mode == "track":
        track = (opts.tracks[index - 1]
                 if opts.tracks and index <= len(opts.tracks) else None)
        cmd_path, x0 = encode._track_args(track, work / f"{paths.out.stem}.cmd", opts.src)
    size = (even(round(K.TARGET_W * scale)), even(round(K.TARGET_H * scale)))
    with _step("its video or sound could not be prepared"):
        # In order: the third reads what the first wrote.
        def commands(gpu: bool) -> list[list[str]]:
            return prepare_cmds(video, clip, paths, mode=opts.mode, out_size=size,
                                cmd_path=cmd_path, x0=x0, gpu=gpu)

        # At 4K the prepared video is taller than H.264 on the card can be, so
        # that one goes to the CPU. H.265 is no way out: Chrome cannot read it.
        encode.run_encode(lambda gpu: commands(gpu)[0], codec="h264",
                          size=(even(round(size[0] * K.PREP_SCALE)),
                                even(round(size[1] * K.PREP_SCALE))))
        for cmd in commands(False)[1:]:
            run(cmd)
        pauses = with_word_gaps(audio.pauses(_speech_wav(work), clip.start, clip.end),
                                clip, words, opts.timing_source)

    reencode = opts.codec == "h265" and FINISH_H265_ROUTE == "reencode"
    card = end_card(direction(emphasis.clip_words(clip, words)),
                    opts.source_title, opts.handle)
    manifest = build_manifest(
        clip, words, paths=paths, root=root, fps=fps,
        timing_source=opts.timing_source,
        pauses=pauses,
        face=face_centre(video, clip, work, mode=opts.mode, src=opts.src),
        end_card=card, scale=scale,
        codec="h264" if reencode else opts.codec,
        crf=K.REENCODE_CRF if reencode else opts.crf,
        preset=opts.preset, music=opts.music, captions=opts.captions, template=opts.template)
    manifest["brand_font"] = opts.brand_font
    if opts.brand_color:
        manifest["brand_color"] = opts.brand_color
    if opts.brand_logo:
        manifest["brand_logo"] = opts.brand_logo
    result = motion.render(url, manifest, on_progress=on_progress, should_stop=should_stop)
    paths.out.parent.mkdir(parents=True, exist_ok=True)
    with _step("the finished video and its sound could not be put together"):
        run(deliver_cmd(
            paths, duration=manifest["duration"] + (K.END_SECONDS if card else 0.0),
            codec=opts.codec, preset=opts.preset, crf=opts.crf,
            reencode=reencode, music=opts.music))
    _, lost = place_phrases(shown_words(clip, words), clip.emphasis)
    return lost + [p for p in result.phrases or [] if p != "shown"]


def finish_all(video: Path, clips: list[Clip], words: list[Word], out_dir: Path,
               work: Path, *, root: Path, url: str, opts: FinishOptions,
               on_clip: Callable[[int, int, Clip, Path], None] | None = None,
               should_stop: Callable[[], bool] | None = None,
               on_progress: Callable[[int, int, float], None] | None = None,
               ) -> FinishReport:
    """Render a whole plan through the motion service: `encode.render_all`'s twin.

    A clip whose prepare, manifest, render or deliver step fails is rendered by
    the captions path instead, and reported. The fallback failing is a real
    failure and propagates. A stop never falls back: `should_stop` is looked at
    between clips, inside `motion.render`, and once more before any fallback,
    and the loop then ends with the clips it has.

    Once the service cannot be reached, the clips after it go straight to the
    captions path: preparing each one costs an encode, for a service that is gone.

    A big line the finished clip does not show is in the note too, by clip number and
    reason. That clip is still Finished: it is not in `fell_back`.

    `on_progress` seconds are held to the clip's own length. The service counts
    the end card too, and a caller's denominators are clip lengths."""
    scale, scale_note = finish_scale(opts.resolution)
    total = len(clips)
    outputs: list[Path] = []
    fell_back: list[int] = []
    reasons: dict[str, list[int]] = {}
    left_out: dict[str, list[int]] = {}
    gone: MotionNotAvailable | None = None

    def stopping() -> bool:
        return bool(should_stop and should_stop())

    for i, clip in enumerate(clips, 1):
        if stopping():
            break
        paths = clip_paths(work, out_dir, encode.clip_stem(i, clip))

        def clip_progress(seconds: float, i=i, limit=clip.duration) -> None:
            if on_progress:
                on_progress(i, total, min(seconds, limit))

        try:
            if gone is not None:
                raise gone
            lost = _finish_clip(i, clip, video, words, paths, work, root=root, url=url,
                                opts=opts, scale=scale, on_progress=clip_progress,
                                should_stop=should_stop)
            for reason in dict.fromkeys(lost):
                left_out.setdefault(reason, []).append(i)
            out = paths.out
        except MotionStopped:
            break
        except QatfError as exc:
            log(f"      finish: clip {i} failed: {type(exc).__name__}: {exc}")
            if isinstance(exc, MotionNotAvailable):
                gone = exc
            _drop(paths.out)                # half a delivery is not a clip
            if stopping():
                break
            out = encode.render_clip(i, clip, video, words, out_dir, work, total=total,
                                     on_progress=on_progress, **opts.fallback)
            fell_back.append(i)
            reasons.setdefault(_clip_reason(exc), []).append(i)
        finally:
            # Hundreds of megabytes a clip on a 4K job, and nothing reads them
            # again. After a stop this also takes the files the service may have
            # completed just as the client hung up.
            _drop(paths.prep, paths.voice, paths.last, paths.motion, paths.bed)
        outputs.append(out)
        if on_clip:
            on_clip(i, total, clip, out)

    notes = [_fell_back_note(reasons), _left_out_note(left_out)]
    if len(fell_back) < len(outputs):       # these describe finished clips only
        notes.append(scale_note)
        if opts.ten_bit:
            notes.append("10-bit is not supported for Finished clips; rendered 8-bit")
    return FinishReport(outputs=outputs, fell_back=fell_back,
                        note=". ".join(n for n in notes if n))
