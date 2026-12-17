# Finished Clips Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A per-job option, `finish: "template"`, that turns every clip in a plan into the approved finished clip: opening card, pill captions, zooms, big lines, end card, ducked music bed. Today's captions-only render stays the untouched default.

**Architecture:** ffmpeg cuts and reframes each clip at 1.2x size and writes a normalised voice track (stage 5d). A separate Node service, `qatf-motion/`, renders the Remotion template from a JSON manifest and composes the music bed (stage 5e). ffmpeg then mixes voice and ducked bed and tags the file (stage 5f). The backend talks to the service over HTTP with the standard library. Two text-only model calls run first, spelling and emphasis. Neither can move a cut.

**Tech Stack:** Python 3.12 (stdlib `urllib`, ffmpeg); Node 22, Remotion 4.0.550, React 19.3.1, vitest; React + Vite for the web UI.

**Spec:** [docs/superpowers/specs/2026-12-18-finished-clips-design.md](../specs/2026-12-18-finished-clips-design.md). Read it before any task: this plan says *how*; the spec says *why* and is the authority on behaviour.

**Branch:** `main`, by the owner's instruction. No worktree.

## Global Constraints

- Captions-only stays the default (`finish: "captions"`). Every existing check stays green on a machine with no Node, no Chrome and no motion service.
- Layering: `api -> jobs -> pipeline -> llm -> core`. `core/` imports nothing of ours. No new Python dependency.
- The model never emits a timing. Spelling and emphasis change `Word.text` or return text; cut points come from `cuts.snap` only.
- Remotion pinned to `4.0.550` on every `@remotion/*` package. Every package the template imports is listed in `qatf-motion/package.json`.
- Fonts are bundled files. Nothing is fetched at render time: no `@remotion/google-fonts`.
- `fps` is the source's probed rate. Never `-r`, never a rounded 30.
- Every H.265 output is tagged `hvc1` with BT.709 colour.
- Caller text reaches React as text children only. Never `dangerouslySetInnerHTML`.
- No error or validator message quotes a caller's value (no `{value!r}`). Name the rule instead.
- `QATF_MOTION_URL` and `QATF_MOTION_ROOT` come from the environment only. They are never editable settings. The service reads `MOTION_ROOT` from its own environment and refuses to start without it.
- `REMOTION_LICENSE_KEY` comes from the environment. Unset means no key. Never hard-code `"free-license"`.
- The worker and the CLI call faked functions through their module (`pipeline.motion.render`, `pipeline.enhance.spell`, `pipeline.emphasis.ask`, `pipeline.finish.run`). A `from x import f` binding cannot be faked, and CLAUDE.md records a suite that tested nothing because of one.
- Python tests use `tests/_harness.py` (`section`, `check`, `raises`), not pytest. A suite passes when it prints `N passed, 0 failed`.
- Measured numbers go in `docs/quality.md` (and CLAUDE.md), nowhere else.
- Commit messages carry no `Co-Authored-By` trailer: the owner's standing rule.

## Review Focus

1. **A clip with no pause, or shorter than 2.5s.** Expect expand at 2.5s, or at half the clip if shorter. There is one shot with no punch-ins, and the render does not fail. Pinned in Task 2.
2. **A title the accent does not occur in, or a long title.** Expect no highlighted line, at most 3 title lines and no overflow. Pinned in Task 2.
3. **Blank words and tatweel stutters inside a clip.** Expect blank words left out of the manifest. A word ending in a tatweel keeps its timing and is marked not captioned. Pinned in Task 12.
4. **The service dies mid-stream, or a stream ends with no `done` line.** Expect `MotionFailed`; that clip falls back to captions-only, and the job records it. Pinned in Task 14 (client) and Task 15 (worker).
5. **An English (LTR) clip.** Expect `direction: "ltr"`, the English end-card label, and a pill moving left to right. Pinned in Task 12 and Task 18 (fixture E).

---

## Part 1: the motion service (`qatf-motion/`)

### Task 1: Bring the approved template into the repo

The scratch copy can disappear: this task comes first.

**Files:**

- Create: `qatf-motion/reference/` (verbatim copy of `qatf-promo/out/test-clip/template-src/*`, never edited, plus `reference/README.md` saying what it is)
- Create: `qatf-motion/package.json`, `qatf-motion/tsconfig.json`, `qatf-motion/remotion.config.ts`, `qatf-motion/.gitignore`
- Create: `qatf-motion/public/fonts/Alexandria[wght].ttf`, `qatf-motion/public/fonts/OFL.txt`
- Create: `qatf-motion/src/look.ts` (ported from `reference/look.ts`)

**Interfaces:**

- Produces: `look.ts` exports the test's design constants unchanged (`SAFFRON = "#F5A91E"`, `INK = "#17120A"`, `WHITE`, easings, `clamp`, `widthOf`, `fontFamily`) and `useFontReady()`. These now load from local files.

- [ ] **Step 1: Copy the reference.** Copy `qatf-promo/out/test-clip/template-src/*` to `qatf-motion/reference/`. Run `git status qatf-motion/reference`; expected: 8 new files (`BigLine.tsx Captions.tsx Cards.tsx Speaker.tsx clip.ts index.tsx look.ts sound.mjs`).
- [ ] **Step 2: Write `package.json`.** Name `qatf-motion`, `"private": true`, `"type": "module"`, `engines.node: ">=22"`.
  - Dependencies, exact pins: `remotion`, `@remotion/cli`, `@remotion/bundler`, `@remotion/renderer`, `@remotion/media`, `@remotion/effects`, `@remotion/fonts`, all `4.0.550`; `react` and `react-dom` `19.3.1`.
  - Dev dependencies: `typescript 5.9.3`, `@types/react 19.3.0`, `@types/node`, and `vitest` at the range `qatf-frontend/package.json` uses (`^3.0.0`).
  - Scripts: `"build": "remotion bundle src/index.ts --out-dir build"`, `"start": "node server.mjs"`, `"test": "vitest run"`, `"typecheck": "tsc --noEmit"`.
  - `tsconfig.json` sets `allowJs` and `checkJs`, because shared logic is `.mjs` with JSDoc types (Task 2). `remotion.config.ts` copies the scratch one (`Config.setRspack(true); Config.setOverwriteOutput(true);`). `.gitignore` covers `node_modules/`, `build/`, `out/` and `public/sample/`.
- [ ] **Step 3: Bundle the font.** Download `Alexandria[wght].ttf` and `OFL.txt` from `https://github.com/google/fonts/tree/main/ofl/alexandria` into `public/fonts/`. In `look.ts`, replace `@remotion/google-fonts/Alexandria` with `loadFont` from `@remotion/fonts`: family `Alexandria`, `url: staticFile("fonts/Alexandria[wght].ttf")`, weights `"600"` and `"800"`. Keep `useFontReady()`'s signature.
- [ ] **Step 4: Install and check.** Run `cd qatf-motion && npm install && npx tsc --noEmit`. Expected: exit 0. Commit `package-lock.json`.
- [ ] **Step 5: Commit**

```bash
git add qatf-motion
git commit -m "feat(motion): bring the approved finished-clip template into the repo"
```

### Task 2: Manifest, schedule and layout as pure, tested modules

**Files:**

- Create: `qatf-motion/src/manifest.mjs`, `qatf-motion/src/schedule.mjs`, `qatf-motion/src/layout.mjs`
- Create: `qatf-motion/sample/manifest.json` (the test clip's data, below)
- Test: `qatf-motion/test/manifest.test.mjs`, `test/schedule.test.mjs`, `test/layout.test.mjs`

**Interfaces:**

- Produces, `manifest.mjs`:
  - `validateManifest(x: unknown): Manifest`. Throws `ManifestError` whose `.field` names the bad field and whose message never contains a value.
  - `Manifest` is the spec's JSON plus five fields: `preset: string` (the job's encoder preset, used for H.264 only), `music: boolean`, `last_frame: string`, `bed: string` (output path for the composed bed) and `media` (`{video, last_frame}` URLs, filled by the server, never by the backend).
  - `words[]` items are `{text, start, end, caption: boolean}`. `emphasis[]` items are `{from, to}` word indexes. `end_card` is optional.
- Produces, `schedule.mjs`:
  - `expandAt(pauses, duration): number`
  - `shots(pauses, duration): {at: number, zoom: number}[]`
  - `bigLineWindows(emphasis, words, pauses): {from: number, to: number, start: number, until: number}[]`. `start` is the first word's start. `until` is the end of the first pause that starts after the phrase's last word *starts*; with no such pause, it is that start + 0.8s. Word ends from a caption track are upper bounds, so they are not used here.
  - `endStart(m: Manifest): number` (= `m.duration`)
  - `totalSeconds(m: Manifest): number` (`duration + 3.2` if `end_card`, else `duration`)
  - Constants: `ZOOMS = [1, 1.17, 1.05, 1.24, 1.1]`, `END_SECONDS = 3.2`.
- Produces, `layout.mjs`:
  - `breakCaptionLines(words, pauses, measure, maxWidth): number[][]` (groups of word indexes)
  - `titleLines(title, accent, measure, maxWidth): {text: string, accent: boolean}[]`
  - `measure` is `(text: string) => number`. The template passes a measurer built from `widthOf`; tests pass a fake.

- [ ] **Step 1: Write `sample/manifest.json`** from `reference/clip.ts`:
  - `fps 30000/1001`, `duration 24.4`, `direction "rtl"`, `timing_source "captions"`.
  - The 49 words. Each word's `end` is the next word's start; the last word ends at 24.4.
  - `pauses` and `face` as in `clip.ts`.
  - `title "هل السعي وحده كافي لتحقيق النجاح؟"`, `title_accent "وحده كافي"`.
  - `emphasis [{from:11,to:13},{from:44,to:47}]`.
  - `end_card {label:"الفيديو كامل على القناة", title:"ليه ساعات بنسعى ومبنوصلش؟", handle:"@Abdel-RahmanSaied"}`.
  - `scale 1`, `codec "h264"`, `crf 20`, `preset "medium"`, `music true`.
  - Paths `sample/prep.mp4`, `sample/voice.wav`, `sample/last.jpg`, `sample/motion.mp4`, `sample/bed.wav`.
- [ ] **Step 2: Write the failing tests**

```js
// schedule.test.mjs
const P = sample.pauses;
expect(expandAt(P, 24.4)).toBe(3.31);              // first pause starting after 2s
expect(expandAt([], 24.4)).toBe(2.5);              // no pause
expect(expandAt([], 1.8)).toBe(0.9);               // clip shorter than 2.5s: half of it
expect(shots(P, 24.4).map(s => s.zoom).slice(0, 5)).toEqual([1, 1.17, 1.05, 1.24, 1.1]);
expect(shots([], 24.4)).toEqual([{ at: 0, zoom: 1 }]);       // no pause: one shot
const w = bigLineWindows(sample.emphasis, sample.words, P);
expect(w[0].start).toBe(sample.words[11].start);
expect(w[0].until).toBe(5.55);                     // the pause after يكرمك (starts 4.52) ends at 5.55
expect(w[1].until).toBe(22.27);
expect(totalSeconds(sample)).toBeCloseTo(27.6);
// layout.test.mjs, with measure = (s) => s.length * 40
expect(titleLines("هل السعي وحده كافي لتحقيق النجاح؟", "وحده كافي", m, 840)
  .find(l => l.accent).text).toBe("وحده كافي");       // the accent gets its own line
expect(titleLines("a b c", "zzz", m, 840).some(l => l.accent)).toBe(false);
expect(titleLines("w ".repeat(60), "", m, 840).length).toBeLessThanOrEqual(3);
const lines = breakCaptionLines(sample.words, P, m, 840);
expect(lines.flat()).toEqual(sample.words.map((_, i) => i).filter(i => sample.words[i].caption));
expect(lines.every(l => l.length >= 2 || lines.length === 1)).toBe(true); // no stray one-word line
// manifest.test.mjs
expect(() => validateManifest({ ...sample, version: 2 })).toThrow(/version/);
expect(() => validateManifest({ ...sample, video: "../x.mp4" })).toThrow(/video/);
expect(() => validateManifest({ ...sample, fps: 0 })).toThrow(/fps/);
```

- [ ] **Step 3: Run them to make sure they fail.** Run `cd qatf-motion && npx vitest run`. Expected: FAIL, modules not found.
- [ ] **Step 4: Implement the three modules.**
  - Line breaking: the speaker's pauses split first, then measured width, shared out evenly. Keep the reference `Captions.tsx` behaviour.
  - A title longer than 3 lines shrinks its type rather than adding a fourth; the line count is capped at 3.
  - `validateManifest` refuses absolute paths and any `..` segment, a `version` other than 1, an unknown `template`, non-finite or non-positive `fps`/`duration`, `scale` outside 1–2, `codec` outside `h264|h265` and `crf` outside 0–51.
- [ ] **Step 5: Run the tests.** Expected: PASS. Then `npx tsc --noEmit`: exit 0.
- [ ] **Step 6: Commit** `feat(motion): manifest validation, shot schedule and line layout`

### Task 3: The template renders from a manifest

**Files:**

- Create: `qatf-motion/src/index.ts`, `src/Root.tsx`, `src/Speaker.tsx`, `src/Captions.tsx`, `src/BigLine.tsx`, `src/Cards.tsx` (ported from `reference/`)
- Create: `qatf-motion/scripts/sample-media.md`: how `public/sample/` is filled (Step 1)

**Interfaces:**

- Consumes: Task 2's modules.
- Produces:
  - Composition id `"Finished"`, 1080x1920. `calculateMetadata` sets `fps = manifest.fps` and `durationInFrames = Math.ceil(totalSeconds(m) * m.fps)`.
  - Props: `{manifest: Manifest}`. `defaultProps.manifest` is `sample/manifest.json`.
  - Media URLs come from `manifest.media`. When `media` is absent (Studio), `staticFile(path)` is used.
  - The composition has **no `<Audio>`**: sound is mixed in stage 5f.

- [ ] **Step 1: Fill the sample media.** Copy `speaker.mp4` to `public/sample/prep.mp4` and `last.jpg` to `public/sample/last.jpg`, both from `C:\Users\abdoa\AppData\Local\Temp\claude\s\386029790300\scratchpad\finish\public\`. If that folder is gone, regenerate them with Task 13's prepare step from job `67fcc5b35378` clip 01, first 24.4s. Record both routes in `scripts/sample-media.md`.
- [ ] **Step 2: Port the components.**
  - Replace every `clip.ts` import with values from the `manifest` prop and Task 2's functions: `shots()` replaces the hand zoom list, `bigLineWindows()` replaces `bigLines`, and `titleLines()` replaces `title`/`titleAccent`.
  - Fixed design values stay as constants.
  - Words with `caption: false` keep their timing but are not drawn.
  - Direction drives text direction and the pill's travel.
  - No component reads the file system.
- [ ] **Step 3: Check the types.** Run `npx tsc --noEmit`. Expected: exit 0.
- [ ] **Step 4: Render stills and compare them to the approved clip.**
  - Run `npx remotion still src/index.ts Finished out/f{N}.png --frame={N}` for N in `0 105 135 345 765`: the thumbnail (0s), the expand (3.5s), a big line (4.5s), a zoom (11.5s) and the end card (25.5s).
  - Extract the same frames from `qatf-promo/out/test-clip/finished.mp4` with `ffmpeg -ss {N/fps} -frames:v 1`.
  - Look at each pair. Expected: same layout, type, colours and window shapes. Only caption line breaks may differ, because the breaker is now general.
- [ ] **Step 5: Commit** `feat(motion): template renders from a manifest prop`

### Task 4: The music bed, placed on the clip's events

**Files:**

- Create: `qatf-motion/music/synth.mjs` (ported from `reference/sound.mjs`: strings, drum, sweep, room, warm, pluck), `qatf-motion/music/compose.mjs`
- Test: `qatf-motion/test/compose.test.mjs`

**Interfaces:**

- Consumes: `schedule.mjs`.
- Produces:
  - `bedEvents(m: Manifest): {at: number, kind: "swell"|"hit"|"pluck"|"sweep"|"close"}[]`
  - `composeBed(m: Manifest, rate = 48000): {left: Float32Array, right: Float32Array, rate: number}`, peak-normalised to 0.8 as in the test
  - `writeWav(path: string, bed): void` (16-bit PCM stereo)

- [ ] **Step 1: Write the failing test**

```js
const ev = bedEvents(sample);
expect(ev.find(e => e.kind === "swell").at).toBeLessThan(expandAt(sample.pauses, 24.4));
expect(ev.filter(e => e.kind === "hit").map(e => e.at))
  .toEqual(expect.arrayContaining([expandAt(sample.pauses, 24.4), ...bigLineWindows(sample.emphasis, sample.words, sample.pauses).map(w => w.start)]));
const plucks = ev.filter(e => e.kind === "pluck").map(e => e.at);
expect(plucks.every((t, i) => i === 0 || t - plucks[i - 1] >= 1.2)).toBe(true);
expect(ev.find(e => e.kind === "close").at).toBe(endStart(sample));
expect(bedEvents({ ...sample, end_card: undefined }).some(e => e.kind === "close")).toBe(false);
const bed = composeBed(sample);
expect(bed.left.length).toBe(Math.round(totalSeconds(sample) * 48000));
const peak = (a) => a.reduce((m, v) => Math.max(m, Math.abs(v)), 0);   // no spread: 1.3M samples
expect(Math.max(peak(bed.left), peak(bed.right))).toBeCloseTo(0.8, 2);
```

- [ ] **Step 2: Run it to make sure it fails.** Run `npx vitest run test/compose.test.mjs`. Expected: FAIL.
- [ ] **Step 3: Implement both modules.** Plucks go at pause starts, at most one every 1.2s.
- [ ] **Step 4: Run it to make sure it passes, then listen.** Expected: PASS. Write `out/bed.wav` from the sample and listen against `qatf-promo/out/test-clip/finished.mp4`: the same instruments, on the same kinds of moment.
- [ ] **Step 5: Commit** `feat(motion): compose the music bed from the clip's events`

### Task 5: The render server

**Files:**

- Create: `qatf-motion/server.mjs`, `qatf-motion/server/paths.mjs`, `qatf-motion/server/media.mjs`
- Test: `qatf-motion/test/paths.test.mjs`, `qatf-motion/test/media.test.mjs`

**Interfaces:**

- Consumes: the bundle in `build/`, `validateManifest`, `composeBed` and `writeWav`.
- Produces, the wire contract the Python client (Task 14) speaks:
  - `GET /healthz` → `200 {"ready": true, "version": "4.0.550"}` once the bundle and Chrome are usable; `503 {"ready": false, "reason": "..."}` otherwise.
  - `POST /render` with a manifest body → `200`, `Content-Type: application/x-ndjson`. One JSON object per line:
    - `{"type":"progress","seconds":S}` while rendering;
    - then exactly one of `{"type":"done","video":"<rel>","bed":"<rel>"|null}` or `{"type":"error","message":"..."}`.
    - A body that fails validation is answered `422 {"error":"invalid manifest","field":"<name>"}` before streaming.
  - `GET /media/<token>`: Range-capable, `Access-Control-Allow-Origin: *`. Serves only files registered for a render in flight. The token is dropped when that render ends.
  - `paths.mjs`: `resolveInRoot(root: string, rel: string, {mustExist: boolean}): string`. It resolves (realpath of the file, or of its parent for outputs), then checks the result sits inside `root`. Otherwise it throws `PathError`.
  - `media.mjs`: `register(absPath): string` (token), `release(token)`, `handle(req, res)`.

- [ ] **Step 1: Write the failing tests**

```js
// paths.test.mjs (tmp dir as root)
expect(resolveInRoot(root, "job/a.mp4", { mustExist: true })).toBe(join(root, "job/a.mp4"));
expect(() => resolveInRoot(root, "../etc/passwd", { mustExist: false })).toThrow(PathError);
expect(() => resolveInRoot(root, "job/link-out", { mustExist: true })).toThrow(PathError); // symlink leaving root
expect(() => resolveInRoot(root, "/abs/x", { mustExist: false })).toThrow(PathError);
// media.test.mjs
const t = register(file);
expect((await get(`/media/${t}`, { Range: "bytes=0-9" })).status).toBe(206);
release(t);
expect((await get(`/media/${t}`)).status).toBe(404);
expect((await get(`/media/not-a-token`)).status).toBe(404);
```

- [ ] **Step 2: Run them to make sure they fail.** Expected: FAIL.
- [ ] **Step 3: Implement `paths.mjs`, `media.mjs`, then `server.mjs`.**
  - Read `MOTION_ROOT` at startup and exit non-zero with a one-line message if it is unset. `PORT` defaults to `3001`.
  - Per render, in order:
    1. validate;
    2. resolve every path;
    3. register the video and the last frame, and set `manifest.media` URLs on `http://127.0.0.1:${PORT}`;
    4. `selectComposition({serveUrl: "build", id: "Finished", inputProps: {manifest}})`;
    5. `renderMedia` with `{codec, crf, scale, colorSpace: "bt709", muted: true, outputLocation, cancelSignal, onProgress, chromiumOptions: {gl: process.env.MOTION_GL ?? "swangle"}, licenseKey: process.env.REMOTION_LICENSE_KEY ?? null}`, plus `x264Preset: manifest.preset` for H.264 only;
    6. if `music`, write the bed;
    7. send `done`.
  - Progress seconds are `renderedFrames / fps`.
  - `req.on("close")` before `done` calls the `cancel()` from `makeCancelSignal()`.
  - Error lines carry Remotion's message without the manifest's text values.
- [ ] **Step 4: Run them to make sure they pass, then try a real render.**
  - Run `npx vitest run`. Expected: PASS.
  - Run `npm run build`, then `MOTION_ROOT=$PWD/public npm start`, then `curl -N -X POST localhost:3001/render --data @sample/manifest.json`.
  - Expected: progress lines, then `done`. `public/sample/motion.mp4` is 1080x1920 at `30000/1001` (`ffprobe -show_entries stream=r_frame_rate,width,height`). `public/sample/bed.wav` exists.
  - Without `MOTION_ROOT`, `npm start` exits non-zero.
- [ ] **Step 5: Commit** `feat(motion): render server with streamed progress and a root-bounded file route`

### Task 6: The image and the compose service

**Files:**

- Create: `qatf-motion/Dockerfile`, `qatf-motion/.dockerignore`, `qatf-motion/README.md`
- Modify: `docker-compose.yaml` (new `motion` service; `QATF_MOTION_URL` on `qatf`)

**Interfaces:**

- Produces: the `motion` service on the compose network at `http://motion:3001`, with no published port. The backend gets `QATF_MOTION_URL: http://motion:3001` and `QATF_MOTION_ROOT: /data`.

- [ ] **Step 1: Write the Dockerfile.**
  - `node:22-slim`; Chrome's system libraries per Remotion's Linux dependency list.
  - `npm ci`, `npx remotion browser ensure`, `npm run build`, all at build time.
  - `ENV MOTION_ROOT=/data`, `CMD ["node","server.mjs"]`.
- [ ] **Step 2: Add the compose service.** Add `motion: {build: ./qatf-motion, volumes: [./qatf-data:/data], environment: {REMOTION_LICENSE_KEY: "${REMOTION_LICENSE_KEY:-}"}}`. Give it no `ports:`, and add the two variables to `qatf`'s environment.
- [ ] **Step 3: Write `qatf-motion/README.md`.** Cover what it is, the licence (Remotion is source-available: free for up to 3 people, a company licence for 4 or more), `REMOTION_LICENSE_KEY` (a company key makes every render report usage to Remotion over the network), and running without Docker (`npm ci && npm run build && MOTION_ROOT=... npm start`).
- [ ] **Step 4: Check it from inside Docker.**
  - Run `docker compose build motion && docker compose up -d qatf motion`, then `docker compose exec qatf python -c "import urllib.request;print(urllib.request.urlopen('http://motion:3001/healthz').read())"`.
  - Expected: `{"ready": true, ...}`.
  - `curl localhost:3001/healthz` from the host fails: the port is not published.
- [ ] **Step 5: Commit** `feat(motion): container image and compose service, no published port`

## Part 2: text that the template shows

### Task 7: The Arabic normalising key and the spelling guard

**Files:**

- Create: `qatf-backend/qatf/core/arabic.py`
- Modify: `qatf-backend/qatf/pipeline/enhance.py` (add `validate_spelling`)
- Test: `qatf-backend/tests/smoke_pipeline.py`, new section `"spelling — the guard is a SERVER rule"`

**Interfaces:**

- Produces:
  - `arabic.spelling_key(text: str) -> str`: NFC; casefold; drop U+064B–U+0652, U+0670 and tatweel U+0640; map أ إ آ ٱ → ا, ؤ → و, ئ → ي, ة → ه, ى → ي. Punctuation is kept.
  - `arabic.token_key(token: str) -> str`: `spelling_key` with edge punctuation (Unicode category `P*`) stripped.
  - `arabic.adds_vowel_marks(was: str, text: str) -> bool`: true when `text` holds more of any mark in U+064C–U+0652 than `was` does. Tanween fath U+064B is exempt.
  - `enhance.validate_spelling(items: list[Suggestion], words: list[Word]) -> tuple[list[Suggestion], list[str]]`. Same return shape as `validate`. The first fix per index wins.

- [ ] **Step 1: Write the failing checks**

```python
section("spelling — the guard is a SERVER rule")
from qatf.core.arabic import adds_vowel_marks, spelling_key, token_key
check("taa marbuta and haa share a key", spelling_key("كفايه") == spelling_key("كفاية"))
check("tanween is not part of the key", spelling_key("دايما") == spelling_key("دايمًا"))
check("alef forms share a key", spelling_key("إتعلمت") == spelling_key("اتعلمت"))
check("Latin case folds", spelling_key("python") == spelling_key("Python"))
check("a different word keeps a different key", spelling_key("من") != spelling_key("مين"))
check("punctuation is part of the spelling key", spelling_key("كفاية") != spelling_key("كفاية."))
check("token_key drops edge punctuation", token_key("يكرمك.") == token_key("يكرمك"))
check("an added kasra is a vowel mark", adds_vowel_marks("من", "مِن"))
check("an added tanween fath is allowed", not adds_vowel_marks("دايما", "دايمًا"))
W = [Word("كفايه", 0, .4), Word("دايما", .5, .9), Word("python", 1, 1.4),
     Word("من", 1.5, 1.7), Word("لك", 1.8, 2.0)]
S = enhance.Suggestion
kept, dropped = enhance.validate_spelling([
    S(0, "كفايه", "كفاية"), S(1, "دايما", "دايمًا"), S(2, "python", "Python"),
    S(3, "من", "مين"), S(4, "لك", ""), S(0, "كفايه", "كفاية جدا"),
    S(3, "من", "مِن"), S(1, "wrong", "دايمًا"), S(9, "x", "y"),
], W)
check("three spelling fixes kept", [k.index for k in kept] == [0, 1, 2])
check("six refused, each with a reason", len(dropped) == 6)
```

- [ ] **Step 2: Run it to make sure it fails.** Run `cd qatf-backend && PYTHONIOENCODING=utf-8 python tests/smoke_pipeline.py`. Expected: FAIL (`ModuleNotFoundError: qatf.core.arabic`).
- [ ] **Step 3: Implement `core/arabic.py` and `validate_spelling`.**
  - Refusal reasons: out of range; `was` mismatch; no-op; empty or more than one token; a different spelling key; an added vowel mark; a second fix for the same index.
  - Log the reasons the way `validate` does.
- [ ] **Step 4: Run the checks.** Run `python tests/smoke_pipeline.py`, then `ruff check .`. Expected: `0 failed`. The existing `"layering — core imports nothing of ours"` section still passes.
- [ ] **Step 5: Commit** `feat: a spelling guard that keeps a fix inside one family of spellings`

### Task 8: Edits remember who made them

**Files:**

- Modify: `qatf-backend/qatf/core/db.py` (`_SCHEMA_V6`, `SCHEMA_VERSION = 6`)
- Modify: `qatf-backend/qatf/pipeline/edits.py`
- Modify: `qatf-backend/qatf/api/schemas.py` (`EditModel`, `TranscriptResponse.edits`), `qatf-backend/qatf/api/routers/plan.py` (`_payload`, `put_transcript`)
- Test: `tests/smoke_db.py`, `tests/smoke_pipeline.py` (per-word overlay sections), `tests/smoke_api.py`

**Interfaces:**

- Produces:
  - `_SCHEMA_V6 = "ALTER TABLE word_edits ADD COLUMN made_by TEXT NOT NULL DEFAULT 'hand';"`. The column is `made_by` because `BY` is an SQL keyword.
  - `Edit.by: str = "hand"`; values `"hand" | "spelling"`. `to_dicts`/`from_dicts` carry it.
  - `edits.carry_by(new: list[Edit], old: list[Edit]) -> list[Edit]`: a new edit keeps `by="spelling"` when the stored edit at its index has the same `was` and `text` and was `spelling`.
  - `edits.add_spelling(work, scope: str, fixes: list[Edit]) -> int`: merges into the stored overlay, skips any index that already has an edit, returns how many were added.
  - `edits.spelling_done(work, scope) -> bool` and `edits.mark_spelling_done(work, scope) -> None`, using an `imported` row with `kind='spelling'`.
  - Legacy re-import (`_import_legacy`) now replaces `hand` rows only. A `spelling` row survives unless the file names its index; then the file wins.
  - `EditModel{index: int, was: str, text: str, by: Literal["hand","spelling"]}`; `TranscriptResponse.edits: list[EditModel]`.

- [ ] **Step 1: Write the failing checks**

```python
# smoke_db.py — "a v5 database migrates to v6 without losing an edit"
# build a v5 file: executescript(_MIGRATIONS[i]) for i < 5, user_version=5,
# INSERT one word_edits row; then db.connect(path)
check("the schema is now 6", con.execute("PRAGMA user_version").fetchone()[0] == 6)
check("the old row reads back as a hand edit",
      con.execute("SELECT made_by FROM word_edits").fetchone()[0] == "hand")
# smoke_pipeline.py — "per-word overlay — spelling fixes"
edits.save(work, "s", [edits.Edit(0, "a", "A")])
added = edits.add_spelling(work, "s", [edits.Edit(0, "a", "Z", by="spelling"),
                                        edits.Edit(1, "كفايه", "كفاية", by="spelling")])
check("a hand edit is never overwritten", added == 1 and edits.load(work, "s")[0].text == "A")
check("the spelling fix is stored as spelling", edits.load(work, "s")[1].by == "spelling")
check("carry_by keeps an unchanged spelling fix",
      edits.carry_by([edits.Edit(1, "كفايه", "كفاية")], edits.load(work, "s"))[0].by == "spelling")
check("the once-marker starts unset", not edits.spelling_done(work, "s"))
edits.mark_spelling_done(work, "s")
check("the once-marker sticks", edits.spelling_done(work, "s"))
# legacy file names index 1 → the file wins; a spelling row at index 2 survives
# smoke_api.py — GET /transcript lists edits with `by`; PUT of the unchanged
# transcript keeps a spelling edit's `by`; PUT restoring the raw word removes it
```

- [ ] **Step 2: Run them to make sure they fail.** Run `python tests/smoke_db.py && python tests/smoke_pipeline.py && python tests/smoke_api.py`. Expected: FAIL.
- [ ] **Step 3: Implement.** In `put_transcript`, after `diff`, call `carry_by(corrections, edits.load(work, job_id))` before `save`. `_payload` fills `edits`. `load`'s re-import branch currently returns the file's rows directly; after a re-import it must return the stored rows, so surviving spelling rows are included.
- [ ] **Step 4: Run all three suites and `ruff check .`.** Expected: `0 failed` in each.
- [ ] **Step 5: Commit** `feat: per-word edits record whether a person or the spelling pass made them`

### Task 9: The spelling call

**Files:**

- Modify: `qatf-backend/qatf/pipeline/enhance.py`
- Test: `tests/smoke_llm.py` (request shape), `tests/smoke_pipeline.py`

**Interfaces:**

- Consumes: `validate_spelling` (Task 7); `SUGGEST_SCHEMA` and `parse_suggestions` (existing, reused unchanged).
- Produces:
  - `build_spelling_prompt(words: list[Word]) -> str`: numbered non-blank tokens, like `build_prompt`.
  - `spell(words: list[Word], settings=None) -> tuple[list[Suggestion], list[str]]`: the same provider construction and truncation rule as `suggest`.

- [ ] **Step 1: Write the failing checks.**
  - smoke_llm: with the faked SDK client, `spell` sends one request whose schema is `SUGGEST_SCHEMA`, whose prompt numbers tokens `0\t...` and skips blanks, and which carries no sampling parameter the preset does not declare.
  - smoke_pipeline: a fake provider returning `{"suggestions":[{"index":0,"was":"كفايه","text":"كفاية"},{"index":1,"was":"من","text":"مين"}]}` gives `kept` of length 1. A truncated completion raises `ModelResponseError`.
- [ ] **Step 2: Run them to make sure they fail.** Expected: FAIL.
- [ ] **Step 3: Implement.** The prompt wording is the builder's. It must ask for spelling only, and say that a different word is not a spelling fix.
- [ ] **Step 4: Run the suites and `ruff check .`.** Expected: `0 failed`.
- [ ] **Step 5: Commit** `feat: an automatic spelling pass, refused by the guard rather than trusted`

### Task 10: The emphasis call and its matcher

**Files:**

- Create: `qatf-backend/qatf/pipeline/emphasis.py`; export it from `qatf/pipeline/__init__.py`
- Modify: `qatf-backend/qatf/core/constants.py` (`EMPHASIS_MAX_PHRASES = 2`, `EMPHASIS_WORDS = (2, 5)`)
- Test: `tests/smoke_pipeline.py` (`"emphasis — text is the authority"`), `tests/smoke_llm.py`

**Interfaces:**

- Produces:
  - `@dataclass Pick: phrases: list[str]; title_accent: str | None`
  - `EMPHASIS_SCHEMA = {"clips": [{"clip": int, "phrases": [str], "title_accent": str}]}`, as a strict JSON schema. `""` means no accent.
  - `build_prompt(items: list[tuple[str, str]]) -> str`: `(title, clip text)` per clip.
  - `parse(raw: str, count: int) -> list[Pick]`: defensive like `parse_suggestions`. Missing clips become `Pick([], None)`.
  - `find_phrase(words: list[Word], phrase: str) -> tuple[int, int] | None`: the first exact `token_key` sequence match. Blank words and words ending in a tatweel (not captioned) are skipped during matching; indexes are into `words`.
  - `clean(pick: Pick, clip_words: list[Word], title: str) -> tuple[Pick, list[str]]`: keeps at most 2 phrases of 2–5 words that `find_phrase` matches, and an accent only when its tokens occur in the title.
  - `ask(clips: list[Clip], words: list[Word], settings=None) -> list[Pick]`: one call for all clips, already cleaned.

- [ ] **Step 1: Write the failing checks**

```python
W = [Word(t, i, i + .9) for i, t in enumerate("اسعى وربنا يكرمك. الجملة دي جميلة".split())]
check("a phrase matches through punctuation", emphasis.find_phrase(W, "وربنا يكرمك") == (1, 2))
check("alef and taa forms match", emphasis.find_phrase(W, "الجمله دي") == (3, 4))
check("no match is None", emphasis.find_phrase(W, "كلام غير موجود") is None)
p, why = emphasis.clean(emphasis.Pick(["وربنا يكرمك", "اسعى", "a b c d e f", "دي جميلة", "اسعى وربنا"],
                                       "وحده كافي"), W, "هل السعي وحده كافي")
check("at most two phrases of 2-5 words", p.phrases == ["وربنا يكرمك", "دي جميلة"])
check("an accent from the title is kept", p.title_accent == "وحده كافي")
check("an accent not in the title is dropped",
      emphasis.clean(emphasis.Pick([], "ليس هنا"), W, "عنوان")[0].title_accent is None)
check("a reply missing a clip yields an empty pick",
      emphasis.parse('{"clips":[{"clip":0,"phrases":["x y"],"title_accent":""}]}', 2)[1].phrases == [])
```

  In smoke_llm: one request for a 3-clip plan; the schema is `EMPHASIS_SCHEMA`; the prompt carries no timestamps (assert no `MM:SS` pattern).
- [ ] **Step 2: Run them to make sure they fail.** Expected: FAIL.
- [ ] **Step 3: Implement.** The prompt wording is the builder's.
- [ ] **Step 4: Run the suites and `ruff check .`.** Expected: `0 failed`.
- [ ] **Step 5: Commit** `feat: emphasis phrases from one text-only call, matched back to words`

### Task 11: Options, clip fields and the job record

**Files:**

- Modify: `qatf-backend/qatf/core/types.py` (`Clip.emphasis: list[str] | None = None`, `Clip.title_accent: str | None = None`; `clips_from_dicts` reads both)
- Modify: `qatf-backend/qatf/core/config.py` (`Settings.motion_url: str | None` from `QATF_MOTION_URL`; `Settings.motion_root: Path | None` from `QATF_MOTION_ROOT`, resolved; neither added to `EDITABLE`)
- Modify: `qatf-backend/qatf/core/constants.py` (`FINISH_STYLES = ("captions", "template")`, `FINISH_TEMPLATES = ("saffron",)`, `HANDLE_PATTERN = r"^@[A-Za-z0-9._-]{1,30}$"`)
- Modify: `qatf-backend/qatf/jobs/model.py` (`Job.finish_used: str = ""`, `finish_note: str = ""`, `spelling: dict | None = None`, `source_title: str = ""`)
- Modify: `qatf-backend/qatf/jobs/worker.py` (`fetch_source` stores `source_title=fetched.title`)
- Modify: `qatf-backend/qatf/api/schemas.py`, `qatf-backend/qatf/api/deps.py` (`to_response`), `qatf-backend/qatf/api/routers/plan.py` (`render_job` docstring lists the finish fields among those that take effect)
- Test: `tests/smoke_api.py`, `"finished clips — options and record"`

**Interfaces:**

- Produces:
  - `JobOptions`:
    - `finish: Literal["captions","template"] = "captions"`;
    - `template: Literal["saffron"] = "saffron"`;
    - `channel_handle: str | None` with `pattern=HANDLE_PATTERN`;
    - `music: bool = True`.
  - `ClipModel.emphasis: list[str] | None` (at most 2 items, each at most 120 characters) and `ClipModel.title_accent: str | None` (at most 300 characters).
  - `SpellingReport{fixed: int, refused: int, note: str}`.
  - `JobResponse` gains `finish_used`, `finish_note`, `spelling: SpellingReport | None` and `source_title`.

- [ ] **Step 1: Write the failing checks**
  - A bad handle (`"no-at"`, `"@" + "a"*31`, `"@x y"`) gets 422, and the response body does not contain the submitted string.
  - `finish: "template"` round-trips through `POST /jobs` and `GET /jobs/{id}`.
  - `PUT /plan` with `emphasis: ["a b"]` and `title_accent: "x"` stores them, and the clip's `start` and `end` equal the same request without them.
  - `snap` keeps `emphasis` (via `dataclasses.replace`).
  - A YouTube job (`fake_download` returns a title) has `source_title` set.
  - The OpenAPI checks in `smoke_api.py` still pass.
- [ ] **Step 2: Run them to make sure they fail.** Expected: FAIL.
- [ ] **Step 3: Implement.** The `Fetched.title` comment in `fetch.py` says the title is metadata, never a path; keep it so.
- [ ] **Step 4: Run `smoke_api.py`, `smoke_pipeline.py` and `ruff check .`.** Expected: `0 failed`.
- [ ] **Step 5: Commit** `feat: finish options, emphasis on the plan and the finish record`

## Part 3: the render path

### Task 12: Pauses, frame rate, face centre and the manifest

**Files:**

- Modify: `qatf-backend/qatf/pipeline/audio.py` (`parse_silences`, `pauses`)
- Modify: `qatf-backend/qatf/core/utils.py` (`probe_fps`)
- Modify: `qatf-backend/qatf/core/constants.py`:
  - `PAUSE_DB = -34`, `PAUSE_MIN = 0.18`, both marked unmeasured;
  - `FACE_DEFAULT = (0.5, 0.35)`;
  - `END_CARD_LABELS = {"rtl": "الفيديو كامل على القناة", "ltr": "Full video on the channel"}`;
  - `FINISH_SCALES = {"1080p": 1.0, "1440p": 4 / 3, "4k": 2.0}`, `FINISH_MAX_SCALE = 2.0` (Task 18 may lower it to `4 / 3`).
- Create: `qatf-backend/qatf/pipeline/finish.py` (manifest half)
- Modify: `qatf-backend/qatf/core/errors.py` (`MotionRootMismatch(QatfError)`, status 422)
- Test: `tests/smoke_pipeline.py`, `"finished clips — the manifest"`

**Interfaces:**

- Produces:
  - `audio.parse_silences(lines: Iterable[str]) -> list[tuple[float, float]]`: reads `lavfi.silence_start=`/`lavfi.silence_end=` lines.
  - `audio.pauses(wav: Path, start: float, end: float) -> list[tuple[float, float]]`: runs `silencedetect=noise=-34dB:d=0.18,ametadata=mode=print:file=-` over `[start, end)` and reads stdout through `run(..., on_output=)` (stderr is not returned by `run`). Times are clip-relative.
  - `utils.probe_fps(path) -> float`: ffprobe `r_frame_rate`, as a fraction.
  - `finish.rel_to_root(path: Path, root: Path) -> str`: resolve, then check; raises `MotionRootMismatch` naming `QATF_MOTION_ROOT`, never the path.
  - `finish.direction(words: list[Word]) -> str`: `"rtl"` when more non-blank words satisfy `captions.is_rtl` than not.
  - `finish.end_card(direction: str, source_title: str, handle: str | None) -> dict | None`.
  - `finish.finish_scale(resolution: str) -> tuple[float, str]`: `source` and `WxH` give `(1.0, "<note>")`. A scale above `FINISH_MAX_SCALE` is capped, with a note.
  - `finish.face_centre(video: Path, clip: Clip, work: Path) -> dict`: `{x, y, source}` with `source` in `"cached" | "detected" | "default"`, via `detect.read_cache` and then `detect.detections_for` at tier `fast` when OpenCV loads.
  - `@dataclass ClipPaths: prep, voice, last, motion, bed, out` (all `Path`); `finish.clip_paths(work: Path, out_dir: Path, stem: str) -> ClipPaths`, under `work / "finish"`.
  - `finish.build_manifest(clip, words, *, paths: ClipPaths, root: Path, fps: float, timing_source: str, pauses, face: dict, end_card: dict | None, scale: float, codec: str, crf: int, preset: str, music: bool) -> dict`. It emits the spec's fields, plus `preset`, `music`, `last_frame` and `bed`. `emphasis` indexes point into the manifest's own `words` list.

- [ ] **Step 1: Write the failing checks**

```python
ROOT = Path(tempfile.mkdtemp(prefix="qatf-finish-")).resolve()
P = finish.clip_paths(ROOT / "job" / ".work", ROOT / "job" / "clips", "01-t")
lines = ["frame:1", "lavfi.silence_start=1.11", "lavfi.silence_end=1.34", "lavfi.silence_start=3.31",
         "lavfi.silence_end=3.86"]
check("silences parse in pairs", audio.parse_silences(lines) == [(1.11, 1.34), (3.31, 3.86)])
W = [Word("هل", 10.0, 10.3), Word("", 10.3, 10.4), Word("كـ", 10.4, 10.5), Word("سعي", 10.5, 10.9),
     Word("قبل", 9.0, 9.5)]
m = finish.build_manifest(Clip(10.0, 11.0, "t", emphasis=["هل سعي"]), W, paths=P, root=ROOT, fps=30000/1001,
                          timing_source="asr", pauses=[(0.3, 0.4)], face={"x": .5, "y": .35, "source": "default"},
                          end_card=None, scale=1.0, codec="h265", crf=20, preset="medium", music=True)
check("times are clip-relative", m["words"][0]["start"] == 0.0)
check("blank words and out-of-clip words are left out", [w["text"] for w in m["words"]] == ["هل", "كـ", "سعي"])
check("a tatweel stutter keeps its timing but is not captioned", m["words"][1]["caption"] is False)
check("emphasis is matched to word indexes", m["emphasis"] == [{"from": 0, "to": 2}])
check("no end card key when there is nothing to show", "end_card" not in m)
check("every path is relative to the root", not any(Path(m[k]).is_absolute() for k in ("video", "audio", "output")))
check("fps is the source's, not 30", m["fps"] == 30000/1001)
check("an English clip reads left to right", finish.direction([Word("hello", 0, 1), Word("world", 1, 2)]) == "ltr")
check("English end card label", finish.end_card("ltr", "", "@me")["label"] == "Full video on the channel")
check("no title and no handle: no end card", finish.end_card("rtl", "", None) is None)
raises("a path outside the root is refused", MotionRootMismatch, finish.rel_to_root, Path("/elsewhere/x"), ROOT)
check("source resolution renders at 1080p and says so", finish.finish_scale("source")[0] == 1.0 and finish.finish_scale("source")[1])
```

- [ ] **Step 2: Run them to make sure they fail.** Expected: FAIL.
- [ ] **Step 3: Implement.** The phrase text is re-matched at every build (Task 10's `find_phrase`). A phrase that no longer matches is skipped and logged, never moved.
- [ ] **Step 4: Run `smoke_pipeline.py` and `ruff check .`.** Expected: `0 failed`.
- [ ] **Step 5: Commit** `feat: build the finished-clip manifest from data qatf already has`

### Task 13: Prepare and deliver (stages 5d and 5f)

**Files:**

- Modify: `qatf-backend/qatf/pipeline/finish.py` (`prepare_cmds`, `deliver_cmd`)
- Modify: `qatf-backend/qatf/pipeline/encode.py`: extract the loop body of `render_all` into `render_clip`; `render_all` calls it, with unchanged behaviour
- Modify: `qatf-backend/qatf/core/constants.py`:
  - `PREP_SCALE = 1.2`, `PREP_CRF = 14`, `PREP_GOP = 15`;
  - `VOICE_LOUDNORM = "loudnorm=I=-16:TP=-1.5"`;
  - `BED_GAIN = 0.5`, `DUCK = "sidechaincompress=threshold=0.03:ratio=5:attack=40:release=420"`, both from the approved test clip;
  - `FINISH_H265_ROUTE = "direct"` (Task 18 may change it to `"reencode"`).
- Test: `tests/smoke_pipeline.py`, `"finished clips — prepare and deliver"`

**Interfaces:**

- Produces:
  - `finish.prepare_cmds(video: Path, clip: Clip, paths: ClipPaths, *, mode: str, out_size: tuple[int, int], cmd_path: Path | None = None, x0: int | None = None) -> list[list[str]]`. It returns three ffmpeg commands:
    1. video only, `encode.filtergraph(mode, None, even(w*1.2), even(h*1.2), ...)`, `libx264 -preset veryfast -crf 14 -g 15`, `-an`;
    2. the voice, `-vn` with `VOICE_LOUDNORM`, 48 kHz WAV;
    3. the last frame as `last.jpg`.
  - `finish.deliver_cmd(paths: ClipPaths, *, duration: float, codec: str, preset: str, crf: int, reencode: bool, music: bool) -> list[str]`.
    - Video is `-c:v copy`, or re-encoded with `encode.CODECS[codec]` at `preset`/`crf` when `reencode`.
    - Audio is the voice, or voice + bed: `[bed]volume=0.5` ducked with `DUCK` under `[voice]apad=whole_dur=D,aformat=channel_layouts=stereo`, then `amix=inputs=2:normalize=0`.
    - Always `-tag:v hvc1` for H.265, `-color_primaries bt709 -color_trc bt709 -colorspace bt709`, `-movflags +faststart`. The output path comes last.
  - `encode.render_clip(index: int, clip: Clip, video: Path, words: list[Word], out_dir: Path, work: Path, **kw) -> Path`, where `kw` is `render_all`'s keyword set less `on_clip`/`should_stop`.

- [ ] **Step 1: Write the failing checks.**
  - Command 1 has no audio map and carries `crf 14`, `-g 15` and a scale of `1296:2304` for `out_size=(1080,1920)`.
  - Command 2 carries `loudnorm=I=-16:TP=-1.5`.
  - `deliver_cmd(codec="h265", reencode=False)` contains `-c:v copy`, `hvc1` and `bt709`, and its last element is `paths.out`.
  - With `music=False` there is no `sidechaincompress` and no bed input.
  - With `reencode=True` the command carries `libx265` and the job's preset.
  - `render_all` over the existing fixtures produces the same commands as before the extraction: compare against `RENDERED` from the existing `fake_run` capture in that section.
- [ ] **Step 2: Run them to make sure they fail.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run `smoke_pipeline.py`, `smoke_api.py` and `ruff check .`.** Expected: `0 failed`. Today's render is unchanged.
- [ ] **Step 5: Commit** `feat: prepare clips for the template and deliver them tagged for iPhone`

### Task 14: The motion client and the health probe

**Files:**

- Create: `qatf-backend/qatf/pipeline/motion.py`; export it from `pipeline/__init__.py`
- Modify: `qatf-backend/qatf/core/errors.py` (`MotionNotAvailable` 503, `MotionFailed` 502, `MotionStopped`). The job's `Cancelled` lives in `jobs/store.py`, which `pipeline/` may not import, hence a pipeline-level stop.
- Modify: `qatf-backend/qatf/api/__init__.py` (prime the probe at startup, as for ffmpeg and the pill), `qatf/api/routers/meta.py`, `qatf/api/schemas.py` (`Health.motion_ready: bool`)
- Test: `tests/smoke_pipeline.py` (`"finished clips — the motion client"`, with a stdlib `http.server` fake on a thread), `tests/smoke_api.py`, `tests/load_api.py` (budgets unchanged)

**Interfaces:**

- Consumes: Task 5's wire contract.
- Produces:
  - `@dataclass MotionResult: video: str; bed: str | None`
  - `motion.render(url: str, manifest: dict, *, on_progress: Callable[[float], None] | None = None, should_stop: Callable[[], bool] | None = None, timeout: float = 3600.0) -> MotionResult`. It reads NDJSON line by line. `should_stop()` true closes the response, which cancels the render server-side, and raises `MotionStopped`. An `error` line, a 4xx/5xx, a dropped connection or EOF without `done` raises `MotionFailed`. A refused connection raises `MotionNotAvailable`. Exceptions from `on_progress` are logged and swallowed, as in `encode.render`.
  - `motion.ready(url: str | None, timeout: float = 2.0) -> bool`: false for `None`.
  - `motion.prime_probe(url) -> bool` and `motion.probe_ready(url) -> bool`: served stale while refreshing, mirroring `utils.prime_ffmpeg_probe`/`ffmpeg_available`.

- [ ] **Step 1: Write the failing checks.** The fake server has four modes: `ok` (3 progress lines, then done), `error`, `truncated` (progress, then close) and `slow` (progress forever).
  - `ok` returns `MotionResult` and calls `on_progress` 3 times.
  - `error` and `truncated` raise `MotionFailed`.
  - A closed port raises `MotionNotAvailable`.
  - `slow` with `should_stop` true after the first reading raises `MotionStopped`, and the fake server sees the connection close.
  - An `on_progress` that raises does not fail the render.
  - `ready(None)` is false.
  - smoke_api: `/healthz` has `motion_ready` as a real boolean, `false` with no URL.
- [ ] **Step 2: Run them to make sure they fail.** Expected: FAIL.
- [ ] **Step 3: Implement.** Use `urllib.request` only. A missing service never makes `/healthz` report `degraded`: it is optional.
- [ ] **Step 4: Run `smoke_pipeline.py`, `smoke_api.py`, `load_api.py` and `ruff check .`.** Expected: `0 failed`, and the load budgets hold.
- [ ] **Step 5: Commit** `feat: stream renders from the motion service and report it on /healthz`

### Task 15: Wire Finished into the job

**Files:**

- Modify: `qatf-backend/qatf/pipeline/finish.py` (`prepare_texts`, `finish_all`)
- Modify: `qatf-backend/qatf/jobs/worker.py` (`run_pipeline`, `render_plan`)
- Test: `tests/smoke_api.py`, `"finished clips — the job"`

**Interfaces:**

- Consumes: Tasks 7–14.
- Produces:
  - `@dataclass TextsReport: spelling: dict | None; clips: list[Clip]; words: list[Word]; notes: list[str]`
  - `finish.prepare_texts(baseline: list[Word], clips: list[Clip], *, work: Path, scope: str, settings, reload_words: Callable[[], list[Word]]) -> TextsReport`. Spelling runs only when `not edits.spelling_done(...)`, then `mark_spelling_done`. `reload_words()` gives caption words with the new edits. Emphasis is asked only for clips whose `emphasis is None`. A provider failure becomes a note, never an exception.
  - `@dataclass FinishOptions: mode, codec, preset, crf, resolution, music, source_title, handle, timing_source, tracks, src`
  - `@dataclass FinishReport: outputs: list[Path]; fell_back: list[int]; note: str`
  - `finish.finish_all(video: Path, clips: list[Clip], words: list[Word], out_dir: Path, work: Path, *, root: Path, url: str, opts: FinishOptions, on_clip=None, should_stop=None, on_progress=None) -> FinishReport`. Per clip, in order: `prepare_cmds` through `run`, `build_manifest`, `motion.render`, `deliver_cmd` through `run`.
    - A `MotionFailed` makes that clip fall back to `encode.render_clip`, and the fallback is recorded.
    - `should_stop()` is checked between clips, as in `render_all`. A `MotionStopped` ends the loop with no fallback, and the worker's `store.checkpoint` then raises `Cancelled`.
    - **H.265 route.** When `codec == "h265"` and `FINISH_H265_ROUTE == "reencode"`, the manifest asks for `codec "h264"` at `crf 14`, and `deliver_cmd(reencode=True)` encodes H.265 at the job's preset and CRF. Otherwise the manifest carries the job's codec and CRF, and deliver copies.
    - `FinishReport.note` also carries `finish_scale`'s note and, when `ten_bit` was asked for, "10-bit is not supported for Finished clips; rendered 8-bit".
  - Worker:
    - `run_pipeline` calls `prepare_texts` right after the plan is stored, when `finish == "template"`.
    - `render_plan` calls it again (it is idempotent). The Finished branch replaces only the final `pipeline.render_all(...)` call: stale-output cleanup, size, `src_dims` and tracking stay shared. Before branching it checks `motion.probe_ready(url)`. If not ready, it sets `finish_used="captions"` and a `finish_note` and continues today's path.
    - Otherwise it calls `finish_all` and sets `finish_used="template"` and `finish_note` (naming any fallen-back clips).
    - It stores `spelling={"fixed", "refused", "note"}` and the emphasis on `clips`, and reports `render_progress` through `render_reporter`.

- [ ] **Step 1: Write the failing checks.** Use fakes for `pipeline.enhance.spell`, `pipeline.emphasis.ask` and `pipeline.motion.render` (which **calls** `on_progress`), with `fake_run` for ffmpeg.
  - A template job reaches `done` with `finish_used == "template"`. Each output's deliver command carries `hvc1`, and `render_progress` moved.
  - `spelling.fixed` equals the faked fixes. `GET /transcript` lists them with `by == "spelling"`. Every word timing and the plan's cuts are unchanged.
  - A hand edit at a fixed index survives.
  - Undo one fix (PUT with the raw word), then render again: it is not re-applied and `spell` is not called again.
  - With `auto_render: false`, the plan at `planned` already carries `emphasis`.
  - No motion URL: `done`, `finish_used == "captions"`, and `finish_note` is set and mentions the service.
  - `motion.render` raising `MotionFailed` on clip 2: clip 2 is rendered by the captions path, `finish_note` names clip 2, and clips 1 and 3 went through the template.
  - `spell` raising `ModelResponseError`: the render completes and `spelling.note` is set.
  - `resolution: "source"` and `ten_bit: true` on a template job: `done`, and `finish_note` says 1080p and 8-bit.
  - With `FINISH_H265_ROUTE` patched to `"reencode"`, the manifest handed to the fake asks for `h264` and the deliver command carries `libx265`.
  - Cancel requested while the fake `motion.render` is mid-clip (it raises `MotionStopped`): the job ends `cancelled`, not `failed`, and no captions fallback ran.
  - A captions-only job never calls `spell`, `ask` or `motion.render`.
- [ ] **Step 2: Run them to make sure they fail.** Expected: FAIL.
- [ ] **Step 3: Implement.** `root` is `settings.motion_root or settings.data_dir`.
- [ ] **Step 4: Run every Python suite and `ruff check .`.** Run `smoke_db`, `smoke_pipeline`, `smoke_llm`, `smoke_api` and `load_api`. Expected: `0 failed` in each.
- [ ] **Step 5: Commit** `feat: render Finished jobs through the motion service, falling back with a reason`

### Task 16: The CLI

**Files:**

- Modify: `qatf-backend/qatf/cli/parser.py` (`--finish {captions,template}`, `--channel-handle`, `--no-music`)
- Modify: `qatf-backend/qatf/cli/runner.py` (`preflight`, the render call)
- Test: `tests/smoke_pipeline.py` (`"cli — finished clips"`, parser plus preflight, no subprocess)

**Interfaces:**

- Consumes: `finish.prepare_texts`, `finish.finish_all`, `motion.ready` and `HANDLE_PATTERN`.
- Produces:
  - `preflight` refuses `--finish template` when `QATF_MOTION_ROOT` is unset or `-o` resolves outside it. The message names `QATF_MOTION_ROOT` and not the path.
  - A bad `--channel-handle` is refused by the parser with the rule, not the value.
  - An unreachable service warns and renders captions-only.
  - The CLI scope for spelling is the resolved output directory, as for edits today.

- [ ] **Step 1: Write the failing checks.**
  - The parser accepts `--finish template --channel-handle @me`. A bad handle exits with code 2.
  - `preflight` with `-o` outside a temp `QATF_MOTION_ROOT` returns the refusal; inside it, it returns `None`.
  - The existing `"import boundary — qatf.cli stays free of pydantic and fastapi"` section still passes.
- [ ] **Step 2: Run them to make sure they fail.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run `smoke_pipeline.py` and `ruff check .`.** Expected: `0 failed`.
- [ ] **Step 5: Commit** `feat(cli): --finish template`

## Part 4: the web UI

### Task 17: Finish choice, emphasis fields and spelling marks

**Files:**

- Modify: `qatf-frontend/src/api/types.ts` (mirror every new wire field: `JobOptions.finish/template/channel_handle/music`, `ClipModel.emphasis/title_accent`, `EditModel`, `TranscriptResponse.edits`, `SpellingReport`, `JobResponse.finish_used/finish_note/spelling/source_title`, `Health.motion_ready`)
- Modify: `qatf-frontend/src/lib/rules.ts` (+ `rules.test.ts`): `channelHandleError(value)`, no stricter than `HANDLE_PATTERN`
- Modify: `qatf-frontend/src/components/OptionsForm.tsx` (+ `.css`), `PlanEditor.tsx`, `TranscriptEditor.tsx`, `qatf-frontend/src/pages/job/JobPage.tsx`
- Modify: `qatf-frontend/src/i18n/en.ts`, `qatf-frontend/src/i18n/ar.ts`

**Interfaces:**

- Consumes: the wire contract from Tasks 8, 11 and 14.
- Produces:
  - **New job:** a Finish choice, "Captions only (fast)" or "Finished (about 3x slower)". The handle field and music switch show when Finished is picked. The choice is disabled with a one-line reason when `motion_ready` is false.
  - **Plan editor:** each clip's emphasis phrases (at most 2) and title highlight as text fields. No time is shown. Saving still sends `snap: true`.
  - **Transcript editor:** words whose edit is `by: "spelling"` are marked, and one action restores `was`.
  - **Job page:** `finish_note` and the spelling counts, shown with `dir="auto"`.

- [ ] **Step 1: Write the failing test** in `rules.test.ts`:

```ts
expect(channelHandleError("@Abdel-RahmanSaied")).toBeNull();
expect(channelHandleError("@a.b_c")).toBeNull();
expect(channelHandleError("no-at")).not.toBeNull();
expect(channelHandleError("@" + "a".repeat(31))).not.toBeNull();
expect(channelHandleError("")).toBeNull();          // optional
```

- [ ] **Step 2: Run it to make sure it fails.** Run `cd qatf-frontend && npm test`. Expected: FAIL.
- [ ] **Step 3: Implement** the types, the rule, the components and both dictionaries. Every new visible word goes in `en.ts` and `ar.ts`; a missing Arabic key is a compile error. Styling follows the design-system rules in CLAUDE.md: class names, logical properties, no inline styles.
- [ ] **Step 4: Run `npm test` and `npm run build`.** Expected: all tests pass; the build exits 0.
- [ ] **Step 5: Look at it.** Run `docker compose up` and open :3000. Check the New job page with the service up and down, in English and Arabic; the plan editor on a template job; and a spelling-marked word restored.
- [ ] **Step 6: Commit** `feat(ui): choose Finished, edit emphasis, see and undo spelling fixes`

## Part 5: proof on real material, then the docs

### Task 18: Fixture E, a real job in Docker, and the measurement that picks the H.265 route

**Files:**

- Modify: `qatf-backend/tests/verify_render.py` (fixture E)
- Modify: `qatf-backend/qatf/core/constants.py` (`FINISH_H265_ROUTE`, `FINISH_MAX_SCALE`, set from the measurement)
- Modify: `docs/quality.md` (the numbers)

**Interfaces:**

- Consumes: everything above, running under `docker compose up`.

- [ ] **Step 1: Write fixture E.** It skips unless `QATF_MOTION_URL` answers `ready`.
  - It renders a 6s synthetic clip (`testsrc2` plus a drawn face box and a tone) twice: once through `finish_all`, once captions-only as the **control**.
  - Asserts on the template render: 1080x1920; `30000/1001` kept; `codec_tag_string == "hvc1"`; duration = clip + 3.2s.
  - The caption pill's horizontal centroid moves right to left on an Arabic transcript and left to right on an English one. Measure glyph positions, not pixel equality.
  - The face box's area grows across the pause in the template render and stays flat in the control. The control must FAIL the zoom check, or the fixture is measuring nothing.
- [ ] **Step 2: Run it.** Run `docker compose exec qatf python tests/verify_render.py`. Expected: fixture E passes, the control's zoom check fails as designed, and every earlier fixture still passes.
- [ ] **Step 3: Measure, in the container,** on clip 01 of a real job at 1080p.
  - Time three renders: (a) today's captions-only render; (b) Finished, Remotion writing H.265 directly; (c) Finished, Remotion writing H.264 CRF 14 and ffmpeg re-encoding to H.265 at the job's preset.
  - Set `FINISH_H265_ROUTE = "direct"` if (b) ≤ 4x (a), else `"reencode"`.
  - Measure 4K the same way. Set `FINISH_MAX_SCALE = 4/3` if 4K Finished exceeds 8x today's 4K, else `2.0`. `finish_scale` already notes a cap.
  - Record peak memory of the motion container (`docker stats`) at default concurrency.
- [ ] **Step 4: Run one real Finished job end to end** (`POST /jobs`, `finish: "template"`).
  - Inspect frames at the opening, the expand, a big line, a zoom and the end card, as the test clip was inspected.
  - Check loudness with `ffmpeg -af ebur128`. Expected: about -16 LUFS integrated, with the bed about 7 LU under the voice.
  - Read every spelling fix and count right, wrong and refused.
  - Listen to the bed on three different clips.
- [ ] **Step 5: Record the results.** Put the timings, memory, loudness and spelling counts in `docs/quality.md`, with the host and date, and set the two constants.
- [ ] **Step 6: Commit** `test: fixture E and the measurements that choose the H.265 route`

### Task 19: Documentation

**Files:**

- Modify: `CLAUDE.md`:
  - a "Finished clips" section (design, anti-goals, measured numbers);
  - the trust-boundary table (motion root, `/media` tokens);
  - the stage list and `verify_render` counts;
  - the "Three model calls" / "`enhance` is operator-triggered" paragraphs, which now also cover the spelling pass on Finished jobs and the emphasis call.
- Modify: `docs/architecture.md`, `docs/api.md`, `docs/cli.md`, `docs/operations.md` (the container; the CLI without Docker), `docs/security.md` (no published port; root from the environment; resolve-then-check; the licence key's network report), `docs/licensing.md` and `NOTICE` (Remotion's terms; Alexandria under the OFL), `docs/troubleshooting.md` (the service is down; a clip will not open on an iPhone; a spelling fix is wrong), and `README.md` (the feature list and status)

- [ ] **Step 1: Write the docs.** Link to `docs/quality.md` for numbers rather than copying them. Endpoint behaviour lives in the route docstrings (Tasks 8, 11 and 14), not only in `docs/api.md`.
- [ ] **Step 2: Check the docs.** Run `cd qatf-backend && python tests/smoke_api.py`. Expected: `0 failed`, with the OpenAPI documentation checks green. Then `grep -rn "free-license" qatf-motion qatf-backend docs`: expected no hits outside the documentation that explains why it is not hard-coded.
- [ ] **Step 3: Commit** `docs: finished clips`
