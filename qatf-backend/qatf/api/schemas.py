"""Request/response models for the HTTP API.

These are the wire contract only. Pipeline types live in `qatf.core.types` and
are deliberately kept as plain dataclasses so the CLI has no pydantic dependency.

`JobState` is re-exported from `qatf.jobs.model` rather than defined here: the
job lifecycle is a domain concept and `jobs` must never import from `api`. It
serialises correctly in responses because it is already a `str` Enum.

Every model carries a worked example. Those examples are the OpenAPI schema —
Swagger UI prefills "Try it out" from them, and client generators emit them as
fixtures — so they must stay *runnable*, not illustrative. A field description
that reads like documentation is doing its job twice: once in `/docs`, once in
the generated client's docstring.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from ..core.constants import (
    CAPTION_MAX_WORDS,
    DEFAULT_CAPTION_STYLE,
    DEFAULT_FONT,
    DEFAULT_TRACK_TIER,
    EMPHASIS_MAX_PHRASES,
    EMPHASIS_PHRASE_MAX,
    HANDLE_PATTERN,
    LANGUAGE_TAG_PATTERN,
    PILL_FONT,
    PROMO_BADGE_MAX,
    PROMO_CTA_MAX,
    PROMO_HOOK_MAX,
    PROMO_PIECES,
    PROMO_QUOTE_MAX,
    PROMO_SECONDS,
    PROMO_SECONDS_RANGE,
    PROMO_SERIES_MAX,
    PROMO_TITLE_MAX,
    TITLE_ACCENT_MAX,
)
from ..jobs.model import RUNNING_STATE_VALUES, RUNNING_STATES, JobState

# encode holds no heavy imports, so naming these at module level costs nothing
# and keeps the wire defaults and the pipeline defaults provably identical.
from ..pipeline.encode import DEFAULT_CODEC, DEFAULT_PRESET, PRESETS

#: Upper bound on any timestamp a caller may send, in seconds — 24 hours. Not a
#: supported-length claim: it exists so `1e999` and other absurd values are
#: refused at the boundary instead of reaching ffmpeg as a duration.
MAX_SECONDS = 86_400.0

#: Upper bound on clips in a hand-edited plan. `JobOptions.clips` caps what the
#: model may be asked for at 50; without this, `PUT /plan` bypasses that cap
#: entirely and one request can queue thousands of ffmpeg encodes.
MAX_PLAN_CLIPS = 100

__all__ = [
    "JobState", "RUNNING_STATES", "RUNNING_STATE_VALUES", "MAX_SECONDS",
    "JobOptions", "JobCreate", "JobFromUrl", "ClipModel", "PlanUpdate", "WordModel",
    "TranscriptResponse", "TranscriptUpdate",
    "PieceModel", "PromoPlanModel", "PieceIn", "PromoPlanIn", "PromoUpdate",
    "ThumbnailModel",
    "ClipOutput", "JobResponse", "JobList", "SpellingReport",
    "ProviderInfo", "Health", "ErrorResponse",
]


class ErrorResponse(BaseModel):
    """Every failure on this API — domain error, validation error or 404 — comes
    back in this shape. `QatfError` subclasses carry their own status code and
    are mapped by a single exception handler, so routers never hand-build one."""

    model_config = ConfigDict(json_schema_extra={
        "examples": [{"detail": "path must be inside QATF_MEDIA_ROOT (/srv/media)"}],
    })

    detail: str = Field(..., description="human-readable cause")


class JobOptions(BaseModel):
    """Everything that controls a run. Every field has a working default, so
    `{"path": "talk.mov"}` is a complete request.

    Grouped by stage: selection (clips, min_len, max_len), transcription
    (whisper, device, language, denoise, hotwords, initial_prompt, fixups),
    captions (font, captions, per_line) and encode (reframe, codec, resolution,
    ten_bit, crf)."""

    model_config = ConfigDict(json_schema_extra={
        "examples": [{
            "clips": 8,
            "min_len": 28,
            "max_len": 52,
            "language": "ar",
            "denoise": True,
            "hotwords": "بايثون جافاسكريبت باك اند فرونت اند ريأكت",
            "font": "Traditional Arabic",
            "resolution": "1080p",
            "codec": "h265",
            "preset": "medium",
        }],
    })

    kind: Literal["clips", "promo"] = Field(
        "clips",
        description="what the job makes. `clips` is several standalone shorts. "
                    "`promo` is one vertical trailer of the whole video that sends "
                    "people to it on YouTube, as a single `promo.mp4`. A promo needs "
                    "the motion service and fails without it, and it ignores the "
                    "options that shape clips: `clips`, `min_len`, `max_len`, "
                    "`finish`, `template`, `music`, `font`, `captions`, "
                    "`per_line`, `caption_style` and `ten_bit`.",
    )
    promo_seconds: int = Field(
        PROMO_SECONDS, ge=PROMO_SECONDS_RANGE[0], le=PROMO_SECONDS_RANGE[1],
        description="seconds of speech to aim for in a promo, before its end card. "
                    "Read only when `kind` is `promo`.",
    )
    episode_title: Annotated[
        str, StringConstraints(strip_whitespace=True, max_length=PROMO_TITLE_MAX)
    ] | None = Field(
        None,
        description="the episode's title, on one line, as a promo's end card first "
                    "shows it. Unset means the title YouTube gives, on a job made from "
                    "a link. Read when the promo is planned; after that the title is "
                    "part of the plan.",
    )
    series: Annotated[
        str, StringConstraints(strip_whitespace=True, max_length=PROMO_SERIES_MAX)
    ] | None = Field(
        None,
        description="the show's name, on one line, above a promo's hook. Unset means "
                    "no such line.",
    )
    clips: int = Field(5, ge=1, le=50, description="how many clips to ask stage 3 for")
    min_len: int = Field(30, ge=1, le=600,
                         description="seconds; a shorter clip is kept and flagged")
    max_len: int = Field(
        75, ge=1, le=600,
        description="seconds. Set 52, not 60, if you are targeting YouTube "
                    "Shorts: stage 4 snaps cuts onto word boundaries AFTER the "
                    "model picks them and routinely adds a few seconds.",
    )
    reframe: Literal["crop", "blur", "track"] = Field(
        "crop",
        description="crop takes a centre slice and keeps ~3x the subject pixels; "
                    "blur letterboxes the whole frame over a blurred fill. Use "
                    "blur only when the framing genuinely needs the full width. "
                    "track is crop with a window that follows the speaker, and "
                    "needs OpenCV on the SERVER (`pip install -e \".[track]\"`) "
                    "— without it the job fails with 503 rather than quietly "
                    "rendering a static crop.",
    )
    track_tier: Literal["fast", "balanced", "best"] = Field(
        DEFAULT_TRACK_TIER,
        description="how hard `reframe: track` looks: face detection at 1fps, "
                    "3fps or 8fps. Ignored by the other two modes. Never "
                    "silently downgraded — a tier this host runs slowly runs "
                    "slowly and says so.",
    )
    codec: Literal["h264", "h265"] = Field(
        DEFAULT_CODEC,
        description="h265 (the default) is ~40% smaller at equal quality and the "
                    "better archival choice, but measured ~3x slower to encode "
                    "than h264 at the same preset — raise `preset` if that "
                    "matters. Some Instagram and TikTok upload paths still "
                    "prefer h264.",
    )
    preset: str = Field(
        DEFAULT_PRESET,
        description="encoder speed/quality trade, and THE lever on render time: "
                    "veryfast measured 1.6x faster than medium on h265. `medium` "
                    "is the default because a clip is rendered once and watched "
                    "many times; use a faster preset while iterating.",
        examples=["medium", "faster", "veryfast"],
    )
    resolution: str = Field(
        "1080p",
        description="source | 1080p | 1440p | 4k | WxH. 'source' keeps the "
                    "cropped region at native pixels (resolved per video).",
        examples=["1080p", "1440p", "4k", "source", "1080x1920"],
    )
    ten_bit: bool = Field(
        False, description="10-bit output; requires a 10-bit source.")
    crf: int = Field(20, ge=0, le=51, description="quality, lower is better")
    finish: Literal["captions", "template"] = Field(
        "captions",
        description="`captions` burns the caption style in and nothing else — "
                    "the product as it always was. `template` renders the "
                    "finished look (title card, big lines, handle) and needs "
                    "the motion service; when it is unavailable the job falls "
                    "back to captions and says so in `finish_note`. With "
                    "`captions: false` the finished look keeps its title card, "
                    "big lines, zooms and end card, and draws no word-by-word "
                    "captions.",
    )
    brand_color: str | None = Field(None, pattern=r"^#[0-9a-fA-F]{6}$")
    brand_font: Literal["Alexandria", "Tajawal"] = "Alexandria"
    brand_logo: str | None = Field(
        None, min_length=12288, max_length=12288, pattern=r"^[A-Za-z0-9+/]+$",
        description="Base64 of 48×48 uncompressed RGBA pixels, no URL or path.")
    template: Literal["saffron", "pulse", "cinema"] = Field(
        "saffron", description="Visual style for Finished clips. Saffron uses rounded "
                               "cards, Pulse uses punchy cuts and kinetic type, and "
                               "Cinema uses slow moves and gold accents. Ignored for "
                               "captions-only clips and promos.")
    channel_handle: str | None = Field(
        None, pattern=HANDLE_PATTERN, max_length=31,
        description="the channel's handle as shown on the clip, an at-sign "
                    "then up to 30 letters, digits, dots, dashes or "
                    "underscores. Read when `finish` is `template`, and on a "
                    "promo.",
        examples=["@qatf.team"],
    )
    music: bool = Field(
        True, description="mix the template's music bed under the speech. "
                          "Ignored unless `finish` is `template`.")
    whisper: str = Field(
        "large-v3",
        description="faster-whisper model size, from the published set. 'small' "
                    "is far quicker if the quality bar allows. Restricted to an "
                    "allowlist over HTTP: `WhisperModel` treats an unrecognised "
                    "name as a HuggingFace repo or a local path, so a free string "
                    "here would let a caller choose what code the server loads.",
        examples=["large-v3", "medium", "small"],
    )
    device: Literal["auto", "cuda", "cpu"] = Field(
        "auto",
        description="auto tries the GPU and falls back to CPU; an explicit "
                    "device is honoured and will not fall back",
    )
    language: str | None = Field(
        None,
        description="e.g. ar, en. omit to autodetect",
        examples=["ar"],
        # a language tag, not free text: this value is part of the transcript
        # cache FILENAME, and "../../x" there escapes the work directory. It
        # also reaches yt-dlp as a regex — see the constant. Stated here for the
        # generated client; ENFORCED in pipeline/fetch.py, which is the layer
        # that owns the risk and the one the CLI also goes through.
        pattern=LANGUAGE_TAG_PATTERN,
        max_length=32,
    )
    denoise: bool = Field(
        False,
        description="speech-band filter + FFT denoise before transcribing. "
                    "Measured 15 to 11 errors on field audio, and faster. "
                    "Produces a separate cached wav, so toggling is safe.",
    )
    fixups: dict[str, str] | None = Field(
        None,
        description="word substitutions applied to caption text after "
                    "transcription, as {wrong: right}. Timestamps are never "
                    "touched, so cuts are unaffected. Applied on read, so this "
                    "can change between renders without re-transcribing.",
        examples=[{"بايسون": "بايثون"}],
    )
    hotwords: str | None = Field(
        None, max_length=4000,
        description="space-separated terms to bias transcription toward, spelled "
                    "the way you want them back. Applies to the whole file — the "
                    "main quality lever on dialect and technical loanwords. Part "
                    "of the transcript cache key.",
    )
    initial_prompt: str | None = Field(
        None, max_length=4000,
        description="free-text prompt seeding ONLY the first ~30s. Prefer "
                    "hotwords. Part of the transcript cache key.",
    )
    font: str | None = Field(
        None,
        description="caption face. Unset means the caption style's own face: "
                    f"{PILL_FONT} for `youtube`, {DEFAULT_FONT} for `pop`. A "
                    "named face must be installed on the RENDERING host, which "
                    "under the API is the server and not the caller's machine. "
                    "libass falls back silently, so a missing Arabic face ships "
                    "as tofu.",
        examples=[None, "Tajawal", "Noto Sans Arabic", "Noto Kufi Arabic"],
    )
    captions: bool = Field(
        True, description="burn captions into the video. On a `finish: template` "
                          "job, false removes the word-by-word captions only: "
                          "the title, the big lines and the end card stay.")
    per_line: int = Field(CAPTION_MAX_WORDS, ge=1, le=8,
                          description="max words per caption line")
    caption_style: Literal["box", "pill", "marker", "youtube", "pop"] = Field(
        DEFAULT_CAPTION_STYLE,
        description="how captions are drawn. Every style but `pop` places each "
                    "word itself and marks the one being spoken, on Arabic as "
                    "well as Latin: `box` (the default) puts the line on a dark "
                    "see-through box with the spoken word in yellow; `pill` "
                    "puts the spoken word in a saffron capsule; `marker` in a "
                    "yellow highlighter box; `youtube` is the earlier pill look "
                    "with no stroke, placed low. `pop` is the original style: "
                    "one caption line at a time, with per-word colouring on "
                    "Latin only. The word-placed styles need shaped word "
                    "measurement on the RENDERING host; where that is "
                    "unavailable the job falls back to `pop`, logs why, and "
                    "reports the style it actually used — check "
                    "`caption_pill_ready` on /healthz before submitting.",
    )
    transcript_source: Literal["auto", "captions", "whisper"] = Field(
        "auto",
        description="where stage 2's words come from. `auto` (the default) uses "
                    "the video's caption track when the source is a URL and the "
                    "track carries per-word timings, and transcribes otherwise. "
                    "`captions` asks for the track and still falls back to "
                    "Whisper if it is unusable — falling back here is a fall UP "
                    "in quality, so it is logged rather than failed. `whisper` "
                    "never reads captions. **A caption track gives one instant "
                    "per token and no word ENDS**, so `timing_source` on the "
                    "transcript comes back `captions` and stage 4 stops "
                    "extending cuts past a bound — see GET /jobs/{id}/transcript.",
    )
    auto_render: bool = Field(
        True,
        description="false stops at state=planned so the plan can be edited "
                    "via PUT /jobs/{id}/plan before rendering, or PUT "
                    "/jobs/{id}/promo on a promo job. A promo job stops "
                    "there unless this is sent as true.",
    )

    @field_validator("episode_title", "series")
    @classmethod
    def _one_line(cls, value: str | None) -> str | None:
        if value and value.splitlines() != [value]:
            raise ValueError("must be a single line")
        return value

    @model_validator(mode="after")
    def _promo_is_reviewed(self) -> JobOptions:
        # The review is part of the feature, so only an explicit true skips it.
        if self.kind == "promo" and "auto_render" not in self.model_fields_set:
            self.auto_render = False
        return self

    @model_validator(mode="after")
    def _lengths_ordered(self) -> JobOptions:
        if self.min_len > self.max_len:
            raise ValueError("min_len must be <= max_len")
        return self

    @model_validator(mode="after")
    def _known_names(self) -> JobOptions:
        # reject a bad resolution at the API boundary rather than three minutes
        # into a job, when the worker finally reaches stage 5
        from ..pipeline.encode import parse_resolution
        parse_resolution(self.resolution)
        # allowlist, not a spelling check — see MODEL_SIZES
        from ..pipeline.asr import MODEL_SIZES
        # Neither message quotes the rejected value back. The 422 handler in
        # `api/__init__.py` strips FastAPI's `input` field, but that only covers
        # errors FastAPI composes: a value formatted into a validator's own
        # message sails straight through it as part of the reason. Live testing
        # found all three of these reflecting caller content while the suite
        # reported the rule as held, because the existing check only exercised
        # the FastAPI-generated path.
        if self.whisper not in MODEL_SIZES:
            raise ValueError(
                f"unknown whisper model. Use one of: "
                f"{', '.join(sorted(MODEL_SIZES))}")
        if self.preset not in PRESETS:
            raise ValueError(
                f"unknown preset. Use one of: {', '.join(PRESETS)}")
        return self


class OptionsIn(JobOptions):
    """The same options, as a caller sends them: a field this API does not have is
    refused, because dropping it renders something other than what was asked for.

    Only requests are this strict. A stored job's options are read through
    `JobOptions`, which must keep accepting a record a newer server wrote."""

    model_config = ConfigDict(extra="forbid")


class RenderOptions(OptionsIn):
    """The options to change for this render. A field you leave out keeps the job's
    own value, whatever default is shown for it here."""

    model_config = ConfigDict(json_schema_extra={
        "examples": [{"finish": "template", "channel_handle": "@qatf.team"}],
    })

    @model_validator(mode="after")
    def _lengths_ordered(self) -> RenderOptions:
        # A partial body has only one of the two, and the other is the job's, not
        # the default. The route judges the merged set by `JobOptions`.
        return self

    @model_validator(mode="after")
    def _promo_is_reviewed(self) -> RenderOptions:
        # Setting `auto_render` here would send a change the caller did not make.
        return self


class JobCreate(OptionsIn):
    """Job from a video already on the server's filesystem."""

    model_config = ConfigDict(json_schema_extra={
        "examples": [{
            "path": "talks/متسلمش دماغك.mov",
            "clips": 8,
            "min_len": 28,
            "max_len": 52,
            "language": "ar",
            "denoise": True,
            "font": "Traditional Arabic",
        }],
    })

    path: str = Field(
        ...,
        description="path to the source video. Relative paths resolve under "
                    "QATF_MEDIA_ROOT; absolute paths must still land inside it. "
                    "This is a security boundary — anything escaping it is a 403.",
        examples=["talks/keynote.mov"],
    )


class JobFromUrl(OptionsIn):
    """Job from a video the server downloads.

    Separate from `JobCreate` rather than making `path` optional: two required
    fields that are mutually exclusive is a contract every generated client has
    to special-case, and `POST /jobs/upload` already established one endpoint
    per source."""

    model_config = ConfigDict(json_schema_extra={
        "examples": [{
            "url": "https://youtu.be/j5HVqFaa2Ts",
            "clips": 8,
            "min_len": 28,
            "max_len": 52,
            "language": "ar",
            "transcript_source": "captions",
            "font": "Noto Naskh Arabic",
        }],
    })

    url: str = Field(
        ...,
        description="https URL of the video to fetch. **Only YouTube hosts are "
                    "accepted** — the fetcher backing this endpoint reads "
                    "`file://` and supports a thousand sites, so an open URL "
                    "field would be a local-file read and an outbound-request "
                    "primitive. Anything else is a 403, the same refusal a path "
                    "outside QATF_MEDIA_ROOT gets.",
        examples=["https://youtu.be/j5HVqFaa2Ts"],
        max_length=3072,
    )


class SuggestionModel(BaseModel):
    """One proposed correction. Nothing is applied until you `PUT` the
    transcript — this endpoint writes nothing."""

    model_config = ConfigDict(json_schema_extra={
        "examples": [{"index": 412, "was": "بايسون", "text": "بايثون",
                      "why": "near-miss of a listed term"}],
    })

    index: int = Field(..., ge=0, description="position in the word list")
    was: str = Field(..., description="the word as it stands, echoed by the "
                                      "model and verified against the "
                                      "transcript before the suggestion "
                                      "survives")
    text: str = Field(..., description="the replacement. Empty string means "
                                       "delete — the word is blanked, which "
                                       "keeps the word count and every timing "
                                       "intact")
    why: str = Field("", max_length=400)


class SuggestRequest(BaseModel):
    """Terms to match against. Sent in the body so you can add one for a single
    run without editing a file on the server."""

    terms: list[str] = Field(
        default_factory=list, max_length=2000,
        description="matched against the transcript. A replacement that is not "
                    "one of these — or the empty string — is refused by the "
                    "server, so this list bounds what the pass can do.")


class SuggestResponse(BaseModel):
    """What the model proposed and what the server refused."""

    suggestions: list[SuggestionModel]
    dropped: int = Field(
        0, description="how many the model proposed that the server refused: "
                       "a wrong index, a no-op, or a replacement outside the "
                       "term list. A large number here means the vocabulary is "
                       "wrong or the model is not up to this.")
    terms_used: int = Field(0, description="how many terms were matched against")
    model: str = Field("", description="which model produced them")


class SettingItem(BaseModel):
    """One editable server setting, and where its current value came from."""

    model_config = ConfigDict(json_schema_extra={
        "examples": [{"key": "llm_model", "value": "anthropic/claude-opus-5",
                      "source": "saved", "restart_required": False}],
    })

    key: str
    value: object | None = Field(
        None,
        description="the value in effect for the next job. Never a credential "
                    "— presets name an API key (`key_env`) and read it from the "
                    "environment; it is neither stored nor returned here.")
    source: Literal["saved", "env", "default"] = Field(
        ...,
        description="`saved` means it was set through this endpoint and "
                    "overrides the environment; `env` means it came from a "
                    "QATF_* variable; `default` means neither was set. This is "
                    "what makes 'reset to environment' meaningful — without it "
                    "a caller cannot tell a value they chose from one the "
                    "container handed them.")
    restart_required: bool = Field(
        False,
        description="true for `workers` only: it is stored, but the thread pool "
                    "is not resized while jobs are in flight, so it takes "
                    "effect on the next restart.")


class SettingsResponse(BaseModel):
    """Every editable setting. Read this to see what the next job will use."""

    items: list[SettingItem]


class ClipModel(BaseModel):
    """One planned clip. `start`/`end` are seconds into the SOURCE video.

    After stage 4 these sit exactly on Whisper word boundaries. If you edit them
    by hand, leave `snap` on in `PUT /plan` — a typed second is a semantic guess
    and skipping the snap is how clips open mid-syllable."""

    # allow_inf_nan=False is load-bearing: `1e999` parses as `inf`, which
    # satisfies `gt=0` and `end > start`, persists into the plan, and reaches
    # ffmpeg as `-t inf`. MAX_SECONDS bounds the rest — a plan is not the place
    # to request a 300-hour encode.
    model_config = ConfigDict(allow_inf_nan=False, json_schema_extra={
        "examples": [{
            "start": 184.32,
            "end": 233.86,
            "title": "PHP لسه عايشة",
            "hook": "كل سنة يقولوا ماتت، وكل سنة بتشغّل نص الويب",
            "why": "self-contained argument with a clean open and a punchline",
            "score": 0.85,
        }],
    })

    start: float = Field(..., ge=0, le=MAX_SECONDS,
                         description="seconds into the source video")
    end: float = Field(..., gt=0, le=MAX_SECONDS,
                       description="seconds into the source video")
    title: str = Field("clip", max_length=300,
                       description="used for the output filename (ASCII-slugified)")
    hook: str = Field("", max_length=2000,
                      description="the opening line the model thinks earns attention")
    why: str = Field("", max_length=2000,
                     description="the model's reason for picking this passage")
    score: float = Field(0.0, ge=0.0, le=1.0, description="the model's own confidence")
    out_of_range: Literal["short", "long"] | None = Field(
        None,
        description="set when this clip misses the job's min_len/max_len by "
                    "more than snapping can account for. It is still in the "
                    "plan and still gets rendered — the label is for you to "
                    "judge, not a refusal. Server-computed and read-only; a "
                    "value sent to PUT /plan is ignored and recalculated.")

    emphasis: list[str] | None = Field(
        None, max_length=EMPHASIS_MAX_PHRASES,
        description="up to two short phrases the finished template shows as a "
                    "big line. `null` means emphasis was never asked for this "
                    "clip; `[]` means it was asked and nothing was worth a "
                    "line. The two are kept apart on purpose. Text only: it "
                    "never moves a cut.")
    zoom: Literal["auto", "off", "soft", "bold"] = "auto"
    title_accent: str | None = Field(
        None, max_length=TITLE_ACCENT_MAX,
        description="the part of `title` the finished template draws in the "
                    "accent colour: whole words of it, with any punctuation "
                    "attached to them. Words that are not in the title "
                    "colour nothing.")

    @field_validator("title_accent")
    @classmethod
    def _accent(cls, value: str | None) -> str | None:
        # blank means no accent; downstream treats None as exactly that
        return value if value is not None and value.strip() else None

    @field_validator("emphasis")
    @classmethod
    def _phrases(cls, value: list[str] | None) -> list[str] | None:
        # No message quotes a phrase back: it is caller text.
        if value is None:
            return None
        cleaned = [p.strip() for p in value]
        if any(not 1 <= len(p) <= EMPHASIS_PHRASE_MAX for p in cleaned):
            raise ValueError("each emphasis phrase must be 1 to 120 characters")
        return cleaned

    @model_validator(mode="after")
    def _ordered(self) -> ClipModel:
        if self.end <= self.start:
            raise ValueError("end must be greater than start")
        return self


class EditRequest(BaseModel):
    clip: ClipModel
    instruction: str = Field("", max_length=1200)
    language: Literal["ar", "en"] = "ar"
    review: bool = False


class EditProposal(BaseModel):
    title: str
    title_accent: str | None
    emphasis: list[str]
    zoom: Literal["auto", "off", "soft", "bold"]
    note: str
    filtered: int


class PlanUpdate(BaseModel):
    """Replace a job's whole plan. There is no partial update — send the clips
    you want, in the order you want them numbered."""

    model_config = ConfigDict(json_schema_extra={
        "examples": [{
            "clips": [{"start": 184.0, "end": 233.0, "title": "PHP لسه عايشة", "score": 0.85}],
            "snap": True,
        }],
    })

    clips: list[ClipModel] = Field(
        ..., min_length=1, max_length=MAX_PLAN_CLIPS,
        description="the clips you want, in the order you want them numbered")
    snap: bool = Field(
        True,
        description="re-snap edited boundaries onto Whisper word times. Leave on "
                    "unless you are deliberately setting acoustic cut points by hand.",
    )


#: Written out because a type cannot be built from `select.PROMO_ROLES`; a check
#: compares the two.
PieceRole = Literal["hook", "turn", "problem", "cliffhanger", ""]

_PIECE_EXAMPLE = {
    "start": 55.02, "end": 57.31, "text": "تعال انا هعمله لك بألفين جنيه",
    "quote": "تعال انا هعمله لك بألفين جنيه", "role": "hook", "beat": False,
    "problem": None,
}
_PROMO_TEXTS_EXAMPLE = {
    "hook": "تطبيق بـ2000 جنيه؟", "hook_accent": "بـ2000 جنيه؟",
    "badge": "الحلقة كاملة على يوتيوب", "cta": "شوف الحلقة كاملة على يوتيوب",
    "cta_accent": "على يوتيوب", "episode_title": "ليه التطبيق وقع؟",
    "length_label": "9:03",
}


class PieceModel(BaseModel):
    """One piece of a promo. `start`/`end` are seconds into the SOURCE video.

    No limits: a plan the server holds is always shown, whatever is in it."""

    model_config = ConfigDict(json_schema_extra={"examples": [_PIECE_EXAMPLE]})

    start: float | None = Field(
        ..., description="null, like `end`, while the piece is not placed")
    end: float | None = Field(..., description="seconds into the source video")
    text: str = Field(
        ..., description="the words the piece shows, from the transcript as it stands "
                         "now, corrections included. Empty in `GET /jobs`, which reads "
                         "no transcripts")
    quote: str = Field(..., description="the line the model asked for")
    role: PieceRole = Field(
        ..., description="what the piece does in the story, for display only")
    beat: bool = Field(
        ..., description="the one piece that gets the boom, on its last word")
    problem: Literal["unmatched", "overlap"] | None = Field(
        ..., description="`unmatched`: it has no place in the video, and stops a render "
                         "until it is given times or removed. `overlap`: it repeats "
                         "footage of an earlier piece, which is allowed")


class PromoPlanModel(BaseModel):
    """A promo's plan: its pieces in playing order, and every text it draws."""

    model_config = ConfigDict(json_schema_extra={
        "examples": [{"pieces": [_PIECE_EXAMPLE], **_PROMO_TEXTS_EXAMPLE,
                      "total_seconds": 2.29, "length": "short"}],
    })

    pieces: list[PieceModel]
    hook: str = Field(..., description="the large line in the header")
    hook_accent: str = Field(
        ..., description="the part of `hook` in the accent colour. Words that are not "
                         "in it colour nothing")
    badge: str = Field(..., description="the header's red pill")
    cta: str = Field(..., description="the end card's line")
    cta_accent: str = Field(..., description="the part of `cta` in the accent colour")
    episode_title: str = Field(..., description="under the video on the end card")
    length_label: str = Field(
        ..., description="the episode's length on the end card, like `9:03` or "
                         "`1:02:03`, or empty for none")
    total_seconds: float = Field(
        ..., description="seconds of speech in the placed pieces, without the short "
                         "holds and the end card the render adds")
    length: Literal["short", "long"] | None = Field(
        ..., description="set when `total_seconds` misses the job's `promo_seconds` by "
                         "more than a small slack. A note, not a refusal")


class PieceIn(BaseModel):
    """A piece as a caller sends it. `text` and `problem` are accepted and not read:
    the server works them out."""

    model_config = ConfigDict(allow_inf_nan=False,
                              json_schema_extra={"examples": [_PIECE_EXAMPLE]})

    start: float | None = Field(
        ..., ge=0, le=MAX_SECONDS,
        description="seconds into the source video, or null to leave it unplaced")
    end: float | None = Field(..., ge=0, le=MAX_SECONDS,
                              description="seconds into the source video, or null")
    quote: str = Field("", max_length=PROMO_QUOTE_MAX,
                       description="the line the model asked for; kept, not looked for")
    role: PieceRole = Field("", description="for display only")
    beat: bool = Field(False, description="gets the boom. One piece at the most")

    @model_validator(mode="after")
    def _ordered(self) -> PieceIn:
        # Equal is allowed: a word can have no length, and a piece cut on one has to
        # be accepted back.
        if self.start is not None and self.end is not None and self.end < self.start:
            raise ValueError("end must not be before start")
        return self


class PromoPlanIn(BaseModel):
    """A promo's plan as a caller sends it. Every text is required, since leaving one
    out would blank it. `total_seconds` and `length` are accepted and not read."""

    model_config = ConfigDict(json_schema_extra={
        "examples": [{"pieces": [_PIECE_EXAMPLE], **_PROMO_TEXTS_EXAMPLE}],
    })

    pieces: list[PieceIn] = Field(
        ..., max_length=PROMO_PIECES[1] * 2, description="in playing order")
    hook: str = Field(..., max_length=PROMO_HOOK_MAX)
    hook_accent: str = Field(..., max_length=PROMO_HOOK_MAX)
    badge: str = Field(..., max_length=PROMO_BADGE_MAX)
    cta: str = Field(..., max_length=PROMO_CTA_MAX)
    cta_accent: str = Field(..., max_length=PROMO_CTA_MAX)
    episode_title: str = Field(..., max_length=PROMO_TITLE_MAX)
    length_label: str = Field(..., pattern=r"^(\d{1,2}(:\d{2}){1,2})?$",
                              description="like `9:03` or `1:02:03`, or empty")

    @model_validator(mode="after")
    def _one_beat(self) -> PromoPlanIn:
        if sum(p.beat for p in self.pieces) > 1:
            raise ValueError("only one piece can be the beat")
        return self


class PromoUpdate(BaseModel):
    """Replace a promo's whole plan. There is no partial update."""

    model_config = ConfigDict(json_schema_extra={
        "examples": [{"plan": {"pieces": [_PIECE_EXAMPLE], **_PROMO_TEXTS_EXAMPLE},
                      "snap": True}],
    })

    plan: PromoPlanIn
    snap: bool = Field(
        True, description="cut each piece on the words nearest to its times. Leave on "
                          "unless you are setting the cut points by hand.")


class ThumbnailModel(BaseModel):
    """The thumbnail as stored, which is not the file that was sent."""

    model_config = ConfigDict(json_schema_extra={
        "examples": [{"width": 1280, "height": 720, "size_bytes": 148_213}],
    })

    width: int
    height: int
    size_bytes: int


class WordModel(BaseModel):
    """One word with the timings stage 4 cuts on."""

    model_config = ConfigDict(allow_inf_nan=False, json_schema_extra={
        "examples": [{"text": "بايثون", "start": 184.32, "end": 184.71}],
    })

    text: str = Field(..., max_length=500)
    start: float = Field(..., ge=0, le=MAX_SECONDS,
                         description="seconds into the source video")
    end: float = Field(..., ge=0, le=MAX_SECONDS,
                       description="seconds into the source video")


class EditModel(BaseModel):
    """One per-word correction in effect, and who made it."""

    index: int = Field(..., ge=0, description="position in the word list")
    was: str = Field(..., description="the word the transcript had there")
    text: str = Field(..., description="what the caption reads instead")
    by: Literal["hand", "spelling"] = Field(
        ..., description="`hand` — a person made it and it always wins. "
                         "`spelling` — the automatic spelling pass; submitting "
                         "the raw word back undoes it and it stays undone.")


class TranscriptResponse(BaseModel):
    """The transcript as it will be captioned — fixups and per-word corrections
    already applied, so what you read here is what gets burned in.

    Word timings are the ONLY acoustic truth in the system; everything stage 4
    does is snap to these. They are reported, never accepted back."""

    model_config = ConfigDict(json_schema_extra={
        "examples": [{
            "language": "ar",
            "language_probability": 1.0,
            "word_count": 2841,
            "edits_applied": 3,
            "edits_stale": 0,
            "words": [{"text": "بايثون", "start": 184.32, "end": 184.71}],
        }],
    })

    language: str | None = None
    language_probability: float | None = Field(
        None, description="Whisper's confidence in the detected language, 0-1")
    timing_source: Literal["asr", "captions"] = Field(
        "asr",
        description="where the word timings came from, and it changes what they "
                    "MEAN. `asr` — Whisper measured both edges of every word "
                    "against the audio. `captions` — a caption track supplied "
                    "one instant per token and no ends at all, so each `end` is "
                    "the next token's start: an upper bound, not a measurement. "
                    "Stage 4 reads this and stops extending cuts past a bound, "
                    "so a caption-sourced clip closes exactly on a word onset.",
    )
    word_count: int
    edits_applied: int = Field(
        0, description="per-word corrections currently in effect")
    edits_stale: int = Field(
        0,
        description="corrections that no longer match the word at their index "
                    "and were therefore SKIPPED, not applied. Non-zero means the "
                    "transcript moved underneath them — usually a re-transcribe "
                    "at a different whisper size, or denoise toggled. Re-submit "
                    "the transcript to rebuild them.",
    )
    edits: list[EditModel] = Field(
        default_factory=list,
        description="the per-word corrections stored for this job, with who "
                    "made each one")
    words: list[WordModel]


class TranscriptUpdate(BaseModel):
    """Correct misheard words.

    Send the whole word list back with `text` changed where it is wrong. The
    submission is diffed against the transcript and stored as an overlay, so this
    is a wholesale replace: re-submitting the untouched transcript clears every
    correction.

    **Only `text` may differ.** The word count and every `start`/`end` must match
    exactly, and a submission that changes either is refused with `422` rather
    than accepted quietly. Timings come from the audio and are what every cut
    point is snapped to — a correction can change what a caption reads and can
    never move a cut. That is also what makes this safe to do after rendering:
    the cut points are provably identical, so only stage 5 has to run again.

    To split one word into two, put both words in that word's `text`. There is no
    honest timing to give a word Whisper never heard."""

    model_config = ConfigDict(json_schema_extra={
        "examples": [{
            "words": [
                {"text": "هو", "start": 204.11, "end": 204.29},
                {"text": "مين", "start": 204.29, "end": 204.58},
                {"text": "قال", "start": 204.58, "end": 204.91},
            ],
        }],
    })

    words: list[WordModel] = Field(
        ..., min_length=1, max_length=200_000,
        description="the complete word list, in order, with corrected text. The "
                    "cap is ~20 hours of speech and exists so an oversized body "
                    "is refused before it is materialised, not after.")


class ClipOutput(BaseModel):
    """A rendered file. `url` is relative to this API's root and needs no auth
    beyond whatever fronts the server."""

    model_config = ConfigDict(json_schema_extra={
        "examples": [{
            "name": "01-php-lsh-ayshh.mp4",
            "size_bytes": 18_432_119,
            "url": "/jobs/a1b2c3d4e5f6/clips/01-php-lsh-ayshh.mp4",
        }],
    })

    name: str
    size_bytes: int
    url: str = Field(..., description="GET this path to download the clip")


class RenderProgressModel(BaseModel):
    """How far stage 5 has got. Seconds of OUTPUT encoded, as ffmpeg reports
    them — so the denominator is the plan's own clip durations, not a guess."""

    model_config = ConfigDict(json_schema_extra={
        "examples": [{
            "clip_index": 3, "clip_count": 8,
            "clip_seconds": 21.4, "clip_duration": 37.31,
            "done_seconds": 128.6, "total_seconds": 281.25,
        }],
    })

    clip_index: int = Field(..., description="1-based clip being encoded now")
    clip_count: int = Field(..., description="clips in this render")
    clip_seconds: float = Field(..., description="seconds of the current clip encoded")
    clip_duration: float = Field(..., description="length of the current clip, seconds")
    done_seconds: float = Field(
        ..., description="seconds encoded across the whole render: every "
                         "finished clip plus the current one's progress")
    total_seconds: float = Field(..., description="total length of every clip, seconds")


class FetchProgressModel(BaseModel):
    """How far stage 0's download has got. Present only while, or after, a
    `source="youtube"` job fetches — null on an upload or a server path."""

    model_config = ConfigDict(json_schema_extra={
        "examples": [{
            "downloaded_bytes": 431_820_800,
            "total_bytes": 1_181_116_006,
            "file_index": 1,
        }],
    })

    downloaded_bytes: int = Field(
        ..., description="bytes of the CURRENT file, not of the fetch as a "
                         "whole — see file_index.")
    total_bytes: int | None = Field(
        None,
        description="size of the current file, or null when nothing knows it. "
                    "May be yt-dlp's ESTIMATE, which can be overshot: clamp a "
                    "bar at 100% and leave the byte counts alone, because the "
                    "bytes are measured and this number may not be.")
    file_index: int = Field(
        ..., description="1-based position in the sequence of files this fetch "
                         "downloads. A merged DASH fetch pulls the video and "
                         "audio streams SEPARATELY, so downloaded_bytes resets "
                         "to zero when this increments. Report the part rather "
                         "than smoothing the reset into a fake percentage.")


class SpellingReport(BaseModel):
    """What the automatic spelling pass did to a job's transcript."""

    model_config = ConfigDict(json_schema_extra={
        "examples": [{"fixed": 4, "refused": 1, "note": ""}],
    })

    fixed: int = Field(0, ge=0, description="corrections applied")
    refused: int = Field(0, ge=0, description="proposals the guard refused")
    note: str = Field("", description="why the pass did less than asked, if so")


class JobResponse(BaseModel):
    """The whole job. This is what you poll.

    `state` drives everything: `done` means `outputs` is final, `planned` means
    `clips` (or `promo`) is ready for review, `failed` means read `error`."""

    model_config = ConfigDict(json_schema_extra={
        "examples": [{
            "id": "a1b2c3d4e5f6",
            "state": "rendering",
            "message": "[5/5] rendered 3/8: 03-php-lsh-ayshh.mp4",
            "error": None,
            "video": "/srv/media/talks/keynote.mov",
            "source": "path",
            "created_at": "2026-08-06T09:14:02Z",
            "updated_at": "2026-08-06T09:31:44Z",
            "language": "ar",
            "device": "cuda",
            "word_count": 2841,
            "transcript_cached": False,
        }],
    })

    id: str
    state: JobState
    message: str = Field("", description="human-readable progress, e.g. '[2/5] transcribing'")
    error: str | None = Field(None, description="set only in state=failed")
    video: str
    source: Literal["upload", "path", "youtube"]
    url: str = Field(
        "", description="the URL a youtube-sourced job was created from. Kept "
                        "because stage 0 replaces `video` with a local path, so "
                        "this is the only record of where the media came from.")
    options: JobOptions
    created_at: str
    updated_at: str
    language: str | None = Field(None, description="detected, or whatever was forced")
    #: device stage 2 actually used — may differ from options.device under `auto`
    device: str | None = Field(
        None,
        description="the device stage 2 ACTUALLY used. Under `auto` this may be "
                    "cpu even though a GPU was requested — check it before "
                    "trusting a benchmark.",
    )
    #: caption style stage 5a actually used — may differ from
    #: options.caption_style when `youtube` falls back to `pop`
    caption_style_used: str = Field(
        "",
        description="the caption style ACTUALLY used. May differ from "
                    "options.caption_style: a word-placed style falls back to "
                    "`pop` when "
                    "shaped word measurement is unavailable on the rendering "
                    "host — check `caption_pill_ready` on /healthz before "
                    "trusting a request for one. Empty when captions were "
                    "not burned in at all (options.captions: false), when the "
                    "finished template drew every clip's captions itself, or on "
                    "a record written before this field existed.",
    )
    word_count: int = 0
    transcript_cached: bool = Field(
        False, description="true when stage 2 was skipped because a matching "
                           "transcript was already on disk")
    clips: list[ClipModel] = Field([], description="the plan; populated from state=planned")
    render_id: str = Field(description="Output generation to send back when publishing.")
    outputs: list[ClipOutput] = Field(
        [], description="rendered files; grows during state=rendering. On a promo job, "
                        "`promo.mp4` exactly while that file exists: the earlier one "
                        "stays listed until a new render replaces it")
    fetch_progress: FetchProgressModel | None = Field(
        None,
        description="stage 0 download progress, updated about once a second "
                    "during state=fetching. Null on a job that never fetched — "
                    "which is not the same as zero bytes, so do not render a "
                    "bar for it.")
    render_progress: RenderProgressModel | None = Field(
        None,
        description="stage 5 encode progress, updated about once a second "
                    "during state=rendering. Kept after the render ends, so "
                    "show it only while the job is rendering. Null on a job "
                    "that never rendered.")
    finish_used: str = Field(
        "", description="the finish look ACTUALLY rendered, which is not "
                        "always options.finish: a template job falls back to "
                        "`captions` when the motion service is unavailable. "
                        "`promo` on a promo job whose promo was made; it never "
                        "falls back, it fails. "
                        "Empty before a render and on older records.")
    finish_note: str = Field(
        "", description="why the clips are not exactly the finish that was "
                        "asked for: a fallback for the whole job or for the "
                        "clips it names, a resolution or bit depth the "
                        "template does not render, no big lines chosen, or a "
                        "big line left out of a clip. Read it with "
                        "`finish_used`: a note beside `template` describes "
                        "Finished clips. Beside `promo` it names an output size "
                        "or bit depth a promo cannot have. Empty when there is "
                        "nothing to say.")
    spelling: SpellingReport | None = Field(
        None, description="what the automatic spelling pass did. Null when it "
                          "never ran, which is not the same as fixing nothing.")
    source_title: str = Field(
        "", description="the title YouTube gave the video, for display only. "
                        "Empty on any other source. Untrusted text: show it, "
                        "never build a path from it.")
    promo: PromoPlanModel | None = Field(
        None, description="a promo job's plan, as `GET /jobs/{id}/promo` returns it. "
                          "Null on a clips job, and until stage 3 has answered.")
    has_srt: bool = Field(
        False, description="An SRT supplies the text. Whisper aligns it to the audio.")
    has_thumbnail: bool = Field(
        False, description="whether `GET /jobs/{id}/thumbnail` has a picture. Always "
                           "false on a clips job.")


class JobList(BaseModel):
    jobs: list[JobResponse]



class ProviderInfo(BaseModel):
    """One row of the stage-3 provider roster, as reported by /healthz."""

    model_config = ConfigDict(json_schema_extra={
        "examples": [{
            "key": "anthropic",
            "default_model": "claude-opus-5",
            "base_url": None,
            "key_env": "ANTHROPIC_API_KEY",
            "structured_output": "json_schema",
            "context_tokens": 1_000_000,
            "note": "",
        }],
    })

    key: str = Field(..., description="the value to put in QATF_LLM_PROVIDER")
    default_model: str
    base_url: str | None = None
    key_env: str | None = Field(None, description="env var holding this provider's credential")
    structured_output: Literal["json_schema", "json_object", "prompt_only"] = Field(
        ...,
        description="json_schema = constrained decoding, malformed output is "
                    "impossible. json_object = valid JSON, shape not guaranteed. "
                    "prompt_only = nothing but the prompt.",
    )
    context_tokens: int | None = None
    note: str = ""


class Health(BaseModel):
    """Everything worth knowing BEFORE submitting an hour of audio.

    `degraded` is not fatal — the server still accepts jobs — but a job that
    reaches stage 3 without a credential fails after transcription has already
    run, which is minutes wasted."""

    model_config = ConfigDict(json_schema_extra={
        "examples": [{
            "status": "ok",
            "version": "0.3.0",
            "model": "anthropic/claude-opus-5",
            "ffmpeg": True,
            "media_root": "/srv/media",
            "max_workers": 1,
            "llm_provider": "openrouter",
            "llm_ready": True,
            "llm_error": None,
            "providers": [],
            "cuda_devices": 1,
            "transcribe_device": "cuda",
            "encode_device": "gpu",
            "caption_pill_ready": True,
            "motion_ready": False,
        }],
    })

    status: Literal["ok", "degraded"] = Field(
        ..., description="degraded when ffmpeg is missing or stage 3 has no credential")
    version: str
    model: str = Field(..., description="the model stage 3 will actually call")
    ffmpeg: bool = Field(..., description="whether ffmpeg is genuinely on PATH")
    media_root: str = Field(..., description="the sandbox POST /jobs paths resolve inside")
    max_workers: int = Field(
        ..., description="concurrent jobs. Defaults to 1 because two large-v3 "
                         "loads fight over the same GPU.")
    #: active stage-3 provider, and whether its credential is actually present
    llm_provider: str
    llm_ready: bool = Field(..., description="whether the provider's credential is present")
    llm_error: str | None = None
    providers: list[ProviderInfo] = Field(
        [], description="the full roster, so a client can offer a provider picker")
    #: what stage 2 will pick under `device: auto`, and how many CUDA devices
    #: CTranslate2 can actually see. Worth knowing before submitting an hour of
    #: audio to a CPU.
    cuda_devices: int = Field(
        0, description="CUDA devices CTranslate2 can actually target — not what "
                       "nvidia-smi reports")
    transcribe_device: str = Field(
        "cpu", description="what stage 2 will pick under device=auto")
    encode_device: str = Field(
        "cpu", description="where clips are encoded: `gpu` (NVENC) or `cpu`. From "
                           "QATF_ENCODER; `auto` picks the GPU when a test encode "
                           "works here. A frame the GPU cannot take goes to the CPU")
    #: whether the `youtube` pill style can actually render on this host — see
    #: `captions.resolve_style`. False means uharfbuzz is missing or fontconfig
    #: cannot resolve the default font, and every job that asks for the pill
    #: style will silently degrade to `pop` until that changes.
    caption_pill_ready: bool = Field(
        True, description="whether the word-placed caption styles (every "
                          "style but 'pop') can render on this host, or every "
                          "job asking for one will fall back to 'pop'")
    #: the motion service answers its own /healthz. Optional: false never
    #: degrades `status`, because captions-only jobs do not need it.
    motion_ready: bool = Field(
        False, description="whether the motion service (QATF_MOTION_URL) is up "
                           "and ready to render Finished clips. False when no URL "
                           "is set. An optional service: a false value never makes "
                           "`status` degraded, it only means a job asking for the "
                           "finished look will fall back to captions only, and a "
                           "promo cannot be rendered")
