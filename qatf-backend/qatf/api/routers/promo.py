"""A promo job's plan, and the thumbnail its end card shows.

The same round trip as `/plan`, over a different shape: the pieces of one promo in
playing order, and the texts drawn around them.
"""

from __future__ import annotations

from dataclasses import replace

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile, status

from ... import pipeline
from ...core.constants import MAX_THUMBNAIL_BYTES
from ...core.errors import NoTranscript
from ...core.types import promo_from_dict, promo_to_dict
from ...jobs import JobState, JobStore
from ..deps import get_store, promo_model, reject_if_running, require_promo
from ..openapi import (
    BAD_THUMBNAIL,
    NO_FFMPEG,
    NO_THUMBNAIL,
    NO_TRANSCRIPT,
    NOT_A_PROMO,
    NOT_FOUND,
    PROMO_NOT_READY,
    RENDERING,
    RUNNING,
    THUMBNAIL_TOO_LARGE,
    merge,
)
from ..schemas import PromoPlanModel, PromoUpdate, ThumbnailModel

router = APIRouter(prefix="/jobs/{job_id}", tags=["promo"])


@router.get(
    "/promo",
    response_model=PromoPlanModel,
    operation_id="getPromo",
    summary="The promo's plan",
    response_description="The pieces in playing order, already cut on word edges, and "
                         "every text the promo draws.",
    responses=merge(NOT_FOUND, PROMO_NOT_READY, NOT_A_PROMO),
)
def get_promo(job_id: str, store: JobStore = Depends(get_store)) -> PromoPlanModel:
    """What the promo will be made of, once stage 3 has answered.

    The model quotes the lines it wants and those words are looked for in the
    transcript, so the times come from the audio and never from the model.

    **No piece is ever dropped.** One whose words were not found comes back without
    times and with `problem: "unmatched"`; one that repeats footage already played
    says `"overlap"`. The first stops a render until it is given times or removed.
    More pieces than `PUT` accepts can come back for the same reason: remove some
    before saving.

    A piece's `text` is read from the transcript as it stands now, corrections
    included, so it is what the captions will say.
    """
    job = require_promo(store, job_id)
    plan = promo_model(store, job)
    if plan is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no promo plan yet")
    return plan


@router.put(
    "/promo",
    response_model=PromoPlanModel,
    operation_id="replacePromo",
    summary="Replace the promo's plan with an edited one",
    response_description="The stored plan, cut on word edges again, so its times can "
                         "differ a little from the ones you sent.",
    responses=merge(NOT_FOUND, RUNNING, NOT_A_PROMO, NO_TRANSCRIPT),
)
def put_promo(job_id: str, body: PromoUpdate,
              store: JobStore = Depends(get_store)) -> PromoPlanModel:
    """Replace the plan wholesale, then `POST /render`.

    Send the whole plan as `GET` returned it, changed: reorder, remove or add
    pieces, retime one, move the beat, edit any text. To add a piece, only its
    `start` and `end` are needed. There is no partial update, so every text has to be
    there. `hook`, the accents and `length_label` may be empty and are then not drawn;
    `badge` and `cta` can be saved empty, but the render refuses a promo without them.

    **Leave `snap` on.** A typed time is a guess, and with `snap` each piece is cut
    on the words nearest to it. Saving the answer again moves nothing. With it off
    the times are kept exactly as sent.

    What the server works out (`text`, `problem`, `total_seconds`, `length`) may be
    sent back but is not read. `problem` is worked out afresh: a piece without both
    times is `"unmatched"`, and its quote is not looked for again.

    A plan with problems can be saved; it is the render that refuses it. The job
    goes back to `planned`. A `promo.mp4` already made stays listed until the next
    render replaces it, and shows the plan as it was.
    """
    job = require_promo(store, job_id)
    reject_if_running(job)

    plan = promo_from_dict(body.plan.model_dump())
    if body.snap:
        transcript = store.transcript_for(job)
        if transcript is None:
            raise NoTranscript("cannot snap: no transcript for this job yet")
        plan = pipeline.replan_promo(plan, transcript.words, transcript.timing_source)
    else:
        pieces = [replace(p, problem="unmatched" if None in (p.start, p.end) else None)
                  for p in plan.pieces]
        plan = replace(plan, pieces=pipeline.promo.flag_overlaps(pieces))

    updated = store.update(job_id, promo=promo_to_dict(plan),
                           state=JobState.planned.value, error=None,
                           message="promo plan replaced — POST /render to make it")
    return promo_model(store, updated)


# A plain `def`, so reading, decoding and encoding run on a worker thread and never
# hold up the event loop.
@router.put(
    "/thumbnail",
    response_model=ThumbnailModel,
    operation_id="putThumbnail",
    summary="Set the picture on the promo's end card",
    response_description="The size of the picture as it was stored.",
    responses=merge(NOT_FOUND, NOT_A_PROMO, RENDERING, THUMBNAIL_TOO_LARGE,
                    BAD_THUMBNAIL, NO_FFMPEG),
)
def put_thumbnail(job_id: str,
                  file: UploadFile = File(
                      ..., description="a PNG, JPEG or WebP picture, up to "
                                       f"{MAX_THUMBNAIL_BYTES // 1024 ** 2} MB"),
                  store: JobStore = Depends(get_store)) -> ThumbnailModel:
    """Store the episode's thumbnail, replacing any earlier one.

    The kind of picture is read from its bytes; the name and the declared type are
    ignored. It is decoded and written again as a JPEG of at most 1280x720, and
    **the bytes you sent are neither kept nor served**. If they cannot be used, the
    earlier thumbnail stays.

    Allowed as soon as the job exists, while it downloads, transcribes or plans; only
    `rendering` refuses it. On a job made from a link, a picture sent here wins over
    the one YouTube has.

    It is read when the promo is rendered. A promo already made keeps the picture it
    was made with, and the job's state does not change: `POST /render` to use the new
    one. Without a thumbnail the end card shows a frame of the first piece.
    """
    job = require_promo(store, job_id)
    if job.state == JobState.rendering.value:
        reject_if_running(job)
    # One byte past the limit is enough for `store` to refuse it.
    return ThumbnailModel(**pipeline.thumbnail.store_measured(
        file.file.read(MAX_THUMBNAIL_BYTES + 1), job.source_dir(store.root)))


@router.get(
    "/thumbnail",
    operation_id="getThumbnail",
    summary="The picture on the promo's end card",
    response_class=Response,
    response_description="The stored JPEG.",
    responses={
        200: {"content": {"image/jpeg": {}}, "description": "The stored JPEG."},
        **merge(NOT_FOUND, NO_THUMBNAIL, NOT_A_PROMO),
    },
)
def get_thumbnail(job_id: str, store: JobStore = Depends(get_store)) -> Response:
    """The thumbnail as qatf stored it, uploaded or taken from YouTube.

    Sent with `Cache-Control: no-store`, because a new upload is served at the same
    address. A page that already shows the old one still has to load it again, for
    example by adding a changing query to the address. `has_thumbnail` on the job
    says whether there is one.
    """
    job = require_promo(store, job_id)
    path = pipeline.thumbnail.path_for(job.source_dir(store.root))
    if path is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no thumbnail for this job")
    # Read whole: an upload can replace the file while a streamed answer is going out.
    return Response(path.read_bytes(), media_type="image/jpeg",
                    headers={"Cache-Control": "no-store"})
