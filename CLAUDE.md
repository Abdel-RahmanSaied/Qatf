# qatf (قطف)

Turns a long video into vertical short-form clips. Python, wrapping ffmpeg +
faster-whisper + Claude, with a CLI and a FastAPI job server over one pipeline.
A job renders its clips **captions-only** (ffmpeg, the default) or **Finished**:
edited and ready to post, drawn by an optional second service, `qatf-motion`.

**Status: working prototype, not production.** Treat everything below
marked UNVERIFIED as unknown rather than working.

Inherits the global `~/.claude/CLAUDE.md` conventions. This file only covers what is
specific to this project.

---

## Layout

Every module lives in a subpackage. Only `__init__.py` and `__main__.py` sit
loose at the package top level.

```text
qatf-backend/      the Python pipeline, CLI and API — everything below lives here
  qatf/
    core/            depends on nothing. imports no pipeline, no jobs, no HTTP
      arabic.py      spelling keys: when two spellings are the same word
      config.py      Settings, read from the environment once
      constants.py   product decisions (9:16, caption budget, snap margins)
      db.py          the only module that imports sqlite3 — WAL, thread-local
                     connections, PRAGMA-versioned migrations
      dotenv.py      .env parser; the real environment always wins
      errors.py      QatfError hierarchy, each carrying its HTTP status
      types.py       Word, Transcript, Clip — plain dataclasses
      utils.py       subprocess, timestamps, slugs, logging
    pipeline/        the five stages, one module each. the ONLY pipeline logic
      fetch.py       0.  url -> local file        yt-dlp, owns the url allowlist
      audio.py       1.  demux                    ffmpeg
      asr.py         2.  transcribe + word times  faster-whisper
      subs.py        2'. caption track -> words   pure, ALTERNATIVE to asr.py
      fixups.py      2b. substitutions by value   text only, never timestamps
      edits.py       2c. corrections by position  text only, never timestamps
      health.py      2d. loop repair + timing flags  text only, never timestamps
      enhance.py     2f. misheard words (asked for) + spelling (Finished)  a model, text only
      emphasis.py    2g. big lines + title highlight (Finished)  a model, text only
      select.py      3.  pick clips               the configured provider
      cuts.py        4.  snap to word bounds      deterministic
      detect.py      4b. find faces               OpenCV, cached against the video
      framing.py     4c. solve the crop path      deterministic
      captions.py    5a. ASS generation           deterministic
      textlayout.py  5a'. word measurement + line layout  pure, no ASS or ffmpeg knowledge
      encode.py      5b. reframe + burn + encode  ffmpeg
      finish.py      5d. prepare a Finished clip, 5f. deliver it  ffmpeg
      motion.py      5e. client for qatf-motion   stdlib HTTP, never a renderer
    llm/             stage 3 providers — the only swappable part of the pipeline
      base.py        the contract: complete_json + declared Capabilities
      claude.py      Anthropic Messages API, official SDK
      openai_compat.py  everything speaking /v1/chat/completions
      presets.py     named endpoints: openai kimi glm ollama vllm openrouter
    jobs/            knows nothing about HTTP
      model.py       Job record, JobState, on-disk layout
      store.py       persistence, accessors, the thread pool
      worker.py      what a job actually runs
    api/             endpoints only
      __init__.py    create_app + the OpenAPI description
      deps.py        shared dependencies and the media-root boundary
      openapi.py     reusable failure declarations for the schema
      schemas.py     pydantic wire contract
      routers/       meta.py jobs.py plan.py outputs.py
    cli/
      parser.py      the argument surface
      runner.py      preflight + the run flow
  qatf.py            legacy shim for `python qatf.py`
  tests/             smoke_{db,pipeline,llm,api}.py, load_api.py, score_transcript.py,
                     verify_render.py, fixtures/, _harness.py
                     api_full_flow.py  every endpoint against a RUNNING server and a
                                       real video — the one test the in-process
                                       fakes cannot stand in for
                     sweep_asr.py      one stage-2 run per decode override, in Docker
                     sweep_all.sh      drives sweep_asr.py across the sweep table
  prompts/         vocab and fixup lists
  Dockerfile       backend image; build context is qatf-backend/
qatf-frontend/     the web UI. React + Vite + TS, served by nginx in Docker
  src/api/         hand-written mirror of the wire contract + fetch client
  src/pages/       JobsList, NewJob, JobDetail
  src/components/  OptionsForm, PlanEditor, TranscriptEditor, ClipGrid, …
  src/lib/rules.ts client-side mirrors of server rules (never the only line)
  nginx.conf       serves the SPA, proxies /api/* -> qatf:8000 with prefix stripped
qatf-motion/       the Finished template and its render service. Node + Remotion,
                   JS with checked types. OPTIONAL: nothing else needs it
  server.mjs       POST /render (progress as NDJSON), GET /healthz, GET /media/<token>
  server/          request checks, the file boundary, media tokens, request order
  src/             the template. schedule.mjs decides what is on screen when;
                   manifest.mjs is the contract with finish.build_manifest
  music/           the music bed, synthesised per clip. no samples
  reference/       the approved look, kept to compare against. never built
  test/            vitest
docker-compose.yaml  one `docker compose up` starts backend (:8000) + frontend (:3000)
                     + motion (no published port)
docker-compose.gpu.yaml  overlay: motion draws and encodes on an NVIDIA card (WSL2)
docs/              human-facing reference — see "Documentation" below
```

**Dependencies run one way only:**

```text
api -> jobs -> pipeline -> llm -> core
cli --------> pipeline -> llm -> core
```

`JobState` lives in `jobs/model.py`, not in `api/schemas.py`, precisely because
of that arrow: the job lifecycle is a domain concept and `jobs` may not import
from `api`. It still serialises correctly in responses because it is a `str`
Enum. If you ever need to import "upward", the thing you are reaching for is in
the wrong layer.

One module per stage is not decoration either: the core invariant below is a rule
about what may cross a stage boundary, and file boundaries make a violation
visible in a diff. Stages 1, 4 and 5 import no model client, and it should stay
that way.

Import cost is deliberate too. `qatf.cli` pulls in neither pydantic nor fastapi
(there is a check for this); faster-whisper and anthropic are imported inside the
functions that use them.

---

## Commands

```bash
docker compose up                    # backend :8000 + web UI :3000
cd qatf-frontend && npm run dev      # UI dev server; proxies /api to localhost:8000
cd qatf-frontend && npm test         # vitest — the client-side rule mirrors
cd qatf-motion && npm test           # vitest — schedule, manifest, file boundary
```

```bash
cd qatf-backend
pip install -e ".[all]"                       # ffmpeg must be on PATH
# or pick one provider: pip install -e ".[api,anthropic]" / ".[api,openai]"
export ANTHROPIC_API_KEY=...                  # or OPENAI_API_KEY / MOONSHOT_API_KEY / ZHIPU_API_KEY

# CLI  (also: python -m qatf, or the legacy python qatf.py)
qatf talk.mp4 -o out/ --plan-only             # transcribe + select, no render
qatf talk.mp4 -o out/ --plan out/plan.json    # render a hand-edited plan

# what a real run looks like — noisy Arabic source, clips sized for Shorts
qatf talk.mov -o reels/ --language ar --clips 8 --min-len 28 --max-len 52 \
  --denoise --vocab-file prompts/ar-tech.txt --fixups prompts/ar-fixups.txt \
  --font "Traditional Arabic"

# Finished clips. -o must sit inside QATF_MOTION_ROOT
QATF_MOTION_URL=http://localhost:3001 QATF_MOTION_ROOT=$PWD \
  qatf talk.mov -o reels/ --language ar --finish template --channel-handle @yourchannel
```

`--max-len 52`, not 60: `snap` moves cut points onto word boundaries *after* the
model picks them, so it routinely adds a few seconds. Ask for 60 and some clips
land at 63, which YouTube Shorts rejects. Reels and TikTok allow longer.

`classify_duration` allows `DURATION_SLACK` (2s) either side, absolute rather
than proportional — the old `hi * 1.4` admitted 72.8s for `--max-len 52`, which
defeats the whole point of passing 52. Anything further out is the model
overrunning its instruction, and it is **flagged and logged, never dropped**.

That last part reversed on 2026-08-20, and the reason is worth keeping. The
function used to be `within_duration` and it DELETED out-of-range clips. Sound
in principle; on a real transcript stage 3 kept proposing 24s clips against a
`min_len` of 30 — six of eight on the run that settled it — and every one was a
publishable 24-second short, discarded unseen for missing a number by four
seconds. Refusing to render a clip is a bigger decision than the flag that
produced it, so the flag now travels on the clip (`ClipModel.out_of_range`:
`short` | `long` | `null`) and the operator decides.

Consequence: a plan can now contain clips outside the range that was asked for,
and `len(clips)` is no longer evidence that they are all usable. Read
`out_of_range` before publishing. The label is derived on read from the clip and
the job's options — never stored, so a plan edit cannot leave it stale.

```bash

# API
cd qatf-backend && uvicorn qatf.api:app --reload   # or: qatf-serve / python -m qatf.api

# open-source provider, self-hosted (from the repo root — docker-compose.yaml lives there)
docker compose --profile ollama up            # GLM-4-9B, easy path
docker compose --profile vllm up              # GLM-4-9B, guided decoding

# tests — no ffmpeg / GPU / API key / network needed
cd qatf-backend
python tests/smoke_pipeline.py                # seconds
python tests/smoke_llm.py
python tests/smoke_api.py
python tests/load_api.py                      # ~20s, 24 threads, asserts
ruff check .

# the one suite that DOES need ffmpeg — it renders clips and measures where the
# subject landed, and exercises stage 4b's decoder directly. Fixture B (real
# face, so the detector too) additionally needs OpenCV and one network fetch
# (cached after the first run); it skips rather than fails without them.
# Fixture E renders two short Finished clips and needs a running qatf-motion
# (QATF_MOTION_URL + QATF_MOTION_ROOT); it skips without one.
# It honours QATF_FFMPEG, so it does not silently no-op where ffmpeg is off PATH.
python tests/verify_render.py                 # ~40s

# grade a transcript against docs/quality.md's tracked terms (--audio needs ffmpeg)
python tests/score_transcript.py <words.json> --audio <wav>   # grade a transcript
```

Transcription is cached in the `transcripts` table of `<work>/qatf.db`, keyed
on the Whisper size and the forced language (`asr.cache_key`) — keying on the
output directory alone silently reused an English transcript after
`--language ar`. A pre-SQLite `<work>/words-<model>-<lang>.json` is imported
into that table on first read and left on disk; **deleting the JSON alone does
not force a re-transcription** once the row exists — delete the row (or the
whole `qatf.db`) instead. Otherwise iterating on clip selection is free.

---

## Documentation

This file is the working agreement for agents. `README.md` and `docs/` are the
human-facing reference, and the OpenAPI description in `qatf/api/__init__.py` is
the reference for anyone calling the server.

```text
README.md                  entry point: what it is, install, quickstart, honest status
docs/architecture.md       five stages, layering, the core invariant, open risks
docs/cli.md                every flag, with the measurement behind each default
docs/api.md                endpoints, lifecycle, JobOptions, the hand-edit round trip
docs/providers.md          provider matrix, the three output tiers, self-hosting
docs/quality.md            the tuning playbook — every number that was measured
docs/operations.md         install, GPU, Docker, caching, deployment limits
docs/security.md           trust model, where each boundary lives, known gaps
docs/troubleshooting.md    the traps, indexed by symptom
```

Three rules, because documentation that drifts is worse than none:

- **The measured numbers live in `docs/quality.md` and here, nowhere else.** Other
  pages link to them. A number copied into a third place is a number that will
  disagree with itself.
- **Endpoint behaviour is documented in the route decorator and docstring**, not
  only in `docs/api.md` — `/docs` is where a caller actually looks. `smoke_api.py`
  asserts every operation has a summary, a description, a tag, a hand-written
  `operationId` and a declared error shape, so an undocumented route fails the
  suite rather than shipping quietly.
- **Reusable failure declarations go in `qatf/api/openapi.py`.** A status code
  documented on one route and forgotten on the next is how a generated client
  ends up with no error type for a case it will definitely hit.

---

## Trust boundaries

`docs/security.md` is the full picture. The rule that matters while editing:

**Caller text reaches two file formats — the ASS subtitle file and the transcript
cache path — and both are enforced in `pipeline/`, not only at the HTTP layer**,
so the CLI gets the same treatment.

| Boundary | Lives in | Do not weaken |
| --- | --- | --- |
| ASS structure | `captions.escape` / `captions.safe_font` | line terminators and `,` in the Style line |
| cache filename | `asr.cache_path` | both components slugified — `language` is caller-supplied |
| model name | `asr.MODEL_SIZES` + `JobOptions` | `WhisperModel` takes a size **or a path** |
| filter quoting | `encode.filtergraph` | `'` needs ffmpeg's `'\''` idiom |
| cut timings | `edits.diff` | check finiteness *before* comparing — NaN defeats `>` |
| media root / downloads | `api/deps.py` | resolve first, check second — that is what catches symlinks |
| source URL | `pipeline/fetch.validate_url` | https + exact-host allowlist. NOT `.endswith` |
| motion root | `qatf-motion/server/paths.mjs`, `request.mjs` | `MOTION_ROOT` comes from the environment, never from a request. Resolve first, check second; a written file is never reached through a link |
| `/media/<token>` | `qatf-motion/server/media.mjs` | a random token per file, dropped when its render ends. Never a path |
| manifest | `qatf-motion/src/manifest.mjs` | bounds on times, words, pauses and phrases; an error names the field, never the value |
| motion URL | `Settings`, from the environment only | it decides where job data is sent, so it is not in `EDITABLE` |
| spelling fixes | `enhance.validate_spelling` | the guard, not the prompt, keeps a fix to the same word |

`qatf-motion` has no authentication and Compose publishes no port for it. Do not
add one. Caller text reaches its React template as text children only.

Two habits behind those:

- **Validate at the layer that owns the risk.** `language` is checked in
  `cache_path` because the risk is a path, not a request. The schema check is a
  second line, not the line.
- **Never echo caller input in an error.** The 422 handler in `api/__init__.py`
  reports location and reason only — FastAPI's default embeds the input, which
  both reflects content and fails outright on a non-serialisable `inf`.
  **The handler cannot finish this job alone**: it strips FastAPI's `input`
  field, but it cannot un-say a value a validator formatted into its own
  message, which arrives as part of the *reason*. `whisper`, `preset` and
  `resolution` all quoted the rejected value back for exactly that reason, while
  `smoke_api.py` reported the rule as held — its check only exercised the
  FastAPI-composed path. A live server found it. So: no `{value!r}` in a
  validator message; name the allowed set instead.

---

## Architecture

Five stages, and the boundary around the model calls is the whole design:

| Call | Runs |
| --- | --- |
| stage 2, Whisper | every job without a cached transcript or a usable caption track |
| stage 3, selection | every job |
| stage 2f, `enhance.suggest`: misheard words | only when an operator asks |
| stage 2f, `enhance.spell`: spelling | automatically, once per **Finished** job |
| stage 2g, `emphasis.ask`: big lines | automatically, for the clips of a **Finished** job never asked before |

Stages 1, 4 and 5 ask no language model and must stay that way.

`enhance` was added on 2026-08-22 and this line used to read "only two are AI".
It was operator-triggered only until Finished clips (2026-12-18) made its spelling
mode automatic there. Both modes and `emphasis` earn their place because they
cannot cross the line that matters: they return text and nothing else, so they can
change what a clip reads and can never move a cut. Acoustic boundaries still come from Whisper alone.

### Device selection (stage 2)

`--device auto` / `"device": "auto"` is the default: it asks CTranslate2 how many
CUDA devices it can use and picks `cuda` if any, `cpu` otherwise. Naming a device
explicitly is honoured and will **not** fall back — asking for `cuda` and
silently getting `cpu` turns a benchmark into a lie.

Availability and usability are separate questions, so there are two layers:

- `resolve_device()` asks CTranslate2, not `nvidia-smi`. A card the installed
  CTranslate2 cannot target (compute capability, driver mismatch) is not a usable
  device, and only the engine knows that.
- `transcribe()` wraps the whole of `_transcribe_on` — model construction AND
  consuming the segment generator — in a try/except, because a device can pass
  the availability check and still fail to load, and faster-whisper builds
  happily on a GPU whose CUDA libraries are missing: the real failure only
  surfaces lazily, on the first encode, which happens while iterating segments.
  A guard around construction alone never sees that, which is why the fallback
  wraps the full call rather than being its own construction-only layer. Under
  `auto` that falls back to CPU with the reason logged; under an explicit
  `cuda` it raises.

The device actually used is recorded on the `Transcript`, echoed in the job record
and `GET /jobs/{id}`, and reported up front by `/healthz` (`cuda_devices`,
`transcribe_device`) — so you can tell *before* submitting an hour of audio
whether it will run on a GPU or crawl. It is deliberately **not** part of the
transcript cache key: a CPU and a GPU transcript of the same audio are
interchangeable enough that re-transcribing after a fallback would be waste.

CPU with `large-v3` is slow enough to warrant the warning stage 2 logs;
`--whisper small` is far quicker if the quality bar allows.

### The graphics card in stage 5

`QATF_ENCODER` (`auto` | `gpu` | `cpu`, default `auto`) follows the same rules: `auto`
encodes a real frame once to find out, `gpu` never falls back, and `/healthz` reports
`encode_device`. Every encode goes through `encode.run_encode`, which sends what NVENC
cannot take (H.264 in 10-bit or over 4096 px) to the CPU and, under `auto`, a failed
encode too, with a log line. `MOTION_GPU=1` does the same for the template: Chrome
draws on the card, and a clip that fails there is drawn again in software.

```text
                                       CPU       GPU
captions-only, 37.6 s at 1080p        98.3 s     9.7 s
Finished, the same clip            332-338 s    72.8 s    (CPU: a 36.8 s clip)
motion container's memory            7.7 GiB   2.7 GB
```

- **`cq = crf + 6`** is measured, in `encode.GPU_CQ_OFFSET` and again in
  `qatf-motion/server/gpu.mjs`. Change both or neither. Files are ~17% larger.
- **No `-hwaccel`.** Decoding an 8K source on the card was 1.7x slower.
- **Mesa and ANGLE fall back to software without an error.** Read the service's
  `drawing with:` log line; nothing else tells you.
- **Three pages at once.** Eight crashed one run in three on 12 GB.
- The suites force `QATF_ENCODER=cpu` in `_harness.py`.

### Transcription quality (stage 2) — measured on real Arabic

Three levers, in order of how much they moved a 12-minute Egyptian-Arabic file
recorded in a moving car. Tracked-error count across the whole transcript:

```text
nothing                       23 wrong,  8 right, 15 wrong after 300s
+ --vocab (hotwords)          19 wrong, 22 right, 14 wrong after 300s
+ --denoise + tuned vocab      7 wrong, 32 right,  5 wrong after 300s
+ --fixups                     3 wrong, 33 right,  1 wrong after 300s
```

- **`--vocab` (faster-whisper `hotwords`)** is the main lever. Write the terms
  the way you want them spelled back. `prompts/ar-tech.txt` is the working list.
- **`--prompt` (`initial_prompt`) seeds only the FIRST ~30s** and then decays.
  It looks excellent on a short clip and does nothing to a long one — see the
  measurement trap below. Prefer `--vocab`.
- **`--denoise`** (speech band + `afftdn`) took 15 → 11 on its own and is ~20%
  *faster*, because a cleaner signal makes the decoder fall back to higher
  temperatures less often. Worth it on any field audio.
- **`--fixups`** is the last resort for words the vocabulary will not take
  (`بايسون` → `بايثون`: the speaker really does say it that way, so Whisper is
  spelling what it heard). Substitutions touch `Word.text` only — **never
  timestamps** — so a spelling fix can change what a caption reads and can never
  move a cut. Applied on read, not baked into the cache.
- **Per-word corrections** (`edits.py`) are the floor under all of it, for the
  errors a substitution structurally cannot reach: a word misheard once where the
  same string is correct elsewhere. `من` → `مين` is unfixable by rule — `من` is
  one of the most common words in Arabic. Keyed by position, stored as an overlay
  in the `word_edits` table of `<work>/qatf.db`, applied on read. For the CLI,
  `<work>/word-edits.json` is still the interface — there is no flag — imported
  into that table and re-imported whenever the file's mtime moves, so editing
  it again after the first run keeps working. `PUT /jobs/{id}/transcript`
  refuses any submission that changes the word count or a timing, so the
  invariant is enforced by the contract, not by discipline. Each correction
  records the text it replaced; if the transcript moves underneath it (different
  Whisper size, `--denoise` toggled) it goes **stale** and is reported rather than
  landing on an unrelated word.

**The overlay is never merged into the cache**, and that is not only about cost:
the cache has to keep saying what Whisper *actually* produced. The moment a
corrected transcript is indistinguishable from a raw one, every number in the
table above becomes unreproducible.

Tested and rejected, so nobody repeats them: `condition_on_previous_text=False`
(no effect alone, worse combined), `beam_size` 8/10 (worse *and* 50% slower),
`dynaudnorm` (correct terms 24 → 13).

**The measurement trap.** The first attempt scored `initial_prompt` on a 70s
slice starting at 395s and reported 14 errors → 0. The slice *began* where the
prompt was applied. On the full file the same audio sits 6.6 minutes in and the
errors came straight back. Score seeding parameters over the whole file, and
report the error count past 300s separately — otherwise a fix that only works
near t=0 looks like a win. Also watch the word count: a config that "reduces
errors" by dropping speech must be visible as a drop in words.

Whisper's 448-token context is shared between the seed and decoding. Overrun it
and faster-whisper dies with `ValueError: The maximum decoding length must be > 0`,
which names neither the vocabulary nor the limit. `check_seed_budget` rejects it
up front instead.

### Stage 0 and stage 2' — a YouTube URL, and captions instead of Whisper

`POST /jobs/url`, or a URL as the CLI's positional argument. Stage 0 downloads
to the job's `source/` directory and rewrites `video` to a local path, so stages
1-5 never learn a URL was involved. A new **source** must not become a new
pipeline.

**The URL is a trust boundary, and a new kind for this project.** `media_root`
bounds which *files* a request may name; nothing bounded which *URLs* it could,
because until now none could. yt-dlp reads `file://` and carries extractors for a
thousand sites, so an unvalidated string is a local-file read and an
outbound-request primitive in one field. `fetch.validate_url` allows https only,
on an exact-host allowlist, refusing userinfo (`https://youtube.com@evil/x`
resolves to `evil`) and ports. **Exact match, never `.endswith`** — that is how
`youtube.com.evil.net` gets in. It is enforced in `pipeline/`, and *again* in the
router so a refusal is a synchronous 403 rather than a 202 and a job that dies on
a worker thread. The suite caught that one: the first version returned 202 for
`file:///etc/passwd`.

**What a caption track actually gives you**, measured on the real 12-minute
Arabic video (724s) against a large-v3 run of the same audio:

```text
                     YouTube ASR   Whisper large-v3
words                       1637               1569
wpm                        135.9              130.5
repetition loops               0                  0
tracked terms            2✓ / 4✗            0✓ / 6✗
cost                  173 KB, ~2s          18m43s CPU
```

Two caveats, and both matter more than the table:

- **That Whisper run used no `hotwords`.** The vocabulary is the main quality
  lever (23 wrong → 19, and → 7 with denoise), so this is YouTube beating an
  *unoptimised* Whisper. A rematch against `prompts/ar-tech.txt` has not been run.
- **`json3` carries `tOffsetMs` — a START — and no end anywhere.** So a caption
  word's `end` is the *next* word's start: an upper bound, not a measurement.

That second point is the whole design. `Transcript.timing_source` records it,
survives the cache (schema v4) and the plan round trip, and `cuts.tail_for`
reads it to drop `SNAP_TAIL` to **zero**. Adding 0.35s to an upper bound does not
extend into silence — it extends past the point the next word already started,
slicing its first phoneme. That is the mid-syllable cut the core invariant exists
to prevent, and nothing downstream could see it: the plan looks right, the
durations look right, only listening reveals it.

A hand-uploaded caption track is line-level, has no per-word offsets, and is
**refused** for this purpose — `subs.has_word_timings` is the gate. The job then
falls back to Whisper and says so. That fallback is deliberately a log, not a
failure, unlike `--device cuda` and `--reframe track`: those two refuse because
they have no better alternative to fall back *to*, whereas here the fallback is a
fall *up* in quality and costs only time.

`subs.py` imports no network client and parses a document, so it is testable from
a fixture with no yt-dlp and no network — same split as `select.parse_response`.
Rolling `aAppend` events need no special handling, which is measured rather than
assumed: of 454 events, 226 carry `aAppend` and all 226 hold only blank segments.

**Download progress: `fetch.progress_hook` builds it, `worker.fetch_reporter`
consumes it.** The split is the layer arrow — `pipeline` may not import `jobs`,
so `download()` takes an `on_progress` callable and the half that knows what a
store is lives in `jobs/`. Four things there are not obvious, and each one was a
bug before it was a rule:

- **A merged DASH fetch downloads two files**, video then audio, and
  `downloaded_bytes` restarts at zero between them. A percentage taken straight
  off the event runs 0→100 twice. `file_index` exists so a consumer can *name*
  the part instead of smoothing the reset into a fake monotonic number.
- **`total_bytes` may be yt-dlp's estimate**, which a real download can
  overshoot, and it is None when nothing knows. Clamp a bar, never the bytes.
- **The closing reading bypasses the write throttle.** Writes are coalesced to
  one a second because yt-dlp reports per chunk and every `store.update` is a
  transaction — which means the last `downloading` event before a file completes
  is exactly the one dropped. Without the bypass a finished job's record sits
  forever claiming 412 MB of 1.1 GB. A stale number reads as authoritative, so
  it is worse than none.
- **Nothing raised by the callback escapes the hook.** yt-dlp calls it inside
  the download loop, so an exception there aborts the fetch: a failure to
  *report* progress would cost the video.

`smoke_api.py`'s `fake_download` **calls** the callback rather than merely
accepting the kwarg. Faking only the signature is how this wiring rots silently
— that fake is the one place the path runs without a network.

### Reframe: crop keeps ~3x the subject pixels

On a 16:9 source, `blur` scales the whole frame to 1080 wide — a 3840x2160
source becomes **1080x608** sitting in a 1920-tall frame, so the subject
occupies a third of the height at a fifth of its original resolution. `crop`
takes a 1215x2160 centre slice and scales it to 1080x1920: nearly native, full
frame. Measured on the same clip at the same CRF, crop carries **2.1x the
bitrate** because there is genuinely that much more detail to encode.

`blur` is also **1.8x slower to render** (4.65s vs 2.59s on the same clip) —
`gblur=sigma=32` over a full 1080x1920 frame. So it is slower *and* softer.

`crop` is the default and is right for a centred talking head. Reach for `blur`
only when the framing genuinely needs the full width — and know what it costs.

`track` is `crop` with a moving x, so it carries the same subject pixels and
costs the same to encode; the extra cost is stage 4b, which is linear in
`--track-tier`. It is a third mode rather than a change to `crop` deliberately:
every number above was measured against the two static graphs, and a mode that
did not exist cannot invalidate them. Read open risk #2 before promising anything
about it.

### YouTube-style pill captions (stage 5a)

`caption_style: "box" | "pill" | "marker" | "youtube" | "pop"` (CLI:
`--caption-style`), default **`box`**. Every style but `pop` is a *look*
(`core/constants.py::CAPTION_LOOKS`, a `CaptionLook` recipe each) rendered by
one engine, `captions.build_ass_look`: every word positioned absolutely, the
spoken one marked — a dark line box with the word in yellow (`box`), a saffron
capsule (`pill`), a yellow highlighter (`marker`), or the original
no-outline pill (`youtube`). This is the first word-level caption system this
project has that works **on Arabic**, which is the differentiator against every
English-first competitor (Opus Clip, Klap, Vizard, Submagic, Choppity, quso,
2short).

**The looks were chosen by eye on 2026-10-17**, from eight real renders of the
same eight seconds of a 4K Arabic job, each modelled on a published short-form
pattern (Hormozi highlight, CapCut box and glow, Submagic box styles, one-word
hooks, a minimal phrase style). Four rejected looks are named in the
`CAPTION_LOOKS` comment so nobody rebuilds them blind. Rules every look keeps,
each one a bug a real render showed: the line is centred **70% down** the
frame, above TikTok's and Shorts' buttons (the first pill sat at ~81%, under
them; 66% sat mid-chest and was moved down on request; 74% touched TikTok's
line — Reels covers its bottom 35%, so there the line overlaps at any of
these); `gap` clears the highlight's overhang (one build spaced
words 8px apart under an 18px pill, and every pill covered its neighbour); a
highlight shorter than **0.15s** is not shown (about one Arabic word in ten is
under 0.12s, and a three-frame highlight reads as flicker); and a word ending
in a tatweel — YouTube's mark for a cut-off stutter, `كـ كـ طبيعتنا` — is not
captioned, though it keeps its timings. Adding a look is a row in
`CAPTION_LOOKS`, a key in `CAPTION_STYLES`, the schema's `Literal` and the UI's
`OFFERED_CAPTION_STYLES`; checks pin the first three together.

**Why absolute positioning, not a fix to the old style.** "The RTL caption
bug" below is a hard limit of the old approach, not a bug with headroom left in
it: any override tag inside a multi-word `Dialogue` line gives libass a reason
to split it into an independently-reordered bidi run, and nothing short of
owning line layout ourselves removes that surface. Giving every word its own
`Dialogue` event leaves no multi-word run for a tag to split — bidi has
nothing left to reorder. The price is that libass stops laying out the line
for us, which is what the new `pipeline/textlayout.py` module is for: it
measures words and solves a line into boxes, and `captions.build_ass_youtube`
turns those boxes into three `Dialogue` events per word (dimmed base layer,
capsule, bright active word) plus a `\p1` capsule drawing. Full mechanism,
including the false-pass traps that apply here too, is in "The RTL caption
bug" below.

**Measurement, not `Pillow`.** Advances and ink extents come from `uharfbuzz`
— the exact shaping engine libass itself uses to draw the frame — via a font
file resolved by `fc-match -f "%{file}"`, the same tool `installed_fonts`
already depends on. Both are behind the `captions` extra (`uharfbuzz>=0.39`,
in `all`); Pillow+Raqm was rejected because Raqm is only present if Pillow was
*built* with libraqm, and when it is not, Pillow falls back to BASIC layout and
gets Arabic advances wrong **without erroring** — silent-and-wrong on the
Arabic path is this project's worst failure mode, and shaping with a different
engine than the one that draws the frame reopens exactly the gap approach 1
depends on staying closed. **Licence checked, not assumed**: uharfbuzz is
Apache-2.0; the HarfBuzz it wraps is the Old MIT License — both permissive,
neither the AGPL-3.0/non-commercial-weights problem that ruled out
ultralytics/insightface for stage 4b.

**Contrast is computed, not eyeballed** — one of the few caption decisions
arithmetic can settle without a render:

```text
white on #E8A317 (the existing highlight yellow)   2.17:1   below even the 3:1 large-text floor
white on #B4560A (the chosen pill fill)            4.91:1   clears 4.5:1, lets the active word drop its outline
white on #A34708 (considered, rejected)            6.07:1   stops reading as the product's accent
```

The existing highlight yellow would need to keep its outline to stay legible,
and outline-on-pill is the muddy combination — worse on Arabic than Latin,
since Naskh and the sans Arabic faces have finer connected strokes than Latin
and a heavy outline thickens the joins until letterforms bleed together (the
reason the caption stroke itself was already cut from 7px to 4px). Deepening
only the pill (`PILL_FILL = "#B4560A"`) keeps every other property — constant
white text, saffron family — and buys enough contrast for the active word to
drop its outline entirely; `smoke_pipeline.py` computes this ratio from the
constant with the actual WCAG relative-luminance formula, not a pinned literal,
so a future edit to `PILL_FILL` that quietly weakens the contrast fails the
suite instead of only disagreeing with a comment.

**The capsule is sized from ink, not the line box — and getting this wrong
produces circles, not rectangles.** Noto Sans Arabic's `hhea` line box reserves
room for diacritics almost no word carries, so at `FONT_SIZE` 64 the line box
is roughly 1.9x the ink a real line puts on screen. Sizing the capsule from the
line box makes every capsule twice as tall as it should be — and because the
capsule's minimum width is clamped to its own height (so the rounded ends of a
short word cannot invert), an over-tall capsule forces every short word to
render as a circle instead of a pill. Both symptoms were one bug: measuring
`ink_extents` per line, not the font's reserved box, fixed both at once.
Font-metric numbers are in `docs/quality.md`.

**`CAPTION_MAX_CHARS` is retired on this path, not fixed.** It was always a
*proxy* for width — its own comment warns it must move with `FONT_SIZE`, from a
"roughly half the em" estimate — and measuring the real advance shows the
proxy has drifted about 20% optimistic. The `youtube` path chunks by measured
width instead (`textlayout.chunk_by_width`); `CAPTION_MAX_CHARS` stays exactly
as it was for `pop`, which is untouched by any of this — every measured number
elsewhere in this file that depends on `pop` still holds.

**Fallback is a warning, never a refusal** — the `font_warning` policy, not the
`--device cuda` policy, because there is a correct alternative to fall back to
here and it is a rendered-and-verified path (`pop`). `captions.resolve_style`
needs uharfbuzz importable **and** a font file resolvable for the requested
family; if either is missing it logs why, renders `pop`, and reports the style
actually used — same discipline as `transcribe_device` under `device: auto`.
`GET /healthz` gains `caption_pill_ready` so an operator can tell **before**
submitting whether the pill path will silently degrade on this host, the same
job `cuda_devices` and `transcribe_device` already do for stage 2.

**Verified by rendering, the same way the original RTL bug was found.**
`tests/verify_render.py`'s fixture C walks the active capsule along a rendered
line and tracks its horizontal centroid — English must sweep left to right,
Arabic must sweep right to left, and the `pop` style (rendered as its own
control) must show no pill movement at all, because a control that cannot fail
measures nothing. All three held, **in a container** (ffmpeg + fontconfig +
Noto + uharfbuzz) against a synthetic transcript — not yet through the real job
pipeline on real video, and not yet against real Whisper Arabic word timings.
See "Verification status" below for exactly what that does and does not cover.

### Performance — measured, and mostly negative results

Synthetic 1080p source, 4 clips x 18s to 1080x1920, 16 cores. Ratios transfer;
absolute times do not.

```text
sequential, -preset medium (current)   10.42s
4 concurrent, -preset medium            8.63s   1.21x
sequential, -preset veryfast            6.62s   1.57x
```

**`-preset` is the only real lever in stage 5 on a CPU** (a card is 10x, above). Now a flag on both front ends,
defaulting to `medium` — a clip is rendered once and watched many times, so the
default must not trade quality for minutes.

```text
preset       h264      h265    h265/h264
medium      2.67s     8.18s      3.06x
veryfast    1.57s     5.09s      3.25x
```

Four things that look worth optimizing and are not:

- **Parallel clip rendering: 1.21x.** The render is x264-encode-bound and x264
  already saturates the machine. Not worth a pool that would fight
  `QATF_WORKERS`, GPU memory and the cancel checkpoint between clips.
- **The filter chain.** The `ass` filter is 2.1% of a render; `flags=lanczos`
  measured *faster* than bicubic; `+faststart` is free. Leave all three.
- **Stage 4 and 5a.** On a 27,000-word transcript with a 20-clip plan: `snap`
  x20 is 95ms, `build_ass` x20 is 48ms for `pop`. `snap`'s two linear scans per
  clip are the obvious `bisect` target and converting them would buy nothing
  while adding a sorted-input assumption to the function that guards the core
  invariant. **Re-measured for `youtube`**, which was flagged as a risk before
  it landed (three `Dialogue` events per word instead of one cue per several
  words) — measured on a synthetic transcript in the same container as the
  render sweep above (ffmpeg + fontconfig + Noto + uharfbuzz), not necessarily
  the host the `48ms` figure came from, whose environment was never recorded:
  `build_ass` x20 is 140-158ms across four runs on the same transcript, against
  `pop` re-measured in that same container run at 47ms — roughly 3x, the
  event-count rise the design predicted, not a surprise. Still two orders of
  magnitude under a job's dominant costs (stage 2, stage 5's encoder), so the
  headroom does transfer regardless.
- **`model_construct` in `to_response`.** It is *slower* than full validation
  (10.3us vs 6.9us) — it still builds the model.

Where the API time actually goes, and both are now fixed:

- **`GET /jobs` stat()ed every clip on every request** — 75% of its cost, scaling
  with job count on the endpoint clients poll. The worker records each size when
  it writes the file; marginal cost fell ~180us -> 12-20us per job.
- **`/healthz` spawned an ffmpeg process per request.** p99 was over a second
  under load, twenty times `GET /jobs/{id}`. Two obvious fixes both failed: a
  plain TTL cache still lets a cold-cache herd spawn 24 probes (p99 114ms), and a
  lock around the probe made it *worse* (p99 199ms, max 357ms) because 23 threads
  then block on one slow thing. **Serialising a slow thing is not removing it.**
  The probe is primed at startup and served stale-while-refreshing; the handler is
  now ~1ms.

Both regressions are pinned by `tests/load_api.py`, which fails on them.

**Stage 2 dominates a job by an order of magnitude and is untuned** beyond
`vad_filter=True`. faster-whisper >=1.0 ships `BatchedInferencePipeline`
(documented 4-12x on GPU, unmeasured here, not used). Measure that before
optimizing anything else.

### Output resolution and codec

```bash
--resolution 1080p|1440p|4k|WxH|source     # default 1080p
--codec h264|h265                          # default h265
--preset veryslow..ultrafast               # default medium — THE render lever
--10bit                                    # needs a 10-bit source
```

`--resolution source` resolves per-video: it probes the input and picks the size
that resamples least. A 3840x2160 source in `crop` mode gives **1214x2160** —
the crop region at native pixels, no scaling at all. In `blur` mode the same
source gives 3840x6826, which is enormous and no platform accepts; `source` is
really only sensible with `crop`.

Platforms deliver 1080x1920 whatever you upload, so higher resolutions buy
archival fidelity and re-edit headroom, not a better viewer experience.

**H.265 is the default** — ~40% smaller at equal quality, the better archive,
and measured **3.06x libx264 at the same preset**. That is why `--preset` exists;
`h265 veryfast` gets 1.61x back. YouTube accepts HEVC; some Instagram and TikTok
upload paths still prefer H.264, so `--codec h264` is one flag away.

**H.265 must be tagged `hvc1`.** Without `-tag:v hvc1` the file is perfectly
valid and QuickTime, Safari and iOS all silently refuse to open it. `CODECS`
sets it; do not remove it.

`--10bit` is worth it from ProRes (4:2:2 10-bit): the extra precision suppresses
banding in skies and skin even though delivery chroma is still 4:2:0. It narrows
device compatibility, so it is opt-in.

### Core invariant — do not violate

**The model never emits precise timing.** It sees the transcript in ~12s blocks
(`select.build_transcript_blocks`) and returns `MM:SS`. Stage 4 (`cuts.snap`)
then moves those onto real word start/end times from Whisper.

If you are ever tempted to ask the model for millisecond timestamps, or to skip
`snap` because the model's numbers "look fine" — don't. The model will confabulate
sub-second values it has no way to know, and clips will open mid-syllable. Semantic
boundaries come from the model; acoustic boundaries come from Whisper. Never mix.

This applies to **hand-edited plans too**, which is why `PUT /jobs/{id}/plan` and
`--plan` re-snap by default. A human typing `"start": 20.0` is making the same kind
of semantic guess the model makes.

Because of that default, **`snap` must stay idempotent** — the round trip runs it
over its own output, so a value it already produced has to be a fixed point. It
was not: `SNAP_TAIL` is 0.35s while Arabic word ends measure ~0.45s apart, so the
re-search landed on the *next* word and every edit-and-resubmit cycle pushed the
end out ~0.5s. Five round trips grew a real clip from 56.70s to 59.21s — a clip
chosen to sit under 60s crossing it, silently, with nothing in the diff to show
for it. `snap` also returns a **new** `Clip` rather than rewriting the caller's:
the first test written for that drift compared `before` with `after` and saw
nothing, because the in-place mutation had made them one object.

Corollary: clip quality problems are usually a stage-3 prompt issue. Clip *edge*
problems are always a stage-4 issue. Diagnose them separately.

---

## Finished clips

`finish: "captions" | "template"` (CLI `--finish`), default **`captions`**: today's
single ffmpeg pass, untouched. `template` makes each clip ready to post: an
opening title card, captions with a pill that slides from word to word, zooms at
pauses, up to two **big lines** (short phrases that fill the screen as they are
spoken), music, and an end card. The look was approved on one test clip on
2026-12-18 and its source is kept in `qatf-motion/reference/` to compare against.
The design and its reasons:
`docs/superpowers/specs/2026-12-18-finished-clips-design.md`.

```text
2f  enhance.spell   fix spelling, once per job             a model, text only
2g  emphasis.ask    big lines + the title's highlight      a model, text only
    ... both before `planned`, or at render start on a job switched to Finished later
5d  finish.py       cut + reframe at 1.2x, voice to -16 LUFS, pauses, face, manifest
5e  motion.py       POST the manifest to qatf-motion, which draws and encodes
5f  finish.py       stream-copy + hvc1 + BT.709, music mixed under the voice
```

The **manifest** is the one JSON document that crosses to `qatf-motion`: relative
file names, the clip's words and pauses, the title, the phrases as word indexes.

### It has failed if any of these happen, even if it works

- **qatf needs Remotion.** Captions-only stays the default and must pass every
  check on a machine with no Node, no Chrome and no motion service.
- **The template moves a cut**, or **a model emits a timing**. `cuts.snap` owns the
  boundaries. Both calls return text, and every time comes from Whisper's words.
- **A silent fallback.** `finish_used` says which look was rendered and
  `finish_note` says why, for the whole job or for the clips it names.
- **A clip an iPhone cannot open.** Remotion tags H.265 `hev1`; 5f retags it `hvc1`.
- **A render that needs the internet.** Chrome, the bundle and the font are in the
  image. One exception: a Remotion company key makes each render report usage.
  Never hard-code `"free-license"`; it would claim that every deployer qualifies.

### Rules that are easy to break

- **Spoken words outrank a big line.** Every captioned word outside a big line is
  on screen for at least `CAPTION_HOLD` (0.5 s). When time is short,
  `schedule.mjs` gives way in this order: captions start late and catch up, then
  words are regrouped, then the big line gives up its `BIG_HOLD` (0.5 s after its
  last word lands), then the phrase is dropped back into the captions. A dropped
  phrase loses its dimming and its music hit too, because the template, the
  dimming and the composer all read `keptEmphasis`. A caption and a big line are
  never up together.
- **The opening leaves in the first pause between 2 s and 5 s, else at 2.5 s.** A
  phrase whose first word starts before that gets no big line and no hit.
- **Pauses are silences plus the gaps between Whisper's words**
  (`finish.with_word_gaps`). A car is louder than `PAUSE_DB`, so silence detection
  alone found none there and the template never moved. A caption-track job has no
  word ends, so it gets silences only.
- **Phrases are stored as text and found again at every render**, so a re-snap
  cannot point one at the wrong words. `emphasis: null` means never asked; `[]`
  means asked, or cleared by a person, and stays empty.
- **The spelling guard decides, not the prompt** (`enhance.validate_spelling`): one
  token in, one token out, the same `arabic.spelling_key`, no added vowel mark but
  tanween fath. A hand edit always wins, and a fix a person undid is not made
  again. It cannot fix a misheard word, and a few families hold two real words
  (على/علي, أن/إن), so every fix is stored as `by: "spelling"`, shown, and undoable.
- **Titles are written in the language spoken in the video** (owner's decision),
  so an Arabic video gives files named `NN-clip.mp4`. `title_direction` follows the
  title, not the clip, and is a **required** manifest field: deploy the backend and
  `qatf-motion` together, or every Finished clip is refused and falls back.
- **`POST /render` changes only the options it is sent.** They are merged over the
  job's own and the result is checked before any clip is deleted, so no body, or
  `{}`, renders the job as it is. Every request model that carries options refuses a
  field it does not know (`schemas.OptionsIn`); `JobOptions` itself must not, because
  stored records are read through it.
- **A big line left out is reported, never dropped in silence.** The service's `done`
  line carries `phrases` (`shown`, `title` or `captions`, in manifest order);
  `finish.py` adds the ones it could not place and names clip and reason in
  `finish_note`, never the phrase. Such a clip is still Finished.
- **The title's highlight is resolved once**, by `emphasis.accent_run`: whole words by
  `token_key`, returned as the title's own text with its punctuation. The template
  splits at that run and the editor's warning mirrors the same rule.
- The API falls back to captions-only when the service is not ready. The CLI does
  too, but **refuses** up front without `QATF_MOTION_ROOT` or with `-o` outside it:
  nothing correct can be done there.
- `source` and any `WxH` but the named sizes written out render at 1080p, 10-bit
  renders as 8-bit, and `--preset` applies to H.264 only. The first two are noted on
  the job.

### Measured

Full conditions in `docs/quality.md`, "Finished clips".

```text
1080p            3.6x a captions-only render     motion container peaks at  7.7 GiB
4K               4.4-4.5x                        14.3 GiB
one encode       VMAF 97.6, against 97.2 for H.264 then x265
spelling         21 of 511 words changed, 21 right, 0 refused
last row of a big line, fully visible            0.00-0.29 s before, 0.53 s after
caption lag behind speech, worst on that job     0.83 s
```

About 96% of a Finished clip is Chrome drawing frames, so `--preset` is not the
lever here. These are CPU figures; the card's are under "The graphics card in stage 5".

---

## Stage 3 providers

Stage 3 is the only language-model call in a captions-only job (a Finished job adds
two text-only ones, through the same provider), and its contract is one line:
transcript in, JSON clip list out. That is what makes the provider swappable —
and it bounds the blast radius. **A provider swap cannot affect cut accuracy or
rendering**, because stages 1, 4 and 5 are model-free. It changes only *which
passages* get picked.

```bash
QATF_LLM_PROVIDER=anthropic   # openai | kimi | glm | ollama | vllm | openrouter
QATF_LLM_MODEL=...            # override the preset's default model
QATF_LLM_BASE_URL=...         # point a preset at another host (proxy, self-host)
```

Two SDK families, deliberately: the official `anthropic` SDK for Claude, and the
`openai` SDK for everything OpenAI-compatible. **Never route Claude through an
OpenAI-compatible shim** — it costs schema-constrained output, adaptive thinking
and prompt caching of the transcript prefix, all of which this stage uses.

### Structured output is three tiers, not a boolean

| Tier | Providers | What you get |
| --- | --- | --- |
| `json_schema` | Anthropic, OpenAI, vLLM | Constrained decoding. Malformed output is impossible. |
| `json_object` | Kimi, GLM, Ollama, OpenRouter | Valid JSON guaranteed, shape is not. |
| `prompt_only` | anything else | Nothing but the prompt. |

`parse_response` is the layer every tier shares, which is why it stays defensive
(fence stripping, wrapper-key tolerance, bare-array fallback) even though the top
tier makes it redundant. Deleting that defence would break the bottom two tiers
silently, at selection time, on someone else's video.

The requested shape is `{"clips": [...]}` and not a bare array because **OpenAI
strict mode rejects an array at the schema root**. A bare array is still accepted
on parse, since json_object-only providers routinely drop the wrapper.

### Capabilities are declared, never probed

A rejected parameter is a 400, not a graceful degrade. Claude Opus 5 and the
GPT-5 family both reject `temperature`; the GPT-5 family renamed `max_tokens` to
`max_completion_tokens` and rejects the old name. So `Capabilities` on each
preset states what may be sent, and the abstraction never blanket-forwards a
parameter. Adding a vendor should be **a row in `presets.py`**, not a subclass.

### Thinking is a toggle, and off never means "disabled" on a must-reason model

`llm_thinking` (default **on**; `QATF_LLM_THINKING`, the Settings page switch).
It exists because the OpenRouter preset used to send `reasoning: {enabled:
false}` unconditionally, and a saved `llm_model=openai/gpt-5` failed every job
at stage 3 — after the full transcription — with `400 Reasoning is mandatory
for this endpoint and cannot be disabled`. Measured through OpenRouter on
2026-10-16 with a trivial JSON prompt:

```text
reasoning sent          openai/gpt-5       anthropic/claude-opus-5
enabled: false          400                ok, 0 reasoning tokens
effort: none            400                ok, 0
effort: minimal         ok, 0              ok, 0
effort: low             ok, 0              ok, 0
effort: medium          ok, 128            ok, 17
```

On the real 1,977-word Arabic transcript of the job that failed, gpt-5 with
thinking on returned 8 clips, all 8 in range after snap.

| Thinking | OpenRouter | Anthropic direct | GPT-5 direct |
| --- | --- | --- | --- |
| on | `reasoning: {effort: llm_effort}` | `thinking: adaptive` + effort | `reasoning_effort: llm_effort` |
| off | `reasoning: {enabled: false}` | effort `low`, no `thinking` | `reasoning_effort: low` |

Off on OpenRouter is byte-for-byte the old request, because it is what fixed
the measured `qwen3-8b` narration failure (`docs/providers.md`). Off on
Anthropic is **never** `{type: "disabled"}`: a 400 on Opus 5.5 / Sonnet 5.5 at
every effort, and where accepted it makes reasoning leak into the visible
answer. A model that refuses off raises `ThinkingRequired`, whose message names
the setting — the provider's error is replaced, never retried, so capabilities
are still declared and not probed. `PUT /settings` takes only a JSON boolean
here: the string `"false"` stored as-is reads truthy and would leave it ON.

Where a vendor's support is ambiguous the preset is deliberately pessimistic:
over-claiming fails the request, under-claiming just leans on `parse_response`.
Ollama is pinned to `json_object` for a sharper reason — it *ignores* unknown
fields rather than erroring, so a `json_schema` request there would silently
produce unconstrained output, which is worse than a failure.

### Self-hosting: what actually fits

`docker compose --profile ollama up` (easy) or `--profile vllm up` (guided
decoding, so `json_schema` is real). Both pull GLM-4-9B, which runs on one
16-24GB GPU quantised.

**Kimi K2 is ~1T parameters and does not self-host on a consumer GPU.** Use the
hosted Moonshot API or OpenRouter. Anyone who reads "open-source model" as
"therefore local" will burn an afternoon on this.

### Open question: Arabic selection quality

The provider roster is untested against the thing this project exists for.
GLM and Kimi are strongest on Chinese and English; their Arabic *judgment* —
picking a self-contained passage, hearing a hook — is unmeasured. Claude and GPT
are the safer assumption there, and that is an assumption, not a measurement.
Before switching the Arabic path to an open model, A/B it on the same transcript
and read the clips. `--plan-only` makes that cheap: same cached transcript, two
providers, diff the two plan.json files.

**One data point now exists, and it is not about judgment.** `ollama:qwen3:14b`
on the real 12-minute Arabic transcript, `--clips 8 --min-len 30 --max-len 75`,
returned 8 well-formed clips of which **1** survived the duration filter. Seven
came back at 23.7–25.4s: `BLOCK_SECONDS` labels that prompt in 12s blocks, and
the model was picking a number of transcript LINES and copying their labels
rather than subtracting one timestamp from the other. Not truncation
(`truncated = 0` at 6503 of 32768 tokens), not parsing — the clips were refused
downstream by the duration filter (now `cuts.classify_duration`, which flags
instead). Reproduced on two jobs, `ca52ad57b0b4` and
`4126b12169dd`. Measurement in `docs/quality.md`.

So there are now **two** questions about a small local model here, and the
cheaper one comes first: can it hold a duration at all? Count the clips that
survive the filter before spending any effort reading them for judgment. A
provider that returns 8 and lands 1 looks like a success at every layer that
only counts responses — which is why the refused clips are now reported in
`out_of_range` on every clip rather than only reaching the log.

**And the cause is the PROMPT, not the model size.** Measured on
`qwen3-235b-a22b`: labelling each transcript block with the span it covers
(`[MM:SS-MM:SS]`) instead of only its start took the same transcript from 2 of 8
in range to **8 of 8**, durations 36-50s. Scaling 8B -> 235B had bought exactly
one clip. `build_transcript_blocks` emits only block starts, so copying two
start labels is the only span the prompt format affords — the models were never
doing bad arithmetic, they had nothing to subtract.

**Implemented 2026-08-22**, and re-measured through the real `pick_clips` path:
8 of 8 in range, durations 37-52s. `build_transcript_blocks` now emits
`[MM:SS-MM:SS]`, a block's end being the next block's start. The core invariant
is untouched — the model still answers in `MM:SS` and stage 4 still snaps every
boundary onto a real word; it gets a better VIEW, not more authority. Numbers in
`docs/quality.md`.

---

## API shape

The pipeline takes minutes, so nothing is synchronous. Every start returns `202`
and a job id; the client polls `GET /jobs/{id}`.

```http
POST   /jobs                  start from a server-side path (sandboxed to media root)
POST   /jobs/upload           multipart; options is a JSON string form field
POST   /jobs/url              fetch a YouTube URL (stage 0). 403 off the allowlist
GET    /jobs                  list, optional ?state=
GET    /jobs/{id}             state, message, error, plan, outputs
POST   /jobs/{id}/cancel      cooperative
DELETE /jobs/{id}             refuses while running
GET    /jobs/{id}/transcript  words, as they will be captioned
PUT    /jobs/{id}/transcript  correct misheard words; text only, never timings
POST   /jobs/{id}/transcript/suggest  ask the model which words look misheard
GET    /jobs/{id}/plan
PUT    /jobs/{id}/plan        the hand-edit round trip; re-snaps unless snap:false
POST   /jobs/{id}/render      encode the current plan; replaces previous outputs
GET    /jobs/{id}/clips       + /{name} to download
GET    /healthz               reports whether ffmpeg is actually on PATH
GET    /settings              editable server settings + where each value came from
PUT    /settings              partial update; applies to the NEXT job
DELETE /settings/{key}        clear an override, fall back to the environment
```

### Settings precedence inverts, and only for eight keys

`GET/PUT/DELETE /settings` edit the stage-3 provider, model, base URL, effort,
thinking, max-tokens, timeout and `workers`. A **saved value beats the environment** —
the opposite of `core/dotenv.py`, where the real environment always wins.

That inversion is deliberate. `docker-compose.yaml` sets
`QATF_LLM_PROVIDER: "${QATF_LLM_PROVIDER:-anthropic}"`, so the variable is
**always present in the container** whether or not anyone set one. Under an
environment-wins rule a saved value could never take effect under Docker — the
only deployment — and the endpoint would look broken rather than opinionated.
`dotenv.py` is unchanged; a layer now sits *above* the environment for the eight
keys in `config.EDITABLE`. Clearing an override deletes the row and falls back.

Three things that bound it, none of them optional:

- **`media_root`, `data_dir`, `motion_url` and `motion_root` are not editable.** `media_root` is a security
  boundary, so an endpoint that can widen it is an endpoint that can switch the
  sandbox off. The allowlist is enforced on write *and* on read — a hand-edited
  row naming a non-editable key is inert.
- **API keys are never stored or returned.** Presets name a credential
  (`key_env`) and read it from the environment. `/healthz` reports `llm_ready`
  without exposing one; that stays the only signal.
- **`llm_base_url` is allowlisted** by `llm.validate_base_url`: a preset's own
  host, or a host resolving *entirely* to loopback/private. It decides who
  receives the transcript **and** the `Authorization` header on an API with no
  auth, so freely editable it is a one-request credential-exfiltration path.

Settings are read **per job**, not held on the store: `JobStore.settings_for_job()`
returns a fresh frozen snapshot, so a save cannot reach a run already in flight.
The job record reports the provider and model used, and a mid-run change would
make it describe a run that did not happen. `workers` is stored but flagged
`restart_required` — the pool is not resized with jobs in flight.

States: `queued → fetching → extracting → transcribing → selecting → planned →
rendering → done`, plus `failed` and `cancelled`. `fetching` only occurs on a
`source="youtube"` job and is its own state because it is the one stage whose
duration depends on somebody else's network. Set `auto_render: false` to stop at
`planned` for review.

Settings come from `qatf.config.Settings`; `create_app(settings=...)` takes an
explicit one, which is how the tests point at a scratch directory without
touching `os.environ`. Env names: `QATF_DATA_DIR`, `QATF_MEDIA_ROOT`,
`QATF_WORKERS`, `QATF_MAX_UPLOAD_MB`, `QATF_MODEL`, `QATF_HOST`, `QATF_PORT`,
`QATF_MOTION_URL`, `QATF_MOTION_ROOT`.

Routers raise `QatfError` subclasses and a single exception handler maps
`status_code`. Don't reintroduce per-case `HTTPException` mapping for domain
failures — HTTP concerns stay out of the pipeline entirely.

### Three things the job model does not do

Deliberate, given the dependency budget. Know them before promising anything:

- **Jobs do not survive a restart.** State is a row in `qatf.db`, but the worker
  is an in-process thread pool. On startup anything left running is marked
  `failed: interrupted by a server restart`. That is honest, not a bug — but it
  is the first thing to fix if this ever runs behind a real deployment.
- **Cancellation is cooperative.** The flag is checked between stages and between
  clips. It cannot interrupt an ffmpeg or Whisper call already in flight.
- **`QATF_WORKERS` defaults to 1.** Two concurrent `large-v3` loads fight over the
  same GPU. Raise it only for CPU-bound render-only work.

`media_root` is a security boundary, not a convenience: without it a `POST /jobs`
body naming `../../etc/passwd` would transcribe any file the process can read.
Absolute paths must still resolve inside it.

---

## The web UI

`qatf-frontend/` is a React SPA over the existing HTTP API — **purely additive;
no UI feature may require a backend change**, the same philosophy as "a provider
swap cannot affect cut accuracy". nginx serves the static build and proxies
`/api/*` to the backend with the prefix stripped, so the backend has no CORS and
never learns a proxy exists.

**The prefix strip is written out, not implicit.** `proxy_pass` names the
upstream through a variable (`set $qatf_upstream qatf`) with a `resolver`,
because a literal name is resolved once at config load and cached forever: one
`docker compose up -d --build qatf` gives the backend a new IP and every call
502s until the *frontend* is restarted too. Measured — old config 502, new 200,
against a backend moved 172.18.0.2 → .5. A variable in `proxy_pass` also
disables nginx's implicit URI rewriting, so the `rewrite ^/api/(.*)$ /$1 break`
above it is what strips the prefix now. Both halves are load-bearing; change one
and the backend starts seeing `/api/jobs`, which is a 404.
`client_max_body_size 0` + `proxy_request_buffering off` are load-bearing:
uploads are multi-GB, so the size check stays in FastAPI
(`QATF_MAX_UPLOAD_MB`) instead of being duplicated as a second, driftable
number in nginx. Know what that check is worth: `UploadFile` makes Starlette
spool the whole body to a temp file before the handler runs, so the limit is
enforced *after* the bytes land, not mid-stream. Neither front end bounds
ingress — see `docs/security.md`.

The UI enforces the core invariant by construction: the transcript editor has no
timing inputs, `PUT /plan` is always sent with `snap: true`, and the saved
response replaces the draft so the user sees where cuts actually landed.
Client-side rule mirrors live in `src/lib/rules.ts` and are exactly that —
mirrors for instant feedback; the server stays the authority on every one. A
mirror may only ever be *looser* than the server by accident, never stricter:
stricter refuses input the server would accept, which reads as a broken UI with
no error to explain it. `RUNNING_STATES` in `src/api/types.ts` exists for the
same reason — three components had each hand-rolled "is this job running?"
differently, and one of them locked the plan editor on failed jobs the API
would have let you fix.

**The video page is one card per clip** (`ClipCard`, drawn by `PlanEditor`): its
video once it is made, its title, times, big lines and download. Three rules, all in
`lib/clips.ts` and `lib/format.ts` so the suite can reach them:

- **A card shows a video only when the file is known to be that clip's**, which is
  in `rendering` and `done` alone. `PUT /plan` and `PUT /transcript` send a done job
  back to `planned` with its files kept, `queued` still holds the files a render is
  about to delete, and a job stopped before its render began holds them too. Nothing
  on the record tells that from a render stopped half way, so in those states the
  files are shown apart, as "made earlier", with no title or length from the list.
- **Times are typed as `M:SS.d`** and read by `parseSeconds`. A field nobody typed in
  keeps its exact number, so one decimal on screen cannot round a cut that was not
  edited. They are still guesses: `PUT /plan` is sent with `snap: true` as before.
- ***Save list* is off until something changed.** Saving sends a done job back to
  `planned`, and its videos off their cards with it.

**The server's words are one click away, never the first thing read.** `job.message`
and `job.error` are written for whoever runs the server (`[3/5] asking …`,
`SourceNotFetchable: …`). The page shows a plain sentence for the state
(`statusKind`) or the failure (`failureKind`, in `lib/display.ts`) and keeps the raw
text under *Technical details*. `failureKind` reads the `ClassName: message` shape
`worker._guard` writes; a class it does not know is `unknown`, never a guess. A new
error class that people will meet wants a row there and a sentence in both
dictionaries. A failed request is put into words by `problemText`: the server's
reason as it came, and the page's own sentence only when no answer arrived at all.

**Settings shows a list where the choices are fixed** (the AI service, from `/healthz`'s `providers`, and the effort), the four everyday settings first and the rest under *More settings*. A control is chosen from the value's own type (`lib/settings.ts`), and `toPatch` sends each value in that type: a number setting saved as text is how `llm_timeout` used to reach the server as a string. A value in use that is not in a list is still offered, so opening the page never changes a setting.

**Finished, in the UI.** New job offers *Captions only* or *Finished*, with the
channel handle and a music switch. While `motion_ready` is false, Finished cannot be
newly picked, and a job that already had it picked may still start. Each clip's card
shows its big lines and the title's highlight as text fields, never a time. The
transcript editor marks automatic spelling fixes, and putting the original word back
undoes one. The job page shows `finish_note` and the spelling counts. *Make clips
again* opens `RenderPanel`: the same `OptionsForm` with only the render options.
`lib/remake.ts` sends just the ones that were changed, and the page says so when the
clip list has edits that were not saved, because a render uses the saved list.

### Design system

One dark theme, warm rather than blue-gray, and the tokens at the top of
`src/styles/base.css` are the whole palette: two accents with fixed jobs —
saffron for action and picked spans, olive for done. Components carry class
names and no inline styles, the single exception being a percentage computed at
runtime (the harvest strip's spans, the upload progress fill, and the two
download bars below), which cannot live in a stylesheet.

**Files.** `styles/base.css` is loaded once by `main.tsx` and only imports, in
cascade order, the eight files beside it (tokens and reset, shell, page header,
buttons, surfaces, forms, feedback, utility): every building block more than one
page uses. `OptionsForm` is one file per section under `components/options/`,
sharing one `FieldKit` so every field shows its error by the same rule. Each page lives in its
own folder with its own stylesheet — `pages/<name>/<Name>Page.tsx` + `.css` —
and each shared component that needs styles imports a sibling `.css`. Pages
are `React.lazy` routes, so a page's JS and CSS download the first time it is
opened. A page stylesheet may use base tokens and classes; it must not restyle
another page's classes.

Type is four faces with fixed jobs: Instrument Serif for display (page, card
and section titles, big numbers), IBM Plex Sans for UI, Plex Mono for data and
eyebrows, Aref Ruqaa for the brand mark only. In Arabic, IBM Plex Sans Arabic
takes the UI and display roles (Instrument Serif has no Arabic letters) and
spaced-out mono labels become plain text: letter-spacing breaks Arabic joins.
Icons are Hugeicons free (MIT), the stroke set the Saudi DGA "Platforms Code"
design system is drawn in, reached only through `components/Icon.tsx` and
imported per icon — never unicode glyphs or emoji. The shell is a sticky sidebar
(brand, the one `Add video` action, nav, the language switch, a live
`ServerStatus` light) that folds into a top bar under 1024px. Every page opens
with `PageHeader`. The New job page is two numbered steps plus a sticky summary;
its advanced option groups are `<details>` that show their current values while
closed and are forced open while they hold a validation error.

**Language.** Every visible word lives in `src/i18n/en.ts` (the source) and
`src/i18n/ar.ts` (typed as the same shape, so a missing translation is a
compile error). Copy is plain language for someone who has never heard of
Whisper or CRF: say what happens, not what the software is called. The
provider sets `<html lang dir>`, and every stylesheet uses logical properties
(`inset-inline-start`, `margin-inline-end`, `text-align: start`) so RTL is a
mirror, not a second layout. Exceptions that must NOT mirror: the harvest strip
(a time axis positioned with runtime `left` percentages) and numeric inputs.
Server-written text (`job.message`, API error details) is English and is shown
with `dir="auto"`. `lib/rules.ts` still writes developer English; the UI shows
the dictionary's message for the same field instead.

The **harvest strip** is the signature element and it is honest by
construction: the API exposes no source-video duration, so the track spans
`0 → max(clip.end)` with both ends labelled and a caption saying the source may
run longer. Do not "improve" it by assuming a total. Same discipline in
`StageTimeline`: `fetching` renders struck-through for a non-URL job rather than
green, because drawing a stage that never ran as completed is the timeline
lying about the one thing it exists to report.

### Progress bars — four of them, one rule

Upload, clip download, stage 0's fetch and stage 5's render each show a bar, and
all four obey the harvest strip's rule: **no bar without a real denominator.**
The render bar's denominator is the plan's own clip lengths and its numerator is
ffmpeg's `-progress` reading (`render_progress`, written by
`worker.render_reporter` on the same one-a-second throttle as the fetch; a
clip's closing reading rides on `on_clip`'s write rather than adding one). It
says how much **video** is left, never a time estimate — encode speed varies
too much with codec, preset and resolution for a countdown to be anything but a
guess. The API fakes CALL the progress callback, for the same reason
`fake_download` does. Where the size
is unknown they render a byte count and no bar at all, rather than an empty
track that implies a total nobody has. A bar with an invented denominator is the
UI lying about the one thing it exists to report.

- **Upload** (`uploadJob`) drops to XHR because fetch has no upload-progress
  events. **Clip download** (`downloadClip`) is the mirror and must NOT copy
  that: fetch *does* expose the download side, as a ReadableStream on
  `res.body`. Denominator is the response's `Content-Length`, falling back to
  the `size_bytes` already on the wire.
- The clip link keeps its real `href` and only `preventDefault`s an unmodified
  left click. That is load-bearing: right-click "Save link as", middle-click and
  a page whose JS failed all still download through the browser. Replacing the
  href with `#` deletes three working behaviours to add one. The trade it *does*
  make is the native download manager — no resume, and navigating away cancels —
  which is acceptable only because a clip is bounded by `--max-len`.
- The busy guard is a `useRef`, not state. State updates are batched, so two
  clicks in one tick both read the stale idle value and start two transfers.
- **`fetch_progress`** is null on a job that never fetched, which is NOT zero
  bytes; only a `source=youtube` job can be the latter. Rendering a bar for null
  draws a download that never happened. It is shown only while
  `state === "fetching"` — the record keeps the closing reading afterwards, and
  presenting a finished download as live progress is the same lie
  `StageTimeline` refuses to tell.
- `describeFetch` in `lib/format.ts` holds all of that arithmetic, deliberately:
  the vitest config is `environment: "node"` with `include: ["src/**/*.test.ts"]`,
  so a component cannot be unit-tested without adding jsdom and
  `@testing-library`. Keeping the decisions in a pure function puts everything
  that can be wrong where the suite can reach it, and leaves the components
  with nothing but rendering.

### Live reload

`docker compose -f docker-compose.yaml -f docker-compose.dev.yaml up`
bind-mounts source into both containers — Vite HMR for the frontend,
`uvicorn --reload` for the backend, no rebuild until a dependency changes. See
`docs/operations.md` for the four details that make it work (the `dev` image
target, `QATF_API_TARGET`, the pinned `--reload-dir`, and the anonymous
`node_modules` volume).

---

## Verification status

Be honest about this in any session. It is the difference between a demo and a tool.

**Verified — executed and inspected:**
- **The pipeline has now run end to end** (stages 1, 4, 5 against real ffmpeg,
  with a seeded transcript cache standing in for stage 2 and `--plan` for stage
  3). Output is 1080x1920, 30fps, yuv420p, audio intact, captions burned in.
- Both filtergraphs (`crop`, `blur`) produce 1080x1920 output with correct duration
- `tests/verify_render.py` (19 checks with neither optional
  dependency, 27 with OpenCV, 22 with fontconfig+uharfbuzz but no OpenCV, 30 with
  both, 43 with both and the motion service): the `track`
  path rendered through real ffmpeg and measured — the tracked render holds the
  subject in every probed frame and the `crop` control provably loses it. Plus
  stage 4b's decoder, which needs ffmpeg but **not** OpenCV and so runs where
  fixture B skips: grid anchoring, that a re-sampled span reproduces the same
  instants, that a failed decode raises instead of reading as "no faces", that
  abandoning a decode does not deadlock, and that a missing ffmpeg arrives as
  `FFmpegNotFound`. The re-sampling check found a real drift bug (3.334 vs
  3.333 for one instant) that one run alone cannot show. **Fixture C** (3
  checks, needs fontconfig + uharfbuzz, skips without them) walks the active
  pill capsule along a rendered line and tracks its horizontal centroid: English
  sweeps left to right, Arabic sweeps right to left, and the `pop` style —
  rendered as its own control — shows no pill movement at all. Run **in a
  container** (ffmpeg 7.1.5 + fontconfig + Noto + uharfbuzz 0.56.1) against a
  synthetic transcript, not a real recording — see "YouTube-style pill
  captions" above and open risk #1. **Fixture D** (8 checks, needs neither)
  finds the full stop on a rendered Arabic line and asserts it is at the LEFT
  end, for `box` and `pop`, after an Arabic word and after a Latin one. Its
  control is the same file with the direction marks stripped, and must fail. **Fixture E** (13 checks, needs a running
  `qatf-motion`) renders two short clips, Arabic and English, through the service and
  reads the result: `hvc1`, BT.709, source rate, length, which way the pill sweeps,
  and that the zoom moves. Its control, the captions-only render, must fail the last two.
- Captions burn in and render inside frame — confirmed by extracting PNGs and
  looking at them, in English **and** Arabic
- RTL word order, after the fix — Arabic reads correctly right-to-left with
  connected letterforms, on both Arial and Traditional Arabic
- `tests/load_api.py` (23 checks): every endpoint under 24 concurrent threads —
  seed, read storm, list scaling, write storm against one job, upload while
  polling, mixed traffic, concurrent deletion. Asserts no 5xx anywhere, no
  corrupted job record, that concurrent renders are refused with 409, and holds
  budgets for per-job list cost, `/healthz` serial cost and poll latency during
  an upload.
- `tests/smoke_db.py` (40 checks): `core/db.py` in isolation from `jobs` and
  `pipeline` — WAL and `busy_timeout` are actually on, the schema version is
  stamped, connecting twice neither duplicates nor drops a table, a v1 database
  migrates forward to v2 without losing a row a v1 client wrote, each thread
  gets its own connection object while the same thread reuses one, a failed
  transaction leaves nothing behind, two threads opening one old file migrate it
  once from every earlier version, a failed step keeps the old version and no half
  of itself, and a corrupt file raises rather than quietly returning an empty
  database.
- `tests/smoke_pipeline.py` (958 checks): timestamp formatting and carry, slugify,
  caption grouping under both budgets, ASS escaping, RTL detection and the
  no-per-word-tags rule, filtergraph escaping and mode rejection, encoder flags
  (no forced `-r`, crf forwarded), device resolution and the CUDA-to-CPU
  fallback, transcript cache keys including vocabulary, fixups (with an explicit
  assertion that timings are untouched), per-word corrections (that `diff`
  refuses a retiming or a changed word count, that a shifted overlay goes stale
  rather than corrupting a word, and again that timings are untouched), snap edge
  cases, model-response parsing, the font-availability warning (that a missing
  family warns, that an absent `fc-list` skips the check rather than warning,
  and that the lookup uses `safe_font`'s output), and the trust boundaries —
  that caption text and font names cannot inject ASS directives, and that
  `language` cannot escape the work directory through the cache filename. Also
  the `youtube` pill style with a fake `Measurer` (so it runs with no uharfbuzz
  installed): direction-run reversal and the embedded-Latin-run case, chunking
  by measured width with the over-wide single word centred rather than dropped,
  the capsule path well-formed and closed with integer coordinates, the capsule
  sized from ink extents rather than the line box (and the width clamp that
  keeps a short word's pill centred on it), the line-disjointness invariant
  **reshaped to a per-line window** rather than per-event (many events are
  simultaneous by design here — every word of a line is live at once, at
  different x positions — so the check now groups by caption line first; still
  fails if `_clamp`'s ceiling is removed, which is what makes it worth keeping),
  and the fallback path (no uharfbuzz, or an unresolvable font, both fall
  through to `pop` with a warning that names the reason and never echoes the
  caller's font name back). Plus a check that computes the WCAG contrast ratio
  of white against `PILL_FILL` from the actual formula rather than pinning the
  hex literal, so a future edit that quietly weakens the contrast fails the
  suite instead of only disagreeing with a comment. Also the Finished path with the
  service faked: the manifest, the end-card and direction rules, the ffmpeg commands,
  the HTTP client, the spelling guard and the phrase matcher.
- `tests/smoke_llm.py` (80 checks): provider request shapes with the SDK client
  faked — that Anthropic gets `output_config.format` and no sampling params,
  that GPT-5 gets `max_completion_tokens`, that Kimi/GLM/Ollama downgrade to
  `json_object` rather than erroring, that vLLM keeps `json_schema`, refusal and
  truncation handling, the context guard, and `parse_response` across all three
  output tiers. Proves request *shape*, not that any endpoint accepts it.
- `tests/smoke_api.py` (428 checks): job state machine, transcript cache round
  trip, the transcript correction round trip (correction reaches the burned-in
  captions, cut points provably unchanged, retiming/add/remove all refused, the
  overlay stays out of the cache file), plan replace with and without re-snap,
  re-render replacing outputs,
  upload size/extension/JSON limits, media-root escape rejected, download
  traversal rejected, restart recovery, input validation at the boundary
  (traversal in `language`, an unlisted `whisper` model, an oversized plan,
  non-finite timings, and that a 422 never echoes the rejected input back),
  and the OpenAPI document — that every
  operation is summarised, described, tagged and hand-named, that every failure
  a caller can hit is declared and typed as `ErrorResponse`, and that a status
  code shared by two failures keeps both descriptions. Also that
  `caption_style` and its fallback warning round-trip through `POST /jobs`, that
  the worker forwards the resolved `caption_style` into `render_all` ->
  `build_ass` rather than leaving it at the `build_ass` default (caught with a
  wiring check that captures the value `encode.py` actually calls with, not the
  module's own reference — patching `captions.build_ass` after `encode.py` has
  already done `from .captions import build_ass` would silently test nothing),
  and that `caption_pill_ready` reaches `GET /healthz` as a real boolean, not a
  key the response model silently drops. It fakes
  `pipeline.audio.run`, `pipeline.encode.run`, `pipeline.asr.transcribe` and
  `pipeline.select.pick_clips`, so it proves nothing about those four. Also
  the Finished job: options, `finish_used`, `finish_note`, `spelling`, the order of the
  text passes, both kinds of fallback, the big lines left out, a partial render body,
  and a 422 for a field no request model has.
- `qatf-motion`'s `npm test` (108 checks, vitest; run in its Linux test image, where the
  symlink tests do not skip): what is on screen when, with a sweep that puts a phrase
  at every position and asserts that no spoken word is lost; text layout; the
  manifest's bounds; the music's events; and the server's file boundary, media tokens
  and request order. No Chrome: it proves the plan of a clip, not the picture.
- `qatf-frontend`'s `npm test` (162 checks, vitest): the client-side rule
  mirrors in `src/lib/rules.ts`, `src/lib/format.ts`'s progress-bar arithmetic and
  time reading, which made file belongs to which clip (`src/lib/clips.ts`), and the
  API client. Type-checked separately by `npm run build` (`tsc --noEmit`
  then `vite build`), which is what catches a wire-contract mirror — like
  `Health.caption_pill_ready` — falling out of step with `qatf/api/schemas.py`.

- **The whole product has now run on real material** — a 12-minute 4K ProRes
  Arabic video, 75 GB, recorded in a car. All five stages: demux, Whisper on a
  real GPU, clip selection through OpenRouter, snap, and render. Output is
  8 vertical clips under 60s with burned-in Arabic captions. Stage 2 and stage 3
  interiors are therefore no longer unverified.

- **The HTTP API has now run the same material end to end** — `POST /jobs` on the
  12-minute 4K ProRes Arabic file (73 GB), all five stages through the server:
  demux + denoise, `large-v3` on CPU (1569 words, `language=ar` at p=1.000),
  stage 3 through OpenRouter, snap, and 8 rendered clips. Every clip is
  1080x1920 hevc, tagged `hvc1`, AAC audio intact, duration matching the plan,
  and `30000/1001` preserved rather than forced to 30. Also confirmed live, none
  of which the in-process fakes can show: `snap` is idempotent across five plan
  round trips on real Arabic word spacing (clip 1 flat at 50.680s); a transcript
  correction leaves the plan byte-identical while a retiming, an added word, a
  removed word and a non-finite timing are each refused 422; `GET /clips` sizes
  match `stat()`; a download is byte-identical to the file on disk; and no
  validator echoes a rejected value back. **Stage 5a is NOT clean** — see open
  risk #4.

- **Finished clips have run on the owner's real material** (2026-12-19): a
  four-minute Arabic recording made in a car, through the API and both containers,
  three clips twice. Job `ae4d38afd4f9` had English titles; `dd7ba537b940` has
  Arabic ones and was rendered again on the final code. Every clip came back
  `finish_used: template` with an empty note: 1080x1920, 30000/1001, H.265 tagged
  `hvc1`, BT.709, and a full decode without an error. Titles, pills, big lines and
  their hand-overs were looked at in extracted frames, and the owner listened to
  clip 1 of the first job and approved the music. Also rendered and looked at: an
  English title on an Arabic recording, 1080p and 4K, and a clip whose Chrome, then
  whose whole service, was killed mid-render (captions-only, with a note).

- **The graphics card has drawn and encoded a real clip** (2026-12-19, RTX 5070 under
  Docker Desktop): one 1080p clip of the owner's recording, Finished and captions-only,
  decoded in full, tags and colour checked, and compared by eye with the CPU version.
  `verify_render.py` passes 43 of 43 with `QATF_ENCODER=gpu`. A service started with
  `MOTION_GPU=1` and no card finished its clip in software. Never tried: a Linux host's
  card, 10-bit or 1440p on the card.

**UNVERIFIED — never executed:**
- **Every provider except OpenRouter and Ollama, against its real endpoint.**
  OpenRouter has served a real request (Claude Opus 5, json_object tier).
  **Ollama has now served two** (`qwen3:14b`, json_object tier, real Arabic
  transcript) — the requests were accepted and parsed, so the wire shape is
  confirmed; the *output* was unusable and is measured under "Open question:
  Arabic selection quality" above. The rest — Anthropic direct, OpenAI, Kimi,
  GLM, vLLM — remain documentation-only. `smoke_llm.py` pins what we *send*;
  those endpoints have never replied. OpenRouter's own default model ID was
  already stale when checked (`kimi-k2` → `kimi-k3`), so expect the same of the
  others.
- Arabic *selection* quality on any non-Claude provider (see Stage 3 providers).
- **Finished clips, beyond what is listed above.** Nobody has listened to any other
  clip, and no file has been opened on a real iPhone: `hvc1` is read off the file,
  not seen on a device. Never timed or rendered on real footage: H.264, 1440p,
  `track`, `blur`, a whole 4K clip on a GPU, two Finished jobs at once. Never run: a
  Latin-language recording, a caption-track (YouTube) job, a title in a third
  language. A dropped phrase, two big lines close together, and a big line on a
  clip's last words are proved by tests only. What Linux does to a render that
  runs out of memory is untested: only kills by hand were.
- Whisper word-timestamp *accuracy* on Arabic. Transcription spelling is now
  measured, but nobody has checked whether the word boundaries `snap` relies on
  land where the words actually start. Clip edges are the thing to inspect.
- **The `youtube` pill caption style first rendered on real video on
  2026-10-16, and it was broken — three ways, all invisible to every check that
  existed.** A 4K Arabic job (`14438e48eab8`, clip 07): each capsule about twice
  its word's width, short words drawn as circles, dimmed words dissolving into
  grey on a white shirt. Fixed, and re-rendered from the same source frames:

  1. **ASS `Fontsize` is not the em.** libass maps it onto the face's win
     ascent+descent; the measurer scaled by `size / upem`, so on Noto Sans
     Arabic (upem 1000, win 2112) every width was 2.1x. `_libass_height` now
     reads libass's order. Bold-face predictions match rendered ink to 1px:
     فشلت 89.1 vs 89, بتعلمك 95.1 vs 95, حاجة 63.0 vs 62.
  2. **The measurer read Regular; the Style draws Bold** — another ~10%
     (فشلت 79px regular vs 89px bold). `font_file` asks for `family:bold`.
  3. **Fixing 1 exposed a third:** at true size one space (~15px) is less than
     the capsule's `PILL_PAD_X` overhang, so the pill covered its neighbour.
     The word gap is now each look's `gap`, used by the chunker too.
  4. **The baseline came from a different table than the size** (found
     2026-10-17, on Tajawal): the height was OS/2 win but the ascender was
     hhea. Noto's tables are identical, so it never showed; Tajawal's are not
     (win 1065/411, hhea 643/-357), and every pill sat 18px too high with the
     text hanging out of its bottom. `textlayout._libass_metrics` now returns
     both from one table. Measured on render: 18px of pill above and below the
     ink, on Tajawal and Noto alike.

  And the dim now applies to the fill only (`\1a`): a 45%-alpha outline on a
  light background is the same grey as the fill, which leaves no edge at all.

  Why nothing caught it: `FakeMeasurer` has no font, so its scale cannot be
  wrong, and fixture C measures only the *direction* the pill moves — a pill
  twice too wide sweeps the right way. **Still not covered: Latin inside an
  Arabic line.** Noto Sans Arabic has no Latin glyphs, libass draws them from a
  fallback face the measurer never sees, so a mixed line's spacing is a guess.

  **The look was then chosen by eye, from real frames of that job** (same three
  moments, rendered by libass with the fixed layout): size 64/96/120/**144**,
  seven faces, three styles, three word gaps, three outline widths. Shipped:
  **Tajawal Bold, 144, no outline, nothing dimmed, 52px gap** — pill-only
  constants in `core/constants.py`, each with its alternatives recorded beside
  it. `pop` keeps `FONT_SIZE` 64, `OUTLINE` 4 and DEFAULT_FONT, because its
  numbers were measured there. A job's `font` is now **optional**: unset means
  the style's own face (`captions.font_for`), so the two defaults cannot drift.
  Tajawal ships in `qatf-backend/fonts/` (OFL; NOTICE and `docs/licensing.md`).
  Every one of the seven faces measured within ~1px of libass after the scale
  fix, so the metric rule is general, not tuned to Noto.

  The words themselves are a separate, stage-2' problem: that job took YouTube's
  caption track (`timing_source: captions`), whose ASR writes stutters as
  tatweel fragments (`كـ كـ طبيعتنا`) and splits words (`إن ما ما فيش` for
  «إنما مافيش»). A whole-line cue hid those; a pill gives each its own beat.
  If the pill looks wrong on real footage, check stage 2 before stage 5a.
- **`QATF_WORKERS > 1` on one graphics card.** The API has transcribed, drawn and
  encoded on a card (2026-12-19), always one job at a time.
- **The entire Arabic path.** See below.

---

## Open risks, in priority order

### 1. Arabic captions — the shaping question is ANSWERED; timing is not

This is the differentiator. Every competitor (Opus Clip, Klap, Vizard, Submagic,
Choppity, quso, 2short) is English-first.

- **RTL shaping and bidi: measured, and it was broken.** libass starts a new bidi
  run wherever an override tag causes an actual style change, so per-word
  highlighting chopped an RTL line into independently-reordered runs and
  scrambled the word order. Fixed for `pop` by not highlighting per word on
  RTL — see "The RTL caption bug" below. Arabic now renders correctly:
  right-to-left order, connected letterforms, inside frame, confirmed on
  rendered frames.
- **Word-level tracking on RTL, once ruled out, is now built.** The `youtube`
  caption style gives every word its own absolutely-positioned `Dialogue`
  event, so there is no multi-word run for an override tag to split — bidi has
  nothing to reorder, and the pill sweeps right to left on Arabic exactly as
  measured on English's left-to-right sweep. See "YouTube-style pill captions"
  under Architecture. **This makes the line below more urgent, not less**: a
  whole-line cue could never expose a mistimed word boundary; a pill sitting on
  the wrong word can and will.
- **Whisper word timestamps on Arabic** degrade relative to English. This feeds
  `snap` directly, so it degrades cut quality, not just captions. **Still
  unmeasured** — it needs a real Arabic recording, not a synthetic transcript.
- **Fonts.** `--font Arial` renders tofu. Needs an Arabic-capable face installed on
  the rendering host. libass falls back silently, which is how you ship 50 clips in
  the wrong typeface without noticing. Under the API the rendering host is the
  server, not the caller's machine.

  **Now warned about, not fixed.** `captions.font_warning` asks `fc-list` whether
  the requested family exists and logs a warning if it does not — from the CLI's
  `preflight` *and* from `jobs/worker.py` before stage 5, because under Docker the
  rendering host is the server and warning only in the CLI would leave the
  deployment that actually renders silent. Three deliberate properties:
  - **A warning, never a refusal.** Unlike `--device cuda` and `--reframe track`,
    which raise rather than degrade, there is no correct alternative to hand the
    caller, and refusing an hour-long job over a font name costs more than an
    ugly substitution.
  - **No fontconfig means "cannot tell", never "missing".** A stock macOS host has
    no `fc-list`; a warning that fires because the *checker* is absent is one
    people learn to ignore. The check silently skips instead.
  - It asks about `safe_font(name)`, the string that actually reaches the
    `Style:` line — not the raw argument, which libass is never asked to resolve.

  Verified in the image: `python:3.12-slim` + the Dockerfile's apt line already
  carries `/usr/bin/fc-list` (fontconfig 2.15.0, pulled in as a dependency) and
  5 Naskh families, so no Dockerfile change was needed. **This is a warning about
  a fallback, not a check that the face has Arabic glyphs** — an installed Latin
  font passes it and still renders tofu.

Related and already visible: `slugify` is ASCII-only, so an all-Arabic title
produces `02-clip.mp4`. Fine while filenames are internal; not fine once a user
sees them.

### 2. Tracking frames a face, not a speaker

`--reframe track` exists: stage 4b (`detect.py`, YuNet via OpenCV) samples face
positions, stage 4c (`framing.py`) solves them into a crop path, stage 5b drives
`crop=x` with `sendcmd`. `tests/verify_render.py` renders and measures where the
subject actually landed, with `crop` as a control that must fail.

**The active-speaker model is not built.** Every `Detection` carries
`speaking=0.0`, so `framing.subject` always takes its largest-face fallback and
will frame the listener in a two-shot — on every tier, `best` included. The tiers
differ only in sample rate today. Say so before claiming multi-speaker support.

**Every `TRACK_*` constant is an unmeasured starting value.** They are product
decisions so they live in `core/constants.py`, but none has been scored against
real footage, which is why none of them is in `docs/quality.md` — that file is
for numbers somebody measured. Two of them encode a real trade worth knowing:

- `TRACK_SHOT_JUMP` (a distance floor) and `TRACK_SHOT_SPEED` (frame widths per
  second) together decide what counts as a cut. One number cannot: the tiers
  sample 8x apart, so a per-sample distance means something different in each.
  A jump must clear both, and it must be confirmed on **both sides** — the new
  position persists into the next sample, and the position it left was itself
  established. A lone bad detection produces two large steps, and confirming
  only the first half still whips on the way back.
- Consequence: at `fast` (1 fps) a cut moving the subject under ~0.75 of frame
  width is indistinguishable from a sprint and gets smoothed across. That is the
  right direction to be wrong in — a missed cut costs one bounded pan, a false
  one costs a whip on every walking step.

Deliberately still behind selection quality: a perfectly tracked bad clip is
still a bad clip.

**The face cache keys on the footage, not the output directory.** Stored in the
`detections` table of `<work>/qatf.db`, row-keyed
`faces-<detector>-<tier>-<key>.json` (still that exact string — a row key now,
not a filename), where `key` hashes (resolved path, size,
mtime) plus `DETECT_WIDTH` and `YUNET_SCORE`. Both halves earn their place: two
videos rendered into one `-o` directory shared a cache and the second inherited
the first's face positions with `fallback=False`, and a knob outside the key is a
knob that silently does nothing on a warm work directory. Same lesson as
`--language ar` and `asr.cache_path`. Bias a cache key toward re-computing:
over-triggering costs one re-detection, under-triggering ships fifty confidently
mis-framed clips.

### 3. Missing basics

No loudness normalization on **captions-only** clips (`loudnorm` is a one-line
filter add, highest value-per-effort item here; Finished clips have it), no silence
trimming, no scene-change detection.

### 4. Caption cues overlapped — FIXED 2026-08-20

Kept because the fix has to stay, and because the way it hid is worth knowing.

`LAST_WORD_HOLD` (0.12s) was added to the end of every caption line with nothing
clamping it against the next line's start. On continuous speech the next line
almost always begins inside that window, so two `Dialogue:` events were live at
once and libass stacks them — for ~3 frames the viewer saw **the upcoming
caption sitting above the one still on screen**.

```text
before   01-clip.ass   35 cues, 34 of 34 consecutive pairs overlap — 100%
                       (an earlier 3-clip sample measured 71 of 81 — 88%)
after                  0 overlapping pairs, on LTR, RTL and gapless speech
```

It hit **LTR as well as RTL**: the highlight path holds each word until the next
word starts *within* a chunk, but the last word of every chunk took the
unclamped `+ LAST_WORD_HOLD`.

**The fix** is `captions._clamp`, and both paths route through it so a future
edit cannot repair one and forget the other. Order inside it matters: `MIN_CUE`
raises a degenerate cue to a visible length FIRST, and the ceiling applies LAST,
so a cue can never buy duration by overlapping its neighbour. The product
decision was clamp-to-next-start rather than push-the-next-cue-later: clamping
gives gap-free hand-offs, which is what short-form editors do, whereas pushing
trades the overlap for a moment with no caption at all. The hold still applies
in full wherever there is room — a line before a pause keeps all 0.12s.

**What let it ship:** nothing anywhere asserted that consecutive cues are
disjoint. There is now a `caption cues must be disjoint` section in
`smoke_pipeline.py` covering LTR, RTL and gapless speech, and it was verified to
FAIL with the clamp removed — a check that cannot fail measures nothing. The
`.ass` file reads as entirely correct either way, the same trap the RTL bug set.

---

## The RTL caption bug (found by rendering, 2026-08)

Worth its own section because it is subtle, it is invisible in the .ass file, and
the obvious ways to test it all give false passes.

**Mechanism.** libass starts a new bidi run wherever an ASS override tag causes
an *actual* style change. `build_ass` wraps the active word in `{\c...}`, which
splits the line into runs that get bidi-reordered independently — so on RTL text
the visual word order changes depending on which word is highlighted.

**How it was measured.** Walk the highlight along a line, render one frame per
position, and track the horizontal centre of the yellow pixels:

```text
english (LTR)   sweep >>>>   OK   — left to right, as it should be
arabic  (RTL)   sweep >>>    BAD  — should be right to left
hebrew  (RTL)   sweep >>>    BAD
```

**Three tests that give a false pass — do not trust them:**

- *Reading the .ass file.* It looks correct either way. This is the trap
  CLAUDE.md already warned about, and it is real.
- *Neutralising the highlight colour to compare against plain text.* Setting the
  highlight to the style's own colour removes the style **change**, so libass
  never splits the run. The comparison then measures a line with no effective
  override in it and reports a perfect match. This produced a confident, wrong
  "verified" result before the position measurement caught it.
- *Comparing rendered frames byte-for-byte.* Splitting a line also shifts outline
  seams by a pixel or two, so a strict pixel diff flags **English** — which
  renders perfectly — as broken. Measure glyph position, not pixel equality.

**What does not fix it:** Unicode bidi controls (RLE/PDF, RLM, FSI/PDI isolates,
per-word isolates), pre-reversing the words, and `\k` karaoke. All still split.

**The fix in place, and where it now applies:** this is the `pop` style's fix,
not the whole caption system's. `build_ass` does not emit per-word tags when
the line contains any RTL character (`captions.is_rtl`) and `style="pop"`. RTL
lines get one cue spanning the whole caption line, which lays out correctly
because nothing splits the run. LTR is untouched and keeps word-by-word
highlighting. Pass `highlight=True` to force the old behaviour on `pop` — the
only reason to is to re-measure the bug.

**The `youtube` style resolves the limitation instead of living with it.**
Per-word `\pos` with measured text widths is exactly the "if this ever becomes
a requirement" escape hatch this section used to name as unwarranted — it is
now built, in `pipeline/textlayout.py` and `captions.build_ass_youtube`. Every
word gets its own `Dialogue` event at an absolute position, so there is no
multi-word run left for an override tag to split: bidi has nothing to reorder.
Measured the same way the original bug was found — walking the active capsule
along a rendered line and tracking its horizontal centroid — English sweeps
left to right and Arabic sweeps right to left, both confirmed on real frames in
`tests/verify_render.py`. See "YouTube-style pill captions" above for the
design and its own caveats (this was measured in a container, on a synthetic
transcript, not yet against a real end-to-end render).

**`pop` still carries the cost as documented, unchanged:** Arabic captions
appear and clear per line rather than tracking the spoken word, and every
measured number elsewhere in this file that depends on `pop` still holds: its
size, outline, face and timing never moved. Only the direction marks below were
added to its Arabic lines, and they draw nothing.

### The second RTL bug: punctuation on the wrong side (fixed 2026-12-18)

A different cause, and it hit **every** style. libass lays each event out as a
LEFT-to-right paragraph. Punctuation has no direction of its own and takes the
paragraph's, so the full stop or comma after an Arabic word was drawn on its
right. Joined words had it worse: `الـAPI` came out with its halves swapped, and
so did any mixed Arabic/Latin line on `pop`. `؟` always looked right, because
Unicode classes it as an Arabic letter — which is how this stayed hidden.

`textlayout.embed_rtl` states the direction when the text is written. What each
treatment drew, rendered through libass:

```text
                              nothing    \fe-1 (guess)   RLE only   embed_rtl
Arabic word + full stop       wrong      right           right      right
الـAPI                         wrong      right           right      right
Python. on an Arabic line     wrong      wrong           right      right
C++                           right      right           ++C        right
```

- **The direction is the LINE's, so only the line can supply it.** `\fe-1` asks
  libass to guess per event, and an event holding `Python.` guesses Latin.
- **Latin runs are embedded back as left-to-right** or their symbols move too.
- **Marks are for drawing, never for measuring**, and go on after `escape`.
- This does not contradict "bidi controls do not fix it" above. They cannot stop
  an override tag from splitting a line; here there is nothing to split.

---

## Gotchas found the hard way

- **`av` is pinned below 19.** PyAV 19 dropped the `metadata_errors` argument that
  faster-whisper 1.2.1 still passes to `open()`, so every transcription died on it.
  Lift the pin only with a faster-whisper that stops passing it.
- **The speech model lives on the `whisper` volume** (~3 GB). Until 2026-12-19 it was
  inside the container, and recreating that lost it. `docker compose down -v` still does.
- **ASS `WrapStyle`.** Must be `0`. With `2` (no wrapping) caption lines overflow
  the 1080px frame and get clipped at both edges. Caught only by looking at a
  rendered frame.
- **Caption line length must be budgeted by characters, not word count.** Four
  12-char words at 82px is wider than 1080px. `group_words` enforces both limits.
- **ASS colours are BGR, not RGB.** `&H00E0FF&` is yellow.
- **`{` and `}` in caption text must be escaped** or they're parsed as ASS override
  tags. `captions.escape` maps them to parens.
- **ffmpeg filter paths need `:` escaped** when passed to the `ass` filter, and
  backslashes turned into forward slashes.
- `-ss` goes before `-i` (fast seek). Timestamps reset to 0, which is why ASS times
  are written relative to clip start.
- **Never force `-r` on NTSC-rate footage.** `render` used to hardcode `-r 30`;
  on a 30000/1001 (29.97) source that makes ffmpeg duplicate roughly one frame
  every 33 seconds — invisible in a still, a periodic micro-stutter in motion.
  `fps=None` (the default) preserves the source rate.
- **Round to centiseconds before decomposing a timestamp, not after.** The original
  `ts_ass` bumped seconds on a centisecond spill but never carried 60s into a
  minute, so `59.999` formatted as the invalid `0:00:60.00`. Reachable — cue times
  are clip-relative and clips run to 75s.
- **`app.routes` does not show included routers** since FastAPI 0.141; they are
  wrapped in `_IncludedRouter` with no `.path`. Enumerate endpoints via
  `app.openapi()["paths"]` or you will "verify" four built-in routes and nothing else.
- **The package directory shadows the sibling `qatf.py`** on import — Python's
  path finder checks directories before same-named modules — which is what stops
  the legacy shim importing itself. Verified after the move. Don't add a third
  `qatf.py` inside the package.

---

## Working agreements

- **Any change to a filtergraph or to caption generation must be verified by
  rendering a clip and visually inspecting an extracted frame.** ffprobe reporting
  correct dimensions is not sufficient — the overflow bug passed every dimension
  check. Generate a test source with
  `ffmpeg -f lavfi -i testsrc2=size=1280x720:rate=30:duration=20`.
  For the reframe path that inspection is now automated: `tests/verify_render.py`
  renders and measures where the subject landed. **Every fixture there renders
  `crop` as a control and asserts the control FAILS**, because a control that
  cannot fail is measuring nothing — twice now a broken harness reported the
  subject absent from both renders and read exactly like a broken feature
  (`drawbox` evaluating `x` at init; then bgr24 read as rgb24).
- **For anything text-layout related, measure glyph positions — do not compare
  frames byte-for-byte, and do not neutralise the thing you are testing.** Both
  shortcuts produced confident wrong answers on the RTL bug (see above). Render
  on a flat neutral background; a busy test pattern hid the yellow highlight
  entirely on the first pass.
- **Stages 1, 4 and 5 can be exercised without a GPU or an API key** by seeding
  `<work>/words-<model>-<lang>.json` and running with `--plan`. Use that for
  render-path work instead of waiting on transcription. (The legacy filename
  still works — `asr.read_cache` imports it into `qatf.db` on first read.)
- **Both smoke suites must stay green, and new behaviour gets a check.** They run
  in seconds with no external dependencies; there is no excuse for skipping them.
  `ruff check .` too.
- **Pipeline logic goes in `qatf/pipeline/`, one stage per module.** If you find
  yourself computing a timestamp in a router or in `cli/runner.py`, it is in the
  wrong file. Front ends parse input, report progress, and set exit codes.
- **Respect the layer arrows.** `api -> jobs -> pipeline -> llm -> core`, and
  `core` imports nothing of ours. An import that points the other way is the
  signal that something is defined in the wrong package — move the definition,
  don't add the import. **A lazy import inside a function body is still a
  dependency**: `Settings.model` hid `from ..llm.presets import PRESETS` in a
  property for months while this file claimed core imported nothing, because
  nothing reads an import that is not in the import block. It is now
  `llm.presets.resolve_model`, and `smoke_pipeline.py` greps every module in
  `core/` as source text — not `sys.modules`, which a deferred import is absent
  from until something calls it.
- Deliberate failures raise `QatfError` subclasses. Bare `RuntimeError` escaping
  the pipeline means something was not thought through.
- **Adding a provider is a row in `presets.py`.** If it needs a subclass, the
  reason must be a real protocol difference, not a different `base_url`. Declare
  capabilities pessimistically and never blanket-forward a parameter — a
  rejected one is a 400, not a degrade.
- No new dependencies without a stated reason. The pipeline needs only ffmpeg
  and faster-whisper; fastapi/uvicorn/pydantic sit behind `[api]` and every
  provider SDK behind its own extra, so installing one provider does not pull
  the others. The CLI must keep working without any of them. The job queue is a
  thread pool on purpose; Celery and Redis are not warranted yet.
- **Load-test concurrent behaviour; a sequential suite cannot see it.**
  `tests/load_api.py` asserts and exits non-zero — it is a test, not a benchmark.
  It found both API regressions above, neither of which is visible in a single
  request. It also caught one of its own: a threshold that was really measuring
  the harness's synchronized burst rather than the endpoint, which is why
  `/healthz` is asserted serially and everything else on p50/p99.
- **Profile before optimizing anything, and record the negative results too.**
  The measured numbers above say the deterministic middle of the pipeline is
  milliseconds, parallel rendering buys 1.21x, and the filter chain is free. Each
  of those is an optimization someone will otherwise attempt. A job's time is in
  stage 2 and stage 5's encoder; nothing else is worth a diff.
- Prefer deterministic Python over another model call. Stages 1, 4, 5 must stay
  model-free.

---

## Naming

`qatf` (قطف) = to pick, to harvest. Chosen after screening; Maqta, Lamha, Wamda,
Nukhba and Zubda were all eliminated on collisions (`zubda.ai` is a live
Arabic-English AI meeting-notes product).

Two items outstanding before commercial use: **SAIP trademark search** (a "Qatf
Agricultural Company" exists — different class, but check), and **the Qatif
question** — القطيف is a Saudi governorate one vowel away in Latin transliteration.
Not resolved. Do not print anything until it is.
