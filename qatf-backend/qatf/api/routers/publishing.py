"""Explicit publishing actions, separate from rendering and source downloads."""

from __future__ import annotations

import secrets
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictBool, model_validator

from ...core.errors import (
    PublishingConflict,
    PublishingForbidden,
    PublishingUnavailable,
    SourceNotFound,
)
from ...core.types import Publication
from ...jobs.publishing import SESSION_SECONDS, Publishing
from ...pipeline.youtube import YouTube
from ..deps import safe_output_path
from ..openapi import (
    NOT_FOUND,
    OUTPUT_BUSY,
    PUBLISH_CONFLICT,
    PUBLISH_DISABLED,
    PUBLISH_ORIGIN,
    PUBLISH_PROVIDER,
    merge,
)

_PREFIX = "/publishing"
_COOKIE_PATH = "/api" + _PREFIX
_GRANT = "qatf_youtube"
_FLOW = "qatf_youtube_flow"


class Channel(BaseModel):
    channel_id: str
    title: str
    can_manage: bool


class Connection(BaseModel):
    configured: bool
    redirect_uri: str
    channel: Channel | None


class Authorization(BaseModel):
    url: str


class Callback(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str = Field(min_length=1, max_length=4096)
    state: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")


class Disconnected(BaseModel):
    revoked: bool


class PublishRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    platform: Literal["youtube"]
    channel_id: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=255)
    render_id: str = Field(max_length=32)
    title: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=5000)
    privacy: Literal["private", "unlisted", "public"]
    publish_at: AwareDatetime | None = None
    made_for_kids: StrictBool
    contains_synthetic_media: StrictBool = False
    retry_unknown: StrictBool = False

    @model_validator(mode="after")
    def check_metadata(self) -> PublishRequest:
        if not self.title.strip() or any(c in self.title + self.description for c in "<>"):
            raise ValueError("enter a title and remove angle brackets from both fields")
        if len(self.description.encode()) > 5000:
            raise ValueError("description exceeds 5000 UTF-8 bytes")
        if self.publish_at is not None:
            if self.privacy != "private":
                raise ValueError("scheduled uploads must start private")
            self.publish_at = self.publish_at.astimezone(timezone.utc)
            if self.publish_at <= datetime.now(timezone.utc):
                raise ValueError("choose a future publication time")
        return self


class BatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    clips: list[PublishRequest] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def check_batch(self) -> BatchRequest:
        if (len({(c.channel_id, c.render_id) for c in self.clips}) != 1
                or any(c.publish_at is None or c.retry_unknown for c in self.clips)):
            raise ValueError("schedule one render on one channel without uncertain retries")
        if (len({c.name for c in self.clips}) != len(self.clips)
                or len({c.publish_at for c in self.clips}) != len(self.clips)):
            raise ValueError("choose distinct files and publication times")
        return self


class SyncRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    channel_id: str = Field(min_length=1, max_length=128)


class SyncResult(BaseModel):
    review: int


class ScheduleChange(SyncRequest):
    remote_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,128}$")
    expected_publish_at: AwareDatetime | None
    publish_at: AwareDatetime | None

    @model_validator(mode="after")
    def check_time(self) -> ScheduleChange:
        if self.publish_at == self.expected_publish_at:
            raise ValueError("choose a different publication time")
        if self.publish_at:
            self.publish_at = self.publish_at.astimezone(timezone.utc)
            if self.publish_at <= datetime.now(timezone.utc):
                raise ValueError("choose a future publication time")
        return self


class Receipt(BaseModel):
    platform: str
    name: str
    state: Literal["uploading", "updating", "uploaded", "review", "unknown", "failed"]
    privacy: str
    publish_at: datetime | None
    remote_id: str | None
    error: str | None


def _private(response: Response):
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(prefix=_PREFIX, tags=["publishing"], dependencies=[Depends(_private)])


def _service(request: Request) -> Publishing:
    return request.app.state.publishing


def _youtube(request: Request) -> YouTube:
    return request.app.state.youtube


def _write(request: Request, youtube: YouTube = Depends(_youtube)) -> YouTube:
    if request.headers.get("origin") != youtube.origin:
        raise PublishingForbidden("open the configured site to publish")
    if not youtube.configured:
        raise PublishingUnavailable("configure the YouTube OAuth client first")
    return youtube


def _session(request: Request) -> str:
    return request.cookies.get(_GRANT, "")


def _cookie(response: Response, youtube: YouTube, name: str, value: str, age: int):
    response.set_cookie(name, value, max_age=age, path=_COOKIE_PATH, httponly=True,
                        samesite="strict", secure=youtube.origin.startswith("https://"))


@router.get("/youtube", operation_id="youtubeConnection", summary="Check the linked channel")
def connection(request: Request, service: Publishing = Depends(_service),
               youtube: YouTube = Depends(_youtube)) -> Connection:
    """Show the registered redirect URI and the channel linked in this browser.
    Credentials are never part of this response. The default UI is on localhost:3000.
    """
    grant = service.grant(_session(request))
    return Connection(configured=youtube.configured, redirect_uri=youtube.redirect_uri,
                      channel=Channel(channel_id=grant.channel_id, title=grant.title,
                                      can_manage=grant.can_manage)
                      if grant else None)


@router.post("/youtube/connect", operation_id="connectYoutube", summary="Start Google consent",
             responses=merge(PUBLISH_ORIGIN, PUBLISH_DISABLED, PUBLISH_CONFLICT))
def connect(request: Request, response: Response, service: Publishing = Depends(_service),
            youtube: YouTube = Depends(_write)) -> Authorization:
    """Open the returned URL in this browser. Writes require the configured UI Origin.
    An HttpOnly cookie binds the state and PKCE verifier to this browser for ten minutes.
    Disconnect an existing channel before switching.
    """
    if service.grant(_session(request)):
        raise PublishingConflict("disconnect the current channel first")
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
    _cookie(response, youtube, _FLOW, state + "." + verifier, 600)
    return Authorization(url=youtube.authorize(state, verifier))


@router.post("/youtube/callback", operation_id="finishYoutube", summary="Link the channel",
             responses=merge(PUBLISH_ORIGIN, PUBLISH_DISABLED, PUBLISH_PROVIDER,
                             PUBLISH_CONFLICT))
def callback(body: Callback, request: Request, response: Response,
             service: Publishing = Depends(_service), youtube: YouTube = Depends(_write)
             ) -> Channel:
    """The UI posts Google's code and state here from /youtube/callback.
    The browser holds an HttpOnly key for its encrypted grant. No Google token
    reaches the UI. Reusing a code is refused by Google.
    """
    state, _, verifier = request.cookies.get(_FLOW, "").partition(".")
    if not verifier or not secrets.compare_digest(state.encode(), body.state.encode()):
        raise PublishingForbidden("expired or invalid authorization. Connect again")
    if service.grant(_session(request)):
        raise PublishingConflict("disconnect the current channel first")
    grant = youtube.connect(body.code, verifier)
    _cookie(response, youtube, _FLOW, "", 0)
    _cookie(response, youtube, _GRANT, service.save(grant), SESSION_SECONDS)
    return Channel(channel_id=grant.channel_id, title=grant.title, can_manage=grant.can_manage)


@router.delete("/youtube", operation_id="disconnectYoutube", summary="Disconnect YouTube",
               responses=merge(PUBLISH_ORIGIN, PUBLISH_DISABLED, OUTPUT_BUSY))
def disconnect(request: Request, response: Response, service: Publishing = Depends(_service),
               youtube: YouTube = Depends(_write)) -> Disconnected:
    """Remove local access and request Google revocation. If revoked is false,
    remove the permission in your Google account. Existing YouTube videos and
    schedules are unchanged. Wait for outstanding transfers first.
    """
    grant = service.forget(_session(request))
    _cookie(response, youtube, _GRANT, "", 0)
    _cookie(response, youtube, _FLOW, "", 0)
    return Disconnected(revoked=not grant or youtube.revoke(grant))


class CalendarEntry(Receipt):
    job_id: str
    title: str
    calendar_at: datetime


@router.get("/calendar", operation_id="publicationCalendar",
            summary="List scheduled uploads for the linked channel",
            responses=PUBLISH_DISABLED)
def calendar(request: Request, service: Publishing = Depends(_service)) -> list[CalendarEntry]:
    """Scheduling receipts across jobs including earlier renders, scoped to this session.
    Returns an empty list when disconnected. calendar_at retains the last slot
    after release or cancellation. Use POST /publishing/youtube/sync to refresh.
    """
    grant = service.grant(_session(request))
    return [CalendarEntry(**row) for row in service.calendar(grant)] if grant else []


@router.post("/youtube/sync", operation_id="syncYoutube", summary="Refresh YouTube receipts",
             responses=merge(PUBLISH_ORIGIN, PUBLISH_DISABLED, PUBLISH_PROVIDER,
                             PUBLISH_CONFLICT))
def sync(body: SyncRequest, request: Request, service: Publishing = Depends(_service),
         youtube: YouTube = Depends(_write)) -> SyncResult:
    """Refresh visibility and schedules of known uploads for this channel, across renders.
    Returns the count of unavailable videos that require review. Never uploads a file.
    """
    return SyncResult(review=service.sync(_session(request), body.channel_id, youtube.statuses))


@router.patch("/youtube/schedule", operation_id="changeYoutubeSchedule",
              summary="Set, move or cancel a private video's release", status_code=204,
              responses=merge(PUBLISH_ORIGIN, PUBLISH_DISABLED, PUBLISH_PROVIDER,
                              PUBLISH_CONFLICT))
def schedule(body: ScheduleChange, request: Request, service: Publishing = Depends(_service),
             youtube: YouTube = Depends(_write)) -> Response:
    """Send the receipt's expected_publish_at and a new future publish_at with UTC offset.
    Explicit null cancels a scheduled release and keeps the video private. Only confirmed
    private uploads on the linked channel qualify. Sync before retrying a failed change.
    """
    service.change(_session(request), body.channel_id, body.remote_id,
                   body.expected_publish_at, body.publish_at, youtube.schedule)
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.get("/jobs/{job_id}", operation_id="listPublications", summary="Read upload receipts",
            responses=NOT_FOUND)
def receipts(job_id: str, request: Request, service: Publishing = Depends(_service)
             ) -> list[Receipt]:
    """Poll while uploading. Only the linked channel's current render is shown.
    Receipts reflect the latest upload, schedule change or explicit YouTube sync.
    A disconnected browser sees an empty list.
    """
    job = service.store.get(job_id)
    if not job:
        raise SourceNotFound("no such job")
    grant = service.grant(_session(request))
    if not grant:
        return []
    return [Receipt(**row) for row in service.receipts(job_id, job.render_id, grant)]


@router.post("/jobs/{job_id}", operation_id="publishClip", summary="Upload or schedule an MP4",
             status_code=202, responses=merge(NOT_FOUND, PUBLISH_CONFLICT,
                                                PUBLISH_ORIGIN, PUBLISH_DISABLED))
def publish(job_id: str, body: PublishRequest, request: Request,
            service: Publishing = Depends(_service), youtube: YouTube = Depends(_write)
            ) -> Receipt:
    """Use a done job's render_id, output name and the linked channel_id.
    Upload immediately. For scheduled public release send private with a future
    publish_at including a UTC offset. YouTube handles release after accepting it.

    Poll GET on this path. A second upload of the same render to this channel
    conflicts unless it failed or you checked an unknown outcome and set retry_unknown.
    """
    return _submit(job_id, [body], request, service, youtube)[0]


@router.post("/jobs/{job_id}/schedule", operation_id="scheduleClips",
             summary="Queue a batch of scheduled YouTube uploads", status_code=202,
             responses=merge(NOT_FOUND, PUBLISH_CONFLICT, PUBLISH_ORIGIN, PUBLISH_DISABLED))
def batch(job_id: str, body: BatchRequest, request: Request,
          service: Publishing = Depends(_service), youtube: YouTube = Depends(_write)
          ) -> list[Receipt]:
    """Validate and reserve all selected clips from one render together. Each needs
    a distinct future release and its own metadata. Transfers then run independently.
    Poll the job's receipts for individual results. Uncertain retries must be reviewed
    and submitted separately.
    """
    return _submit(job_id, body.clips, request, service, youtube)


def _submit(job_id: str, clips: list[PublishRequest], request: Request,
            service: Publishing, youtube: YouTube) -> list[Receipt]:
    store = service.store
    job = store.get(job_id)
    files = []
    for body in clips:
        if not job or body.name not in job.outputs or not body.name.endswith(".mp4"):
            raise SourceNotFound("no such rendered clip")
        try:
            path = safe_output_path(job, store.root, body.name)
        except HTTPException as exc:
            raise SourceNotFound("no such rendered clip") from exc
        if (path != job.out_dir(store.root).absolute() / body.name
                or path.name != body.name or not path.is_relative_to(store.root.resolve())):
            raise SourceNotFound("no such rendered clip")
        files.append((path, Publication(body.title, body.description, body.privacy,
                                        body.publish_at, body.made_for_kids,
                                        body.contains_synthetic_media)))
    first = clips[0]
    service.submit(job_id, first.render_id, files, _session(request), first.channel_id,
                   youtube.upload, first.retry_unknown)
    return [Receipt(platform=c.platform, name=c.name, state="uploading", privacy=c.privacy,
                    publish_at=c.publish_at, remote_id=None, error=None) for c in clips]
