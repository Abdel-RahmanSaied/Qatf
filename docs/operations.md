# Operations

Install, GPU setup, Docker, caching and what to know before running this behind
anything real.

---

## Install

```bash
cd qatf-backend
pip install -e ".[all]"              # api + every provider SDK
pip install -e ".[api,anthropic]"    # or just the one you use — without `captions`, so the
                                      # default caption style falls back to `pop` at runtime
pip install -e ".[api,openai]"       # also drives kimi, glm, vllm, ollama, openrouter
pip install -e ".[dev]"              # httpx + ruff, for the smoke suites
```

The base install pulls only `faster-whisper`. **ffmpeg is a system dependency**
and must be on `PATH`, or named explicitly:

```bash
QATF_FFMPEG=C:\tools\ffmpeg\bin\ffmpeg.exe
QATF_FFPROBE=C:\tools\ffmpeg\bin\ffprobe.exe
```

`GET /healthz` reports whether ffmpeg is genuinely reachable. Check it before
concluding an install worked.

No provider SDK is a base dependency: stage 3's provider is chosen at runtime, so
its client library is an extra. Installing every SDK to use one of them is waste,
and it would break the rule that the CLI works without any of them.

### Configuration

```bash
cp ../.env.example ../.env   # from qatf-backend/ — both files belong at the repo root
```

Keep `.env` at the repo root. `docker-compose.yaml` interpolates the provider keys
from there, and because `.env` is read from the working directory **or any parent**,
a root `.env` also serves the CLI and a server started from `qatf-backend/`. **A real environment
variable always wins** over a `.env` entry — see
[`core/dotenv.py`](../qatf-backend/qatf/core/dotenv.py). `.env` is gitignored; `.env.example`
is not.

---

## GPU

```bash
cd qatf-backend
qatf talk.mov -o out/                  # --device auto is the default
curl -s localhost:8000/healthz | jq '{cuda_devices, transcribe_device}'
```

`auto` asks **CTranslate2**, not `nvidia-smi`, whether it can target a CUDA
device. A card the installed CTranslate2 cannot use — compute capability, driver
mismatch — is not a usable device, and only the engine knows that.

Two layers, because availability and usability are different questions:

| Layer | Answers | On failure under `auto` | Under explicit `cuda` |
| --- | --- | --- | --- |
| `resolve_device()` | can CTranslate2 see a device? | pick `cpu` | raise |
| `transcribe()`'s try/except around `_transcribe_on` | can it actually load AND decode? (OOM, missing kernels, or a lazy CUDA failure on first encode) | fall back to `cpu`, reason logged | raise |

**An explicit `--device cuda` never falls back.** Silently getting CPU turns a
benchmark into a lie, so it raises instead. Use the explicit form whenever you
need certainty.

The device actually used is recorded on the `Transcript`, echoed in the job
record and `GET /jobs/{id}` as `device`, and reported up front by `/healthz`.

It is deliberately **not** in the transcript cache key: a CPU and a GPU
transcript of the same audio are interchangeable enough that re-transcribing
after a fallback would be waste.

### Encoding and drawing

Two more steps can use the card. `/healthz` reports the first as `encode_device`.

| Step | Switch | Default |
| --- | --- | --- |
| encoding every clip (NVENC) | `QATF_ENCODER` = `auto`, `gpu` or `cpu` | `auto`: the card, if a test encode works at startup |
| drawing Finished clips (Chrome) | `docker-compose.gpu.yaml`, below | software |

- Under `auto`, a clip the card cannot encode is made on the CPU, and the log says
  why. `gpu` never falls back: the clip fails instead.
- The card cannot encode H.264 in 10-bit, or H.264 wider or taller than 4096. Those
  go to the CPU, and so does the intermediate video of a 4K Finished clip.
- In Docker the container needs the `video` driver capability. Compose sets it.
- Reading the source video and finding faces stay on the CPU. Decoding on the card
  [measured slower](quality.md#encoding-on-the-graphics-card).

**Drawing on the card, under Docker Desktop on Windows.** Add one line to `.env`:

```bash
COMPOSE_FILE=docker-compose.yaml;docker-compose.gpu.yaml      # ":" on Linux
```

```bash
docker compose up -d motion
docker compose logs motion | grep "drawing with"    # must name your card
```

If that line says `llvmpipe` or `SwiftShader`, Chrome is drawing in software. If the
card fails during a clip, the service draws that clip again in software, which is
slow but has the same look. A separate file because it mounts `/usr/lib/wsl`, which
only WSL2 has. Drawing on the card of a Linux host was never tried.

### If CUDA is present but unused

See [troubleshooting.md](troubleshooting.md#cublas64_12dll-is-not-found--or-the-gpu-is-never-used).
The short version: the failure is **lazy** — it fires during generator
consumption, not at model construction — and on Windows both
`os.add_dll_directory` *and* a `PATH` prepend are required, because ctranslate2
resolves cuBLAS from C++ via a plain `LoadLibrary`.

### If there is no GPU

CPU with `large-v3` is slow enough that stage 2 logs a warning. `--whisper small`
is far quicker if the quality bar allows. `--denoise` also helps: it is ~20%
*faster*, because a cleaner signal makes the decoder fall back to higher
temperatures less often.

---

## Changing the stage-3 model without a rebuild

`PUT /settings` (or the Settings page in the web UI) changes the provider, model
and base URL for the **next** job. No `.env` edit, no `docker compose build` —
which used to mean a full image rebuild to change one string.

```bash
curl -X PUT localhost:8000/settings   -H 'Content-Type: application/json'   -d '{"llm_provider": "openrouter", "llm_model": "anthropic/claude-opus-5"}'
```

`.env` still matters: it **seeds** a fresh deployment and it is the fallback
whenever an override is cleared. What changed is the direction — for the eight
editable keys a saved value now wins over the variable, because compose always
sets `QATF_LLM_*` and an environment-wins rule would make the endpoint inert.
See "Settings precedence inverts" in CLAUDE.md.

API keys are **not** settable this way and never will be. They stay in the
environment, named by each preset's `key_env`.

## Caching

```text
<work>/qatf.db
```

Under the CLI, `<work>` is `<out>/.work/`. Under the API it is
`$QATF_DATA_DIR/<job-id>/.work/`. The transcript is a row in the `transcripts`
table, keyed the same way the old `words-<model>-<lang>.json` filename was; the
per-word correction overlay (`word_edits`) and the face-detection cache
(`detections`) live in the same file. Job records and cancel flags are a
*separate* `qatf.db`, one per store root — `$QATF_DATA_DIR/qatf.db` under the
API — not per job, since the job list itself is what `GET /jobs` queries.

Delete the row (or the whole `qatf.db`) to re-transcribe; otherwise iterating on
clip selection is free.

**In the key:** Whisper size, forced language, hotword vocabulary, initial
prompt.

**Not in the key:** the device, and both text-correction layers — `--fixups` and
the per-word overlay. Those are applied on read, so editing either never orphans
the cache and never changes a timestamp. It also keeps the cache saying what
Whisper *actually* produced, which is what makes the numbers in
[quality.md](quality.md) reproducible — the storage medium changed, that
guarantee did not.

**Upgrading from a pre-SQLite work directory needs nothing.** A `words-*.json`,
`word-edits.json` or `faces-*.json` file left over from an older install is
imported into `qatf.db` the first time it is read and then left on disk,
untouched — nothing in the upgrade path deletes a file. That is what makes a bad
upgrade reversible: checking out the previous commit finds the same files it
left behind and reads them exactly as before, because they were never rewritten
or removed.

> Drop a transcription flag on a re-run and you get a **cache miss**, not the old
> transcript. Keep `--language`, `--whisper`, `--vocab-file` and `--denoise` the
> same across runs you want to reuse. (`--denoise` selects a different wav, so it
> matters too.)

The cheapest iteration loop, in order of cost:

| Change | Re-runs |
| --- | --- |
| `--crf`, `--font`, `--reframe`, `--track-tier`, `--codec`, `--resolution` | stage 5 only (`--reframe track` also re-runs stage 4b/4c, itself cached per video) |
| plan edits (`--plan`, `PUT /plan`) | stages 4–5 |
| `--finish template` on a job that never had it | stage 5, plus two short model calls |
| `--clips`, `--min-len`, `--max-len`, provider | stages 3–5 |
| `--language`, `--whisper`, `--vocab`, `--denoise` | everything |

Stage 2 dominates a cold run by an order of magnitude, which is what makes the
cache worth its complexity. Everything deterministic between stages 3 and 5 —
snapping, caption generation, plan serialisation — is milliseconds and not worth
tuning. See [quality.md](quality.md#render-performance).

---

## Docker

`docker-compose.yaml` sits at the repo root, alongside `qatf-backend/` and
`qatf-frontend/` — run these from the root, not from either package directory.

```bash
docker compose up qatf                    # hosted provider
docker compose --profile ollama up        # + local GLM-4-9B via Ollama
docker compose --profile vllm up          # + local GLM-4-9B via vLLM (needs a GPU)
docker compose up                         # backend + web UI + motion service
```

The `qatf` service builds from `./qatf-backend` and maps `./qatf-data → /data`
and `./media → /media:ro`, and sets `QATF_MEDIA_ROOT=/media` — so the media root
is both the sandbox and a read-only mount. Provider keys pass through from your
shell or `.env`.

The `qatf` service **reserves one NVIDIA GPU**. Delete its `deploy:` block on a host
without one: Compose refuses to start a service whose reservation it cannot satisfy.

Whisper's model (about 3 GB for `large-v3`) is downloaded on first use and kept on the
`whisper` volume, so a new container still has it. `docker compose down -v` deletes it.

**Coming from a version without that volume?** The model is inside the old container.
Copy it out before you recreate it, or the next job downloads it again.

### The motion service

`motion` draws [Finished clips](architecture.md#finished-clips). It builds from
`./qatf-motion`: Node, [Remotion](https://www.remotion.dev) and a headless Chrome. A plain `docker compose up` builds and starts it.

**It is optional.** Captions-only jobs never use it. To leave it out, name the
services you want: `docker compose up qatf frontend`. A job that asks for Finished
then gets captions-only clips and a note saying why.

```bash
docker compose up -d --build motion
curl -s localhost:8000/healthz | jq .motion_ready     # true
docker compose logs motion
```

It publishes no port, because it has no authentication
([security.md](security.md#the-motion-service)). It shares `./qatf-data` with the
backend, and both run as the same user so that each can delete the other's files.

| Variable | Set on | Value in Compose | |
| --- | --- | --- | --- |
| `QATF_MOTION_URL` | backend or CLI | `http://motion:3001` | `http://host:port`, nothing after it |
| `QATF_MOTION_ROOT` | backend or CLI | `/data` | the shared folder, as this side sees it |
| `MOTION_ROOT` | service | `/data` | the shared folder, as the service sees it. It refuses to start without one |
| `PORT` / `MOTION_HOST` | service | `3001` / `0.0.0.0` | the host is `127.0.0.1` outside Docker |
| `MOTION_GPU` | service | unset; `1` in `docker-compose.gpu.yaml` | draw and encode [on the card](#encoding-and-drawing) |
| `MOTION_GL` | service | unset | names Chrome's drawing backend by hand. Otherwise `swangle`, or `angle-egl` with `MOTION_GPU` |
| `REMOTION_LICENSE_KEY` | service | empty | see below |

- **Give it memory.** A render peaks at several gigabytes, and a 4K one at far more:
  [the figures](quality.md#finished-clips). Under Docker Desktop the limit is the one
  set for Docker, not the machine's. `docker-compose.gpu.yaml` caps the service at
  10 GB.
- **If a render is killed,** by Linux for memory or by you, the clip is made with
  captions only. If the whole service went down, so are the clips after it, and
  `finish_note` says so. Compose sets no restart policy, so start it again with
  `docker compose up -d motion`. Killing it by hand was tested; really running out
  of memory was not. If Linux kills the *backend* instead, the job ends as
  `failed: interrupted by a server restart`.
- **Update both together.** The two exchange a document whose required fields can
  change, and a service that gets an older one refuses it. Every clip then falls back.
  `docker compose up -d --build qatf motion`.
- **One clip at a time.** The service renders one clip and answers "busy" to anyone
  else; the backend waits its turn. Raising `QATF_WORKERS` does not make Finished
  clips faster.
- **Licence.** Remotion is free for individuals, non-profits and companies of up to 3
  employees; a larger company needs a [paid licence](licensing.md#remotion). Put its
  key in `.env` as `REMOTION_LICENSE_KEY`. **With a key, each render reports usage to
  Remotion over the network**, so the container needs internet access. Without one,
  rendering needs none.

#### Without Docker

Node 22 or newer. The first start needs internet, to download Chrome:

```bash
cd qatf-motion
npm ci && npm run build
MOTION_ROOT=/path/to/shared npm start
```

Then point the CLI, or your own server, at it:

```bash
export QATF_MOTION_URL=http://localhost:3001
export QATF_MOTION_ROOT=/path/to/shared
qatf talk.mov -o /path/to/shared/reels --finish template
```

For a server, `QATF_DATA_DIR` must also be inside that folder.

### The frontend service

`frontend` builds from `./qatf-frontend` and publishes the web UI on `:3000`; it
`depends_on: [qatf]` but does not gate on the backend being healthy, only
started. nginx serves the static build and reverse-proxies `/api/*` to the
`qatf` service on the compose network, so the browser only ever talks to one
origin. **The UI adds no auth of its own** — it is the same unauthenticated
trust model as the API itself (see [security.md](security.md)); whatever you put
in front of `:3000` (or `:8000`, if exposed directly) is the only gate either
way.

### Live reload while developing

```bash
docker compose -f docker-compose.yaml -f docker-compose.dev.yaml up
```

`docker-compose.dev.yaml` bind-mounts the source into both containers, so a file
saved on the host takes effect without an image rebuild:

| | how the change lands | rebuild needed? |
| --- | --- | --- |
| `qatf-frontend/src/**` | Vite dev server, hot module replacement | no |
| `qatf-backend/qatf/**` | `uvicorn --reload` restarts the app | no |
| `package-lock.json`, `pyproject.toml` | dependency change | **yes** |

Four details that are load-bearing rather than incidental:

- The frontend image gains a `dev` target that stops after `npm ci` and runs
  the Vite dev server; the published port stays `:3000` (mapped to Vite's 5173)
  so the URL does not change between modes.
- Inside the frontend container `localhost` is that container, not the backend,
  so the dev overlay sets `QATF_API_TARGET=http://qatf:8000` and
  `vite.config.ts` reads it. The `/api` prefix is stripped by the Vite proxy
  exactly as nginx strips it in production.
- The backend mount is **read-only** and `--reload-dir` is pinned to
  `/app/qatf`. Watching `/data` instead would restart the server every time a
  job wrote a record or a rendered clip — most painfully, mid-render.
- An anonymous volume covers `/app/node_modules`. Without it the host directory
  (or its absence) shadows what `npm ci` installed in the image and the
  container starts with no dependencies at all.

Bind mounts on Windows and WSL do not deliver inotify events into a container,
so Vite is configured to poll. That is why saving a file is picked up in about a
second rather than instantly.

**This overlay is for development only.** It runs a file watcher and an
unminified dev server; plain `docker compose up` still starts the production
stack.

### Pointing at a local model

```bash
QATF_LLM_PROVIDER=ollama QATF_LLM_BASE_URL=http://ollama:11434/v1
QATF_LLM_PROVIDER=vllm   QATF_LLM_BASE_URL=http://vllm:8000/v1
```

The `ollama-pull` one-shot service pulls `glm4:9b` up front so the first clip
request is not a cold download.

vLLM supports **guided decoding**, so `json_schema` is real there rather than
best-effort — which is why the `vllm` preset declares it and the `ollama` preset
does not. See [providers.md](providers.md#structured-output-is-three-tiers-not-a-boolean).

**Kimi K2 is ~1T parameters and does not self-host on a consumer GPU.** GLM-4-9B
does fit one 16–24 GB GPU quantised, which is why both local profiles pull it.

---

## Running the server

```bash
cd qatf-backend
uvicorn qatf.api:app --reload      # development
qatf-serve                         # reads QATF_HOST / QATF_PORT
python -m qatf.api                 # same
```

| Variable | Default | |
| --- | --- | --- |
| `QATF_DATA_DIR` | `qatf-data` | job directories |
| `QATF_MEDIA_ROOT` | `.` | the `POST /jobs` sandbox — a **security boundary** |
| `QATF_WORKERS` | `1` | concurrent jobs |
| `QATF_MAX_UPLOAD_MB` | `2048` | |
| `QATF_HOST` / `QATF_PORT` | `127.0.0.1` / `8000` | |
| `QATF_ENCODER` | `auto` | `auto`, `gpu` or `cpu`: [where clips are encoded](#encoding-and-drawing) |
| `QATF_MOTION_URL` / `QATF_MOTION_ROOT` | unset / the data directory | [the motion service](#the-motion-service) |

### Set `QATF_MEDIA_ROOT` deliberately

It defaults to `.`, which is fine for development and wrong for anything
exposed. Without a tight root, a `POST /jobs` body naming `../../etc/passwd`
would have the server transcribe any file the process can read. Absolute paths
are allowed but must still resolve inside it.

### Leave `QATF_WORKERS` at 1 on a single GPU

Two concurrent `large-v3` loads fight over the same device. Raise it only for
CPU-bound render-only work.

---

## Before this runs behind anything real

Three gaps, all deliberate given the dependency budget — a thread pool and job
records as SQLite rows, no broker and no cross-process job claiming:

1. **Jobs do not survive a restart.** State persists, the worker does not. On
   startup anything left running is marked `failed: interrupted by a server
   restart`. That is honest, not a bug, but it is **the first thing to fix** for a
   real deployment. The cached transcript survives, so a resubmitted job that died
   during rendering restarts cheaply.
2. **Cancellation is cooperative.** It lands between stages and between clips,
   never mid-ffmpeg.
3. **No auth, no rate limiting, no quota.** Put something in front of it.
4. **Do not run more than one server process against the same `QATF_DATA_DIR`.**
   SQLite's WAL mode makes concurrent *writes* to the job database safe; it does
   not make `QATF_WORKERS` safe *across processes*. Two processes would each
   pull queued jobs onto their own pool and run the same job twice — nothing
   claims a job atomically yet. See
   [api.md](api.md#limits-to-know-before-deploying).

Also unaddressed: nothing cleans up old job directories. A 4K source plus its
wav plus its clips is not small, and `DELETE /jobs/{id}` is the only reaper.

**Read [security.md](security.md) first.** It carries the trust model, where each
boundary is enforced, and the gaps that are your problem rather than the code's —
including that `docker compose up` publishes an unauthenticated API on every
interface.

---

## Tests

Seconds to run. No ffmpeg, GPU, API key or network needed.

```bash
cd qatf-backend
python tests/smoke_db.py
python tests/smoke_pipeline.py
python tests/smoke_llm.py
python tests/smoke_api.py
python tests/load_api.py          # ~20s
ruff check .

cd ../qatf-motion && npm test     # the Finished template's schedule, and its server
```

Each suite prints its own `N passed, 0 failed`.

`tests/verify_render.py` is the one that needs ffmpeg. It renders clips and measures
the picture. One part of it renders two short Finished clips and runs only when
`QATF_MOTION_URL` and `QATF_MOTION_ROOT` point at a running motion service.

**Every suite must stay green, and new behaviour gets a check.** CI runs all of them
on every push and pull request, `qatf-motion`'s included. The one thing it does not
run is the part of `verify_render.py` that needs a motion service. The smoke suites
run locally in seconds, so there is rarely a reason to find out from CI rather than
before you push.

`load_api.py` is a load *test*, not a benchmark: it asserts and exits non-zero.
It found two things a sequential suite could not — `/healthz` spawning a process
per request, and the cost of stat()ing every clip on every list — and its
thresholds exist to stop both coming back. Raise `--jobs` and `--concurrency` to
push harder:

```bash
cd qatf-backend
python tests/load_api.py --jobs 500 --concurrency 48 --rounds 8
```

What they actually cover:

- **`smoke_db.py`** — `core/db.py` in isolation: WAL and `busy_timeout` are
  actually on, migrations are idempotent and carry a v1 database's data forward
  to v2 without loss, each thread gets its own connection, a failed transaction
  leaves nothing behind, and a corrupt file raises rather than reading as empty.
- **`smoke_pipeline.py`** — timestamp formatting and carry, slugify, caption
  grouping under both budgets, ASS escaping, RTL detection and the
  no-per-word-tags rule, filtergraph escaping and mode rejection, encoder flags
  (no forced `-r`, crf forwarded), device resolution and the CUDA-to-CPU
  fallback, transcript cache keys including vocabulary, fixups (with an explicit
  assertion that **timings are untouched**), snap edge cases, model-response
  parsing.
- **`smoke_llm.py`** — provider request shapes with the SDK client faked. Proves
  request *shape*, not that any endpoint accepts it.
- **`smoke_api.py`** — job state machine, transcript cache round trip, plan
  replace with and without re-snap, re-render replacing outputs, upload
  size/extension/JSON limits, media-root escape rejected, download traversal
  rejected, OpenAPI completeness (every operation summarised, tagged, hand-named
  and error-typed), restart recovery. It fakes `pipeline.audio.run`,
  `pipeline.encode.run`, `pipeline.asr.transcribe` and
  `pipeline.select.pick_clips`, so it **proves nothing about those four**.

### Working without a GPU or an API key

Stages 1, 4 and 5 can be exercised by seeding
`<work>/words-<model>-<lang>.json` and running with `--plan`. Use that for
render-path work instead of waiting on transcription. (The legacy filename
still works — `asr.read_cache` imports it into `qatf.db` on first read.)

Any change to a filtergraph or to caption generation must be verified by
**rendering a clip and looking at an extracted frame**. ffprobe reporting correct
dimensions is not sufficient — the caption overflow bug passed every dimension
check.

```bash
ffmpeg -f lavfi -i testsrc2=size=1280x720:rate=30:duration=20 test.mp4
```
