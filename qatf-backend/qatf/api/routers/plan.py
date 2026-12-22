"""Transcript and plan — the hand-edit round trip.

`--plan-only` used to write a plan.json that nothing could read back. This is
the endpoint pair that makes reviewing and editing a plan real.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Body, Depends, HTTPException, status
from fastapi.responses import FileResponse
from pydantic import ValidationError

from ... import pipeline
from ...core.config import Settings
from ...core.errors import EmptyPlan, NoTranscript
from ...core.types import Word, clips_from_dicts, clips_to_dicts, words_from_dicts
from ...jobs import JobState, JobStore
from ...jobs.worker import baseline_words, caption_words
from ...llm.presets import resolve_model
from ...pipeline import editor, enhance
from ..deps import (
    clip_models,
    describe_errors,
    get_settings,
    get_store,
    reject_if_running,
    require_clips,
    require_job,
    to_response,
)
from ..openapi import (
    EDITOR_FAILURE,
    KIND_LOCKED,
    NO_PLAN,
    NO_TRANSCRIPT,
    NOT_CLIPS,
    NOT_FOUND,
    OUTPUT_BUSY,
    RUNNING,
    TIMING_LOCKED,
    merge,
)
from ..schemas import (
    ClipModel,
    EditProposal,
    EditRequest,
    JobOptions,
    JobResponse,
    PlanUpdate,
    RenderOptions,
    SuggestionModel,
    SuggestRequest,
    SuggestResponse,
    TranscriptResponse,
    TranscriptUpdate,
)

router = APIRouter(prefix="/jobs/{job_id}", tags=["plan"])


@router.post("/editor", operation_id="suggestClipEdit", summary="Review or edit one clip",
             responses=merge(NOT_FOUND, NOT_CLIPS, NO_TRANSCRIPT, EDITOR_FAILURE))
def suggest_clip_edit(job_id: str, body: EditRequest,
                      store: JobStore = Depends(get_store)) -> EditProposal:
    """Ask the configured provider about a draft against the job's corrected transcript.
    Only text and camera style are proposed. This never changes the saved plan.
    """
    job = require_clips(store, job_id)
    transcript = store.transcript_for(job)
    if transcript is None:
        raise NoTranscript("no transcript yet")
    words = caption_words(transcript, job.options, job.work_dir(store.root), job.id)[0]
    clip = clips_from_dicts([body.clip.model_dump()])[0]
    return EditProposal(**editor.suggest(clip, words, body.instruction, body.language,
                                         store.settings_for_job(), review=body.review))


@router.get("/preview", operation_id="previewSource", summary="Preview source video",
            response_class=FileResponse, responses=merge(NOT_FOUND, NOT_CLIPS))
def preview_source(job_id: str, store: JobStore = Depends(get_store),
                   settings: Settings = Depends(get_settings)) -> FileResponse:
    """Stream the job's original video for interactive trimming after selection.

    Supports byte ranges. Only the recorded source inside the configured media
    root or this job's own source directory can be played.
    """
    job = require_clips(store, job_id)
    path = Path(job.video).resolve()
    root = (settings.media_root.resolve() if job.source == "path"
            else job.source_dir(store.root).absolute())
    if (not job.clips or not path.is_relative_to(root) or not path.is_file()
            or path.suffix.lower() not in {".mp4", ".mov", ".webm", ".m4v", ".mkv", ".avi"}):
        raise HTTPException(404, "source preview unavailable")
    return FileResponse(path, headers={"X-Content-Type-Options": "nosniff",
                                       "Cache-Control": "private, no-store"})


def _payload(transcript, words: list[Word], applied: int,
             stale: int, edits: list | None = None) -> TranscriptResponse:
    return TranscriptResponse(
        language=transcript.language,
        language_probability=transcript.language_probability,
        timing_source=transcript.timing_source,
        word_count=len(words),
        edits_applied=applied,
        edits_stale=stale,
        edits=[e.__dict__ for e in edits or []],
        words=[w.__dict__ for w in words],
    )


def _read(store: JobStore, job) -> TranscriptResponse:
    """The transcript as it will be captioned, read fresh from the cache."""
    transcript = store.transcript_for(job)
    if transcript is None:
        raise NoTranscript("no transcript yet")
    work = job.work_dir(store.root)
    words, _blanked, applied, stale = caption_words(transcript, job.options,
                                                     work, job.id)
    return _payload(transcript, words, applied, stale,
                    pipeline.edits.load(work, job.id))


@router.get(
    "/transcript",
    response_model=TranscriptResponse,
    operation_id="getTranscript",
    summary="Word-level transcript, as it will be captioned",
    response_description="Every word with its start and end, plus the detected language.",
    responses=merge(NOT_FOUND, NO_TRANSCRIPT),
)
def get_transcript(job_id: str, store: JobStore = Depends(get_store)) -> TranscriptResponse:
    """The transcript once stage 2 has run, with fixups and per-word corrections
    already applied — so what you read here is what gets burned in.

    These word timings are the only acoustic truth in the system: stage 4 snaps
    every cut point onto one of them. If a clip opens mid-syllable, this is where
    to look first, not the plan. Each word's `start` is also how you find it in
    the audio — scrub there, hear what was actually said, then correct it with
    `PUT`.

    **Some words may come back with an empty `text`.** `pipeline.health.repair`
    blanks a decoder repetition loop (four or more identical tokens in a row)
    rather than deleting it, so the word count and every `start`/`end` stay put
    — deleting would break `PUT`'s position-keyed overlay and its own refusal of
    a word-count change. A blank renders as nothing (`captions.group_words`
    skips it), but it is still a real element of `words`: `PUT` must echo it
    back unchanged like any other word, or it trips the same word-count/timing
    contract as an accidental deletion would.

    Read from the `transcripts` row in `<work>/qatf.db` (a pre-SQLite
    `words-<model>-<lang>.json`, if that is all that is there, is imported into
    that row on first read and left on disk). The cache key includes the
    Whisper size and the forced language, so `?language=ar` after an English run
    re-transcribes rather than silently reusing the wrong transcript. Fixups and
    corrections are deliberately *not* in the key: they are applied on read, so
    editing either never orphans the cache and never rewrites what Whisper
    actually produced.
    """
    return _read(store, require_job(store, job_id))


@router.post(
    "/transcript/suggest",
    response_model=SuggestResponse,
    operation_id="suggestCorrections",
    summary="Ask the model which words look misheard",
    response_description="Proposed corrections. Nothing is applied — PUT the "
                         "transcript to accept them.",
    responses=merge(NOT_FOUND, NO_TRANSCRIPT),
)
def suggest_corrections(job_id: str, body: SuggestRequest,
                        store: JobStore = Depends(get_store)) -> SuggestResponse:
    """Propose per-word corrections against a list of terms.

    **This endpoint writes nothing.** It returns candidates; you apply them to
    your copy and submit the whole word list through `PUT /transcript` like any
    hand edit. So the count-and-timing contract is still enforced in exactly one
    place, and there is no second write path to keep honest.

    **Synchronous, and the deliberate exception** to this API's "nothing is
    synchronous" rule. That rule exists for Whisper and ffmpeg, which take
    minutes; this is one model call over a few thousand tokens. Expect a few
    seconds to half a minute depending on the configured model.

    **What it may propose is bounded by the server, not by the prompt.** A
    replacement must be one of `terms` exactly, or the empty string (which
    blanks the word — that is how a non-word is dropped without changing the
    count). Anything else is refused, so a model that decides to "improve"
    ordinary Arabic cannot. It also cannot hear the audio: it is matching text
    against your vocabulary, not re-transcribing, which is precisely why the
    scope is drawn this tight.

    `dropped` counts what was refused. A large number is worth reading as a
    signal — the term list is wrong, or the model is not up to this job."""
    job = require_job(store, job_id)
    transcript = store.transcript_for(job)
    if transcript is None:
        raise NoTranscript("no transcript yet")
    # The BASELINE, not the captioned view: a suggestion is keyed by position
    # and diffed against exactly what `PUT /transcript` will diff against.
    words, _blanked = baseline_words(transcript, job.options)
    terms = sorted({*body.terms, *enhance.load_vocab(),
                    *(job.options.get("hotwords") or "").split()})
    settings = store.settings_for_job()
    kept, dropped = enhance.suggest(words, terms, settings=settings)
    return SuggestResponse(
        suggestions=[SuggestionModel(**s) for s in enhance.to_dicts(kept)],
        dropped=len(dropped),
        terms_used=len(terms),
        model=resolve_model(settings.llm_provider, settings.llm_model),
    )


@router.put(
    "/transcript",
    response_model=TranscriptResponse,
    operation_id="correctTranscript",
    summary="Correct misheard words",
    response_description="The transcript with the corrections applied, and how "
                         "many took effect.",
    responses=merge(NOT_FOUND, RUNNING, NO_TRANSCRIPT, TIMING_LOCKED),
)
def put_transcript(job_id: str, body: TranscriptUpdate,
                   store: JobStore = Depends(get_store)) -> TranscriptResponse:
    """Fix words Whisper heard wrong. Then `POST /render`.

    Send the whole word list back with `text` changed where it is wrong. This is
    a **wholesale replace**: the submission is diffed against the transcript and
    stored as an overlay, so re-submitting the untouched transcript clears every
    correction.

    **Only `text` may differ.** Word count and every `start`/`end` must match
    exactly; anything else is `422`. That refusal is the core invariant enforced
    at the boundary — a correction can change what a caption reads and can never
    move a cut. It is also what makes this cheap: the cut points are provably
    identical, so only stage 5 has to run again. No model call, no
    re-transcription.

    This is the tool for the errors `fixups` cannot reach. A global substitution
    fixes a term the decoder always mishears the same way; it is useless when the
    misheard word is common and correct elsewhere — `من` for `مين` cannot be
    replaced globally without wrecking every other `من` in the file. Corrections
    are keyed by position, so they touch that one word.

    Corrections are stored beside the transcript cache, never inside it:
    re-transcribing must not silently discard them, and the cache has to keep
    saying what Whisper actually produced. They carry the text they replaced, so
    if the transcript later moves underneath them the correction goes **stale**
    and is reported in `edits_stale` rather than landing on the wrong word.
    """
    job = require_job(store, job_id)
    reject_if_running(job)

    transcript = store.transcript_for(job)
    if transcript is None:
        raise NoTranscript("no transcript to correct yet")

    baseline, _blanked = baseline_words(transcript, job.options)
    submitted = words_from_dicts([w.model_dump() for w in body.words])
    work = job.work_dir(store.root)
    corrections = pipeline.edits.carry_by(
        pipeline.edits.diff(baseline, submitted),
        pipeline.edits.load(work, job_id))
    pipeline.edits.save(work, job_id, corrections)

    fields: dict = {"message": f"transcript corrected ({len(corrections)} word(s))"
                               " — POST /render to re-encode"}
    if job.state == JobState.done.value:
        # the rendered clips now caption text nobody will see again. Saying
        # `done` while that is true would be a lie the client cannot detect.
        fields["state"] = JobState.planned.value
    store.update(job_id, **fields)

    # Build the response from the baseline already in hand rather than re-reading
    # and re-parsing the cache. `baseline` carries the job's fixups; layering the
    # corrections we just stored on top of it produces exactly the words a render
    # would use. On a 3-hour transcript the second parse was ~16ms and a 1.6 MB
    # file read, for a result we could already derive.
    words, applied, stale = pipeline.edits.apply(baseline, corrections)
    return _payload(transcript, words, applied, len(stale), corrections)


@router.get(
    "/plan",
    response_model=list[ClipModel],
    operation_id="getPlan",
    summary="The current plan",
    response_description="Clips in output order, boundaries already snapped.",
    responses=merge(NOT_FOUND, {404: {"description": "the job has no plan yet"}}, NOT_CLIPS),
)
def get_plan(job_id: str, store: JobStore = Depends(get_store)) -> list[ClipModel]:
    """What stage 3 picked, after stage 4 snapped it.

    Available from `state: planned` onwards. Durations here can exceed `max_len`
    by a couple of seconds — snapping moves boundaries outward to the nearest
    word edge, and that is the intended behaviour, not drift.

    A promo job has no clip plan: `409`, and its plan is at `/promo`.
    """
    job = require_clips(store, job_id)
    if not job.clips:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no plan yet")
    return clip_models(job.clips, job.options)


@router.put(
    "/plan",
    response_model=list[ClipModel],
    operation_id="replacePlan",
    summary="Replace the plan with a hand-edited one",
    response_description="The stored plan — re-snapped, so the boundaries you get "
                         "back will differ slightly from the ones you sent.",
    responses=merge(NOT_FOUND, RUNNING, NO_TRANSCRIPT, NOT_CLIPS),
)
def put_plan(job_id: str, body: PlanUpdate,
             store: JobStore = Depends(get_store)) -> list[ClipModel]:
    """Replace the plan wholesale, then `POST /render`.

    **Leave `snap` on.** With it true (the default) your edited boundaries are
    moved back onto real Whisper word times. Hand-typed seconds are semantic
    guesses exactly like the model's, and skipping the snap is how clips end up
    opening mid-syllable. Turn it off only when you are deliberately setting
    acoustic cut points yourself.

    There is no partial update — send the clips you want, in the order you want
    them numbered. The job moves back to `planned`, so a previously-rendered job
    can be re-cut without re-transcribing.

    Refused with `409` on a promo job, whose plan is at `/promo`.
    """
    job = require_clips(store, job_id)
    reject_if_running(job)

    clips = clips_from_dicts([c.model_dump() for c in body.clips])
    if body.snap:
        transcript = store.transcript_for(job)
        if transcript is None:
            raise NoTranscript("cannot snap: no transcript for this job yet")
        # The tail comes from the transcript's own provenance, exactly as it did
        # on the first pass — see `cuts.tail_for`. Re-snapping with a different
        # tail than the run that produced the plan would move every boundary a
        # little on each edit, which is the drift that `snap`'s idempotence
        # exists to prevent, reintroduced through the back door.
        tail = pipeline.tail_for(transcript.timing_source)
        clips = [pipeline.snap(c, transcript.words, tail=tail) for c in clips]

    updated = store.update(job_id, clips=clips_to_dicts(clips),
                           state=JobState.planned.value, error=None,
                           message="plan replaced — POST /render to encode")
    # Re-labelled against the job's range, not echoed back: a caller who typed
    # a 20s clip should see it come back marked `short` rather than unmarked.
    return clip_models(updated.clips, updated.options)


@router.post(
    "/render",
    response_model=JobResponse,
    status_code=status.HTTP_202_ACCEPTED,
    operation_id="renderPlan",
    summary="Encode the current plan",
    response_description="The job, in state `queued`. Poll `GET /jobs/{job_id}`.",
    responses=merge(NOT_FOUND, RUNNING, NO_PLAN, KIND_LOCKED, OUTPUT_BUSY),
)
def render_job(job_id: str,
               options: RenderOptions | None = Body(
                   None,
                   description="the job's options to change for this render, and "
                               "only those: a field left out keeps the job's own "
                               "value, and one this API does not have is a 422. "
                               "Only the stage-5 fields take effect here "
                               "(reframe, codec, preset, resolution, ten_bit, "
                               "crf, font, captions, per_line, finish, template, "
                               "channel_handle, music) — the transcript "
                               "and the plan already exist.",
               ),
               store: JobStore = Depends(get_store)) -> JobResponse:
    """Stage 5 alone, over whatever plan the job currently holds.

    No model call and no re-transcription, which is what makes iterating on
    framing, font or codec cheap: `PUT` a plan, render, look at it, render again
    at a different `crf` or a faster `preset`.

    **Re-rendering deletes the previous clips first.** Download anything you want
    to keep before calling this again. Returns 409 during a publication upload.

    **Send only what you want to change.** Each field in the body replaces the job's
    own, and one you leave out stays as it is, so no body (or `{}`) renders the job
    again unchanged. `null` clears a field that can be empty. The result is checked
    as a whole before anything is deleted: a `422` leaves the job and its clips
    untouched.

    The exception to "no model call" is `finish: "template"`: the first such
    render of a job runs the automatic spelling pass, and asks for big lines for
    each clip whose `emphasis` is still `null`. Neither can move a cut, and
    neither failing fails the render.

    **A promo** is drawn whole or the job fails, with the reason in `error`: a piece
    that is not placed, nothing on the end card to search for, or no motion service.
    The earlier `promo.mp4` stays until nothing can refuse the new one. `kind` can only
    be the job's own: another one is a `422`.
    """
    job = require_job(store, job_id)
    reject_if_running(job)
    if not (job.clips or job.promo):
        raise EmptyPlan("job has no plan to render")
    merged = None
    if options is not None and (sent := options.model_dump(exclude_unset=True)):
        if "kind" in sent and sent["kind"] != job.options.get("kind", "clips"):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                                "kind: a job cannot change what it makes — leave it out")
        merged = {**job.options, **sent}
        try:
            JobOptions(**merged)
        except ValidationError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                                describe_errors(exc.errors())) from exc
    store.submit_render(job_id, merged)
    return to_response(store, require_job(store, job_id))
