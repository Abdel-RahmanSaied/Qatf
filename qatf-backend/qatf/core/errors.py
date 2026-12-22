"""Domain errors.

Every failure this project raises on purpose is a `QatfError`. Anything else
escaping the pipeline is a bug, and the API surfaces it as a 500 rather than
pretending it was a client mistake.

`status_code` exists so `qatf.api` can map these without a chain of isinstance
checks. The pipeline itself never imports HTTP anything.
"""

from __future__ import annotations


class QatfError(Exception):
    """Base for deliberate failures."""

    status_code: int = 500


# -- environment -----------------------------------------------------------

class FFmpegNotFound(QatfError):
    """ffmpeg is not on PATH."""

    status_code = 503


class CommandFailed(QatfError):
    """A subprocess exited non-zero. Message carries the tail of its stderr."""


# -- stage 2 ---------------------------------------------------------------

class InvalidSrt(QatfError):
    """An uploaded subtitle track cannot be parsed or aligned to the audio."""

    status_code = 422


class NoSpeechFound(QatfError):
    """Whisper returned no words. Nothing to clip."""

    status_code = 422


class SeedTooLong(QatfError):
    """The vocabulary/prompt would leave Whisper no context to decode into."""

    status_code = 422


# -- stage 3 ---------------------------------------------------------------

class ModelResponseError(QatfError):
    """The model returned something that was not the requested JSON."""

    status_code = 502


class ProviderNotConfigured(QatfError):
    """Unknown provider key, or a hosted provider with no API key."""

    status_code = 503


class ThinkingRequired(QatfError):
    """`llm_thinking` is off, and the configured model cannot stop reasoning.

    OpenRouter answers that with a bare 400 that names neither the setting nor
    the fix, after stage 2 has already spent its minutes. The message this
    carries names both."""

    status_code = 502


class ModelRefused(QatfError):
    """The provider's safety classifiers declined the request.

    Distinct from a transport failure: the call succeeded, the model chose not
    to answer. Retrying the same prompt on the same provider will not help."""

    status_code = 502


class TranscriptTooLong(QatfError):
    """The transcript will not fit the provider's context window."""

    status_code = 413


# -- stage 0 (fetch) -------------------------------------------------------

class FetcherNotAvailable(QatfError):
    """A URL source was asked for and yt-dlp is not installed.

    Same shape and the same reasoning as `DetectorNotAvailable` and
    `TranscriberNotAvailable`: a missing optional dependency is a deployment
    fact the caller can act on, not a crash."""

    status_code = 503


class UnsupportedSourceUrl(QatfError):
    """A caller-supplied URL failed the scheme/host allowlist.

    A security boundary, and the URL twin of `SourceOutsideMediaRoot`. yt-dlp
    accepts `file://` and carries a thousand site extractors, so an unvalidated
    URL from a request body is simultaneously a local-file read and an
    outbound-request primitive. 403 rather than 422 for the same reason
    `SourceOutsideMediaRoot` is: this is a refusal, not a typo."""

    status_code = 403


class SourceNotFetchable(QatfError):
    """The URL passed the allowlist and the download still failed.

    Distinct from `UnsupportedSourceUrl` on purpose: one is us refusing, the
    other is the far end — private video, region block, removed, rate limit.
    502 because the failure is upstream, not in the request.

    It means ONLY the far end. A malformed request of our own construction must
    not arrive wearing this class — see `CaptionLanguageInvalid`."""

    status_code = 502


class CaptionLanguageInvalid(QatfError):
    """A caption language tag cannot be handed to yt-dlp as a regex.

    yt-dlp fullmatches every `subtitleslangs` entry — `re.compile(v).fullmatch`
    — so a tag carrying regex metacharacters is not a loose match but a crash,
    raised inside `extract_info` and therefore taking the VIDEO download with it,
    not merely the captions.

    422 rather than 500 because the reachable trigger is caller input: the API
    constrains `language` to a tag shape, but the CLI does not, so `--language
    '('` arrives here raw. Same reasoning as `asr.cache_path` slugifying
    `language` itself — the risk belongs to the code doing the work, and the
    schema is a second line rather than the line.

    Carries no value in its message, for the reason `api/__init__.py` documents:
    a rejected string echoed into an error body is reflected caller content."""

    status_code = 422


# -- stage 4b --------------------------------------------------------------

class TranscriberNotAvailable(QatfError):
    """faster-whisper is not installed, so stage 2 cannot run.

    The same shape as `DetectorNotAvailable`, and it exists for the same reason:
    an optional dependency that is missing is a deployment fact the caller can
    act on, not a crash. Without it the raw `ModuleNotFoundError` reached the
    job record verbatim — no status code, no install hint, and a bare
    ImportError escaping the pipeline is precisely what the QatfError hierarchy
    is for. Found by submitting a real job to a real server."""

    status_code = 503


class DetectorNotAvailable(QatfError):
    """`--reframe track` was asked for and no detector can run.

    Deliberately not a silent fall back to `crop`: asking for tracking and
    quietly getting a static centre crop is the same class of lie as asking for
    `--device cuda` and quietly getting CPU."""

    status_code = 503


# -- plan / render ---------------------------------------------------------

class ReframeNotConfigured(QatfError):
    """A reframe mode was asked for without the inputs that mode needs.

    A wiring bug, not a caller mistake — which is why it keeps the base 500 and
    why it is typed at all: a bare ValueError out of stage 5 arrives at the API
    as an untyped crash, and the whole point of this hierarchy is that a
    deliberate failure never does that."""


class EmptyPlan(QatfError):
    """Asked to render a job with no clips."""

    status_code = 409


class NoTranscript(QatfError):
    """Asked for something that needs a transcript before one exists."""

    status_code = 409


class TranscriptStructureChanged(QatfError):
    """A submitted transcript changed something other than word text.

    Word timings come from the audio and are what every cut point is snapped to.
    Corrections may change what a caption reads; they may never move a cut. This
    is the core invariant refusing at the boundary rather than downstream."""

    status_code = 422


# -- source resolution -----------------------------------------------------

class InvalidBaseURL(QatfError):
    """A `base_url` that is neither a known provider host nor a private address.

    The sibling of `UnsupportedSourceUrl`, and a boundary for the same reason.
    `base_url` decides who receives the transcript AND the `Authorization:
    Bearer` header, and the API has no authentication in front of it, so a
    freely editable one is a single-request credential-exfiltration path.

    403 rather than 422: this is a refusal, not a typo."""

    status_code = 403


class InvalidSetting(QatfError):
    """A settings key outside the editable allowlist.

    422 because it IS a malformed request — the caller named something that is
    not a setting they may change. The message names the allowed set and never
    the rejected key: a validator that formats caller input into its own message
    defeats the 422 handler that strips it."""

    status_code = 422


class SourceNotFound(QatfError):
    status_code = 404


class SourceOutsideMediaRoot(QatfError):
    """A caller-supplied path escaped the media root. Security boundary."""

    status_code = 403


class UploadTooLarge(QatfError):
    status_code = 413


class UnsupportedSource(QatfError):
    status_code = 415


# -- finished clips (stage 5e) ---------------------------------------------

class MotionRootMismatch(QatfError):
    """A file a Finished render reads or writes is outside `QATF_MOTION_ROOT`.

    The motion service resolves every manifest path against its own root and
    refuses anything outside it, so a path there would only fail later, inside
    the service. The message names the setting, never the path: a path is
    caller content."""

    status_code = 422


class FinishOptionInvalid(QatfError):
    """A job option the motion service would refuse — a codec or preset it
    does not take. Named by setting, never by value, for the reason
    `CaptionLanguageInvalid` gives."""

    status_code = 422


class FrameRateUnsupported(CommandFailed):
    """The source runs faster than the finished template renders. Its own class
    so the job record can say that, rather than that a probe failed."""

    status_code = 422


class MotionNotAvailable(QatfError):
    """The motion service is not configured, not running, or refused the
    connection. A deployment fact, like `DetectorNotAvailable`: the caller can
    act on it, so it is a 503 and not a crash."""

    status_code = 503


class MotionFailed(QatfError):
    """The motion service answered and the render did not succeed: an `error`
    line, a 4xx or 5xx, a dropped connection, or a stream that ended without
    `done`. 502 because the failure is upstream. The message names a status
    and at most a field, never the manifest, a path, a title or the URL."""

    status_code = 502


class MotionStopped(QatfError):
    """The caller asked a render to stop and the client hung up on the service.

    The job's own `Cancelled` lives in `jobs/store.py`, which `pipeline/` may
    not import, so the pipeline has its own. Not a failure: the worker turns it
    into whatever the job's cancellation already does."""

    status_code = 409


# -- episode promo ---------------------------------------------------------

class PromoNotReady(QatfError):
    """A promo's plan cannot be rendered as it stands.

    The message is one of a fixed set of reasons, never caller text: the
    pieces and the end card's lines are both."""

    status_code = 409


class ThumbnailInvalid(QatfError):
    """An uploaded thumbnail is not a picture this server can read."""

    status_code = 415


class PublishingConflict(QatfError):
    """Stale render, changed channel or duplicate upload."""

    status_code = 409


class PublishingForbidden(QatfError):
    """The browser or OAuth request could not be verified."""

    status_code = 403


class PublishingUnavailable(QatfError):
    status_code = 503


class PublishingFailed(QatfError):
    """Only fixed, safe messages. Upstream bodies and URLs may contain secrets."""

    status_code = 502


class UploadUnconfirmed(PublishingFailed):
    """The final status is unknown. Never retry by creating a second video."""
