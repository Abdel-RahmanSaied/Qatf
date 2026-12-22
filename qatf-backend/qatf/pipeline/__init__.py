"""The numbered stages, one module each, plus a download before them (0).

    fetch.py     0. url -> local file       yt-dlp
    audio.py     1. demux, find pauses      ffmpeg
    asr.py       2. transcribe + word times faster-whisper
    srt.py       2. align supplied text to the audio with Whisper
    subs.py      2'. caption track -> words instead of asr.py
    fixups.py    2b. substitutions by value text only, never timestamps
    edits.py     2c. corrections by position text only, never timestamps
    health.py    2d. loop repair + flags    text only, never timestamps
    enhance.py   2f. word corrections       the configured provider, text only
    emphasis.py  2g. pick the big lines     the configured provider, text only
    select.py    3. pick clips, or a promo  the configured provider
    cuts.py      4. snap to word bounds     local, deterministic
    detect.py    4b. find faces             OpenCV, cached against the video
    framing.py   4c. solve the crop path    local, deterministic
    captions.py  5a. ASS generation         local
    textlayout.py 5a'. measure and lay out  local
    encode.py    5b. reframe + burn         ffmpeg
    finish.py    5d, 5f. Finished clips     ffmpeg, before and after motion.py
    motion.py    5e. Finished clips         HTTP client of the Remotion service
    promo.py     find and cut promo pieces  local, deterministic
    promo_render.py 5d, 5f. a promo         ffmpeg, before and after motion.py
    thumbnail.py a picture -> our own JPEG  ffmpeg, owns the thumbnail boundary

A job makes one language-model call, stage 3. A Finished job adds at most two:
the spelling pass of 2f, and 2g. The rest of 2f runs only when a person asks.
Finished jobs (`finish: "template"`) take 5d-5f in place of 5a-5b, and each clip
that cannot be finished falls back to 5a-5b.

CORE INVARIANT — the model never emits precise timing. It sees the transcript in
~12s blocks and returns MM:SS; `cuts.snap` moves those onto real Whisper word
times. Semantic boundaries from the model, acoustic boundaries from Whisper,
never mixed. 2f and 2g return words, never a time. Stages 1, 4 and 5 must stay
model-free — the file layout is there to make violating that obvious in a diff.

Front ends (`qatf.cli`, `qatf.api`) import from here and must contain no
pipeline logic of their own.
"""

from __future__ import annotations

from dataclasses import replace

from ..core.constants import PROMO_HOOK_MAX, PROMO_QUOTE_MAX, PROMO_TITLE_MAX
from ..core.types import Clip, Detection, PromoPlan, Track, Transcript, Word, track_to_dict
from . import (
    asr,
    audio,
    captions,
    cuts,
    detect,
    edits,
    emphasis,
    encode,
    enhance,
    fetch,
    finish,
    fixups,
    framing,
    health,
    motion,
    promo,
    promo_render,
    select,
    srt,
    subs,
    thumbnail,
)
from .asr import (
    DEVICES,
    cache_key,
    cache_path,
    compute_type_for,
    cuda_device_count,
    db_path,
    read_cache,
    resolve_device,
    transcribe,
    transcribe_cached,
    write_cache,
)
from .audio import DENOISE_FILTER, audio_path, extract_audio
from .captions import (
    build_ass,
    font_available,
    font_for,
    font_warning,
    group_words,
    resolve_style,
)
from .cuts import classify_duration, report_durations, snap, tail_for, words_in
from .detect import detections_for
from .encode import REFRAME_MODES, clip_stem, filtergraph, render, render_all
from .fetch import Fetched, is_url, validate_url
from .framing import crop_width, sanitise, solve
from .select import build_transcript_blocks, parse_response, pick_clips
from .subs import has_word_timings, to_transcript

__all__ = [
    "asr", "audio", "captions", "cuts", "detect", "encode", "framing", "select",
    "extract_audio", "audio_path", "DENOISE_FILTER", "fixups", "edits", "health", "emphasis",
    "enhance", "finish", "motion", "promo", "promo_render",
    "transcribe", "transcribe_cached", "cache_key", "cache_path", "db_path",
    "read_cache", "write_cache",
    "DEVICES", "resolve_device", "cuda_device_count", "compute_type_for",
    "pick_clips", "build_transcript_blocks", "parse_response",
    "snap", "words_in", "classify_duration", "report_durations", "plan_clips",
    "plan_promo", "replan_promo", "tail_for",
    "fetch", "subs", "srt", "Fetched", "validate_url", "is_url",
    "has_word_timings", "to_transcript",
    "build_ass", "group_words", "font_available", "font_for", "font_warning",
    "resolve_style",
    "detections_for", "solve", "crop_width", "sanitise", "track_clips",
    "render", "render_all", "filtergraph", "clip_stem", "REFRAME_MODES",
    "Clip", "Detection", "PromoPlan", "Track", "Transcript", "Word",
]


def plan_clips(words: list[Word], n: int, lo: int, hi: int,
               model: str | None = None, settings=None,
               timing_source: str | None = None) -> list[Clip]:
    """Stages 3 and 4 together: propose, then snap. Returns the WHOLE plan.

    Nothing is dropped for length any more. `cuts.report_durations` logs the
    clips that missed the requested range and they stay in the plan, flagged,
    for the operator to judge — see `cuts.classify_duration` for why that
    reversed. A four-second miss is not worth discarding a clip nobody has
    looked at.

    Deliberately goes through the modules rather than the re-exported names, so
    a test that patches `pipeline.select.pick_clips` is actually honoured.

    `settings` is threaded rather than read from the process — see
    `select.pick_clips`.

    `timing_source` decides the snap tail and must be the transcript's own —
    see `cuts.tail_for`. It is threaded rather than inferred because the same
    decision has to be reproducible in `PUT /jobs/{id}/plan`, which re-snaps
    over this function's output; a round trip that used a different tail than
    the first pass would move the boundaries on every edit."""
    clips = select.pick_clips(words, n, lo, hi, model=model, settings=settings)
    tail = cuts.tail_for(timing_source)
    clips = [cuts.snap(c, words, tail=tail) for c in clips]
    cuts.report_durations(clips, lo, hi)
    return clips


def plan_promo(words: list[Word], seconds: int, title: str, *, settings=None,
               timing_source: str | None = None, model: str | None = None) -> PromoPlan:
    """Stages 3 and 4 of a promo: the model quotes the pieces, the words place them.

    A piece that cannot be placed, or that overlaps another, stays in the plan
    with its `problem` named, and is logged. Goes through the modules, and threads
    `settings` and `timing_source`, for the reasons `plan_clips` gives.

    The model's texts and the title are cut to the lengths a saved plan may have, or
    the plan could be neither returned nor drawn. `length_label` is left for the
    caller, who knows the video."""
    title = promo.fit_text(title, PROMO_TITLE_MAX)
    draft = select.pick_promo(words, seconds, title, model=model, settings=settings)
    pieces = promo.flag_overlaps(promo.place(draft, words, cuts.tail_for(timing_source)))
    promo.report(pieces, seconds)
    # Only now: the whole quote is what the pieces were looked for by.
    pieces = [replace(p, quote=promo.fit_text(p.quote, PROMO_QUOTE_MAX)) for p in pieces]
    hook = promo.fit_text(draft.hook, PROMO_HOOK_MAX)
    # As the hook spells it, so it is never longer than the hook, and "" once cut away.
    accent = emphasis.accent_run(hook, draft.hook_accent)
    return PromoPlan(pieces, hook=hook, hook_accent=accent,
                     episode_title=title, **promo.default_texts(finish.direction(words)))


def replan_promo(plan: PromoPlan, words: list[Word],
                 timing_source: str | None) -> PromoPlan:
    """Stage 4 again, over a plan a person edited: every time is a guess until it
    is cut on the words. Idempotent, because a saved plan comes back here.

    Problems are worked out afresh. A piece without times stays unplaced; its
    quote is not looked for again."""
    tail = cuts.tail_for(timing_source)
    pieces = []
    for p in plan.pieces:
        if p.start is None or p.end is None:
            pieces.append(replace(p, problem="unmatched"))
        else:
            start, end = promo.cut(p.start, p.end, words, tail)
            pieces.append(replace(p, start=start, end=end, problem=None))
    return replace(plan, pieces=promo.flag_overlaps(pieces))


def track_clips(video, clips: list[Clip], work, src: tuple[int, int], *,
                tier: str = "balanced") -> list[Track]:
    """Stages 4b and 4c together: detect, then solve one crop path per clip.

    Same shape as `plan_clips`, and here for the same reason — the front ends
    parse input and report progress, they do not compute geometry.

    Each solved track is written to `<work>/track-NN.json`. Nothing reads those
    back yet; they exist so a framing decision is reviewable, which is the whole
    point of making the track an artifact rather than a temporary."""
    import json

    dets, detector = detect.detections_for(video, clips, work, tier=tier)
    crop_w = framing.crop_width(*src)
    tracks = []
    for index, clip in enumerate(clips, 1):
        track = framing.solve(dets, clip, crop_w, detector=detector, tier=tier)
        (work / f"track-{index:02d}.json").write_text(
            json.dumps(track_to_dict(track)), encoding="utf-8")
        tracks.append(track)
    return tracks
