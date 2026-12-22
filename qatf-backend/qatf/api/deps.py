"""Shared dependencies and response mapping for the routers.

No pipeline logic. Anything here is either plumbing or a security boundary.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from fastapi import HTTPException, Request, status
from pydantic import ValidationError

from ..core.config import Settings
from ..core.constants import PROMO_SECONDS
from ..core.errors import SourceNotFound, SourceOutsideMediaRoot
from ..core.types import clips_from_dicts, promo_from_dict
from ..jobs import RUNNING_STATES, Job, JobState, JobStore
from ..jobs.worker import caption_words
from ..pipeline import classify_duration, promo, thumbnail
from ..pipeline.select import PROMO_ROLES
from .schemas import (
    ClipModel,
    ClipOutput,
    FetchProgressModel,
    JobOptions,
    JobResponse,
    PieceModel,
    PromoPlanModel,
    RenderProgressModel,
    SpellingReport,
)


def spelling_report(raw) -> SpellingReport | None:
    """A stored record that does not fit reads as absent rather than 500ing
    every poll of the job."""
    if not raw or not isinstance(raw, dict):
        return None
    try:
        return SpellingReport(**raw)
    except (ValidationError, TypeError):
        return None


def clip_models(clips: list[dict], options: dict) -> list[ClipModel]:
    """Wire clips, each labelled against the job's requested duration range.

    Derived on read, never stored. The label is a pure function of the clip and
    the job's `min_len`/`max_len`, so persisting it would create a second copy
    that a plan edit could leave stale — and a clip wrongly marked `short` is
    worse than no mark at all, because the operator would stop trusting the one
    that is right. Any `out_of_range` a caller submitted is discarded here for
    the same reason: the server owns this label.""" 
    lo = options.get("min_len", 0)
    hi = options.get("max_len", 10 ** 6)
    models = []
    for raw, clip in zip(clips, clips_from_dicts(clips), strict=True):
        body = {k: v for k, v in raw.items() if k != "out_of_range"}
        # `Clip` has already sanitised these two against a hand-damaged record
        body["emphasis"] = clip.emphasis
        body["title_accent"] = clip.title_accent
        body["zoom"] = clip.zoom
        label = classify_duration(clip, lo, hi) or None
        try:
            models.append(ClipModel(**body, out_of_range=label))
        except ValidationError:
            # Backstop: one clip's damaged text fields must not 500 every poll.
            body["emphasis"] = None
            body["title_accent"] = None
            models.append(ClipModel(**body, out_of_range=label))
    return models


def promo_model(store: JobStore, job: Job, *, texts: bool = True) -> PromoPlanModel | None:
    """The promo's plan on the wire, or None while there is none.

    `text`, `total_seconds` and `length` are worked out on read and never stored, for
    the reason `clip_models` gives. `texts=False` leaves `text` empty: it costs
    reading the job's whole transcript.

    Nothing here refuses a stored plan. The limits are for what a caller sends."""
    if job.promo is None:
        return None
    plan = promo_from_dict(job.promo)
    transcript = store.transcript_for(job) if texts and plan.pieces else None
    words = (caption_words(transcript, job.options, job.work_dir(store.root), job.id)[0]
             if transcript else [])
    pieces = [PieceModel(
        start=p.start, end=p.end, text=promo.piece_text(p, words), quote=p.quote,
        role=p.role if p.role in PROMO_ROLES else "", beat=p.beat,
        problem=p.problem if p.problem in ("unmatched", "overlap") else None,
    ) for p in plan.pieces]
    return PromoPlanModel(
        pieces=pieces, hook=plan.hook, hook_accent=plan.hook_accent, badge=plan.badge,
        cta=plan.cta, cta_accent=plan.cta_accent, episode_title=plan.episode_title,
        length_label=plan.length_label,
        total_seconds=promo.total_seconds(plan.pieces),
        length=promo.length_flag(plan.pieces,
                                 job.options.get("promo_seconds", PROMO_SECONDS)))


def get_store(request: Request) -> JobStore:
    return request.app.state.store


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def resolve_source(raw: str, settings: Settings) -> Path:
    """Resolve a caller-supplied path inside the media root.

    This is a security boundary, not a convenience. Without it a POST body
    naming ../../etc/passwd would have the server transcribe any file the
    process can read. Absolute paths must still land inside the root."""
    root = settings.media_root
    candidate = Path(raw)
    resolved = (candidate if candidate.is_absolute() else root / candidate).resolve()
    if not resolved.is_relative_to(root):
        raise SourceOutsideMediaRoot(f"path must be inside QATF_MEDIA_ROOT ({root})")
    if not resolved.is_file():
        raise SourceNotFound(f"no such file: {raw}")
    return resolved


def require_job(store: JobStore, job_id: str) -> Job:
    job = store.get(job_id)
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no such job: {job_id}")
    return job


def require_promo(store: JobStore, job_id: str) -> Job:
    job = require_job(store, job_id)
    if not job.is_promo:
        raise HTTPException(status.HTTP_409_CONFLICT, "this job makes clips, not a promo")
    return job


def require_clips(store: JobStore, job_id: str) -> Job:
    """A job that is not a promo. Its plan would read as empty here, and a clip plan
    saved on it would be stored and never rendered."""
    job = require_job(store, job_id)
    if job.is_promo:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"this job makes a promo — its plan is at /jobs/{job.id}/promo")
    return job


def reject_if_running(job: Job) -> None:
    if JobState(job.state) in RUNNING_STATES:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"job is {job.state} — cancel it first")


#: Options whose KEYS are the caller's own words, so a location stops at them.
_FREE_KEYS = ("fixups",)


def describe_errors(errors: Iterable[dict], prefix: tuple[str, ...] = ()) -> str:
    """A validation failure as one line: where it is and why, never what was sent.

    A location is normally a field of ours. Two kinds of it are the caller's own
    words: the name of a field this API does not have, and a key inside `fixups`.
    Both are left out."""
    lines: list[str] = []
    for err in errors:
        loc, msg = [str(part) for part in err["loc"]], err["msg"]
        if err["type"] == "extra_forbidden":
            loc = loc[:-1]
            msg = "unknown field: send only the fields this endpoint documents"
        for key in _FREE_KEYS:
            if key in loc:
                loc = loc[:loc.index(key) + 1]
        line = f"{'.'.join([*prefix, *loc]) or 'body'}: {msg}"
        if line not in lines:
            lines.append(line)
    return "; ".join(lines)


def safe_output_path(job: Job, root: Path, name: str) -> Path:
    """Resolve a download name inside the job's own output directory."""
    out_dir = job.out_dir(root).resolve()
    path = (out_dir / name).resolve()
    if not path.is_relative_to(out_dir) or not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no such clip: {name}")
    return path


def to_response(store: JobStore, job: Job, *, texts: bool = True) -> JobResponse:
    """Map a job record onto the wire. `texts` is `promo_model`'s.

    Sizes come from the record, not the filesystem. This used to stat() every
    output on every read, which measured 75% of `GET /jobs` and scaled with the
    job count on the endpoint clients poll. The worker records each size when it
    writes the clip; a rendered file never changes size afterwards.

    Records written before `output_sizes` existed fall back to a stat, so an old
    job reports the truth rather than zero."""
    sizes = job.output_sizes or {}
    out_dir = job.out_dir(store.root)
    outputs = []
    for name in job.outputs:
        size = sizes.get(name)
        if size is None:                      # legacy record, no stored size
            path = out_dir / name
            size = path.stat().st_size if path.exists() else 0
        outputs.append(ClipOutput(
            name=name,
            size_bytes=size,
            url=f"/jobs/{job.id}/clips/{name}",
        ))
    return JobResponse(
        id=job.id,
        state=JobState(job.state),
        message=job.message,
        error=job.error,
        video=job.video,
        source=job.source,
        url=job.url,
        options=JobOptions(**job.options),
        created_at=job.created_at,
        updated_at=job.updated_at,
        language=job.language,
        device=job.device,
        caption_style_used=job.caption_style_used,
        word_count=job.word_count,
        transcript_cached=job.transcript_cached,
        clips=clip_models(job.clips, job.options),
        outputs=outputs,
        render_id=job.render_id,
        fetch_progress=(FetchProgressModel(**job.fetch_progress)
                        if job.fetch_progress else None),
        render_progress=(RenderProgressModel(**job.render_progress)
                         if job.render_progress else None),
        finish_used=job.finish_used,
        finish_note=job.finish_note,
        spelling=spelling_report(job.spelling),
        source_title=job.source_title,
        has_srt=job.has_srt,
        promo=promo_model(store, job, texts=texts),
        # Only a promo can have one, so no other job costs a stat here.
        has_thumbnail=(job.is_promo
                       and thumbnail.path_for(job.source_dir(store.root)) is not None),
    )
