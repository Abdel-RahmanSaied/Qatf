# Episode Promo Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A new kind of qatf job, `promo`, that turns one episode into one ~25 s vertical trailer: pieces chosen by the model and found by their words, reviewed by the owner, drawn by a new `promo` template in qatf-motion with a header and a "watch it on YouTube" end card.

**Architecture:** Stage 3 gets a second prompt that returns quotes, not times. `pipeline/promo.py` finds each quote in the transcript, `snap`s it, and keeps its edges off the neighbouring words. `pipeline/promo_render.py` cuts each piece with ffmpeg, freezes the holds, joins everything into one muted video plus one voice, and sends a `template: "promo"` manifest to qatf-motion. qatf-motion draws the `Promo` composition and synthesises the boom and the whoosh. 5f mixes them under the voice.

**Tech Stack:** Python 3.12 (FastAPI, pydantic, stdlib HTTP), ffmpeg, Node 22 + Remotion 4.0.550 (React 19), React + Vite + TS frontend, vitest.

**Spec:** `docs/superpowers/specs/2026-12-21-episode-promo-design.md`. Read it before any task. Every "why" is there, not here.

## Global Constraints

- Branch first: `git switch -c feat/episode-promo`. Never commit to `main`.
- **Never add a `Co-Authored-By:` trailer naming any AI model** to a commit (global `~/.claude/CLAUDE.md`).
- Python suites, `ruff` and ffmpeg run **in Docker**, never on the Windows host (Smart App Control blocks them). The image is `qutf-qatf`, and it runs on a copy of the whole repo:
  `docker run --rm -v "E:/Qutf:/src:ro" qutf-qatf sh -c 'cp -r /src /w && cd /w/qatf-backend && <CMD>'`
  Below, `PY <CMD>` means exactly this. Never `docker compose down -v`, which deletes the speech model.
- Node work (`qatf-motion`, `qatf-frontend`) runs on the host with `npm`.
- Layering: `api -> jobs -> pipeline -> llm -> core`. `core` imports nothing of ours. Stages 1, 4 and 5 call no model.
- **The model never emits a time.** Piece edges come from Whisper words → `cuts.snap` → `promo.limit_edges`. `snap` itself is not changed.
- No new Python dependency. Remotion stays pinned at `4.0.550`. New fonts are OFL, ship with their licence files, and are listed in `docs/licensing.md`.
- No validator message quotes the rejected value. Name the allowed set instead.
- Every caller text (hook, badge, cta, titles, series, handle) reaches React as **text children only**.
- Every new route gets a summary, a description, a tag, a hand-written `operationId` and declared errors from `qatf/api/openapi.py` (`smoke_api.py` asserts this).
- Every visible word in the UI goes in both `src/i18n/en.ts` and `src/i18n/ar.ts`. Stylesheets use logical properties only.
- Values pinned by the spec (in `qatf/core/constants.py` unless stated otherwise):
  `PROMO_SECONDS = 20` (allowed 10-45), `PROMO_PIECES = (3, 7)`, `PROMO_SLACK = 3.0`, `QUOTE_WINDOW = 30.0`, `BEAT_HOLD = 0.9`, `LAST_HOLD = 0.4`, `JOIN_FADE = 0.008`, `PROMO_END_SECONDS = 5.0` (mirrored as `END_SECONDS` in `qatf-motion/src/promo-schedule.mjs`), `PROMO_ZOOM_MAX = 1.4`, `PROMO_OUTPUT = "promo.mp4"`, `MAX_THUMBNAIL_BYTES = 10 * 1024 * 1024`, `THUMBNAIL_BOX = (1280, 720)`.
- Labels (`PROMO_LABELS`, keyed by direction):
  - rtl: badge «الحلقة كاملة على يوتيوب», cta «شوف الحلقة كاملة على يوتيوب», cta_accent «على يوتيوب», search «ابحث على يوتيوب:»
  - ltr: "Full episode on YouTube", "Watch the full episode on YouTube", "on YouTube", "Search YouTube:"

## Review Focus

1. **The same line said twice in an episode.** The match nearest `at_mmss` must win, and two pieces quoting one line must be flagged `overlap`, not silently merged. Tests in Task 2.
2. **`kind` sent in a `POST /render` body.** A plan's shape depends on its kind, so switching kind at render must be a 422, never a crash halfway through a render. Test in Task 8.
3. **A thumbnail uploaded while the promo is rendering.** Must be a 409. Replacing the file Chrome is reading mid-render corrupts the end card. Test in Task 8.
4. **A transcript word corrected after the plan exists.** Piece `text` is derived on read from the current words, so the editor shows the corrected word and the stored times stay untouched. Test in Task 8.
5. **A 3-hour episode.** The promo prompt goes through the same `provider.fits` guard as clips and raises `TranscriptTooLong`, not a provider 400. Test in Task 3.

---

### Task 1: Reference copy and the clean export

**Files:**
- Create: `qatf-motion/reference/promo/` (copies of `Promo.tsx`, `PromoSource.tsx`, `PromoHeader.tsx`, `PromoCaptions.tsx`, `PromoEndCard.tsx` from `E:\Youtube content\السوفتوير فين\1\src\promo\`)
- Modify: `qatf-motion/reference/README.md` (one paragraph: what the promo reference is, that it is never built, and that it imports episode-project modules that do not exist here)
- Outside the repo, no commit: `E:\Youtube content\السوفتوير فين\1\src\episode\Footage.tsx`, `...\1\edit\render-final.mjs`, `...\1\package.json`

**Interfaces:**
- Produces: `qatf-motion/reference/promo/*.tsx`, the visual reference for Tasks 10 and 11.

- [ ] **Step 1: Copy the five files** into `qatf-motion/reference/promo/`. Check that `qatf-motion/tsconfig.json` and the vitest config do not pick up `reference/`, just as they skip the Finished reference today. Confirm with `cd qatf-motion && npm run typecheck`. Expected: exit 0.
- [ ] **Step 2: Make captions switchable in the episode project.** In `Footage.tsx`, render `<EpisodeCaptions />` only when `getInputProps().captions !== false` (`getInputProps` from `remotion`). In `render-final.mjs`, handle `--clean=1`: pass `--props={"captions":false}` to the CLI and write `final/episode-4k-clean.mp4`. Add `"export:clean": "node edit/render-final.mjs --clean=1"` to `package.json`.
- [ ] **Step 3: Verify by eye.** Run `node edit/render-final.mjs --clean=1 --still=900` in the episode project and open the still: no caption band. Run it without `--clean`: the band is there.
- [ ] **Step 4: Commit (qatf repo only)**

```bash
git add qatf-motion/reference
git commit -m "docs(motion): keep the hand-made promo as the promo template's reference"
```

---

### Task 2: Promo plan types, piece matching and edges

**Files:**
- Modify: `qatf-backend/qatf/core/types.py` (new dataclasses and their dict helpers)
- Modify: `qatf-backend/qatf/core/constants.py` (every value under Global Constraints)
- Modify: `qatf-backend/qatf/core/errors.py`
- Create: `qatf-backend/qatf/pipeline/promo.py`
- Test: `qatf-backend/tests/smoke_pipeline.py` (new `section("promo: ...")` blocks at the end)

**Interfaces:**
- Produces (in `core/types.py`):
  ```python
  @dataclass
  class DraftPiece:          # what stage 3 returns, before matching
      at: float              # seconds, from at_mmss
      quote: str
      role: str = ""         # "hook" | "turn" | "problem" | "cliffhanger" | ""
      beat: bool = False

  @dataclass
  class PromoDraft:
      pieces: list[DraftPiece]
      hook: str = ""
      hook_accent: str = ""

  @dataclass
  class Piece:
      start: float | None    # None = unplaced
      end: float | None
      quote: str = ""        # what the model quoted; kept so an unplaced piece can be shown
      role: str = ""
      beat: bool = False
      problem: str | None = None   # None | "unmatched" | "overlap"

  @dataclass
  class PromoPlan:
      pieces: list[Piece]
      hook: str = ""; hook_accent: str = ""; badge: str = ""
      cta: str = ""; cta_accent: str = ""
      episode_title: str = ""; length_label: str = ""

  def promo_to_dict(plan: PromoPlan) -> dict: ...
  def promo_from_dict(data: dict) -> PromoPlan: ...
  ```
- Produces (in `core/errors.py`): `PromoNotReady(QatfError)`, status 409. Its message is one of a fixed set of reasons, never caller text. `ThumbnailInvalid(QatfError)`, status 415.
- Produces (in `pipeline/promo.py`):
  - `find_quote(words: list[Word], quote: str, near: float, window: float = QUOTE_WINDOW) -> tuple[int, int] | None`: word indexes of the match whose first word starts closest to `near`, within `window`. Same token rule as `emphasis.find_phrase` (`token_key`; skips blank and tatweel words).
  - `limit_edges(start: float, end: float, words: list[Word]) -> tuple[float, float]`: pulls `start` up to at least the midpoint of the gap before the first word inside, and `end` down to at most the midpoint of the gap after the last word inside.
  - `cut(start: float, end: float, words: list[Word], tail: float) -> tuple[float, float]`: `cuts.snap` on a `Clip`, then `limit_edges`. Must be idempotent.
  - `place(draft: PromoDraft, words: list[Word], tail: float) -> list[Piece]`
  - `flag_overlaps(pieces: list[Piece]) -> list[Piece]`: returns new pieces with `problem="overlap"` on the later piece of any overlapping pair, in playing order.
  - `total_seconds(pieces: list[Piece]) -> float`: placed pieces only, holds excluded.
  - `length_flag(pieces: list[Piece], target: int) -> str | None`: `"short"` or `"long"` outside `target ± PROMO_SLACK`.
  - `piece_text(piece: Piece, words: list[Word]) -> str`: the shown words inside the piece, joined. `""` when unplaced.
  - `length_label(seconds: float) -> str`: `"9:03"`, or `"1:02:05"` from an hour.
  - `default_texts(direction: str) -> dict[str, str]`: `badge`, `cta`, `cta_accent` from `PROMO_LABELS`.

- [ ] **Step 1: Write the failing checks** in `smoke_pipeline.py`. Use the existing `words(n, step)` helper and a hand-built Arabic word list for repeats:
  ```python
  section("promo: finding a quoted piece")
  ws = [Word(t, i * 0.5, i * 0.5 + 0.4) for i, t in enumerate("a b c d e f a b c g".split())]
  check("exact quote found", find_quote(ws, "c d e", near=1.0) == (2, 4))
  check("the repeat nearest at_mmss wins", find_quote(ws, "a b", near=3.4) == (6, 7))
  check("outside the window is no match", find_quote(ws, "a b c", near=200.0) is None)
  arabic_ws = [Word("ان", 0.0, 0.3), Word("شاء", 0.35, 0.6), Word("الله", 0.65, 0.9)]
  check("spelling variants match by token key", find_quote(arabic_ws, "إن شاء الله", near=0) == (0, 2))
  stutter = [Word("قال", 0.0, 0.3), Word("كـ", 0.35, 0.4), Word("طبيعتنا", 0.45, 0.9)]
  check("a quote reads across a tatweel fragment", find_quote(stutter, "قال طبيعتنا", near=0) == (0, 2))
  section("promo: edges stay off the neighbouring words")
  tight = [Word("x", 0.0, 0.40), Word("y", 0.42, 0.80), Word("z", 0.82, 1.20)]
  s, e = cut(0.42, 0.80, tight, tail=0.35)
  check("end stops at the middle of the gap", e <= 0.81 + 1e-9, e)
  check("start stops at the middle of the gap", s >= 0.41 - 1e-9, s)
  check("cut is idempotent", cut(s, e, tight, tail=0.35) == (s, e))
  sparse = [Word("x", 0.0, 0.4), Word("y", 2.4, 2.8), Word("z", 4.8, 5.2)]
  check("in silence the snap padding survives",
        cut(2.4, 2.8, sparse, tail=0.35) == (2.25, 3.15), cut(2.4, 2.8, sparse, tail=0.35))
  section("promo: placing a draft")
  pieces = place(PromoDraft([DraftPiece(1.0, "c d e"), DraftPiece(9.0, "nothing like this")]), ws, tail=0.35)
  check("unmatched piece kept, unplaced and named", pieces[1].start is None and pieces[1].problem == "unmatched")
  check("placed piece edges are word edges", pieces[0].start <= ws[2].start and pieces[0].end >= ws[4].end)
  twice = place(PromoDraft([DraftPiece(1.0, "c d e"), DraftPiece(1.0, "c d e")]), ws, tail=0.35)
  check("two pieces quoting one line: the later is flagged overlap",
        flag_overlaps(twice)[0].problem is None and flag_overlaps(twice)[1].problem == "overlap")
  five = [Piece(i * 10.0, i * 10.0 + 5.0) for i in range(3)]       # 15 s
  four_fives = [Piece(i * 10.0, i * 10.0 + 5.0) for i in range(4)]  # 20 s
  check("length flag", length_flag(five, 20) == "short" and length_flag(four_fives, 20) is None)
  check("length label", length_label(543) == "9:03" and length_label(3725) == "1:02:05")
  check("promo dict round trip", promo_from_dict(promo_to_dict(plan)) == plan)  # plan: two pieces, one unplaced, every text set
  ```
- [ ] **Step 2: Run and see them fail.** `PY python tests/smoke_pipeline.py`. Expected: ImportError on `qatf.pipeline.promo`.
- [ ] **Step 3: Implement** the types, constants and errors, then `pipeline/promo.py`. Make `emphasis._tokens` public as `emphasis.tokens` and use it, so the two matchers cannot drift.
- [ ] **Step 4: Run.** `PY python tests/smoke_pipeline.py`. Expected: all pass, `0 failed`. Then `PY ruff check .`. Expected: clean.
- [ ] **Step 5: Commit** `feat(promo): find quoted pieces in the transcript and cut them on word edges`.

---

### Task 3: Stage 3 promo prompt and `plan_promo`

**Files:**
- Modify: `qatf-backend/qatf/pipeline/select.py`
- Modify: `qatf-backend/qatf/pipeline/__init__.py`
- Test: `qatf-backend/tests/smoke_pipeline.py`, `qatf-backend/tests/smoke_llm.py`

**Interfaces:**
- Consumes: Task 2's types, `promo.place`, `promo.flag_overlaps`, `promo.default_texts`, `finish.direction`.
- Produces:
  - `select.PROMO_SCHEMA`: `{"pieces": [{"at_mmss", "quote", "role", "beat"}], "hook", "hook_accent"}`, every key required, `additionalProperties: false` throughout, `role` an enum of the four roles.
  - `select.build_promo_prompt(words: list[Word], seconds: int, title: str) -> str`
  - `select.parse_promo_response(raw: str) -> PromoDraft`. Fence stripping as in `parse_response`. Accepts a bare `pieces` array. Raises `ModelResponseError` on a malformed piece. Ignores any `start`, `end` or `*_seconds` key a model adds.
  - `select.pick_promo(words, seconds, title, model=None, provider=None, settings=None) -> PromoDraft`: the same `fits`, refusal and truncation handling as `pick_clips`.
  - `pipeline.plan_promo(words, seconds, title, *, settings=None, timing_source=None, model=None) -> PromoPlan`: pick, place (tail from `cuts.tail_for`), `flag_overlaps`, `default_texts(direction(words))`, `episode_title=title`. Goes through the modules, not the re-exported names, as `plan_clips` does.
  - `pipeline.replan_promo(plan: PromoPlan, words, timing_source) -> PromoPlan`: re-cuts every placed piece with `promo.cut`, keeps unplaced pieces as they are, clears and recomputes `overlap`.

**What the prompt must say** (in English, like `PROMPT`; the substance is fixed, the wording is yours): a trailer for the whole episode, not a standalone clip. 3-7 pieces in playing order, together about `{seconds}` s. Each piece a line or two the speaker actually says, quoted **exactly** from the transcript, with `at_mmss` the block it is in. Open on a hook, build to the problem, end on the open question, **never include the answer**. Exactly one piece is `beat: true`: the punch, usually the problem. `hook`: a few words for the header, in the transcript's language, never translated. `hook_accent`: the part of `hook` to colour. The episode title, when known, as context.

- [ ] **Step 1: Write the failing checks.**
  - smoke_pipeline: `parse_promo_response` on a fenced object, on a bare array, with an extra `"start": 12.3` key (the result's pieces carry no such value: `DraftPiece` has no field for it), and with a piece missing `quote` (raises `ModelResponseError`). `plan_promo` with `select.pick_promo` patched to return a two-piece draft: both pieces placed and `episode_title` passed through.
  - smoke_llm, in a new `section("promo call — request shape")` modelled on `"emphasis call — request shape"`: Anthropic gets `output_config.format` carrying `PROMO_SCHEMA`; a json_object provider gets `response_format: json_object`; the prompt contains `MM:SS` and never asks for seconds.
  - **Review Focus 5**: `pick_promo` on 27,000 words with a provider whose `fits` returns False raises `TranscriptTooLong`.
- [ ] **Step 2: Run both suites.** `PY python tests/smoke_pipeline.py` and `PY python tests/smoke_llm.py`. Expected: the new checks FAIL.
- [ ] **Step 3: Implement** the four `select` functions and the two `pipeline` functions.
- [ ] **Step 4: Run both suites and `ruff`.** Expected: `0 failed`, clean.
- [ ] **Step 5: Commit** `feat(promo): ask the model for a trailer as quoted pieces`.

---

### Task 4: Thumbnails

**Files:**
- Create: `qatf-backend/qatf/pipeline/thumbnail.py`
- Modify: `qatf-backend/qatf/pipeline/fetch.py`
- Test: `qatf-backend/tests/smoke_pipeline.py`

**Interfaces:**
- Produces:
  - `thumbnail.sniff(data: bytes) -> str | None`: `"png"`, `"jpeg"` or `"webp"`, read from the magic bytes only.
  - `thumbnail.normalise_cmd(src: Path, dest: Path) -> list[str]`: one ffmpeg command that decodes one frame and scales it down to fit `THUMBNAIL_BOX`, never up (`force_original_aspect_ratio=decrease`, then `min()` against the source size), writing JPEG (`-q:v 3`).
  - `thumbnail.store(data: bytes, source_dir: Path) -> Path`: raises `UploadTooLarge` over `MAX_THUMBNAIL_BYTES` and `ThumbnailInvalid` when `sniff` is None or ffmpeg fails. Writes a temp file, runs the command into `source_dir / "thumbnail.jpg"`, **deletes the temp file whatever happens**, and returns the JPEG's path.
  - `thumbnail.path_for(source_dir: Path) -> Path | None`: `thumbnail.jpg` if it exists.
  - `fetch.download(..., want_thumbnail: bool = False)`: sets yt-dlp's `writethumbnail` when asked. `Fetched.thumbnail: Path | None` holds the file yt-dlp wrote.

- [ ] **Step 1: Write the failing checks.** `sniff` on PNG, JPEG and WebP headers, on a text file (None) and on an MP4 header (None). `normalise_cmd` contains `-frames:v 1`, a scale clamped to `THUMBNAIL_BOX`, and ends with `dest`. `store` on 10 MB + 1 byte raises `UploadTooLarge`. `store` with `run` faked to fail raises `ThumbnailInvalid` and leaves no temp file in `source_dir`. `download` with yt-dlp faked: `writethumbnail` is in the options only with `want_thumbnail=True`. Extend the fake in `smoke_api.fake_download` in Task 8, not here.
- [ ] **Step 2: Run.** Expected: FAIL (no module).
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run `smoke_pipeline` and `ruff`.** Expected: pass, clean.
- [ ] **Step 5: Commit** `feat(promo): take a thumbnail by upload or from YouTube, re-encoded on the way in`.

---

### Task 5: Promo 5d/5f building blocks (pure and command-shaped)

**Files:**
- Create: `qatf-backend/qatf/pipeline/promo_render.py`
- Test: `qatf-backend/tests/smoke_pipeline.py`

**Interfaces:**
- Consumes: Task 2 types, `promo.piece_text`, `finish.rel_to_root`, `finish.direction`, `finish.text_direction`, `encode.filtergraph`, `encode.gpu_video_args`, `emphasis.accent_run`.
- Produces:
  - `PromoPaths` (dataclass) and `promo_paths(work: Path, out_dir: Path, count: int) -> PromoPaths`, with fields `pieces_video: list[Path]`, `pieces_voice: list[Path]`, `video`, `voice`, `first_frame`, `thumb`, `motion`, `sfx`, `out` (= `out_dir / PROMO_OUTPUT`). Everything else lives under `<work>/promo/`.
  - `holds_for(pieces: list[Piece]) -> list[float]`: `BEAT_HOLD` on the beat piece, `LAST_HOLD` on the last piece, the larger of the two when they are the same piece, else 0.
  - `starts_for(pieces: list[Piece], holds: list[float]) -> list[float]`: each piece's start on the promo timeline.
  - `retime(words: list[Word], pieces: list[Piece], holds: list[float]) -> list[Word]`: the shown words of each piece, shifted into promo time. Never inside a hold.
  - `piece_cmds(video: Path, piece: Piece, i: int, paths: PromoPaths, *, mode: str, out_size: tuple[int, int], hold: float, x0: int | None, cmd_path: Path | None, gpu: bool) -> list[list[str]]`: [video, voice]. Video: `-ss` before `-i`, `encode.filtergraph`, then `tpad=stop_mode=clone:stop_duration={hold}` when `hold > 0`, H.264 at `PREP_CRF` and `PREP_GOP`, BT.709 tags, never `-r`. Voice: `afade` in and out of `JOIN_FADE`, then `apad=pad_dur={hold}`, 48 kHz PCM, **no loudnorm**.
  - `join_cmds(paths: PromoPaths) -> list[list[str]]`: [video concat (concat demuxer, `-c copy`), voice concat + `VOICE_LOUDNORM`, first frame JPEG of piece 1].
  - `search_text(handle: str | None, series: str | None, direction: str) -> str`: `PROMO_LABELS[dir]["search"] + " " + (handle or series)`, or `""`.
  - `check_renderable(plan: PromoPlan, words: list[Word], *, series: str | None, handle: str | None) -> None`: raises `PromoNotReady` with one of `"the promo has no pieces"`, `"a piece is not placed"`, `"a piece has no words left in it"` (its shown words were edited away), or `"the end card gives nothing to search for: add a title, a show name or a channel handle"`.
  - `build_manifest(plan: PromoPlan, words: list[Word], *, paths: PromoPaths, root: Path, fps: float, holds: list[float], face: dict, series: str, handle: str | None, thumbnail: bool, scale: float, codec: str, crf: int, preset: str, timing_source: str) -> dict`, with exactly the fields of spec §5 plus `frame`:
    - `"template": "promo"` and `version` = `finish.MANIFEST_VERSION`
    - `cuts` = `[{"at": start, "beat": bool}]`, and `holds`
    - `duration` = speech plus holds; the end card is not included
    - `words` as Finished: `text`, `start`, `end`, `caption`
    - `hook_accent` and `cta_accent` resolved with `emphasis.accent_run`
    - `frame` = `paths.first_frame`, which the end card uses when there is no thumbnail
    - `thumbnail` present only when `thumbnail` is true
    - `sfx`, a written `.wav`
  - `deliver_cmd(paths: PromoPaths, *, duration: float, codec: str, preset: str, crf: int, reencode: bool) -> list[str]`: like `finish.deliver_cmd` with `music=True`, except the second input is `paths.sfx` (no ducking). `apad=whole_dur`, `-t duration`, `-tag:v hvc1` for H.265, BT.709.

- [ ] **Step 1: Write the failing checks.** `holds_for` (beat on piece 2 of 4 → `[0, 0.9, 0, 0.4]`, beat on the last → `[0, 0, 0, 0.9]`). `starts_for` with those holds. `retime` puts piece 2's first word at piece 1's length + 0, and no word lands inside a hold. `piece_cmds`: `-ss` precedes `-i`, `tpad` only when `hold > 0`, no `-r`, no `loudnorm` in the voice command. `join_cmds`: the voice command carries `VOICE_LOUDNORM` exactly once. `search_text` covers handle, series only, and neither. `check_renderable` raises for each of its four reasons (for the third, a placed piece whose only word was edited to `""`) and passes with only `series` set. The manifest's keys equal the spec §5 list, `hook_accent` is `""` when not found in `hook`, and no `thumbnail` key appears without one. In `deliver_cmd`, `hvc1` appears only for h265 and `-t` equals `duration`.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run `smoke_pipeline` and `ruff`.** Expected: pass, clean.
- [ ] **Step 5: Commit** `feat(promo): cut, hold, join and describe a promo for the motion service`.

---

### Task 6: `render_promo`: the whole of stage 5 for one promo

**Files:**
- Modify: `qatf-backend/qatf/pipeline/promo_render.py`
- Modify: `qatf-backend/qatf/pipeline/finish.py` (`_spelling_pass` → public `spelling_pass`, callers updated)
- Test: `qatf-backend/tests/smoke_pipeline.py`

**Interfaces:**
- Consumes: Task 5, `motion.render`, `motion.probe_ready`, `finish.face_centre`, `finish.finish_scale`, `encode.run_encode`, `utils.probe_fps`, `utils.run`.
- Produces:
  - `PromoOptions` (dataclass): `mode`, `codec`, `preset`, `crf`, `resolution`, `series: str | None`, `handle: str | None`, `timing_source`, `src: tuple[int, int]`.
  - `render_promo(video: Path, plan: PromoPlan, words: list[Word], out_dir: Path, work: Path, *, root: Path, url: str, opts: PromoOptions, thumbnail: Path | None, should_stop=None, on_progress: Callable[[float, float], None] | None = None) -> Path`. Steps: `check_renderable`; refuse with `MotionNotAvailable` when `motion.probe_ready(url)` is false; delete the old `paths.out`; then piece cmds → join → manifest → `motion.render` → deliver. **No fallback** to captions-only. Every intermediate file under `<work>/promo/` is dropped in `finally`. A half-written `paths.out` is removed on any error. `MotionStopped` propagates. `on_progress(done_seconds, total_seconds)` is held to speech plus holds.
  - Prep scale for promo pieces: `max(PREP_SCALE, PROMO_ZOOM_MAX)`, so the template's strongest zoom never upscales.
  - `reframe` follows the Finished rules: `crop` and `track` through the same helpers, each piece passed as a `Clip(start, end, title="")`. Whatever Finished refuses, `render_promo` refuses with `FinishOptionInvalid`.

- [ ] **Step 1: Write the failing checks**, with `promo_render.run`, `motion.render` and `motion.probe_ready` patched the way `smoke_api.py`'s `job_run`/`job_motion` do it:
  - The commands run in order (pieces, join, then deliver), and the manifest handed to `motion.render` has `"template": "promo"`.
  - The service not ready → `MotionNotAvailable`, and `run` was never called.
  - `motion.render` raising `MotionFailed` → the error propagates, `paths.out` does not exist, and `<work>/promo` is empty.
  - `should_stop` true before the render → `MotionStopped`, with nothing delivered.
  - `thumbnail=None` → the manifest has no `thumbnail` key.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run `smoke_pipeline`, `smoke_api` (the rename must not break the Finished tests) and `ruff`.** Expected: `0 failed`, clean.
- [ ] **Step 5: Commit** `feat(promo): render a promo through the motion service, never falling back`.

---

### Task 7: The job: options, record and worker

**Files:**
- Modify: `qatf-backend/qatf/api/schemas.py` (`JobOptions` only, in this task)
- Modify: `qatf-backend/qatf/jobs/model.py`
- Modify: `qatf-backend/qatf/jobs/worker.py`
- Test: `qatf-backend/tests/smoke_api.py` (a new `section("promo — the job")`, with fakes modelled on `job_spell`, `job_motion` and `job_run`)

**Interfaces:**
- Consumes: `pipeline.plan_promo`, `pipeline.replan_promo`, `promo_render.render_promo`, `thumbnail.store` and `thumbnail.path_for`, `finish.spelling_pass`.
- Produces:
  - `JobOptions.kind: Literal["clips", "promo"] = "clips"`. `promo_seconds: int = Field(PROMO_SECONDS, ge=10, le=45)`. `episode_title: str | None = Field(None, max_length=200)` and `series: str | None = Field(None, max_length=80)`, both stripped, refusing line terminators. A validator sets `auto_render=False` when `kind == "promo"` and `"auto_render" not in self.model_fields_set`.
  - `Job.promo: dict | None = None` (`promo_to_dict` form). No migration: records are JSON documents, and unknown keys are filtered on read.
  - Worker: in `run_pipeline`, a promo job branches after `caption_words`. It calls `plan_promo(words, opts["promo_seconds"], opts.get("episode_title") or job.source_title, ...)`. It sets `length_label` from `fetched.duration` when there was a fetch, else from `probe_duration(job.video)`. It runs `finish.spelling_pass` and stores `spelling` as Finished does, stores `promo`, and stops at `planned` unless `auto_render`. Message: `"[3/5] asking {provider}:{model} for a promo"`. Stage 0 passes `want_thumbnail=(kind == "promo")` and stores the file through `thumbnail.store(Path(f).read_bytes(), job.source_dir(root))`. A thumbnail that fails to store is logged, never fatal.
  - `run_render` on a promo job calls a new `render_promo_job(store, job_id)`. That function sets `state=rendering` and reports `render_progress` with `clip_index=1, clip_count=1`. It sets `outputs=["promo.mp4"]` with its size, `finish_used="promo"` and `state=done`. A `PromoNotReady` or `MotionNotAvailable` fails the job with that message.

- [ ] **Step 1: Write the failing checks.**
  - A promo job created over `POST /jobs` with `kind: "promo"` stops at `planned` without `auto_render` in the body, and its record has `promo` with placed pieces.
  - A clips job is unchanged: same states, `promo` is null.
  - With the motion fake ready, `POST /render` on the promo job ends `done`, with `outputs == ["promo.mp4"]` and `finish_used == "promo"`.
  - With the fake not ready, the job ends `failed`, and its `error` names the motion service.
  - No title, series or handle → `failed` with the "nothing to search for" reason.
- [ ] **Step 2: Run.** `PY python tests/smoke_api.py`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run `smoke_api`, `smoke_pipeline`, `PY python tests/load_api.py` and `ruff`.** Expected: `0 failed`, clean.
- [ ] **Step 5: Commit** `feat(promo): a promo is a kind of job`.

---

### Task 8: API routes

**Files:**
- Modify: `qatf-backend/qatf/api/schemas.py`
- Modify: `qatf-backend/qatf/api/routers/plan.py`
- Create: `qatf-backend/qatf/api/routers/promo.py` (wired up wherever the other routers are included)
- Modify: `qatf-backend/qatf/api/openapi.py` (a `NOT_A_PROMO` and a `PROMO_NOT_READY` declaration)
- Test: `qatf-backend/tests/smoke_api.py`

**Interfaces:**
- Produces (schemas):
  - `PieceModel`: `start: float | None`, `end: float | None` (both finite, `0..MAX_SECONDS`), `text: str` (derived, ignored on input), `quote: str` (max 500), `role: Literal["hook","turn","problem","cliffhanger",""]`, `beat: bool`, `problem: Literal["unmatched","overlap"] | None` (derived, ignored on input).
  - `PromoPlanModel`: `pieces: list[PieceModel]` (max `PROMO_PIECES[1] * 2`), `hook` (80), `hook_accent` (80), `badge` (60), `cta` (80), `cta_accent` (80), `episode_title` (200), `length_label` (`^\d{1,2}(:\d{2}){1,2}$` or empty), plus the derived `total_seconds: float` and `length: Literal["short","long"] | None`. Only one piece may have `beat: true`, else 422.
  - `PromoUpdate`: `plan: PromoPlanModel`, `snap: bool = True`.
  - `JobResponse` gains `promo: PromoPlanModel | None` and `has_thumbnail: bool`.
- Produces (routes, tag `promo`):
  - `GET /jobs/{id}/promo` (`getPromo`): 404 with no plan yet, 409 `NOT_A_PROMO` on a clips job. `text` is derived on read with `piece_text`, from the current caption words (edits applied).
  - `PUT /jobs/{id}/promo` (`replacePromo`): 409 while running. Re-cuts through `replan_promo` when `snap`, and moves the job back to `planned`.
  - `PUT /jobs/{id}/thumbnail` (`putThumbnail`): multipart `file`. Returns `{width, height, size_bytes}`. 409 while the job is `rendering`, 413 too large, 415 not an image.
  - `GET /jobs/{id}/thumbnail` (`getThumbnail`): `image/jpeg`, 404 when there is none.
  - `GET/PUT /jobs/{id}/plan` on a promo job: 409 `NOT_A_PROMO`'s twin, whose message names `/promo`.
  - `POST /jobs/{id}/render` with `kind` in the body set to anything other than the job's own: 422.

- [ ] **Step 1: Write the failing checks.** Round trip: GET → move piece 3 to the front, edit `cta` → PUT → the response keeps the order, the new `cta`, and edges that are fixed points (PUT the response again and every time is unchanged). Two pieces with `beat: true` → 422. A non-finite `start` → 422, with no echo of the value. The thumbnail routes: PNG ok, then GET returns `image/jpeg` whose bytes are not the uploaded ones; a text file → 415; 10 MB + 1 → 413.
  - **Review Focus 3**: thumbnail PUT while `rendering` → 409.
  - **Review Focus 4**: `PUT /transcript` correcting a word inside piece 1 → `GET /promo` shows the corrected word in `text`, with times unchanged.
  - **Review Focus 2**: `POST /render` with `{"kind": "clips"}` on a promo job → 422.
  - `/plan` on a promo job → 409. The OpenAPI checks (summary, description, tag, operationId, declared errors) pass for all four new operations.
  - **Review Focus 1, through the API**: a fake `pick_promo` returning two pieces with one quote → `GET /promo` shows the second as `overlap`.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.** Put each route's behaviour in its docstring, as for `/plan`.
- [ ] **Step 4: Run `smoke_api`, `load_api` and `ruff`.** Expected: `0 failed`, clean.
- [ ] **Step 5: Commit** `feat(api): promo plan and thumbnail routes`.

---

### Task 9: CLI

**Files:**
- Modify: `qatf-backend/qatf/cli/parser.py`, `qatf-backend/qatf/cli/runner.py`
- Test: `qatf-backend/tests/smoke_pipeline.py` (the CLI is already exercised there through `build_parser`; follow that)

**Interfaces:**
- Produces flags: `--promo`, `--promo-seconds N` (10-45), `--episode-title TEXT`, `--series TEXT`, `--thumbnail FILE`. `--promo` requires `QATF_MOTION_URL` and `QATF_MOTION_ROOT`, with `-o` inside the root (the same refusal as `_finish_preflight`). `--plan-only` writes `<out>/promo-plan.json` (`promo_to_dict`). `--promo --plan FILE` reads one and re-cuts it with `replan_promo` unless `--no-snap`. The run prints the pieces with their text and `problem`, and prints the output path.
- [ ] **Step 1: Write the failing checks.** Parse `--promo --series "x" --thumbnail t.png` → the attributes are set. `preflight` on `--promo` without `QATF_MOTION_ROOT` returns a refusal message. `--promo-seconds 9` is a parser error.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.** Keep the logic in `pipeline/`. The runner only parses, reports and sets exit codes.
- [ ] **Step 4: Run `smoke_pipeline` and `ruff`.** Also check that `qatf.cli` still imports neither pydantic nor fastapi; the existing check covers this. Expected: pass.
- [ ] **Step 5: Commit** `feat(cli): --promo`.

---

### Task 10: qatf-motion: the promo manifest, the schedule, the sounds and the server

**Files:**
- Create: `qatf-motion/src/promo-manifest.mjs`, `qatf-motion/src/promo-schedule.mjs`, `qatf-motion/music/sfx.mjs`
- Modify: `qatf-motion/src/manifest.mjs` (`validateAny`), `qatf-motion/server/request.mjs`, `qatf-motion/server.mjs`
- Test: `qatf-motion/test/promo-manifest.test.mjs`, `test/promo-schedule.test.mjs`, `test/sfx.test.mjs`, and new cases in `test/request.test.mjs`

**Interfaces:**
- Produces:
  - `validatePromoManifest(x: unknown): PromoManifest`, and `validateAny(x)` in `manifest.mjs`, which dispatches on `template` (`"saffron"` → `validateManifest`, `"promo"` → `validatePromoManifest`). Bounds: `duration` ≤ 120. `cuts` 1-12, ascending, each `at` inside the duration, at most one `beat`. `holds.length === cuts.length`, each 0-2. Words as Finished (bounded, inside the duration). Text lengths as in Task 8. `length_label` must match the same pattern. `thumbnail` optional and a `safePath`. `sfx` a `safePath`. Directions are `"rtl" | "ltr"`. Errors name the field, as `ManifestError` does.
  - `promo-schedule.mjs` (pure): `END_SECONDS = 5` (must equal backend `PROMO_END_SECONDS`), `ZOOMS = [1.15, 1.3, 1.12, 1.22, 1.38, 1.15]` (from the reference), `promoTotal(m) => m.duration + END_SECONDS`, `zoomAt(m, t) => number`, `pages(m) => {start, end, words: number[]}[]` (caption pages break at every cut and after at most 3 words; a page ends at the next page's start or its last word's end + 0.5 s, whichever comes first), `sfxEvents(m) => {kind: "boom"|"whoosh", at: number}[]` (boom at the start of the beat piece's last word; whoosh at `m.duration - 0.15`).
  - `sfx.mjs`: `boom(rate)` and `whoosh(rate)` → `Float32Array`, synthesised (no samples), and `composeSfx(m, rate = 48000)`, which returns the same shape as `composeBed` for `writeWav`.
  - Server: `COMPOSITIONS = { saffron: "Finished", promo: "Promo" }`. `request.prepare` picks and resolves per template. For promo the inputs are `video`, `audio`, `frame` (piece 1's first frame) and `thumbnail` (optional, must exist), and the written files are `output` (`.mp4`) and `sfx` (`.wav`). The thumbnail gets a `/media/<token>`. After drawing, `writeWav(paths.sfx, composeSfx(m))`, and the `done` line carries `sfx`.
- [ ] **Step 1: Write the failing tests.**
  - Manifest: a valid sample passes; each bound fails, naming its field; a `thumbnail` of `../x.jpg` fails on `thumbnail`; an error message never contains the title.
  - Schedule: every word is on exactly one page; no page crosses a cut; `pages` covers every word with `caption: true`; `zoomAt` steps at each cut; `sfxEvents` gives none when no piece is the beat.
  - sfx: boom and whoosh are non-empty, finite, and peak at or below 1. `composeSfx` lasts `promoTotal(m)`.
  - request: a promo manifest resolves its paths; `sfx` equal to `video` is refused; a saffron manifest still resolves exactly as before.
- [ ] **Step 2: Run.** `cd qatf-motion && npm test`. Expected: the new tests FAIL and the old ones pass.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run `npm test` and `npm run typecheck`.** Expected: all pass, exit 0.
- [ ] **Step 5: Commit** `feat(motion): promo manifest, schedule, sounds and routing`.

---

### Task 11: qatf-motion: the `Promo` composition

**Files:**
- Create: `qatf-motion/src/Promo.tsx`, `src/promo/Header.tsx`, `src/promo/Captions.tsx`, `src/promo/EndCard.tsx`, `src/promo/look.ts`
- Create: `qatf-motion/public/fonts/Lalezar-Regular.ttf`, `public/fonts/IBMPlexSansArabic-Bold.ttf`, and their OFL texts
- Create: `qatf-motion/sample/promo-manifest.json` (built from the reference: the six pieces of episode 1 as `cuts`, their words and texts)
- Modify: `qatf-motion/src/Root.tsx`, `docs/licensing.md`, `qatf-motion/README.md`

**Interfaces:**
- Consumes: Task 10's `PromoManifest`, `promo-schedule.mjs`, and the `reads()` helper from `look.ts`.
- Produces: `export const Promo = ({ manifest }: { manifest: PromoManifest }) => JSX.Element`, registered in `Root.tsx` as `id="Promo"`, 1080x1920, with fps and duration from `calculateMetadata` (`validatePromoManifest`, then `promoTotal`). As with `Finished`, there is no file system access and all input comes through props. Media comes from `m.media` when served, else `staticFile`.

**What each part draws** (from `reference/promo/`, in the reference's sizes and colours; `look.ts` holds them):
- **Header**, on screen for the speech: a top shade; the `series` line in IBM Plex Sans Arabic 700 at 42 px; `hook` in Lalezar 128 with `hook_accent` in `#ffd21f` and the same entrance; the brush stroke under it, revealed from the reading side; the `badge` pill (`#ff0033`, play triangle). It fades over the last 10 frames before the end card. Latin and number runs inside an RTL line sit in `dir="ltr"` spans, so `#1` stays `#1`.
- **Video**: the joined prep video, a punch-in per `cuts` entry from `zoomAt`, origin at the top, so the face drops below the header.
- **Captions**: from `pages`, Lalezar 104, white with a 12 px `#0d0e11` stroke and `paint-order: stroke fill`, the spoken word in `#ffd21f`, unspoken words at opacity 0 (no reflow), the pop scale 0.72→1 over 160 ms. Lines centred about 70% down the frame.
- **End card**, `END_SECONDS`: the thumbnail (else `frame`) blurred as the background; `cta` with `cta_accent` in yellow; the video card with `length_label`; the play button on the card's bottom edge; `episode_title`; and the `search` pill when it is non-empty.

- [ ] **Step 1: Bundle and look.** `npm run build`, then render stills from the sample at frames 20, 300, 440 and the end card's middle, with `npx remotion still src/index.ts Promo out/promo-f<N>.jpg --frame=<N> --props=sample/promo-manifest.json`. Open each one. Compare them side by side with the reference frames from `E:\Youtube content\السوفتوير فين\1\final\promo-vertical.mp4` at the same moments (extract with Remotion's ffmpeg: `npx remotion ffmpeg -ss <t> -i <file> -frames:v 1 out/ref-<N>.jpg`). Expected: the same layout. The header does not cover the face. `#1` reads `#1`. The captions sit above the bottom third.
- [ ] **Step 2: Fix what differs**, then repeat Step 1 until it matches.
- [ ] **Step 3: Run `npm test` and `npm run typecheck`.** Expected: exit 0.
- [ ] **Step 4: Commit** `feat(motion): the Promo composition`.

---

### Task 12: Web UI

**Files:**
- Modify: `qatf-frontend/src/api/types.ts`, `src/api/client.ts`, `src/i18n/en.ts`, `src/i18n/ar.ts`
- Create: `qatf-frontend/src/lib/promo.ts`, `src/lib/promo.test.ts`
- Create: `qatf-frontend/src/components/options/PromoFields.tsx`, `src/components/PromoEditor.tsx` + `.css`, `src/components/ThumbnailField.tsx` + `.css`
- Modify: the New job page (`src/pages/new-job/`), the job page (`src/pages/job/`), `src/lib/display.ts` (a `failureKind` row for `PromoNotReady` and `ThumbnailInvalid`)

**Interfaces:**
- Consumes: the Task 8 wire contract, mirrored by hand in `types.ts`.
- Produces:
  - client: `getPromo(id)`, `putPromo(id, plan, snap = true)`, `uploadThumbnail(id, file, onProgress?)` (XHR, like `uploadJob`), `thumbnailUrl(id)`.
  - `lib/promo.ts` (pure): `movePiece(pieces, from, to)`, `setBeat(pieces, index)` (exactly one beat), `promoSpeechSeconds(pieces)`, `promoIssues(plan, opts) => ("unplaced" | "overlap" | "noDestination")[]` (a mirror that is never stricter than the server), and `promoDirty(saved, draft)`.
  - New job: a first choice, *Clips* or *Promo*. Promo shows `PromoFields` (episode title, show name, handle, speech length) plus a thumbnail picker that uploads right after the job is created. It hides the clip-count and length fields. Beside the link field it shows a note: a link suits only videos without captions burned in. While `motion_ready` is false, Promo cannot be newly picked, and the reason is shown.
  - Job page for a promo job: the video at the top once `done`. Then `PromoEditor`: an ordered list (up, down, delete, add a piece by times, `TimeField` start and end, role shown, a beat radio button, the problem shown in words), the text fields, `ThumbnailField`, and *Save*, disabled until something changes. *Make promo* is disabled while `promoIssues` is non-empty, with the reason shown.
- [ ] **Step 1: Write the failing tests** in `promo.test.ts`: `movePiece` keeps every piece; `setBeat` leaves exactly one beat; `promoIssues` gives `noDestination` only when title, series and handle are all empty, `unplaced` for a piece with `start: null`, and `[]` for a good plan; `promoDirty` is false for an equal plan.
- [ ] **Step 2: Run.** `cd qatf-frontend && npm test`. Expected: FAIL.
- [ ] **Step 3: Implement**, with every string in both dictionaries.
- [ ] **Step 4: Run `npm test` and `npm run build`.** The build runs `tsc` and catches a contract mirror that has drifted. Expected: both exit 0.
- [ ] **Step 5: Look at it.** Start the app with `docker compose up --build`, create a promo job from the clean export, and confirm the plan view shows the pieces and their text. Check the layout in both languages.
- [ ] **Step 6: Commit** `feat(ui): make a promo`.

---

### Task 13: Render check, docs and the real run

**Files:**
- Modify: `qatf-backend/tests/verify_render.py` (fixture F)
- Modify: `CLAUDE.md` (a short "Episode promo" section under Finished clips: what it is, the rules from the spec's anti-goals, where things live; and the verification status), `docs/api.md`, `docs/cli.md`, `docs/quality.md` (only numbers measured here), `README.md`, `docs/superpowers/specs/2026-12-21-episode-promo-design.md` (Status, plus "What shipped differently" if anything did)

- [ ] **Step 1: Fixture F**, which skips without a running qatf-motion, as fixture E does. Build a source of three 4-second solid-colour segments (red, green, blue) with a tone. Make a plan of three pieces, one from each segment, with the beat on piece 2. Render it through `render_promo`. Check: `hvc1`, BT.709, a duration equal to speech + holds + `PROMO_END_SECONDS` within one frame, and a frame 0.1 s after each cut start showing that piece's colour. **Control:** the same check with the colours in the wrong order must fail.
- [ ] **Step 2: Run it** with the stack up: `docker compose up -d`, then `PY python tests/verify_render.py` with `QATF_MOTION_URL` and `QATF_MOTION_ROOT` set as for fixture E. Expected: every check passes, and fixture F's control fails as designed.
- [ ] **Step 3: The real run.** Upload `final/episode-4k-clean.mp4` as a promo job in the web UI (title «حمادة همبكة ونهاية عصر المبرمجين | السوفتوير فين؟ #1», show `</> السوفتوير فين؟ #1`, thumbnail from `final/`). Review the plan, render, download. Watch it next to the hand-made `final/promo-vertical.mp4`. Write down what differs. **The owner listens to it**, and nothing goes in "Verification status" until they have.
- [ ] **Step 4: Docs.** Write only what was run and seen. Put measured times in `docs/quality.md`, and nowhere else.
- [ ] **Step 5: Run every suite one last time:** `PY python tests/smoke_pipeline.py`, `smoke_llm.py`, `smoke_api.py`, `smoke_db.py`, `load_api.py`, `ruff check .`, then `npm test` in `qatf-motion` and `qatf-frontend`. Expected: all green.
- [ ] **Step 6: Commit** `docs(promo): how it works, what was verified`.
