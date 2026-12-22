"""Stage 2 — transcription with word timestamps.

This is where every real timing in the system comes from. Stage 4 snaps onto
these and nothing else.

Device selection is two-layered on purpose. `resolve_device` asks CTranslate2
whether a usable CUDA device exists, which is what decides the log message and
`/healthz`. `transcribe` then wraps the whole of `_transcribe_on` — model
construction AND consuming the segment generator — in a try/except, because
availability and usability are different things: a driver mismatch, an
unsupported compute capability, or an out-of-memory GPU all report a device and
then fail either at construction or lazily, on the first encode. A guard around
construction alone cannot see the lazy failures — faster-whisper builds happily
on a GPU whose CUDA libraries are missing, and only errors once decoding starts
— which is why the fallback wraps the full call rather than being a separate
construction-only layer. (An earlier `load_model` helper was exactly that
narrower, construction-only layer; it caught less than `transcribe`'s own
try/except already did, had no production caller, and was removed rather than
kept as a second, incomplete path.)

UNVERIFIED: `model.transcribe`'s exact `info` attributes and `WhisperModel`
kwargs are from documentation, not from a run.
"""

from __future__ import annotations

import functools
import hashlib
import json
import os
from collections.abc import Callable
from pathlib import Path

from ..core import db
from ..core.errors import QatfError, SeedTooLong, TranscriberNotAvailable
from ..core.types import Transcript, Word, words_from_dicts, words_to_dicts
from ..core.utils import log, slugify

DEVICES = ("auto", "cuda", "cpu")

#: Model names faster-whisper resolves to a published checkpoint.
#:
#: This is an allowlist, and it matters at a trust boundary. `WhisperModel`
#: accepts a "size OR path": anything not in this set is treated as a HuggingFace
#: repo id or a local directory, so an unvalidated name lets a caller make the
#: server fetch an arbitrary repo and hand its weights to CTranslate2 — remote
#: fetch plus untrusted native deserialisation, chosen over HTTP.
#:
#: The CLI is deliberately NOT restricted to this list. A local user pointing at
#: their own converted model is legitimate and crosses no boundary; a `POST /jobs`
#: body does. See `qatf.api.schemas.JobOptions`.
MODEL_SIZES = frozenset({
    "tiny", "tiny.en", "base", "base.en", "small", "small.en",
    "medium", "medium.en", "large", "large-v1", "large-v2", "large-v3",
    "large-v3-turbo", "turbo", "distil-small.en", "distil-medium.en",
    "distil-large-v2", "distil-large-v3",
})

#: int8 on CPU, float16 on GPU. CTranslate2 falls back internally if a GPU
#: cannot do float16, so this does not need per-architecture special casing.
_COMPUTE = {"cuda": "float16", "cpu": "int8"}

#: models heavy enough that CPU inference is painful rather than merely slower
_HEAVY = ("large", "medium")

#: Whisper's decoder context is 448 tokens and the prompt/hotwords share a
#: fraction of it. Overrun it and faster-whisper dies with the deeply unhelpful
#: "ValueError: The maximum decoding length must be > 0" — nothing names the
#: vocabulary as the cause. Conservative character budget; Arabic and other
#: non-Latin scripts run 2-3 chars per token, so this errs small on purpose.
HOTWORD_CHAR_BUDGET = 300
PROMPT_CHAR_BUDGET = 800


@functools.lru_cache(maxsize=1)
def cuda_device_count() -> int:
    """Usable CUDA devices according to CTranslate2 — the engine faster-whisper
    actually runs on. `nvidia-smi` seeing a card is not the same question.

    Cached: the answer cannot change within a process, and `/healthz` asks it
    twice per request (once directly, once inside `resolve_device`) on an
    endpoint that gets polled hard."""
    try:
        import ctranslate2
    except ImportError:
        return 0
    try:
        return int(ctranslate2.get_cuda_device_count())
    except Exception:                       # noqa: BLE001 — any failure means unusable
        return 0


def compute_type_for(device: str) -> str:
    return _COMPUTE.get(device, "int8")


def resolve_device(requested: str = "auto") -> str:
    """`auto` prefers CUDA and falls back to CPU. An explicit device is honoured
    as written — asking for `cuda` and silently getting `cpu` would turn a
    20-minute benchmark into a lie."""
    if requested not in DEVICES:
        raise ValueError(f"unknown device {requested!r}, expected one of {DEVICES}")
    if requested != "auto":
        return requested
    return "cuda" if cuda_device_count() > 0 else "cpu"


def whisper_model_class():
    """Import WhisperModel, or say which package is missing and how to get it.

    Imported inside the functions that need it — CLAUDE.md's import-cost rule —
    which is exactly why the failure needs typing here: a lazy import turns a
    missing extra into a `ModuleNotFoundError` raised from the middle of a
    running job rather than at startup. It reached the job record raw, with no
    status code and no install hint, until a live API run surfaced it."""
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise TranscriberNotAvailable(
            "stage 2 needs faster-whisper — install it with "
            "`pip install -e \".[all]\"`, or pass --plan to render a plan you "
            "already have and skip transcription entirely"
        ) from exc
    return WhisperModel


#: handles from os.add_dll_directory must stay alive — the directory is removed
#: from the search path when the handle is garbage-collected
_DLL_HANDLES: list = []


def register_cuda_dlls() -> int:
    """Windows: make pip-installed CUDA runtime libraries findable.

    `pip install nvidia-cublas-cu12 nvidia-cudnn-cu12` puts the DLLs under
    site-packages/nvidia/*/bin, which is NOT on the default DLL search path.
    PyTorch registers those directories on import; CTranslate2 does not — so
    without this the libraries are installed and still fail to load with
    'cublas64_12.dll is not found'.

    BOTH mechanisms are needed, and this is the part that is easy to get wrong:
    `os.add_dll_directory` only affects loads that go through Python's own
    LoadLibraryEx call, which covers extension modules. CTranslate2 resolves
    cuBLAS from inside its C++ layer with a plain LoadLibrary, and that searches
    PATH. Registering the directory without also prepending PATH looks correct
    and changes nothing. Returns how many directories were added."""
    if os.name != "nt" or _DLL_HANDLES:
        return len(_DLL_HANDLES)
    import site

    found: list[str] = []
    roots = [*site.getsitepackages(), site.getusersitepackages()]
    for root in roots:
        nvidia = Path(root) / "nvidia"
        if not nvidia.is_dir():
            continue
        for lib_dir in sorted(nvidia.glob("*/bin")):
            if any(lib_dir.glob("*.dll")):
                found.append(str(lib_dir))
                try:
                    _DLL_HANDLES.append(os.add_dll_directory(str(lib_dir)))
                except OSError:             # directory vanished mid-scan
                    pass
    if found:
        os.environ["PATH"] = os.pathsep.join([*found, os.environ.get("PATH", "")])
    return len(found)


#: Decode parameters, in one place so a sweep changes one thing at a time.
#:
#: EVERY VALUE HERE IS THE CURRENT BEHAVIOUR, NOT A MEASURED OPTIMUM. The only
#: non-default entry is min_silence_duration_ms, which this project set to 500
#: for speed; faster-whisper's default under vad_filter is 160, and a higher
#: value merges across short pauses into longer chunks (capped at
#: max_speech_duration_s = 30s). A 30s window of noisy audio that decodes to
#: almost nothing is how 15 seconds of speech became one `آآ` token. That is
#: hypothesis #1 in docs/quality.md, not a conclusion.
DECODE: dict = {
    "vad_filter": True,
    "vad_parameters": {"min_silence_duration_ms": 500},
}


def merge_decode(overrides: dict | None) -> dict:
    """DECODE with `overrides` merged one level deep, leaving DECODE untouched.

    One level is enough — `vad_parameters` is the only nested key — and a deeper
    merge would hide which knob a sweep actually moved. A shallow `dict(DECODE)`
    is not enough on its own: it copies the top level but leaves `vad_parameters`
    shared by reference, so `merged["vad_parameters"]["x"] = y` would mutate the
    module-level dict every later run inherits. Each nested dict is copied too,
    and a nested override updates the copy rather than replacing it, so
    overriding `speech_pad_ms` alone still keeps `min_silence_duration_ms`."""
    merged = {k: (dict(v) if isinstance(v, dict) else v) for k, v in DECODE.items()}
    for key, value in (overrides or {}).items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key].update(value)
        else:
            merged[key] = value
    return merged


def load_whisper(model_size: str, device: str):
    if device == "cuda":
        register_cuda_dlls()
    return whisper_model_class()(model_size, device=device,
                                 compute_type=compute_type_for(device))


def _transcribe_on(wav: Path, model_size: str, device: str,
                   language: str | None,
                   initial_prompt: str | None = None,
                   hotwords: str | None = None,
                   decode: dict | None = None) -> Transcript:
    """Build the model AND fully consume the segment generator.

    Consuming inside this function is the whole point. `WhisperModel(...)`
    constructs happily on a GPU whose CUDA libraries are missing — faster-whisper
    initialises lazily, so the real failure (`cublas64_12.dll is not found`)
    surfaces on the first encode, which happens while iterating `segments`. A
    guard around construction alone never sees it."""
    model = load_whisper(model_size, device)
    segments, info = model.transcribe(
        str(wav),
        language=language,          # None => autodetect; "ar" / "en" to force
        word_timestamps=True,
        # VAD and any other decode knob live in DECODE (above), so a sweep can
        # change exactly one of them per run instead of editing this call.
        **merge_decode(decode),
        # `hotwords` biases vocabulary on EVERY window; `initial_prompt` seeds
        # only the first. On a 12-minute Egyptian Arabic file, measured over the
        # whole transcript:
        #     baseline         21 wrong,  8 right, 13 wrong after 300s
        #     initial_prompt   16 wrong, 12 right, 16 wrong after 300s
        #     hotwords          7 wrong, 22 right,  6 wrong after 300s
        # initial_prompt looks fine on a short clip and then decays — measuring
        # it on a slice that starts where the prompt was applied flatters it
        # badly. Combining both scored no better and dropped 118 words.
        initial_prompt=initial_prompt or None,
        hotwords=hotwords or None,
    )

    words: list[Word] = []
    for seg in segments:  # generator — this is where the work actually happens
        for w in (seg.words or []):
            token = w.word.strip()
            if token:
                words.append(Word(token, float(w.start), float(w.end)))

    return Transcript(
        words=words,
        language=getattr(info, "language", None),
        language_probability=getattr(info, "language_probability", None),
        device=device,
        compute_type=compute_type_for(device),
    )


def check_seed_budget(initial_prompt: str | None, hotwords: str | None) -> None:
    """Reject an over-long vocabulary before Whisper does, with a usable message.

    Whisper spends part of its 448-token context on the prompt and hotwords. Go
    over and decoding has no room left, which surfaces as `ValueError: The
    maximum decoding length must be > 0` from deep inside faster-whisper —
    a message that names neither the vocabulary nor the limit."""
    if hotwords and len(hotwords) > HOTWORD_CHAR_BUDGET:
        raise SeedTooLong(
            f"--vocab is {len(hotwords)} characters ({len(hotwords.split())} "
            f"terms); the budget is ~{HOTWORD_CHAR_BUDGET}. Whisper shares a "
            f"448-token context between the vocabulary and decoding, so an "
            f"over-long list leaves no room to transcribe. Keep the terms the "
            f"model actually gets wrong and drop the rest."
        )
    if initial_prompt and len(initial_prompt) > PROMPT_CHAR_BUDGET:
        raise SeedTooLong(
            f"--prompt is {len(initial_prompt)} characters; the budget is "
            f"~{PROMPT_CHAR_BUDGET}."
        )


def transcribe(wav: Path, model_size: str, device: str,
               language: str | None,
               initial_prompt: str | None = None,
               hotwords: str | None = None,
               decode: dict | None = None) -> Transcript:
    """`device` may be auto/cuda/cpu. The device actually used is recorded on the
    returned Transcript, so callers report what happened rather than what was
    asked for.

    A CUDA failure falls back to CPU only when the device was auto-selected; an
    explicit `--device cuda` raises, because the caller asked a specific
    question. The fallback wraps the whole transcription, not just the model
    load — see `_transcribe_on`."""
    check_seed_budget(initial_prompt, hotwords)
    return on_device(model_size, device, lambda selected: _transcribe_on(
        wav, model_size, selected, language, initial_prompt, hotwords, decode))


def on_device(model_size: str, device: str, run: Callable[[str], Transcript]) -> Transcript:
    """Apply the same device policy to transcription and SRT alignment."""
    resolved = resolve_device(device)
    if resolved == "cpu" and model_size.startswith(_HEAVY):
        log(f"      running {model_size} on CPU — this is slow; "
            f"--whisper small (or base) is far quicker if quality allows")

    try:
        return run(resolved)
    except QatfError:
        raise
    except Exception as exc:                # noqa: BLE001 — CUDA failures are not one type
        if resolved != "cuda" or device == "cuda":
            raise
        log(f"      GPU transcription failed ({type(exc).__name__}: {exc})")
        log("      falling back to CPU. For GPU speed install the CUDA runtime: "
            "pip install nvidia-cublas-cu12 nvidia-cudnn-cu12")
    return run("cpu")


def cache_key(model_size: str, language: str | None,
              initial_prompt: str | None = None,
              hotwords: str | None = None) -> str:
    """The cache key: model, forced language, and a digest of the seed.

    Identical derivation to the filename `cache_path` built, minus the directory
    and the suffix, so every rule already paid for carries over — keying on the
    output directory alone silently reused an English transcript after
    `--language ar`, and a vocabulary outside the key is a vocabulary that
    silently does nothing on a warm cache. `cache_path` now delegates here
    rather than repeating this derivation, so this is the ONLY place it lives."""
    # BOTH components are slugified, and this is a security fix, not tidiness.
    # This function's return value is turned back into a path two ways: by
    # `cache_path`, and directly by `read_cache` (`work / f"{key}.json"`, its
    # legacy-file lookup). `language` is a free-form caller-supplied string, and
    # an unslugified `language="../../../x"` would let either one resolve
    # outside the work directory — a read or write chosen by a POST body.
    # slugify leaves a real language code untouched ("ar" -> "ar"), so no
    # existing cache is invalidated.
    stem = f"words-{slugify(model_size)}-{slugify(language) if language else 'auto'}"
    seed = f"{initial_prompt or ''}\x00{hotwords or ''}"
    if seed.strip("\x00"):
        stem += "-" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:8]
    return stem


def subs_cache_key(language: str | None, track: str = "orig") -> str:
    """The cache key for a transcript that came from a CAPTION track.

    A different shape from `cache_key`, not a variant of it, and that is the
    safety property: `subs-…` can never equal `words-…`, so a caption transcript
    and a Whisper transcript of the same video cannot land on the same row no
    matter what the other parameters are. They must not, because their word ENDS
    mean different things — one is measured, one is an upper bound — and a
    collision would hand stage 4 a bound while `timing_source` said it was a
    measurement.

    Deliberately carries no Whisper model: a caption transcript does not depend
    on one, and putting a model in the key would re-transcribe (re-download,
    really) every time `--whisper` changed, for a result that cannot differ.
    `language` is slugified for the same reason it is in `cache_key` — it is
    caller-supplied and this string reaches a filename on the legacy path."""
    return f"subs-{slugify(language) if language else 'auto'}-{slugify(track)}"


def db_path(work: Path) -> Path:
    """One database per work directory — `<out>/.work/qatf.db` for the CLI,
    `$QATF_DATA_DIR/<job>/.work/qatf.db` for a job."""
    return Path(work) / "qatf.db"


def cache_path(work: Path, model_size: str, language: str | None,
               initial_prompt: str | None = None,
               hotwords: str | None = None) -> Path:
    """The pre-SQLite filename. Kept so the legacy importer can name the file
    it is importing, and so the derivation lives in exactly ONE place: this
    used to repeat `cache_key`'s five lines verbatim, which meant the two
    agreed only by copy-paste and a future edit to either could silently break
    the key rules the cache depends on (see `cache_key`) — the model, the
    forced language, and the seed digest are the whole reason `--language ar`
    stopped silently reusing an English transcript, and a divergence here would
    bring that back without a test noticing, since the smoke check on
    `cache_key` alone has no way to see `cache_path` disagree with it.

    NOT called by `read_cache`: that function is given a `key` (already the
    output of `cache_key`), not the `model_size`/`language`/... this function
    needs to rederive one, and a hash cannot be run backwards. `read_cache`
    builds the legacy filename directly from its `key` — `work / f"{key}.json"`
    — which is identical to what this function returns for the same inputs,
    precisely because both now bottom out in `cache_key`."""
    return work / f"{cache_key(model_size, language, initial_prompt, hotwords)}.json"


def _read_legacy_cache(path: Path) -> Transcript:
    """Parse a pre-SQLite `words-*.json` file. `read_cache` calls this once, on
    the first read after upgrading, and writes the result into the database —
    the file itself is left on disk, never deleted, so a bad upgrade stays
    reversible by checking out the previous commit."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(raw, list):          # pre-0.2 format: a bare word list
        raw = {"words": raw}
    return Transcript(
        words=words_from_dicts(raw.get("words", [])),
        language=raw.get("language"),
        language_probability=raw.get("language_probability"),
        device=raw.get("device"),
        compute_type=raw.get("compute_type"),
    )


def read_cache(work: Path, key: str) -> Transcript | None:
    """The cached transcript, or None. Imports a pre-SQLite file if one is there.

    What comes back is RAW Whisper output. Fixups, repetition repair and
    per-word corrections are applied by the callers on read and never written
    back — the moment a corrected transcript is indistinguishable from a raw one
    every number in docs/quality.md stops being reproducible.

    Closes its own connection before returning — see `db.close`. This database
    lives inside a job's own directory, and a job is deletable at any time from
    whatever HTTP thread handles the request; a handle this thread left cached
    would otherwise sit there until process exit, and on Windows an open handle
    blocks `shutil.rmtree` on the job directory regardless of which thread asks
    for the delete."""
    try:
        con = db.connect(db_path(work))
        row = con.execute(
            "SELECT language, language_probability, device, compute_type, words, "
            "timing_source FROM transcripts WHERE key=?", (key,)).fetchone()
        if row is None:
            legacy = Path(work) / f"{key}.json"
            if legacy.is_file():
                transcript = _read_legacy_cache(legacy)
                write_cache(work, key, transcript)   # the file is left in place
                return transcript
            return None
        return Transcript(
            words=words_from_dicts(json.loads(row["words"])),
            from_srt=key.startswith("srt-"),
            language=row["language"],
            language_probability=row["language_probability"],
            device=row["device"],
            compute_type=row["compute_type"],
            # NULL on any row written before the column existed, and every one
            # of those came from Whisper. Defaulting to "asr" is therefore the
            # true answer for old rows and the safe one for a corrupt value —
            # it keeps the full SNAP_TAIL, which is only ever wrong in the
            # direction of a slightly late cut, never a clipped word.
            timing_source=row["timing_source"] or "asr",
        )
    finally:
        db.close(db_path(work))


def write_cache(work: Path, key: str, transcript: Transcript) -> None:
    """Closes its own connection before returning — see `read_cache`."""
    try:
        with db.transaction(db_path(work)) as con:
            con.execute(
                "INSERT INTO transcripts "
                "(key, language, language_probability, device, compute_type, words, "
                "timing_source) "
                "VALUES (?,?,?,?,?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET language=excluded.language, "
                "language_probability=excluded.language_probability, "
                "device=excluded.device, compute_type=excluded.compute_type, "
                "words=excluded.words, timing_source=excluded.timing_source",
                (key, transcript.language, transcript.language_probability,
                 transcript.device, transcript.compute_type,
                 json.dumps(words_to_dicts(transcript.words), ensure_ascii=False),
                 transcript.timing_source),
            )
    finally:
        db.close(db_path(work))


def transcribe_cached(wav: Path, work: Path, model_size: str, device: str,
                      language: str | None,
                      initial_prompt: str | None = None,
                      hotwords: str | None = None,
                      decode: dict | None = None) -> tuple[Transcript, bool]:
    """Returns (transcript, was_cached). Delete the row (or the legacy file) to
    re-transcribe.

    `decode` is deliberately NOT part of `cache_key`. Stability is what
    CAUSES reuse, not what prevents it — a key that stayed the same across two
    different `decode` values would be exactly the bug: run 2 would read run
    1's cached transcript back and silently report it as run 2's result. It is
    keying on `decode` (i.e. making the key CHANGE when `decode` changes) that
    would prevent that, and this function does not do it.

    Nothing is broken by that today, but only because of where the boundary
    actually is: `tests/sweep_asr.py` calls `asr.transcribe()` directly, not
    this function, so a decode-parameter sweep never goes through this cache at
    all — each run is written to its own explicitly named output file instead.
    That is what "each run compared side by side" actually depends on; it has
    nothing to do with this function's key being stable.

    The hazard this leaves: `transcribe_cached` still ACCEPTS a `decode`
    parameter, and on a warm cache it is silently ignored — a caller who does
    reach this function directly with a `decode` override and an existing
    cache row gets back whatever `decode` produced the cached transcript, not
    the one just requested. That is the exact "a knob outside the key is a
    knob that silently does nothing" pattern CLAUDE.md names for `--language`
    in `cache_key` and again for the face-detection cache — reproduced here
    the moment anything other than `sweep_asr.py` calls this function with a
    non-default `decode`. Not fixed here: whether a decode override should
    invalidate the cache once a value graduates from the sweep into `DECODE`
    is an open question, left for whoever does that promotion."""
    key = cache_key(model_size, language, initial_prompt, hotwords)
    cached = read_cache(work, key)
    if cached is not None:
        return cached, True

    transcript = transcribe(wav, model_size, device, language,
                            initial_prompt, hotwords, decode)
    write_cache(work, key, transcript)
    return transcript, False
