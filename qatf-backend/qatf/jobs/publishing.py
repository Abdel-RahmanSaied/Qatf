"""Browser grants and upload receipts, independent of rendering and of HTTP."""

from __future__ import annotations

import hashlib
import json
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from ..core import db
from ..core.errors import PublishingConflict, PublishingFailed, UploadUnconfirmed
from ..core.types import ChannelGrant, Publication, UploadResult
from .store import JobStore

SESSION_SECONDS = 180 * 86400
Upload = Callable[[ChannelGrant, Path, Publication], UploadResult]
ReadStatuses = Callable[[ChannelGrant, list[str]], dict[str, UploadResult]]
Schedule = Callable[[ChannelGrant, str, datetime | None, datetime | None], UploadResult]
_WHERE = "job_id=? AND render_id=? AND name=? AND platform=? AND channel_id=?"
_REMOTE = "platform='youtube' AND channel_id=? AND remote_id=?"
_REVIEW = "sync with YouTube or check the video in Studio"


def _digest(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


class Publishing:
    def __init__(self, store: JobStore):
        self.store = store
        self.path = store.db_path
        # Serialize remote snapshots with schedule changes. Uploads, reads and
        # local job operations never wait for Google while holding a DB lock.
        self._calendar_lock = threading.Lock()
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="publish")
        with db.transaction(self.path) as con:
            con.execute("DELETE FROM publishing_grants WHERE expires <= ?", (time.time(),))
            # A lost final HTTP response and an interrupted upload are
            # indistinguishable. Replaying either could create a duplicate.
            con.execute("UPDATE publications SET state='unknown', "
                        "error='server restarted. Check YouTube before retrying' "
                        "WHERE state='uploading'")
            con.execute("UPDATE publications SET state='review', error=? "
                        "WHERE state='updating'", (_REVIEW,))

    def save(self, grant: ChannelGrant) -> str:
        """The browser alone holds the key. A copy of the database cannot publish."""
        key = Fernet.generate_key()
        encrypted = Fernet(key).encrypt(json.dumps(asdict(grant)).encode())
        with db.transaction(self.path) as con:
            con.execute("INSERT INTO publishing_grants VALUES (?,?,?)",
                        (_digest(key.decode()), encrypted, int(time.time()) + SESSION_SECONDS))
        return key.decode()

    def grant(self, key: str) -> ChannelGrant | None:
        if not key:
            return None
        row = db.connect(self.path).execute(
            "SELECT encrypted FROM publishing_grants WHERE session_hash=? AND expires>?",
            (_digest(key), time.time())).fetchone()
        if not row:
            return None
        try:
            return ChannelGrant(**json.loads(Fernet(key.encode()).decrypt(row[0])))
        except (ValueError, InvalidToken, TypeError):
            return None

    def forget(self, key: str) -> ChannelGrant | None:
        with db.transaction(self.path) as con:
            grant = self.grant(key)
            if grant and con.execute(
                "SELECT 1 FROM publications WHERE platform=? AND channel_id=? "
                "AND state IN ('uploading','updating')", (grant.platform, grant.channel_id),
            ).fetchone():
                raise PublishingConflict("wait for publishing to finish")
            con.execute("DELETE FROM publishing_grants WHERE session_hash=?", (_digest(key),))
        return grant

    def calendar(self, grant: ChannelGrant) -> list[dict]:
        """Keep schedules from older renders visible for the linked channel."""
        rows = db.connect(self.path).execute(
            "SELECT job_id,name,title,platform,state,privacy,publish_at,calendar_at,"
            "remote_id,error FROM publications WHERE platform=? AND channel_id=? "
            "AND calendar_at IS NOT NULL ORDER BY calendar_at",
            (grant.platform, grant.channel_id))
        return [dict(row) for row in rows]

    def receipts(self, job_id: str, render_id: str, grant: ChannelGrant) -> list[dict]:
        rows = db.connect(self.path).execute(
            "SELECT name, platform, state, privacy, publish_at, remote_id, error "
            "FROM publications WHERE job_id=? AND render_id=? AND platform=? AND channel_id=?",
            (job_id, render_id, grant.platform, grant.channel_id))
        return [dict(row) for row in rows]

    def _channel(self, key: str, channel_id: str) -> ChannelGrant:
        grant = self.grant(key)
        if not grant or (grant.platform, grant.channel_id) != ("youtube", channel_id):
            raise PublishingConflict("channel changed. Reconnect before publishing")
        return grant

    def sync(self, key: str, channel_id: str, read: ReadStatuses) -> int:
        """Refresh only our own receipts. A missing video is not a cancellation."""
        with self._calendar_lock:
            grant = self._channel(key, channel_id)
            ids = [row[0] for row in db.connect(self.path).execute(
                "SELECT DISTINCT remote_id FROM publications WHERE platform='youtube' "
                "AND channel_id=? AND remote_id IS NOT NULL AND state IN ('uploaded','review')",
                (channel_id,))]
            results = read(grant, ids) if ids else {}
            with db.transaction(self.path) as con:
                self._channel(key, channel_id)
                for remote in ids:
                    result = results.get(remote)
                    if not result:
                        con.execute("UPDATE publications SET state='review',error=? WHERE "
                                    + _REMOTE, (_REVIEW, channel_id, remote))
                        continue
                    when = result.publish_at.isoformat() if result.publish_at else None
                    con.execute(
                        "UPDATE publications SET state='uploaded',error=NULL,privacy=?,"
                        "publish_at=?,calendar_at=coalesce(?,calendar_at) WHERE " + _REMOTE,
                        (result.privacy, when, when, channel_id, remote))
            return len(ids) - len(results)

    def change(self, key: str, channel_id: str, remote: str, expected: datetime | None,
               when: datetime | None, schedule: Schedule) -> None:
        with self._calendar_lock:
            with db.transaction(self.path) as con:
                grant = self._channel(key, channel_id)
                if not grant.can_manage:
                    raise PublishingConflict("reconnect YouTube to manage schedules")
                row = con.execute("SELECT publish_at FROM publications WHERE " + _REMOTE
                                  + " AND state='uploaded' AND privacy='private'",
                                  (channel_id, remote)).fetchone()
                if not row or (datetime.fromisoformat(row[0]) if row[0] else None) != expected:
                    raise PublishingConflict("sync with YouTube before editing this schedule")
                con.execute("UPDATE publications SET state='updating' WHERE " + _REMOTE,
                            (channel_id, remote))
            try:
                result = schedule(grant, remote, expected, when)
            except Exception:
                with db.transaction(self.path) as con:
                    con.execute("UPDATE publications SET state='review',error=? WHERE "
                                + _REMOTE, (_REVIEW, channel_id, remote))
                raise
            slot = result.publish_at.isoformat() if result.publish_at else None
            with db.transaction(self.path) as con:
                con.execute("UPDATE publications SET state='uploaded',error=NULL,"
                            "publish_at=?,calendar_at=coalesce(?,calendar_at) WHERE " + _REMOTE,
                            (slot, slot, channel_id, remote))

    def submit(self, job_id: str, render_id: str, files: list[tuple[Path, Publication]],
               key: str, channel_id: str, upload: Upload, retry_unknown: bool) -> None:
        """Reserve the whole selection before the first file can leave the server."""
        with self.store.output_access(job_id), db.transaction(self.path) as con:
            grant = self._channel(key, channel_id)
            job = self.store.get(job_id)
            if (not job or job.state != "done" or job.render_id != render_id
                    or any(file.name not in job.outputs for file, _ in files)):
                raise PublishingConflict("the render changed. Reload the video")
            pending = []
            for file, post in files:
                identity = (job_id, render_id, file.name, grant.platform, channel_id)
                old = con.execute("SELECT state FROM publications WHERE " + _WHERE,
                                  identity).fetchone()
                if old and old[0] != "failed" and not (old[0] == "unknown" and retry_unknown):
                    raise PublishingConflict("this output has already been submitted")
                slot = post.publish_at.isoformat() if post.publish_at else None
                con.execute(
                    "INSERT OR REPLACE INTO publications (job_id,render_id,name,platform,"
                    "channel_id,state,privacy,publish_at,calendar_at,title) "
                    "VALUES (?,?,?,?,?,'uploading',?,?,?,?)",
                    (*identity, post.privacy, slot, slot, post.title))
                pending.append((identity, file, post))
        for identity, file, post in pending:
            self.pool.submit(self._run, identity, upload, grant, file, post)

    def _run(self, identity, upload: Upload, grant: ChannelGrant, file: Path,
             post: Publication) -> None:
        remote_id = error = None
        privacy, when = post.privacy, post.publish_at
        try:
            result = upload(grant, file, post)
            remote_id = result.remote_id
            privacy, when = result.privacy, result.publish_at
            state = "uploaded"
            if privacy != post.privacy or when != post.publish_at:
                state = "review"
                error = "YouTube did not confirm the requested visibility or schedule"
        except UploadUnconfirmed as exc:
            state, error = "unknown", str(exc)
        except PublishingFailed as exc:
            state, error = "failed", str(exc)
        except Exception:
            state, error = "unknown", "upload not confirmed. Check YouTube before retrying"
        slot = when.isoformat() if when else None
        with db.transaction(self.path) as con:
            con.execute(
                "UPDATE publications SET state=?,remote_id=?,error=?,privacy=?,publish_at=?,"
                "calendar_at=coalesce(?,calendar_at) "
                "WHERE " + _WHERE,
                (state, remote_id, error, privacy, slot, slot, *identity))
