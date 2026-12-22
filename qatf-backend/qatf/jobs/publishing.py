"""Browser grants and upload receipts, independent of rendering and of HTTP."""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from ..core import db
from ..core.errors import PublishingConflict, PublishingFailed, UploadUnconfirmed
from ..core.types import ChannelGrant, Publication, UploadResult
from .store import JobStore

SESSION_SECONDS = 180 * 86400
Upload = Callable[[ChannelGrant, Path, Publication], UploadResult]
_WHERE = "job_id=? AND render_id=? AND name=? AND platform=? AND channel_id=?"


def _digest(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


class Publishing:
    def __init__(self, store: JobStore):
        self.store = store
        self.path = store.db_path
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="publish")
        with db.transaction(self.path) as con:
            con.execute("DELETE FROM publishing_grants WHERE expires <= ?", (time.time(),))
            # A lost final HTTP response and an interrupted upload are
            # indistinguishable. Replaying either could create a duplicate.
            con.execute("UPDATE publications SET state='unknown', "
                        "error='server restarted. Check YouTube before retrying' "
                        "WHERE state='uploading'")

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
                "AND state='uploading'", (grant.platform, grant.channel_id),
            ).fetchone():
                raise PublishingConflict("wait for the upload to finish")
            con.execute("DELETE FROM publishing_grants WHERE session_hash=?", (_digest(key),))
        return grant

    def calendar(self, grant: ChannelGrant) -> list[dict]:
        """Keep schedules from older renders visible for the linked channel."""
        rows = db.connect(self.path).execute(
            "SELECT job_id,name,platform,state,privacy,publish_at,remote_id,error "
            "FROM publications WHERE platform=? AND channel_id=? AND publish_at IS NOT NULL "
            "ORDER BY publish_at", (grant.platform, grant.channel_id))
        return [dict(row) for row in rows]

    def receipts(self, job_id: str, render_id: str, grant: ChannelGrant) -> list[dict]:
        rows = db.connect(self.path).execute(
            "SELECT name, platform, state, privacy, publish_at, remote_id, error "
            "FROM publications WHERE job_id=? AND render_id=? AND platform=? AND channel_id=?",
            (job_id, render_id, grant.platform, grant.channel_id))
        return [dict(row) for row in rows]

    def submit(self, job_id: str, render_id: str, file: Path, key: str, platform: str,
               channel_id: str, post: Publication, upload: Upload, retry_unknown: bool) -> None:
        identity = (job_id, render_id, file.name, platform, channel_id)
        with self.store.output_access(job_id), db.transaction(self.path) as con:
            grant = self.grant(key)
            if not grant or (grant.platform, grant.channel_id) != (platform, channel_id):
                raise PublishingConflict("channel changed. Reconnect before uploading")
            job = self.store.get(job_id)
            if (not job or job.state != "done" or job.render_id != render_id
                    or file.name not in job.outputs):
                raise PublishingConflict("the render changed. Reload the video")
            old = con.execute("SELECT state FROM publications WHERE " + _WHERE,
                              identity).fetchone()
            if old and old[0] != "failed" and not (old[0] == "unknown" and retry_unknown):
                raise PublishingConflict("this output has already been submitted")
            con.execute(
                "INSERT OR REPLACE INTO publications (job_id,render_id,name,platform,"
                "channel_id,state,privacy,publish_at) VALUES (?,?,?,?,?,'uploading',?,?)",
                (*identity, post.privacy,
                 post.publish_at.isoformat() if post.publish_at else None))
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
        with db.transaction(self.path) as con:
            con.execute(
                "UPDATE publications SET state=?,remote_id=?,error=?,privacy=?,publish_at=? "
                "WHERE " + _WHERE,
                (state, remote_id, error, privacy,
                 when.isoformat() if when else None, *identity))
