"""Pipeline data types.

Plain dataclasses on purpose: the CLI must not need pydantic. The pydantic
mirrors of these live in `qatf.schemas` and exist only to describe the HTTP wire
format.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from datetime import datetime

from .constants import EMPHASIS_MAX_PHRASES, EMPHASIS_PHRASE_MAX, TITLE_ACCENT_MAX


@dataclass(frozen=True)
class ChannelGrant:
    platform: str
    channel_id: str
    title: str
    refresh_token: str = field(repr=False)
    # Grants saved before schedule management can still upload and read.
    can_manage: bool = False


@dataclass(frozen=True)
class Publication:
    title: str
    description: str
    privacy: str
    publish_at: datetime | None
    made_for_kids: bool
    contains_synthetic_media: bool


@dataclass(frozen=True)
class UploadResult:
    remote_id: str
    privacy: str
    publish_at: datetime | None


@dataclass
class Word:
    """One word with acoustic boundaries from Whisper. These are the only
    timings in the system that are real — see the core invariant."""

    text: str
    start: float
    end: float


@dataclass
class Transcript:
    words: list[Word] = field(default_factory=list)
    language: str | None = None
    language_probability: float | None = None
    #: the device transcription actually ran on, which is not always the one
    #: requested — see `pipeline.asr.transcribe`'s auto-to-cpu fallback
    device: str | None = None
    compute_type: str | None = None
    #: where the WORD TIMINGS came from, which decides how stage 4 may use them.
    #:
    #: `"asr"` — Whisper measured both edges of every word against the audio.
    #: Both `start` and `end` are observations, and `SNAP_TAIL` may extend past
    #: an end because there is real silence there to extend into.
    #:
    #: `"captions"` — a caption track gave a START per token and no end at all
    #: (YouTube's `json3` carries `tOffsetMs` and nothing else). `end` is then
    #: the NEXT token's start: an upper bound on the true end, not a measurement
    #: of it. Adding `SNAP_TAIL` to an upper bound overshoots into the next
    #: word's first phoneme, which is the exact mid-syllable cut the core
    #: invariant exists to prevent — so `cuts.tail_for` returns 0.0 here.
    #:
    #: This field is why that distinction survives the cache, the job record and
    #: the hand-edit round trip. A transcript that forgot where its timings came
    #: from would be re-snapped with the wrong tail on the first `PUT /plan`.
    timing_source: str = "asr"
    #: The words were supplied by the editor. Whisper still measured their times.
    from_srt: bool = False

    def __len__(self) -> int:
        return len(self.words)

    def __bool__(self) -> bool:
        return bool(self.words)


@dataclass
class Detection:
    """One sampled observation from stage 4b — where a face was, and how much
    the audio says that face was the one talking.

    Coordinates are normalised to the source frame (0..1), never pixels: the
    cache then survives a resolution change, and the same detections drive a
    1080p render and a `source` render alike.

    `t` is absolute in the source video, because the cache is keyed to the video
    and has to stay valid when a plan edit moves every clip boundary."""

    t: float
    cx: float
    cy: float
    w: float
    h: float
    score: float = 0.0
    #: 0..1 from the active-speaker model. Always 0.0 on the `fast` tier, which
    #: runs no such model — `framing.subject` falls back to size there.
    speaking: float = 0.0


@dataclass
class Keyframe:
    """Where the crop window centre sits at time `t`.

    `t` is clip-relative, for the same reason ASS cue times are: `-ss` before
    `-i` is a fast seek and resets timestamps to 0. `cx` stays normalised to
    source width, so one track renders at any output resolution."""

    t: float
    cx: float


@dataclass
class Track:
    """A solved crop path for one clip — the output of stage 4c.

    Cached at `<work>/track-NN.json` and hand-editable, so a framing the solver
    got wrong is correctable without re-running the detector. `coverage` and
    `fallback` are how that review gets prioritised: a clip at 0.2 coverage is
    one to look at, and `fallback` means nothing was found at all and the render
    is a plain centre crop."""

    keyframes: list[Keyframe] = field(default_factory=list)
    detector: str = ""
    tier: str = ""
    #: fraction of sampled instants that produced a confident subject
    coverage: float = 0.0
    #: True when the whole clip fell back to centre — never an error, but worth
    #: surfacing rather than shipping fifty silently mis-framed clips
    fallback: bool = False

    def __bool__(self) -> bool:
        return bool(self.keyframes)


@dataclass
class Clip:
    """A proposed clip. `start`/`end` are semantic guesses until `snap` has run
    over them, whether they came from the model or from a human editing a plan."""

    start: float
    end: float
    title: str
    hook: str = ""
    why: str = ""
    score: float = 0.0
    #: Phrases the finished template shows as a big line. None means "never
    #: asked"; [] means "asked, and there was nothing worth a line" — the two
    #: must not be conflated, or a clip the model declined to emphasise is asked
    #: again on every render. Text only: it never moves a cut.
    emphasis: list[str] | None = None
    #: the word or phrase of `title` the template draws in the accent colour
    title_accent: str | None = None
    zoom: str = "auto"

    @property
    def duration(self) -> float:
        return self.end - self.start


def clips_to_dicts(clips: Iterable[Clip]) -> list[dict]:
    return [asdict(c) for c in clips]


def _emphasis_from(raw) -> list[str] | None:
    """None stays None and [] stays [] — see `Clip.emphasis`.

    A stored plan is not trusted to be well formed: anything but a list reads as
    None, non-string and blank items are dropped, and at most two survive."""
    if not isinstance(raw, list):
        return None
    kept = [p.strip() for p in raw if isinstance(p, str)]
    return [p for p in kept if 1 <= len(p) <= EMPHASIS_PHRASE_MAX][:EMPHASIS_MAX_PHRASES]


def _accent_from(raw) -> str | None:
    """A stored accent the wire model would refuse reads as None."""
    if not isinstance(raw, str) or not raw.strip() or len(raw) > TITLE_ACCENT_MAX:
        return None
    return raw


def clips_from_dicts(data: Iterable[dict]) -> list[Clip]:
    """Rebuild a plan from JSON — the hand-edit round trip."""
    return [
        Clip(
            start=float(item["start"]),
            end=float(item["end"]),
            title=str(item.get("title", "clip")),
            hook=str(item.get("hook", "")),
            why=str(item.get("why", "")),
            score=float(item.get("score", 0.0)),
            emphasis=_emphasis_from(item.get("emphasis")),
            title_accent=_accent_from(item.get("title_accent")),
            zoom=item["zoom"] if item.get("zoom") in ("off", "soft", "bold") else "auto",
        )
        for item in data
    ]


def words_to_dicts(words: Iterable[Word]) -> list[dict]:
    return [asdict(w) for w in words]


def words_from_dicts(data: Iterable[dict]) -> list[Word]:
    return [Word(text=d["text"], start=float(d["start"]), end=float(d["end"]))
            for d in data]


def detections_to_dicts(dets: Iterable[Detection]) -> list[dict]:
    return [asdict(d) for d in dets]


def detections_from_dicts(data: Iterable[dict]) -> list[Detection]:
    """Rebuild the face cache. Tolerant of a missing `speaking`, because a cache
    written on the `fast` tier has no active-speaker column at all."""
    return [
        Detection(
            t=float(d["t"]),
            cx=float(d["cx"]),
            cy=float(d["cy"]),
            w=float(d["w"]),
            h=float(d["h"]),
            score=float(d.get("score", 0.0)),
            speaking=float(d.get("speaking", 0.0)),
        )
        for d in data
    ]


def track_to_dict(track: Track) -> dict:
    return asdict(track)


def track_from_dict(data: dict) -> Track:
    """Rebuild a track — the hand-edit round trip for framing.

    Nothing is validated here. `framing.sanitise` owns that, and it owns it
    because the risk is a crop window off the edge of the frame, not a bad
    request: the CLI reading an edited file has to be held to the same rule as
    a PUT."""
    return Track(
        keyframes=[Keyframe(t=float(k["t"]), cx=float(k["cx"]))
                   for k in data.get("keyframes", [])],
        detector=str(data.get("detector", "")),
        tier=str(data.get("tier", "")),
        coverage=float(data.get("coverage", 0.0)),
        fallback=bool(data.get("fallback", False)),
    )


@dataclass
class DraftPiece:
    """One piece of a promo as the model proposed it: words to find, and roughly
    where. `at` only chooses between repeats of the quote; it is never a cut."""

    at: float
    quote: str
    role: str = ""
    beat: bool = False


@dataclass
class PromoDraft:
    """What stage 3 returns for a promo, before its quotes are matched."""

    pieces: list[DraftPiece]
    hook: str = ""
    hook_accent: str = ""


@dataclass
class Piece:
    """One stretch of the episode in a promo, in playing order.

    `start` and `end` are None while the piece is unplaced: its quote was not
    found, and it is kept so a person can see it and fix or delete it."""

    start: float | None
    end: float | None
    #: what the model quoted
    quote: str = ""
    role: str = ""
    #: the picture holds for a moment after this piece
    beat: bool = False
    #: None, "unmatched" or "overlap"
    problem: str | None = None


@dataclass
class PromoPlan:
    pieces: list[Piece]
    hook: str = ""
    hook_accent: str = ""
    badge: str = ""
    cta: str = ""
    cta_accent: str = ""
    episode_title: str = ""
    length_label: str = ""


def promo_to_dict(plan: PromoPlan) -> dict:
    return asdict(plan)


def _time_from(raw) -> float | None:
    return None if raw is None else float(raw)


def promo_from_dict(data: dict) -> PromoPlan:
    """Rebuild a promo plan from its stored JSON."""
    return PromoPlan(
        pieces=[
            Piece(
                start=_time_from(p.get("start")),
                end=_time_from(p.get("end")),
                quote=str(p.get("quote", "")),
                role=str(p.get("role", "")),
                beat=bool(p.get("beat", False)),
                problem=p.get("problem"),
            )
            for p in data.get("pieces", [])
        ],
        hook=str(data.get("hook", "")),
        hook_accent=str(data.get("hook_accent", "")),
        badge=str(data.get("badge", "")),
        cta=str(data.get("cta", "")),
        cta_accent=str(data.get("cta_accent", "")),
        episode_title=str(data.get("episode_title", "")),
        length_label=str(data.get("length_label", "")),
    )
