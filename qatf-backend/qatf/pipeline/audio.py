"""Stage 1 — demux audio. ffmpeg only, no model."""

from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path

from ..core.constants import PAUSE_DB, PAUSE_MIN
from ..core.utils import run

#: Speech-band limit plus FFT denoise. Measured on 12 minutes recorded in a
#: moving car: transcription errors 15 -> 11, and ~20% FASTER, because a cleaner
#: signal makes the decoder fall back to higher temperatures less often.
#: Deliberately no `dynaudnorm` — level normalisation was tested and made things
#: markedly worse (correct terms 24 -> 13).
DENOISE_FILTER = "highpass=f=80,lowpass=f=7500,afftdn=nr=12:nf=-25"


def audio_path(work: Path, denoise: bool = False) -> Path:
    """Denoised audio is a different file, not a different flag on the same one —
    otherwise toggling `--denoise` silently reuses whichever wav exists."""
    return work / ("audio-denoised.wav" if denoise else "audio.wav")


def extract_audio(video: Path, out_wav: Path, force: bool = False,
                  denoise: bool = False) -> Path:
    """Demux to 16k mono wav, which is what Whisper wants.

    Skipped when the wav is already there. The transcript cache exists to make
    clip-selection iteration free, and a full ffmpeg pass on every run defeats
    that."""
    if out_wav.exists() and out_wav.stat().st_size > 0 and not force:
        return out_wav
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["ffmpeg", "-y", "-i", str(video), "-vn"]
    if denoise:
        cmd += ["-af", DENOISE_FILTER]
    cmd += ["-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(out_wav)]
    run(cmd)
    return out_wav


#: `ametadata=mode=print` writes one `key=value` per line. With more than one
#: channel and `mono=1`, silencedetect suffixes the key with the channel.
_SILENCE = re.compile(r"^lavfi\.silence_(start|end)(?:\.\d+)?=(-?[0-9.eE+-]+)\s*$")


def parse_silences(lines: Iterable[str], until: float | None = None
                   ) -> list[tuple[float, float]]:
    """`lavfi.silence_start=` / `lavfi.silence_end=` lines -> (start, end) pairs.

    A start silencedetect places before zero (it subtracts the minimum length)
    is held at zero. A silence still open when the lines run out is closed at
    `until` when given, and dropped otherwise: an end nobody measured is not
    invented."""
    out: list[tuple[float, float]] = []
    opened: float | None = None
    for line in lines:
        hit = _SILENCE.match(line.strip())
        if not hit:
            continue
        try:
            value = float(hit.group(2))
        except ValueError:
            continue
        if hit.group(1) == "start":
            opened = max(0.0, value)
        elif opened is not None:
            if value >= opened:
                out.append((round(opened, 3), round(value, 3)))
            opened = None
    if opened is not None and until is not None and until > opened:
        out.append((round(opened, 3), round(until, 3)))
    return out


def pauses(wav: Path, start: float, end: float) -> list[tuple[float, float]]:
    """The pauses in `[start, end)` of `wav`, in seconds from `start`.

    ffmpeg's `silencedetect` at `PAUSE_DB` / `PAUSE_MIN` (unmeasured starting
    values). Its results are read from STDOUT through `ametadata` because
    `run` hands a caller stdout lines only — silencedetect's own log goes to
    stderr, which `run` drains and discards. `-ss` before `-i` resets
    timestamps to zero, so the times come back clip-relative. These are
    acoustic measurements, like Whisper's word edges; nothing here is a model's
    guess."""
    length = max(0.0, end - start)
    lines: list[str] = []
    cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-nostats",
           "-ss", f"{start:.3f}", "-t", f"{length:.3f}", "-i", str(wav),
           "-af", f"silencedetect=noise={PAUSE_DB}dB:d={PAUSE_MIN},"
                  f"ametadata=mode=print:file=-",
           "-f", "null", "-"]
    run(cmd, on_output=lines.append)
    return [(a, b) for a, b in parse_silences(lines, until=length) if a < length]
