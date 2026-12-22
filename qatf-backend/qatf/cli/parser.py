"""The command-line surface. Nothing here executes anything."""

from __future__ import annotations

import argparse
import re
from collections.abc import Callable
from pathlib import Path

from ..core.constants import (
    CAPTION_MAX_WORDS,
    CAPTION_STYLES,
    DEFAULT_CAPTION_STYLE,
    DEFAULT_FONT,
    DEFAULT_TRACK_TIER,
    FINISH_STYLES,
    FINISH_TEMPLATES,
    HANDLE_PATTERN,
    PILL_FONT,
    PROMO_SECONDS,
    PROMO_SECONDS_RANGE,
    PROMO_SERIES_MAX,
    PROMO_TITLE_MAX,
    TRACK_TIERS,
)
from ..pipeline import DEVICES, REFRAME_MODES
from ..pipeline.encode import CODECS, DEFAULT_CODEC, DEFAULT_PRESET, PRESETS
from ..pipeline.promo import is_text


def handle(value: str) -> str:
    """`--channel-handle`: `@` plus 1 to 30 of `[A-Za-z0-9._-]`.

    `fullmatch`, because the pattern ends in `$`, which also matches before a
    trailing newline. `ArgumentTypeError` rather than `ValueError`: argparse
    quotes the rejected value in its message for the second and not the first,
    and the rule is what the caller needs, never the value."""
    if not re.fullmatch(HANDLE_PATTERN, value):
        raise argparse.ArgumentTypeError(
            "must be @ followed by 1 to 30 letters, digits, dots, dashes or "
            "underscores")
    return value


def promo_seconds(value: str) -> int:
    lo, hi = PROMO_SECONDS_RANGE
    try:
        seconds = int(value)
    except ValueError:
        seconds = lo - 1
    if not lo <= seconds <= hi:
        raise argparse.ArgumentTypeError(f"must be a whole number from {lo} to {hi}")
    return seconds


def one_line(limit: int) -> Callable[[str], str]:
    """A text of a promo, by the rule the API has: one line, at most `limit` long."""
    def check(value: str) -> str:
        value = value.strip()
        if len(value) > limit:
            raise argparse.ArgumentTypeError(f"must be at most {limit} characters")
        if value and value.splitlines() != [value]:
            raise argparse.ArgumentTypeError("must be one line")
        if not is_text(value):              # it goes into the plan file
            raise argparse.ArgumentTypeError("must be valid text")
        return value
    return check


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="qatf",
        description="qatf — harvest the parts of a long video worth watching.",
    )
    # str, NOT Path. `Path("https://youtu.be/x")` silently collapses the double
    # slash to `https:/youtu.be/x`, so converting back to a string hands the
    # fetcher a URL that no longer parses. `runner` decides which of the two
    # this is via `pipeline.is_url`.
    ap.add_argument("video", type=str,
                    help="path to a video file, or an https URL to fetch "
                         "(YouTube only — see --transcript-source)")
    ap.add_argument("-o", "--out", type=Path, default=Path("shorts"))
    ap.add_argument("--clips", type=int, default=5)
    ap.add_argument("--min-len", type=int, default=30)
    ap.add_argument("--max-len", type=int, default=75)
    ap.add_argument("--reframe", choices=list(REFRAME_MODES), default="crop",
                    help="crop fills the 9:16 frame from the centre; blur fits "
                         "the whole frame over a blurred fill; track follows the "
                         "subject. On a 16:9 source crop keeps ~3x the subject "
                         "pixels AND renders ~1.8x faster — blur is slower and "
                         "softer, so prefer crop unless the framing genuinely "
                         "needs the full width. track is crop with a moving "
                         "window and needs OpenCV: pip install -e \".[track]\"")
    ap.add_argument("--track-tier", choices=list(TRACK_TIERS),
                    default=DEFAULT_TRACK_TIER,
                    help="how hard --reframe track looks. fast is 1fps face "
                         "detection; balanced is 3fps; best is 8fps. Never "
                         "silently downgraded — asking for a tier this host "
                         "cannot run quickly runs it slowly and says so.")
    ap.add_argument("--crf", type=int, default=20,
                    help="quality, lower is better. 20 is a good default; on "
                         "h265 the same number is roughly one step better "
                         "quality at a smaller size.")
    ap.add_argument("--codec", choices=list(CODECS), default=DEFAULT_CODEC,
                    help="h265 (default) is ~40%% smaller at the same quality "
                         "and the better archival choice, but measured ~3x "
                         "slower to encode than h264 at the same preset. "
                         "YouTube accepts it; some upload paths on Instagram "
                         "and TikTok still prefer h264.")
    ap.add_argument("--preset", choices=list(PRESETS), default=DEFAULT_PRESET,
                    help="encoder speed/quality trade — THE lever on render "
                         "time. veryfast measured 1.6x faster than medium on "
                         "h265. medium is the default because a clip is "
                         "rendered once and watched many times; reach for a "
                         "faster preset while iterating on framing or captions.")
    ap.add_argument("--resolution", default="1080p",
                    help="source | 1080p | 1440p | 4k | WxH. 'source' keeps the "
                         "cropped region at native pixels with no scaling at "
                         "all — maximum fidelity, largest files. Platforms "
                         "deliver 1080p regardless.")
    ap.add_argument("--10bit", dest="ten_bit", action="store_true",
                    help="keep 10-bit precision (needs a 10-bit source such as "
                         "ProRes). Suppresses banding in skies and skin.")
    ap.add_argument("--transcript-source", choices=["auto", "captions", "whisper"],
                    default="auto",
                    help="where stage 2's words come from. auto uses the "
                         "caption track when the source is a URL and the track "
                         "has per-word timings, else transcribes. captions asks "
                         "for the track and still falls back to Whisper if it is "
                         "unusable. whisper never reads captions. NOTE a caption "
                         "track carries word STARTS and no ends, so cut points "
                         "close at the next word's onset rather than a measured "
                         "boundary.")
    ap.add_argument("--whisper", default="large-v3")
    ap.add_argument("--device", choices=list(DEVICES), default="auto",
                    help="auto tries the GPU and falls back to CPU; naming a "
                         "device explicitly is honoured and will not fall back")
    ap.add_argument("--language", default=None, help="e.g. ar, en. omit to autodetect")
    ap.add_argument("--vocab", default=None,
                    help="space-separated terms to bias transcription toward, "
                         "spelled the way you want them back. THE quality lever "
                         "on dialect and technical loanwords: measured 21 wrong "
                         "tokens to 7 on 12 minutes of Egyptian Arabic. Applies "
                         "to the whole file.")
    ap.add_argument("--vocab-file", type=Path, default=None,
                    help="read --vocab from a file, so a term list can be "
                         "versioned per channel or topic")
    ap.add_argument("--prompt", default=None,
                    help="free-text prompt seeding ONLY the first ~30s. Rarely "
                         "what you want — prefer --vocab, which holds for the "
                         "whole file. Measuring this on a short clip flatters it.")
    ap.add_argument("--prompt-file", type=Path, default=None,
                    help="read --prompt from a file")
    ap.add_argument("--denoise", action="store_true",
                    help="speech-band filter + FFT denoise before transcribing. "
                         "Measured 15 to 11 errors on noisy source (recorded in "
                         "a car), and ~20%% faster. Worth it on any field audio.")
    ap.add_argument("--fixups", type=Path, default=None,
                    help="file of 'wrong = right' word substitutions applied to "
                         "caption text after transcription. Timestamps are never "
                         "touched, so cuts are unaffected. Use for errors the "
                         "vocabulary will not take.")
    ap.add_argument("--font", default=None,
                    help="caption face; must be installed on the rendering "
                         f"host. Default: the style's own ({PILL_FONT} for "
                         f"youtube, {DEFAULT_FONT} for pop)")
    ap.add_argument("--per-line", type=int, default=CAPTION_MAX_WORDS,
                    help="max words per caption line")
    ap.add_argument("--caption-style", choices=CAPTION_STYLES,
                    default=DEFAULT_CAPTION_STYLE,
                    help="box (default) = line on a dark box, spoken word in "
                         "yellow; pill = saffron capsule on the spoken word; "
                         "marker = yellow highlighter box; youtube = the "
                         "earlier pill, no stroke. All four need "
                         "qatf[captions]. pop = one line at a time")
    ap.add_argument("--no-captions", action="store_true",
                    help="no word-by-word captions. With --finish template the "
                         "title, big lines and end card stay.")
    ap.add_argument("--finish", choices=list(FINISH_STYLES), default="captions",
                    help="captions (default) burns the captions in. template makes "
                         "each clip ready to post: an opening title, motion, big "
                         "lines, music and an end card, through the motion service. "
                         "Needs QATF_MOTION_URL and QATF_MOTION_ROOT, and -o "
                         "inside that root; an unreachable service falls back to "
                         "captions, with a warning.")
    ap.add_argument("--template", choices=FINISH_TEMPLATES, default=FINISH_TEMPLATES[0],
                    help="visual style for --finish template (default: saffron)")
    ap.add_argument("--channel-handle", type=handle, default=None, metavar="@HANDLE",
                    help="shown on the end card of a Finished clip or a promo")
    ap.add_argument("--no-music", dest="music", action="store_false",
                    help="leave the music bed out of a Finished clip")
    ap.add_argument("--promo", action="store_true",
                    help="make one vertical trailer of the whole video, promo.mp4, that "
                         "sends people to it on YouTube, instead of clips. Drawn by the "
                         "motion service: needs QATF_MOTION_URL and QATF_MOTION_ROOT, "
                         "and -o inside that root. Its end card needs a title, a show "
                         "name or a handle to look for.")
    ap.add_argument("--promo-seconds", type=promo_seconds, default=PROMO_SECONDS,
                    metavar="N",
                    help="seconds of speech to aim for in a promo, before its end card "
                         f"({PROMO_SECONDS_RANGE[0]}-{PROMO_SECONDS_RANGE[1]}, default "
                         f"{PROMO_SECONDS})")
    ap.add_argument("--episode-title", type=one_line(PROMO_TITLE_MAX), default=None,
                    metavar="TEXT",
                    help="the title on a promo's end card. Default: the one YouTube "
                         "gives, for a URL")
    ap.add_argument("--series", type=one_line(PROMO_SERIES_MAX), default=None,
                    metavar="TEXT", help="the show's name, at the top of a promo")
    ap.add_argument("--thumbnail", type=Path, default=None, metavar="FILE",
                    help="the picture on a promo's end card: PNG, JPEG or WebP. Default: "
                         "the video's own, for a URL, else a frame of the promo")
    ap.add_argument("--plan-only", action="store_true",
                    help="transcribe + select, write plan.json (promo-plan.json with "
                         "--promo), skip rendering")
    ap.add_argument("--plan", type=Path, default=None,
                    help="render this hand-edited plan.json (promo-plan.json with "
                         "--promo) instead of calling the model")
    return ap
