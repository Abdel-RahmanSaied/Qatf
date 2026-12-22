"""Job state and record.

`JobState` lives here rather than in `api.schemas` because the job lifecycle is a
domain concept, not a wire format — `jobs` must never import from `api`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path

from ..core.constants import PROMO_OUTPUT


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class JobState(str, Enum):
    queued = "queued"
    #: stage 0 — downloading a URL source. Its own state rather than folded into
    #: `extracting` because it is the one stage whose duration depends on someone
    #: else's network, and a client watching a job sit still deserves to know
    #: whether it is waiting on YouTube or on ffmpeg.
    fetching = "fetching"
    extracting = "extracting"
    transcribing = "transcribing"
    selecting = "selecting"
    planned = "planned"          # plan ready, awaiting review or render
    rendering = "rendering"
    done = "done"
    failed = "failed"
    cancelled = "cancelled"


#: states in which a worker holds the job. Nothing may mutate it here, and on
#: startup anything still in one of these is failed — no worker survived.
RUNNING_STATES = frozenset({
    JobState.queued, JobState.fetching, JobState.extracting, JobState.transcribing,
    JobState.selecting, JobState.rendering,
})

#: the same set as bare strings, for comparing against `Job.state`
RUNNING_STATE_VALUES = frozenset(s.value for s in RUNNING_STATES)


@dataclass
class Job:
    id: str
    video: str
    source: str                      # "upload" | "path" | "youtube"
    options: dict
    #: the URL a `source="youtube"` job was created from. Kept so the job record
    #: says where the media came from after stage 0 has replaced `video` with a
    #: local path — otherwise a finished job cannot answer "which video was
    #: this?" once the download is deleted. Empty for the other two sources.
    url: str = ""
    #: which `transcripts` row this job's transcript actually landed in.
    #:
    #: Recorded rather than re-derived, because there are now TWO key shapes —
    #: `words-<model>-<lang>-<seed>` for Whisper and `subs-<lang>-<track>` for a
    #: caption track — and which one a job used depends on a runtime decision
    #: (were captions available?) that no amount of reading `options` can
    #: reconstruct. A job that fell back from captions to Whisper would
    #: otherwise be looked up under the key it did not use, and
    #: `GET /transcript` would answer 409 on a job that plainly has one.
    #:
    #: Empty on records written before this field existed; `transcript_for`
    #: falls back to deriving the Whisper key, which is what those jobs used.
    transcript_key: str = ""
    has_srt: bool = False
    state: str = JobState.queued.value
    message: str = ""
    error: str | None = None
    language: str | None = None
    #: device transcription actually ran on, once stage 2 has resolved it
    device: str | None = None
    #: caption style actually used, which is not always the one requested — see
    #: `captions.resolve_style`. Recorded for the same reason `device` is: a
    #: silent fallback that reports success is indistinguishable from the
    #: feature working. Empty on records written before this field existed.
    caption_style_used: str = ""
    word_count: int = 0
    transcript_cached: bool = False
    clips: list[dict] = field(default_factory=list)
    #: a promo job's plan, in `promo_to_dict` form. None on a clips job, and on a
    #: promo job until stage 3 has answered.
    promo: dict | None = None
    outputs: list[str] = field(default_factory=list)
    # An empty id names the original files on jobs made before publishing.
    render_id: str = ""
    #: output name -> size in bytes, recorded once when the clip is written.
    #:
    #: Deriving this on read instead cost one stat() per clip per job per
    #: request, which is 75% of `GET /jobs` and scales with the job count on the
    #: endpoint clients poll. A rendered file does not change size afterwards,
    #: so the size belongs to the write, not the read.
    #:
    #: Absent on records written before this field existed; `api.deps` falls
    #: back to stat() for those rather than reporting a wrong number.
    output_sizes: dict[str, int] = field(default_factory=dict)
    #: stage 0 download progress, as `{"downloaded_bytes", "total_bytes",
    #: "file_index"}` — or None on a job that never fetched.
    #:
    #: None rather than a zeroed dict on purpose: "this job downloaded nothing"
    #: and "this job has downloaded 0 bytes so far" are different facts, and only
    #: a `source="youtube"` job can ever be in the second. A client that cannot
    #: tell them apart draws an empty progress bar on an upload.
    #:
    #: A plain dict for the same reason `clips` is: the record round-trips
    #: through `asdict`/`json.dumps`, and a nested dataclass buys nothing there.
    #: Absent on records written before this field existed, which read as None.
    fetch_progress: dict | None = None
    #: stage 5 encode progress, as `{"clip_index", "clip_count", "clip_seconds",
    #: "clip_duration", "done_seconds", "total_seconds"}` — or None on a job that
    #: never rendered. Seconds of OUTPUT encoded, as ffmpeg reports them, so a
    #: client can draw a real bar: the denominator is the plan's own durations.
    #: Kept after the render ends, like `fetch_progress`; a client shows it only
    #: while the job is `rendering`.
    render_progress: dict | None = None
    #: finish look actually produced, which is not always the one requested.
    #: Empty on records written before this field existed, and on a job that has
    #: not rendered.
    finish_used: str = ""
    #: why the clips are not exactly the finish that was asked for: a fallback
    #: for the whole job or for named clips, a size or bit depth the template does
    #: not render, big lines no model chose. Plain words, shown to users: never a
    #: path, caller text or a raw error. Empty otherwise.
    finish_note: str = ""
    #: what the automatic spelling pass did, as `{"fixed", "refused", "note"}` —
    #: or None when it never ran, which is not the same as "fixed nothing".
    spelling: dict | None = None
    #: the title YouTube gave the video. Display metadata and untrusted text:
    #: never a path, never a filename.
    source_title: str = ""
    created_at: str = field(default_factory=now)
    updated_at: str = field(default_factory=now)

    @property
    def running(self) -> bool:
        return self.state in RUNNING_STATE_VALUES

    @property
    def is_promo(self) -> bool:
        return self.options.get("kind") == "promo"

    def promo_on_disk(self, root: Path) -> dict:
        """The record's output fields for a promo job, read from its folder.

        The file is the truth: it is there exactly while it is whole and good (see
        `promo_render`), and a render can end, or the server stop, on either side of
        its deletion."""
        path = self.out_dir(root) / PROMO_OUTPUT
        if not path.is_file():
            return {"outputs": [], "output_sizes": {}, "finish_used": "", "finish_note": ""}
        return {"outputs": [path.name], "output_sizes": {path.name: path.stat().st_size},
                "finish_used": "promo"}

    # -- on-disk layout, all relative to the store root --------------------

    def dir(self, root: Path) -> Path:
        return root / self.id

    def work_dir(self, root: Path) -> Path:
        return self.dir(root) / ".work"

    def out_dir(self, root: Path) -> Path:
        return self.dir(root) / "clips"

    def source_dir(self, root: Path) -> Path:
        return self.dir(root) / "source"
