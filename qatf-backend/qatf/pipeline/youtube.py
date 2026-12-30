"""YouTube publishing only. Source downloads remain in fetch.py.

No redirects, credential-bearing URLs in logs or unbounded file reads. After a
lost PUT response only the same upload session may be retried.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import time
from datetime import datetime, timezone
from http.client import HTTPException, HTTPSConnection
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from ..core.config import Settings
from ..core.errors import (
    PublishingConflict,
    PublishingFailed,
    PublishingUnavailable,
    UploadUnconfirmed,
)
from ..core.types import ChannelGrant, Publication, UploadResult

_AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
_TOKEN = "https://oauth2.googleapis.com/token"
_CHANNEL = "https://youtube.googleapis.com/youtube/v3/channels?part=snippet&mine=true"
_UPLOAD = "https://youtube.googleapis.com/upload/youtube/v3/videos"
_VIDEOS = "https://youtube.googleapis.com/youtube/v3/videos"
# videos.update requires management access. This also covers insert and list.
_SCOPES = ("https://www.googleapis.com/auth/youtube.force-ssl",)
_SESSION_HOSTS = {"www.googleapis.com", "youtube.googleapis.com"}
_RETRY = {500, 502, 503, 504}
_RECONNECT = "reconnect YouTube in Settings and allow video management"
_STALE = "the schedule changed. Sync with YouTube before editing"
_UNCONFIRMED = "schedule not confirmed. Sync with YouTube or check Studio"
_RESET_IF_OMITTED = ("embeddable", "license", "publicStatsViewable")
_KEEP = (*_RESET_IF_OMITTED, "selfDeclaredMadeForKids", "containsSyntheticMedia")


def _request(method, url, headers, body=None):
    """http.client streams an open file in blocks and never follows redirects."""
    parts = urlsplit(url)
    connection = HTTPSConnection(parts.hostname, timeout=120 if method == "PUT" else 20)
    try:
        path = parts.path + ("?" + parts.query if parts.query else "")
        connection.request(method, path, body, headers)
        response = connection.getresponse()
        raw = response.read(1 << 20)
        try:
            data = json.loads(raw) if raw else {}
        except ValueError:
            data = {}
        return response.status, response.headers, data if isinstance(data, dict) else {}
    except (OSError, HTTPException):
        return 503, {}, {}
    finally:
        connection.close()


def _form(url: str, **params: str):
    return _request("POST", url, {"Content-Type": "application/x-www-form-urlencoded"},
                    urlencode(params).encode())


def _check(status: int, data: dict) -> None:
    if status in (200, 201):
        return
    error = data.get("error")
    if error == "invalid_grant" or status == 401:
        raise PublishingFailed(_RECONNECT)
    if status in (403, 429):
        raise PublishingFailed("check YouTube permissions, API enablement and upload quota")
    if status == 400:
        raise PublishingFailed("YouTube rejected the request. Check the details and try again")
    raise PublishingFailed("could not connect to YouTube")


class YouTube:
    def __init__(self, settings: Settings):
        self._id = settings.youtube_client_id
        self._secret = settings.youtube_client_secret
        self.origin = settings.public_origin
        self.redirect_uri = self.origin + "/youtube/callback"

    @property
    def configured(self) -> bool:
        parsed = urlsplit(self.origin)
        local = parsed.hostname in {"localhost", "127.0.0.1", "::1"}
        safe = parsed.scheme == "https" or (local and parsed.scheme == "http")
        return bool(self._id and self._secret and safe and parsed.hostname
                    and not (parsed.path or parsed.query or parsed.fragment or parsed.username))

    def authorize(self, state: str, verifier: str) -> str:
        if not self.configured:
            raise PublishingUnavailable("configure the YouTube OAuth client first")
        digest = hashlib.sha256(verifier.encode()).digest()
        return _AUTH + "?" + urlencode({
            "client_id": self._id, "redirect_uri": self.redirect_uri,
            "response_type": "code", "scope": " ".join(_SCOPES),
            "access_type": "offline", "prompt": "consent", "state": state,
            "code_challenge": base64.urlsafe_b64encode(digest).rstrip(b"="),
            "code_challenge_method": "S256",
        })

    def _token(self, **params: str) -> dict:
        status, _, data = _form(_TOKEN, client_id=self._id, client_secret=self._secret,
                                **params)
        _check(status, data)
        if not data.get("access_token"):
            raise PublishingFailed(_RECONNECT)
        return data

    def connect(self, code: str, verifier: str) -> ChannelGrant:
        token = self._token(grant_type="authorization_code", code=code,
                            code_verifier=verifier, redirect_uri=self.redirect_uri)
        if (not token.get("refresh_token")
                or not set(_SCOPES).issubset(token.get("scope", "").split())):
            raise PublishingFailed(_RECONNECT)
        channel = self._channel(token["access_token"])
        return ChannelGrant("youtube", channel["id"], channel["snippet"]["title"],
                            token["refresh_token"], can_manage=True)

    def revoke(self, grant: ChannelGrant) -> bool:
        status, _, _ = _form("https://oauth2.googleapis.com/revoke", token=grant.refresh_token)
        return status == 200

    @staticmethod
    def _channel(access: str) -> dict:
        status, _, data = _request("GET", _CHANNEL, {"Authorization": "Bearer " + access})
        _check(status, data)
        items = data.get("items", [])
        if len(items) != 1 or not items[0].get("id") or not items[0].get("snippet", {}).get(
                "title"):
            raise PublishingFailed("choose a Google account with one active YouTube channel")
        return items[0]

    def _auth(self, grant: ChannelGrant) -> dict[str, str]:
        token = self._token(grant_type="refresh_token", refresh_token=grant.refresh_token)
        access = token["access_token"]
        if self._channel(access)["id"] != grant.channel_id:
            raise PublishingFailed(_RECONNECT)
        return {"Authorization": "Bearer " + access}

    @staticmethod
    def _videos(auth: dict, channel_id: str, ids: list[str]) -> dict[str, dict]:
        query = urlencode({"part": "snippet,status", "id": ",".join(ids),
                           "fields": "items(id,etag,snippet(channelId),status)"})
        code, _, data = _request("GET", _VIDEOS + "?" + query, auth)
        _check(code, data)
        items = data.get("items")
        if not isinstance(items, list):
            raise PublishingFailed(_UNCONFIRMED)
        return {item["id"]: item for item in items
                if item.get("id") in ids
                and item.get("snippet", {}).get("channelId") == channel_id}

    def statuses(self, grant: ChannelGrant, ids: list[str]) -> dict[str, UploadResult]:
        auth = self._auth(grant)
        results = {}
        for start in range(0, len(ids), 50):
            videos = self._videos(auth, grant.channel_id, ids[start:start + 50])
            for remote, video in videos.items():
                result = _status(video)
                if result:
                    results[remote] = result
        return results

    def schedule(self, grant: ChannelGrant, remote: str, expected: datetime | None,
                 when: datetime | None) -> UploadResult:
        """Change only an owned, still-private video. Never send a past publishAt."""
        if not grant.can_manage:
            raise PublishingConflict(_RECONNECT)
        auth = self._auth(grant)
        video = self._videos(auth, grant.channel_id, [remote]).get(remote)
        current = _status(video) if video else None
        now = datetime.now(timezone.utc)
        if (not current or current.privacy != "private" or current.publish_at != expected
                or (expected and expected <= now)):
            raise PublishingConflict(_STALE)
        if when is not None and when <= now:
            raise PublishingConflict("choose a future publication time")
        # A status update replaces fields, including the licence and embed
        # settings. Never send read-only fields or touch the snippet.
        old = video["status"]
        if not video.get("etag") or any(k not in old for k in _RESET_IF_OMITTED):
            raise PublishingFailed(_UNCONFIRMED)
        status = {k: old[k] for k in _KEEP if k in old}
        status["privacyStatus"] = "private"
        if when is not None:
            status["publishAt"] = when.isoformat()
        etag = video["etag"].strip('"')
        code, _, data = _request(
            "PUT", _VIDEOS + "?part=status",
            {**auth, "Content-Type": "application/json", "If-Match": f'"{etag}"'},
            json.dumps({"id": remote, "status": status}).encode())
        if code == 412:
            raise PublishingConflict(_STALE)
        _check(code, data)
        # A 200 alone does not confirm a cancellation. Re-read even if the
        # update response omits the time or contains only a partial resource.
        latest = self._videos(auth, grant.channel_id, [remote]).get(remote)
        result = _status(latest) if latest else None
        if not result or result.privacy != "private" or result.publish_at != when:
            raise PublishingFailed(_UNCONFIRMED)
        return result

    def upload(self, grant: ChannelGrant, file: Path, post: Publication) -> UploadResult:
        auth = self._auth(grant)
        status = {"privacyStatus": post.privacy, "selfDeclaredMadeForKids": post.made_for_kids,
                  "containsSyntheticMedia": post.contains_synthetic_media}
        if post.publish_at:
            # A past publishAt would publish immediately. Queueing may take time.
            if post.privacy != "private" or post.publish_at <= datetime.now(timezone.utc):
                raise PublishingFailed("choose a future publication time")
            status["publishAt"] = post.publish_at.isoformat()
        body = {"snippet": {"title": post.title, "description": post.description},
                "status": status}
        size = file.stat().st_size
        code, headers, data = _request(
            "POST", _UPLOAD + "?uploadType=resumable&part=snippet,status",
            {**auth, "Content-Type": "application/json", "X-Upload-Content-Type": "video/mp4",
             "X-Upload-Content-Length": str(size)}, json.dumps(body).encode())
        _check(code, data)
        session = headers.get("Location", "")
        parts = urlsplit(session)
        if (parts.scheme != "https" or parts.netloc not in _SESSION_HOSTS
                or parts.path != "/upload/youtube/v3/videos" or parts.fragment):
            raise PublishingFailed("invalid YouTube upload session")
        with file.open("rb") as stream:
            return _transfer(session, auth, stream, size)


def _status(video: dict) -> UploadResult | None:
    status = video.get("status") or {}
    privacy = status.get("privacyStatus")
    if (privacy not in ("private", "public", "unlisted")
            or status.get("uploadStatus") in ("deleted", "failed", "rejected")):
        return None
    when = status.get("publishAt")
    if when is not None:
        try:
            when = datetime.fromisoformat(when.replace("Z", "+00:00"))
        except (AttributeError, ValueError):
            return None
        if when.tzinfo is None or privacy != "private":
            return None
        when = when.astimezone(timezone.utc)
    return UploadResult(video["id"], privacy, when)


def _transfer(session, auth, stream, size: int) -> UploadResult:
    offset = 0
    probe = False
    for attempt in range(6):
        if attempt:
            time.sleep(2 ** (attempt // 2))
        if probe:
            headers = {**auth, "Content-Length": "0", "Content-Range": f"bytes */{size}"}
            code, response, data = _request("PUT", session, headers, b"")
        else:
            stream.seek(offset)
            headers = {**auth, "Content-Length": str(size - offset),
                       "Content-Type": "video/mp4"}
            if offset:
                headers["Content-Range"] = f"bytes {offset}-{size - 1}/{size}"
            code, response, data = _request("PUT", session, headers, stream)
        if code in _RETRY:
            probe = True
            continue
        if code == 308:
            received = response.get("Range")
            match = re.fullmatch(r"bytes=0-(\d+)", received or "")
            if received and not match:
                break
            offset = int(match[1]) + 1 if match else 0
            if offset >= size:
                break
            probe = False
            continue
        if probe and code not in (200, 201):
            break
        _check(code, data)
        remote = data.get("id", "")
        if not re.fullmatch(r"[\w-]{1,128}", remote, re.ASCII):
            break
        status = data.get("status", {})
        when = status.get("publishAt")
        return UploadResult(remote, status.get("privacyStatus", "unknown"),
                            datetime.fromisoformat(when.replace("Z", "+00:00"))
                            if when else None)
    # It might have landed. The queue treats this differently from a refusal.
    raise UploadUnconfirmed("check YouTube before trying again")


