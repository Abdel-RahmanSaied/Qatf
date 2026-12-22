"""What a job actually runs.

Module-level functions taking the store, rather than methods on it: this is the
only place that knows the stage order, and keeping it out of `store.py` means
persistence and orchestration can be read independently.

Cancellation is cooperative. `store.checkpoint()` is called between stages and
`should_stop` between clips; neither can interrupt an ffmpeg or Whisper call
already in flight.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from .. import pipeline
from ..core.constants import DEFAULT_CAPTION_STYLE, DEFAULT_TRACK_TIER, FINISH_TEMPLATES
from ..core.errors import (
    EmptyPlan,
    NoSpeechFound,
    QatfError,
)
from ..core.types import (
    Clip,
    PromoPlan,
    Word,
    clips_from_dicts,
    clips_to_dicts,
    promo_from_dict,
    promo_to_dict,
)
from ..core.utils import log, probe_duration, probe_video
from ..llm.presets import resolve_model
from .model import JobState

if TYPE_CHECKING:
    from .store import JobStore


def out_of_range_note(clips: list[Clip], opts: dict) -> str:
    """The clause appended to a job message when part of the plan misses the
    requested range. Empty when it does not, so the common path reads unchanged.

    Says "kept" out loud. These clips ARE in the plan and WILL be rendered — the
    note exists so that is a decision the operator saw, not a surprise."""
    n = sum(1 for c in clips
            if pipeline.classify_duration(c, opts["min_len"], opts["max_len"]))
    if not n:
        return ""
    return (f" — {n} of {len(clips)} outside "
            f"{opts['min_len']}-{opts['max_len']}s, kept and flagged")


def baseline_words(transcript, opts: dict) -> tuple[list[Word], int]:
    """Transcript words with the job's fixups and repairs applied, and nothing
    else. Returns (words, blanked) — `blanked` is `health.repair`'s own count,
    kept rather than discarded so a caller can log it. It used to be thrown
    away here (`words, _ = pipeline.health.repair(words)`), which is why
    `cli/runner.py` could log "blanked N looped token(s)" and the identical
    job run over `POST /jobs` could not — see `run_pipeline`, the only caller
    that uses the second element.

    This is what a per-word correction is diffed against, so it must be what the
    caller was shown minus their own corrections — see `api.routers.plan`.
    Repair belongs here rather than in `caption_words` for that reason: put it
    downstream and the burned-in captions would disagree with what
    `GET /jobs/{id}/transcript` returns."""
    words = transcript.words
    if transcript.from_srt:
        # The editor supplied the text. Only explicit per-word edits apply.
        return words, 0
    mapping = opts.get("fixups") or {}
    if mapping:
        words, _ = pipeline.fixups.apply(words, mapping)
    words, blanked = pipeline.health.repair(words)
    return words, blanked


def caption_words(transcript, opts: dict, work: Path | None = None,
                  job_id: str | None = None) -> tuple[list[Word], int, int, int]:
    """The text that actually gets burned in: fixups, then per-word corrections.

    Returns (words, blanked, corrections applied, corrections gone stale).

    Both layers are applied here rather than at transcription time, so either can
    change between renders without re-transcribing — and so `run_render` gets
    exactly the same text `run_pipeline` did.

    Order matters: fixups are a global rule, corrections are a specific override,
    so a correction wins on the word it names.

    `job_id` is the overlay's scope (see `pipeline.edits.load`) and is required
    whenever `work` is — both name the same job, just at different layers.
    Enforced, not just documented: `edits.load(work, None)` would not raise —
    SQLite would happily bind NULL and match zero rows, which reads as "no
    corrections for this job" instead of the caller bug it actually is, and
    that would stay silent until someone noticed a job's corrections never
    took effect."""
    words, blanked = baseline_words(transcript, opts)
    if work is None:
        return words, blanked, 0, 0
    if not job_id:
        raise ValueError("caption_words: job_id is required whenever work is given")
    words, applied, stale = pipeline.edits.apply(
        words, pipeline.edits.load(work, job_id))
    return words, blanked, applied, len(stale)


#: how often stage 0 writes a progress reading to the job record.
#:
#: yt-dlp calls its hook per chunk — hundreds of times a second on a fast link —
#: and every `store.update` is a SQLite transaction. Unthrottled, a job would
#: spend more time persisting how the download is going than downloading. One
#: second sits well inside any sane client poll interval, so nothing a user
#: could see is lost by coalescing.
FETCH_PROGRESS_SECONDS = 1.0


def fetch_reporter(
    store: JobStore, job_id: str,
) -> Callable[[pipeline.fetch.FetchProgress], None]:
    """A throttled `on_progress` callback for stage 0.

    Built here rather than in `pipeline/fetch.py` because it is the half that
    knows about a store, and the layer arrows say `pipeline` may not. `fetch`
    is handed a plain callable and stays ignorant of jobs entirely."""
    last = 0.0

    def report(reading: pipeline.fetch.FetchProgress) -> None:
        nonlocal last
        moment = time.monotonic()
        # A closing reading is never throttled. The last `downloading` event
        # before a file completes is precisely the one this throttle would drop,
        # and the record would then claim a finished download was still partway
        # through — a wrong number that looks authoritative.
        if not reading.final and moment - last < FETCH_PROGRESS_SECONDS:
            return
        last = moment
        store.update(job_id, fetch_progress={
            "downloaded_bytes": reading.downloaded_bytes,
            "total_bytes": reading.total_bytes,
            "file_index": reading.file_index,
        })

    return report


def render_reading(clips: list[Clip], index: int, seconds: float) -> dict:
    """The `render_progress` record for clip `index` (1-based) at `seconds`."""
    durations = [c.duration for c in clips]
    duration = durations[index - 1] if 0 < index <= len(durations) else 0.0
    return {
        "clip_index": index,
        "clip_count": len(clips),
        "clip_seconds": round(seconds, 2),
        "clip_duration": round(duration, 2),
        "done_seconds": round(sum(durations[:index - 1]) + seconds, 2),
        "total_seconds": round(sum(durations), 2),
    }


def render_reporter(
    store: JobStore, job_id: str, clips: list[Clip],
) -> Callable[[int, int, float], None]:
    """A throttled `on_progress` callback for stage 5, the twin of
    `fetch_reporter`.

    ffmpeg's `-progress` writes a reading roughly every half second per clip,
    and every `store.update` is a transaction, so readings are coalesced to one
    a second. A clip's CLOSING reading is not written here at all: `on_clip`
    already writes once when a clip finishes (its output and size), and carries
    that clip's final reading in the same transaction — one write instead of
    two, and the throttle can never be what leaves a finished clip reading as
    partway through."""
    last = 0.0

    def report(index: int, total: int, seconds: float) -> None:
        nonlocal last
        moment = time.monotonic()
        if moment - last < FETCH_PROGRESS_SECONDS:
            return
        last = moment
        store.update(job_id, render_progress=render_reading(clips, index, seconds))

    return report


#: longest `source_title` kept on the record
SOURCE_TITLE_MAX = 300


def fetch_source(store: JobStore, job_id: str, job) -> object | None:
    """Stage 0. Returns what was fetched, or None for a job that needs no fetch.

    Only `source="youtube"` jobs fetch. The job's `video` is rewritten to the
    downloaded path here, so every later stage is handed a local file and none
    of them learns that a URL was ever involved — the same shape as an upload,
    which also rewrites `video` before submitting."""
    if job.source != "youtube" or not job.url:
        return None

    want_captions = job.options.get("transcript_source", "auto") != "whisper"
    store.update(job_id, state=JobState.fetching.value,
                 message="[0/5] fetching the video"
                         + (" and its captions" if want_captions else ""))
    fetched = pipeline.fetch.download(
        job.url, job.source_dir(store.root),
        language=job.options.get("language"),
        want_captions=want_captions,
        on_progress=fetch_reporter(store, job_id),
        want_thumbnail=job.is_promo,
    )
    # It is deleted below, so be sure that it is not the video.
    if fetched.thumbnail is not None and fetched.thumbnail != fetched.video:
        # One already there was uploaded while the video was downloading: it is kept.
        pipeline.thumbnail.keep_fetched(Path(fetched.thumbnail), job.source_dir(store.root))
    # Metadata only. Bounded, and never used to build a path (see `Fetched.title`).
    store.update(job_id, video=str(fetched.video),
                 source_title=fetched.title[:SOURCE_TITLE_MAX])
    log(f"stage 0: fetched {fetched.title!r} ({fetched.duration}s)")
    return fetched


def obtain_transcript(store: JobStore, job_id: str, opts: dict, work: Path,
                      wav: Path, fetched, srt_path: Path | None = None
                      ) -> tuple[object, bool, str]:
    """Stage 2, from a caption track when one is usable and Whisper otherwise.

    Returns (transcript, was_cached, cache key).

    The preference is a request, not a guarantee, and the fallback is LOUD on
    purpose. Falling back here is a fall *up* in quality — Whisper measures both
    edges of every word, where a caption track bounds one — so the only thing
    lost is the minutes stage 2 costs, which is worth a log line rather than a
    failed job. That is the opposite of `--device cuda` and `--reframe track`,
    which refuse rather than degrade, and the difference is exactly that those
    two have no better alternative to fall back TO."""
    preference = opts.get("transcript_source", "auto")
    language = opts.get("language")

    if srt_path is not None:
        store.update(job_id, state=JobState.transcribing.value,
                     message="[2/5] aligning SRT words with the audio")
        return pipeline.srt.align_cached(wav, work, srt_path.read_bytes(), opts["whisper"],
                                         opts.get("device", "auto"), language)

    if preference != "whisper" and fetched is not None and fetched.captions:
        raw = Path(fetched.captions).read_text(encoding="utf-8")
        if pipeline.subs.has_word_timings(raw):
            key = pipeline.asr.subs_cache_key(language)
            cached = pipeline.read_cache(work, key)
            if cached is not None:
                return cached, True, key
            store.update(job_id, state=JobState.transcribing.value,
                         message="[2/5] reading the caption track (no transcription)")
            transcript = pipeline.subs.to_transcript(raw, language)
            if transcript.words:
                pipeline.write_cache(work, key, transcript)
                log(f"stage 2: {len(transcript.words)} tokens from captions — "
                    f"word ends are BOUNDS, not measurements (see timing_source)")
                return transcript, False, key
            note = "the caption track parsed to no words"
        else:
            note = "the caption track has no per-word timings (line-level only)"
    elif preference == "captions":
        note = "no caption track was available"
    else:
        note = ""

    if preference == "captions" and note:
        log(f"stage 2: asked for captions but {note} — transcribing instead")
        store.update(job_id, message=f"[2/5] captions unusable ({note}) — transcribing")

    requested = opts.get("device", "auto")
    device = pipeline.resolve_device(requested)
    store.update(job_id, state=JobState.transcribing.value,
                 message=f"[2/5] transcribing with whisper {opts['whisper']} on "
                         f"{device}{' (auto-selected)' if requested == 'auto' else ''}")
    key = pipeline.cache_key(opts["whisper"], language,
                             opts.get("initial_prompt"), opts.get("hotwords"))
    transcript, cached = pipeline.transcribe_cached(
        wav, work, opts["whisper"], requested, language,
        opts.get("initial_prompt"), opts.get("hotwords")
    )
    return transcript, cached, key


def prepare_texts(store: JobStore, job_id: str, clips: list[Clip],
                  settings) -> pipeline.finish.TextsReport:
    """The spelling and emphasis passes of a Finished job, recorded on the job.

    The transcript is read from the cache each time rather than passed in:
    applying corrections writes into the word list it is given, and the pass has
    to see the words as they were before any correction."""
    job = store.require(job_id)
    work = job.work_dir(store.root)
    baseline, _ = baseline_words(store.transcript_for(job), job.options)
    report = pipeline.finish.prepare_texts(
        baseline, clips, work=work, scope=job_id, settings=settings,
        reload_words=lambda: caption_words(
            store.transcript_for(job), job.options, work, job_id)[0],
        on_spelling=lambda done: store.update(job_id, spelling=done))
    store.update(job_id, clips=clips_to_dicts(report.clips),
                 finish_note=". ".join(report.notes))
    return report


def run_pipeline(store: JobStore, job_id: str) -> None:
    """All five stages. Stops at `planned` when auto_render is off."""
    job = store.require(job_id)
    opts = job.options
    work = job.work_dir(store.root)

    store.checkpoint(job_id)
    fetched = fetch_source(store, job_id, job)
    if fetched is not None:
        job = store.require(job_id)      # stage 0 rewrote `video`

    store.checkpoint(job_id)
    denoise = opts.get("denoise", False)
    store.update(job_id, state=JobState.extracting.value,
                 message="[1/5] extracting audio" + (" (denoising)" if denoise else ""))
    wav = pipeline.extract_audio(Path(job.video),
                                 pipeline.audio_path(work, denoise),
                                 denoise=denoise)

    store.checkpoint(job_id)
    srt_path = job.source_dir(store.root) / pipeline.srt.FILENAME if job.has_srt else None
    transcript, cached, transcript_key = obtain_transcript(
        store, job_id, opts, work, wav, fetched, srt_path)
    store.update(job_id, transcript_key=transcript_key)
    if not transcript:
        raise NoSpeechFound("no speech found — nothing to clip")
    if job.has_srt:
        # Preserve the submitted spelling across Finished renders and retries.
        pipeline.edits.mark_spelling_done(work, job_id)
    words, blanked, _, _ = caption_words(transcript, opts, work, job_id)
    # `cli/runner.py` logs both of these after the same call; `warnings()` had
    # no other caller, so a job run over `POST /jobs` logged neither and a
    # repeated-token repair or a bad timing was invisible on the server side —
    # visible only to someone who happened to run the same video through the
    # CLI too. `warnings()` here sees `words` after edits are applied rather
    # than right after repair, unlike the CLI's ordering; that's fine because
    # fixups and edits only ever touch `Word.text`, never a timing (the core
    # invariant), so the timing-defect list `warnings()` reports is identical
    # either side of them.
    if blanked:
        log(f"      blanked {blanked} looped token(s) — the decoder repeated "
            f"itself; timings and word count are untouched")
    for note in pipeline.health.warnings(words):
        log(f"      NOTE {note}")
    # `transcript.device` alone, with no local fallback: a caption transcript
    # ran on no device at all and must report None rather than inheriting
    # whatever `resolve_device` would have answered. The Whisper path already
    # records the device it actually used on the Transcript — including after
    # the CUDA-to-CPU fallback, which is the whole reason that field exists.
    store.update(job_id, language=transcript.language,
                 word_count=len(words), transcript_cached=cached,
                 device=transcript.device)

    store.checkpoint(job_id)
    # Per JOB, not per store — see JobStore.settings_for_job. Still not the
    # process-wide ones (see JobStore.__init__), and now also a snapshot: a
    # settings change made while this job is selecting must not reach it, or
    # the record would report a provider the run did not use.
    settings = store.settings_for_job()
    model = resolve_model(settings.llm_provider, settings.llm_model)
    if job.is_promo:
        run_promo(store, job_id, words, transcript.timing_source, fetched,
                  settings, model)
        return
    store.update(job_id, state=JobState.selecting.value,
                 message=f"[3/5] asking {settings.llm_provider}:{model} "
                         f"for {opts['clips']} clips")
    # stage 4 (snap) runs inside plan_clips — deterministic, no model.
    # `settings` is passed, not looked up: stage 3 is the only part of the
    # pipeline that opens a network connection and spends a credential, so it
    # must use the object this app was built with, not the environment's.
    clips = pipeline.plan_clips(words, opts["clips"],
                                opts["min_len"], opts["max_len"],
                                model=model, settings=settings,
                                timing_source=transcript.timing_source)
    store.update(job_id, clips=clips_to_dicts(clips),
                 message="[4/5] snapped cuts to word boundaries"
                         + out_of_range_note(clips, opts))

    if not clips:
        # Reachable only when stage 3 itself returned nothing. Length no longer
        # empties a plan, so this now means what it says.
        store.update(job_id, state=JobState.planned.value,
                     message="stage 3 returned no clips")
        return

    texts = None
    if opts.get("finish") == "template":
        # Here rather than at render start, so a plan held for review already
        # shows the big lines and the corrected words.
        store.update(job_id, message=("[4/5] choosing the big lines" if job.has_srt else
                                      "[4/5] checking the spelling and choosing the big lines"))
        texts = prepare_texts(store, job_id, clips, settings)
        words, clips = texts.words, texts.clips
        store.checkpoint(job_id)

    if not opts.get("auto_render", True):
        store.update(job_id, state=JobState.planned.value,
                     message="plan ready — PUT /plan to edit, POST /render to encode")
        return

    store.checkpoint(job_id)
    render_plan(store, job_id, words, clips, texts=texts)


def promo_note(plan: PromoPlan) -> str:
    """`out_of_range_note` for a promo: the pieces a person should look at."""
    n = sum(1 for p in plan.pieces if p.problem)
    return f" — {n} of {len(plan.pieces)} pieces need a look, kept and flagged" if n else ""


def check_spelling(store: JobStore, job_id: str, settings) -> None:
    """The spelling pass of a promo job, recorded as a Finished job's is."""
    job = store.require(job_id)
    # Read from the cache again, as `prepare_texts` does and for its reason.
    baseline, _ = baseline_words(store.transcript_for(job), job.options)
    store.update(job_id, spelling=pipeline.finish.spelling_pass(
        baseline, job.work_dir(store.root), job_id, settings))


def run_promo(store: JobStore, job_id: str, words: list[Word], timing_source: str,
              fetched, settings, model: str) -> None:
    """Stages 3 and 4 of a promo job, then stage 5 when `auto_render` asks for it."""
    job = store.require(job_id)
    opts = job.options
    store.update(job_id, state=JobState.selecting.value,
                 message=f"[3/5] asking {settings.llm_provider}:{model} for a promo")
    plan = pipeline.plan_promo(
        words, opts["promo_seconds"], opts.get("episode_title") or job.source_title,
        settings=settings, timing_source=timing_source, model=model)
    seconds = (fetched.duration if fetched is not None else None) or probe_duration(job.video)
    if seconds:
        plan.length_label = pipeline.promo.length_label(seconds)
    store.update(job_id, promo=promo_to_dict(plan),
                 message="[4/5] cut the pieces on word boundaries" + promo_note(plan))
    if not plan.pieces:
        store.update(job_id, state=JobState.planned.value,
                     message="stage 3 returned no pieces")
        return

    store.checkpoint(job_id)
    if not job.has_srt:
        store.update(job_id, message="[4/5] checking the spelling")
        check_spelling(store, job_id, settings)
    store.checkpoint(job_id)

    if not opts.get("auto_render", False):
        store.update(job_id, state=JobState.planned.value,
                     message="promo plan ready — POST /render to make it" + promo_note(plan))
        return
    render_promo_job(store, job_id, spelling_checked=True)


def run_render(store: JobStore, job_id: str) -> None:
    """Stage 5 alone, over whatever plan the job currently holds. No model call —
    this is what makes the hand-edit round trip cheap. A Finished job's two text
    passes are the exception, and they run only for what was never asked."""
    job = store.require(job_id)
    if job.is_promo:
        render_promo_job(store, job_id)
        return
    clips = clips_from_dicts(job.clips)
    if not clips:
        raise EmptyPlan("job has no plan to render")
    transcript = store.transcript_for(job)
    if transcript is None:
        raise EmptyPlan("job has no transcript to caption from")
    words, _, _, _ = caption_words(transcript, job.options,
                                   job.work_dir(store.root), job_id)
    render_plan(store, job_id, words, clips)


def render_promo_job(store: JobStore, job_id: str, *,
                     spelling_checked: bool = False) -> None:
    """Stage 5 of a promo job. It draws the whole promo or it fails: there is no
    captions-only version to fall back to.

    `render_promo` deletes the previous file itself, once nothing can refuse the
    render any more, so nothing is deleted here and the file stays listed until then.
    A spelling pass that failed is asked again, unless `spelling_checked` says that
    was a moment ago: it is not worth a second timeout."""
    job = store.require(job_id)
    opts = job.options
    if not job.promo:
        raise EmptyPlan("job has no promo to render")
    transcript = store.transcript_for(job)
    if transcript is None:
        raise EmptyPlan("job has no transcript to caption from")
    settings = store.settings_for_job()
    plan = promo_from_dict(job.promo)
    out_dir, work = job.out_dir(store.root), job.work_dir(store.root)
    length = (pipeline.promo.total_seconds(plan.pieces)
              + sum(pipeline.promo_render.holds_for(plan.pieces)))
    whole = [Clip(0.0, length, "")]          # one file, so one clip to report on
    report = render_reporter(store, job_id, whole)

    def current_words() -> list[Word]:
        return caption_words(store.transcript_for(job), opts, work, job_id)[0]

    store.update(job_id, state=JobState.rendering.value,
                 message="[5/5] rendering the promo",
                 render_progress=render_reading(whole, 1, 0.0))
    try:
        if not (spelling_checked or pipeline.edits.spelling_done(work, job_id)):
            # `render_promo` checks these too, but only after the model was paid for.
            pipeline.promo_render.check_renderable(
                plan, current_words(), series=opts.get("series"),
                handle=opts.get("channel_handle"))
            pipeline.motion.prime_probe(settings.motion_url)
            pipeline.promo_render.check_service(settings.motion_url)
            check_spelling(store, job_id, settings)
        words = current_words()
        src = probe_video(job.video)
        resolution = opts.get("resolution", "1080p")
        # Asked now: `render_promo` reads the last answer, which may be old or none.
        pipeline.motion.prime_probe(settings.motion_url)
        out = pipeline.promo_render.render_promo(
            Path(job.video), plan, words, out_dir, work,
            root=settings.motion_root or settings.data_dir, url=settings.motion_url or "",
            opts=pipeline.promo_render.PromoOptions(
                mode=opts["reframe"], codec=opts.get("codec", pipeline.encode.DEFAULT_CODEC),
                preset=opts.get("preset", pipeline.encode.DEFAULT_PRESET),
                crf=opts.get("crf", 20), resolution=resolution,
                series=opts.get("series"), handle=opts.get("channel_handle"),
                timing_source=transcript.timing_source,
                src=(int(src["width"]), int(src["height"])),
                track_tier=opts.get("track_tier", DEFAULT_TRACK_TIER)),
            thumbnail=pipeline.thumbnail.path_for(job.source_dir(store.root)),
            should_stop=lambda: store.cancel_requested(job_id),
            on_progress=lambda done, _total: report(1, 1, min(done, length)),
            on_cleared=lambda: store.update(job_id, **job.promo_on_disk(store.root)))
    except Exception:
        store.update(job_id, **job.promo_on_disk(store.root))
        store.checkpoint(job_id)             # a stop, or a failure a stop caused
        raise

    note = promo_format_note(resolution, opts.get("ten_bit", False))
    store.update(job_id, outputs=[out.name], output_sizes={out.name: out.stat().st_size},
                 render_id=uuid.uuid4().hex,
                 finish_used="promo", finish_note=note,
                 render_progress=render_reading(whole, 1, length))
    store.checkpoint(job_id)
    store.update(job_id, state=JobState.done.value, message=f"done. {out.name}")


def promo_format_note(resolution: str, ten_bit: bool) -> str:
    """What was asked of the file and a promo cannot have, for the job record."""
    notes = []
    scale, changed = pipeline.finish.finish_scale(resolution)
    if changed:
        notes.append("a promo cannot have the output size asked for; rendered at "
                     + ("1080p" if scale == 1 else "the largest size it can have"))
    if ten_bit:
        notes.append("10-bit is not supported for a promo; rendered 8-bit")
    return ". ".join(notes)


def render_plan(store: JobStore, job_id: str,
                words: list[Word], clips: list[Clip],
                texts: pipeline.finish.TextsReport | None = None) -> None:
    """Stage 5. `texts` is the Finished passes' report when this same run has
    already done them: a pass that failed a moment ago is retried by the next
    render, not twice in one run at the price of two timeouts."""
    job = store.require(job_id)
    opts = job.options
    out_dir = job.out_dir(store.root)
    for stale in out_dir.glob("*.mp4"):
        stale.unlink()
    pipeline.finish.clear_leftovers(job.work_dir(store.root))

    # The CLI warns about this in `preflight`; the server has no preflight, and
    # under Docker the RENDERING host is the server rather than the caller's
    # machine — so this path is the one that actually matters. Warning only in
    # `cli/runner.py` would leave the deployment that renders in production the
    # one deployment that says nothing, which is the same front-end asymmetry
    # `baseline_words` had to fix for the repetition-repair count.
    # The font each style actually draws in — an unset `font` means the style's
    # own face (PILL_FONT for youtube), so warning about `opts["font"]` raw
    # would check a None, or a face the render never uses.
    requested_style = opts.get("caption_style", DEFAULT_CAPTION_STYLE)
    if opts.get("captions", True) and (note := pipeline.font_warning(
            pipeline.font_for(requested_style, opts.get("font")))):
        log(f"      WARNING {note}")

    # Gated the same as `font_warning` above, and for the same reason: a job
    # with `captions: False` never calls `build_ass` (see `encode.render`), so
    # no caption style is used at all. Recording one anyway — even "pop" with a
    # fabricated font-fallback warning — would be a record of something that
    # never happened, the exact failure this project refuses elsewhere by
    # design (`StageTimeline` strikes through a stage that never ran rather
    # than drawing it green; a progress bar never appears without a real
    # denominator). Left at the `Job` default of `""` when captions are off.
    #
    # Resolved (and recorded) even before Task 7 wires `caption_style` into
    # `JobOptions` — `opts.get` then always falls to the default, so today this
    # reports whether the pill path is available on THIS host. Recording it is
    # what stops a silent fallback from being indistinguishable from the
    # feature working, same as `device` on stage 2.
    #
    # `style_used`, not `requested_style`, is what reaches `render_all` below.
    # `resolve_style` and `build_ass` each independently call `load_measurer`
    # to decide the same fallback (flagged in Task 6's review) — forwarding the
    # REQUESTED style would leave those as two separate computations free to
    # drift, and `caption_style_used` could then describe a render that did not
    # happen. Forwarding the RESOLVED value instead makes "what was recorded"
    # and "what will be rendered" the same value by construction.
    style_used = ""
    if opts.get("captions", True):
        style_used, style_note = pipeline.resolve_style(requested_style, opts.get("font"))
        if style_note:
            log(f"      WARNING {style_note}")
        store.update(job_id, caption_style_used=style_used)

    store.update(job_id, state=JobState.rendering.value, outputs=[],
                 render_id=uuid.uuid4().hex,
                 output_sizes={}, finish_used="", finish_note="",
                 message=f"[5/5] rendering {len(clips)} clips",
                 # A real zero, not None: this job IS rendering, and has
                 # encoded nothing yet. A previous render's reading is reset.
                 render_progress=render_reading(clips, 1, 0.0))

    done: list[str] = []
    sizes: dict[str, int] = {}

    def on_clip(index: int, total: int, clip: Clip, path: Path) -> None:
        done.append(path.name)
        # Record the size here, where the file was just written and is already
        # in the OS cache. Deriving it on read cost one stat() per clip per job
        # per request and dominated `GET /jobs`; a rendered clip never changes
        # size, so this belongs to the write.
        try:
            sizes[path.name] = path.stat().st_size
        except OSError:
            pass
        store.update(job_id, outputs=list(done), output_sizes=dict(sizes),
                     message=f"[5/5] rendered {index}/{total}: {path.name}",
                     # The clip's closing progress reading rides on this
                     # write — see render_reporter.
                     render_progress=render_reading(clips, index, clip.duration))

    template = opts.get("finish") == "template"
    finish_note = ""
    if template:
        settings = store.settings_for_job()
        if texts is None:
            store.update(job_id, message="[5/5] checking the spelling and choosing "
                                         "the big lines")
            texts = prepare_texts(store, job_id, clips, settings)
            words, clips = texts.words, texts.clips
            store.update(job_id, message=f"[5/5] rendering {len(clips)} clips")
            store.checkpoint(job_id)
        # Asked now, not read from the cache `/healthz` serves: an old "no" would
        # cost the job its look, and an old "yes" a prepare encode for nothing.
        # This is a worker thread, so the two seconds it can take block no request.
        if not pipeline.motion.prime_probe(settings.motion_url):
            template = False
            finish_note = ("the motion service is not ready" if settings.motion_url
                           else "the motion service is not set up on this server"
                           ) + ", so the clips were rendered without the finished look"

    mode = opts["reframe"]
    size = pipeline.encode.parse_resolution(opts.get("resolution", "1080p"))
    # `track` needs the real dimensions whatever the requested resolution is —
    # stage 4c solves a crop path in normalised units and stage 5b turns it back
    # into pixels against the SOURCE frame, not the output one.
    src_dims = None
    if size is None or mode == "track":
        src = probe_video(job.video)
        src_dims = (int(src["width"]), int(src["height"]))
    if size is None:
        size = pipeline.encode.native_size(*src_dims, mode)
    if template and src_dims is None:
        # Only the template needs it here, so only the template is lost.
        try:
            src = probe_video(job.video)
            src_dims = (int(src["width"]), int(src["height"]))
        except (QatfError, OSError) as exc:
            log(f"      could not probe the source: {type(exc).__name__}: {exc}")
            template = False
            finish_note = ("the source video's size could not be read, so the clips "
                           "were rendered without the finished look")

    tracks = None
    if mode == "track":
        # Stages 4b and 4c. Raises DetectorNotAvailable (503) if OpenCV or the
        # weights are missing, rather than degrading to a centre crop — asking
        # for tracking and quietly getting a static crop is the same lie as
        # asking for `device: cuda` and quietly getting CPU.
        store.update(job_id, message=f"[5/5] tracking subjects across "
                                     f"{len(clips)} clips")
        tracks = pipeline.track_clips(
            Path(job.video), clips, job.work_dir(store.root), src_dims,
            tier=opts.get("track_tier", DEFAULT_TRACK_TIER))
        lost = sum(1 for t in tracks if t.fallback)
        if lost:
            store.update(job_id, message=f"[5/5] {lost}/{len(tracks)} clips found "
                                         f"no subject and fall back to a centre crop")

    render_opts = dict(
        mode=mode, font=opts.get("font"), captions=opts.get("captions", True),
        per_line=opts.get("per_line", 4),
        # `style_used` is "" when captions are off (never resolved above), in
        # which case `render_all` never calls `build_ass` at all — the `or` is
        # a total expression for that case, not a fallback with any meaning.
        caption_style=style_used or requested_style,
        crf=opts.get("crf", 20),
        width=size[0], height=size[1],
        codec=opts.get("codec", pipeline.encode.DEFAULT_CODEC),
        ten_bit=opts.get("ten_bit", False),
        preset=opts.get("preset", pipeline.encode.DEFAULT_PRESET),
        tracks=tracks, src=src_dims,
    )
    hooks = dict(
        on_clip=on_clip,
        should_stop=lambda: store.cancel_requested(job_id),
        on_progress=render_reporter(store, job_id, clips),
    )
    finish_used = "captions"
    if template:
        report = pipeline.finish.finish_all(
            Path(job.video), clips, words, out_dir, job.work_dir(store.root),
            root=settings.motion_root or settings.data_dir, url=settings.motion_url,
            opts=pipeline.finish.FinishOptions(
                template=opts.get("template", FINISH_TEMPLATES[0]),
                brand_color=opts.get("brand_color"), brand_logo=opts.get("brand_logo"),
                brand_font=opts.get("brand_font", "Alexandria"),
                mode=mode, codec=render_opts["codec"], preset=render_opts["preset"],
                crf=render_opts["crf"], resolution=opts.get("resolution", "1080p"),
                music=opts.get("music", True), source_title=job.source_title,
                handle=opts.get("channel_handle"),
                timing_source=store.transcript_for(job).timing_source,
                tracks=tracks, src=src_dims, ten_bit=render_opts["ten_bit"],
                captions=render_opts["captions"],
                fallback=render_opts),
            **hooks)
        finish_note = report.note
        # Every clip falling back is a captions render, whatever was attempted.
        if len(report.fell_back) < len(report.outputs):
            finish_used = "template"
            finish_note = ". ".join(n for n in (report.note, *texts.notes) if n)
        if not report.fell_back:
            # The template drew every caption; no ASS style was used.
            store.update(job_id, caption_style_used="")
    else:
        pipeline.render_all(
            Path(job.video), clips, words, out_dir, job.work_dir(store.root),
            **render_opts, **hooks)

    # Before the checkpoint: a cancelled render still says what its finished
    # clips are. With none, there is no finish to name.
    if finish_note:
        log(f"      WARNING {finish_note}")
    store.update(job_id, finish_used=finish_used if done else "",
                 finish_note=finish_note)
    store.checkpoint(job_id)
    store.update(job_id, state=JobState.done.value,
                 message=f"done. {len(done)} clips"
                         + out_of_range_note(clips, opts))
