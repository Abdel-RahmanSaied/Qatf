"""Stage 2 for an uploaded SubRip transcript.

Cue times locate audio windows. Whisper aligns the supplied tokens to the
recording without decoding replacement text. Only its word boundaries leave
this stage, including when an editor changes the plan later.
"""

from __future__ import annotations

import hashlib
import html
import math
import re
from dataclasses import dataclass
from pathlib import Path

from ..core.errors import InvalidSrt, UploadTooLarge
from ..core.types import Transcript, Word
from . import asr

MAX_BYTES = 2 * 1024 * 1024
FILENAME = "subtitles.srt"
_STAMP = r"(\d{1,3}:[0-5]\d:[0-5]\d[,.]\d{1,3})"
_TIMES = re.compile(_STAMP + r"\s*-->\s*" + _STAMP)
_STYLE = re.compile(r"</?(?:i|b|u|s|font)\b[^<>]*>|\{\\an[1-9]\}", re.I)


@dataclass(frozen=True)
class Cue:
    start: float
    end: float
    text: str


def _seconds(stamp: str) -> float:
    hours, minutes, seconds = stamp.replace(",", ".").split(":")
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def parse(raw: bytes) -> list[Cue]:
    """Read a whole track or refuse it. Never quote uploaded text in errors."""
    if len(raw) > MAX_BYTES:
        raise UploadTooLarge("SRT exceeds 2 MiB")
    try:
        encoding = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
        document = raw.decode(encoding).replace("\r\n", "\n").replace("\r", "\n")
    except UnicodeError:
        raise InvalidSrt("save the SRT as UTF-8 or UTF-16 with a BOM") from None
    if not document.strip() or "\0" in document:
        raise InvalidSrt("SRT must contain timed subtitles")
    cues: list[Cue] = []
    for index, block in enumerate(re.split(r"\n[ \t]*\n+", document.strip()), 1):
        lines = block.strip().splitlines()
        if lines and lines[0].strip().isdigit():
            lines.pop(0)
        times = _TIMES.fullmatch(lines[0].strip()) if lines else None
        if not times:
            raise InvalidSrt(f"invalid SRT timestamps in cue {index}")
        start, end = map(_seconds, times.groups())
        if end <= start or (cues and start < cues[-1].end):
            raise InvalidSrt(f"SRT cue {index} must have ordered, non-overlapping times")
        if end - start > 30:
            raise InvalidSrt(f"split SRT cue {index} into lines of at most 30 seconds")
        try:
            text = " ".join(html.unescape(_STYLE.sub("", " ".join(lines[1:]))).split())
        except ValueError:
            raise InvalidSrt(f"invalid character reference in SRT cue {index}") from None
        if not text or "-->" in text or "\0" in text:
            raise InvalidSrt(f"invalid SRT text or missing blank line at cue {index}")
        cues.append(Cue(start, end, text))
    return cues


def _windows(cues: list[Cue], tokenizer):
    """Batch nearby lines within Whisper's audio and decoder contexts."""
    group: list[dict] = []
    count = 0
    for index, cue in enumerate(cues, 1):
        tokens = tokenizer.encode(" " + cue.text)
        if not tokens or len(tokens) > 430 or any(t >= tokenizer.eot for t in tokens):
            raise InvalidSrt(f"split or remove special tokens from SRT cue {index}")
        if group and (cue.end - group[0]["start"] > 30 or count + len(tokens) > 430
                      or cue.start - group[-1]["end"] > 1):
            yield group
            group, count = [], 0
        group.append({"start": cue.start, "end": cue.end, "tokens": tokens, "text": cue.text})
        count += len(tokens)
    if group:
        yield group


def _words(group: list[dict], start: float, end: float) -> list[Word]:
    """Keep a token with no separate acoustic span with its neighbour."""
    words: list[Word] = []
    pending: list[str] = []
    for segment in group:
        for item in segment["words"]:
            text = item["word"].strip()
            if not text:
                continue
            a, b = item["start"], item["end"]
            if not math.isfinite(a) or not math.isfinite(b):
                raise InvalidSrt("SRT alignment returned invalid times")
            a, b = max(a, words[-1].end if words else start), min(b, end)
            pending.append(text)
            if b > a:
                words.append(Word(" ".join(pending), a, b))
                pending.clear()
    if not words:
        raise InvalidSrt("could not align the SRT to the audio")
    if pending:
        words[-1].text += " " + " ".join(pending)
    expected = "".join(s["text"] for s in group)
    actual = "".join(w.text for w in words)
    if "".join(expected.split()) != "".join(actual.split()):
        raise InvalidSrt("could not align all SRT words to the audio")
    return words


def _align(wav: Path, cues: list[Cue], size: str, device: str,
           language: str | None) -> Transcript:
    model = asr.load_whisper(size, device)
    from faster_whisper.audio import decode_audio, pad_or_trim
    from faster_whisper.tokenizer import Tokenizer

    rate = model.feature_extractor.sampling_rate
    audio = decode_audio(str(wav), sampling_rate=rate)
    duration = len(audio) / rate
    if cues[-1].start >= duration or cues[-1].end > duration + 1:
        raise InvalidSrt("SRT timestamps extend beyond the audio")
    probability = None
    if not model.model.is_multilingual:
        language = "en"
    if not language:
        first = round(cues[0].start * rate)
        language, probability, _ = model.detect_language(audio=audio[first:first + rate * 30])
    try:
        tokenizer = Tokenizer(model.hf_tokenizer, model.model.is_multilingual,
                              task="transcribe", language=language)
    except ValueError:
        raise InvalidSrt("choose the spoken language for SRT alignment") from None

    words: list[Word] = []
    for group in _windows(cues, tokenizer):
        start, end = group[0]["start"], min(duration, group[-1]["end"])
        features = model.feature_extractor(audio[round(start * rate):round(end * rate)])
        frames = min(features.shape[-1], model.feature_extractor.nb_max_frames)
        if frames < 2:
            raise InvalidSrt("SRT cue too short for word alignment")
        group[0]["seek"] = round(start * model.frames_per_second)
        model.add_word_timestamps(
            [group], tokenizer, model.encode(pad_or_trim(features)), frames,
            prepend_punctuations="\"'“¿([{-", append_punctuations="\"'.。,，!！?？:：”)]}、،؟؛",
            last_speech_timestamp=start)
        words.extend(_words(group, start, end))
    return Transcript(words, language, probability, device, asr.compute_type_for(device),
                      from_srt=True)


def align_cached(wav: Path, work: Path, raw: bytes, size: str, device: str,
                 language: str | None) -> tuple[Transcript, bool, str]:
    cues = parse(raw)
    key = f"srt-{asr.cache_key(size, language)}-{hashlib.sha256(raw).hexdigest()[:16]}"
    cached = asr.read_cache(work, key)
    if cached is not None:
        return cached, True, key
    result = asr.on_device(size, device, lambda d: _align(wav, cues, size, d, language))
    asr.write_cache(work, key, result)
    return result, False, key
