# Finished clips: a Remotion template as qatf's second way to render

Status: built, 2026-12-19. Design date: 2026-12-18.

## What shipped differently

The text below is the design as it was approved. Where it disagrees with this list, this
list and the code are right.

- **Pauses** also come from the gaps between Whisper's words (`finish.with_word_gaps`),
  not from silence detection alone. A noisy recording has no silence, and the template
  never moved on one. Caption-track jobs have no word ends, so they get silences only.
- **The opening** expands in the first pause between 2 s and 5 s, else at 2.5 s. It does
  not wait for a later pause. A title covered the speaker for up to 26 s that way.
- **A big line** stays for 0.5 s after its last word lands (`BIG_HOLD`).
- **Spoken words outrank a big line.** Every captioned word outside one is on screen for
  at least 0.5 s (`CAPTION_HOLD`). When there is no room, captions run late, then the
  words are regrouped, then the line gives up its hold, then the phrase is dropped back
  into the captions, with its dimming and its music hit.
- **The title's highlight bar** is drawn round the measured ink of the line.
- **Titles** are written in the language spoken in the video (owner's decision).
- **The manifest** gained `version`, `template`, `last_frame`, `bed`, `preset`,
  `music`, a `caption` flag on each word, and `title_direction` on the manifest and on
  the end card. All are required, so the backend and the service are deployed together.
- **The manifest is bounded**: times inside the clip, 6000 words, 6000 pauses, 20 phrases.
- **Chrome reads media by a random token** (`/media/<token>`), not by path.
- **Music** sits about 20 LU under the voice, not 7.
- **H.265 goes the direct route** and 4K stays on. Measurements are in
  `docs/quality.md`. The web UI therefore says "about 4x slower", not 3x.
- **`captions: false`** on a Finished job removes the word-by-word captions only.

## Intent

Today qatf saves a creator the time it takes to find and cut clips. It hands back
vertical clips with captions burned in. The creator still opens an editor to
turn each one into something they would post: an opening title, motion, the
important line made big, music, an end card.

This design makes qatf do that edit too. The creator picks **Finished** instead
of **Captions only** and gets clips ready to post.

The look is already chosen. It is the test clip the owner approved on
2026-12-18 ("its very good"): `qatf-promo/out/test-clip/finished.mp4`, made by
the throwaway template in `qatf-promo/out/test-clip/template-src/`. That folder
is git-ignored. **Copy the template source into the repo before anything else**:
it is the reference for every visual decision below, and the scratch copy can
disappear.

## What the approved clip does

All of it must survive into the product:

1. **Opening.** The first frame is a saffron card with the clip's title in large
   type and the speaker in a rounded window below it. That frame is also the
   thumbnail, so it must be fully readable at frame 0. One title line is
   highlighted (dark bar, saffron text). In the first pause after 2s, the window
   expands to full frame while the title leaves upward.
2. **Captions.** A dark rounded box. Words appear with a short rise. A saffron
   pill slides from word to word, and the active word turns dark exactly where
   the pill covers it: the pill clips its own dark copy of the text. The box
   resizes smoothly between lines. Lines break at the speaker's pauses first,
   then by measured width, shared out evenly so no line ends on one stray word.
3. **Zooms.** At each pause the frame punches in or out around the face, with a
   short zoom blur. Each shot also pushes in slowly. The zoom sequence cycles
   1.0, 1.17, 1.05, 1.24, 1.1.
4. **Big lines.** Up to two short phrases per clip fill the screen in large
   type. The video dims, the phrase arrives word by word as it is spoken, and
   the last row is saffron. Captions step aside while a big line is up.
   A phrase whose first word is spoken before the window expands gets no big
   line and no music hit, and its words stay ordinary captions.
5. **End card.** When the speech ends, the frame shrinks into a circle on the
   saffron card. Below it: "الفيديو كامل على القناة", the source video's title,
   and the channel handle in a dark pill. It lasts 3.2s.
6. **Sound.** The voice is normalised to -16 LUFS. A quiet synthesised music
   bed, with no licence attached, ducks under the voice.

Measured on that clip, Windows, 16 cores: 57s to render 27.6s of video, against
20s for today's render of the same 24.4s. Picture quality matched today's (SSIM
0.951 vs 0.952 against the source).

## Goals

- A job option that produces the finished look for every clip in the plan,
  automatically, from data qatf already has or can compute deterministically.
- Runs under `docker compose up`, the only deployment, and from the CLI.
- Works on Arabic first, and on English.
- Progress, cancel and errors behave like today's render.

## Non-goals (later steps, not this one)

- Live preview in the web UI with `@remotion/player`. That is step 3 of the
  agreed roadmap. Design the template so the same component can be dropped
  into a Player later: all input through props, no file system access.
- More templates, brand colours, logos, user music.
- Opening a clip in Remotion Studio.
- Hosting other people's Remotion projects. Remotion's licence requires
  written approval for that.

## Anti-goals: it fails if any of these happen, even if it works

- **qatf stops working without Remotion.** Captions-only stays the default and
  must keep working, with every existing check green, on a machine with no
  Node, no Chrome and no motion service.
- **The template moves a cut.** Clip boundaries still come from `cuts.snap`
  only. The template receives finished boundaries and never changes them.
- **A model emits a timing.** The emphasis call returns phrases and the
  spelling pass returns word text. Times come from Whisper's words only.
- **A silent fallback.** If a job asked for Finished and got something else,
  the job record and the log say so. This is the `transcribe_device` rule.
- **A clip that iPhones cannot open.** Remotion tags H.265 as `hev1`. QuickTime,
  Safari and iOS refuse it. Every output must be tagged `hvc1`.
- **The render needs the internet.** Fonts, Chrome and the template bundle are
  in the image. Nothing is fetched at render time.

## Approaches considered

| | How | Verdict |
| --- | --- | --- |
| A | Remotion draws only the captions as a transparent layer; ffmpeg composites | Rejected: no zooms, transitions or big lines. The owner asked for Remotion's full features. |
| **B** | **ffmpeg cuts and crops each clip to vertical; Remotion finishes it** | **Chosen.** Full features. Cropping first keeps Remotion off the 4K/8K source: 45s instead of 113s for a 20s 4K clip. |
| C | Remotion does everything from the source | Rejected: 5.5x today's time on 4K, for the same picture. |

The owner picked B on 2026-12-18, after seeing the timings.

## Constraints

- Layering stays `api -> jobs -> pipeline -> llm -> core`. The new render code
  is in `pipeline/`. It talks to the motion service over HTTP with the standard
  library: no new Python dependency.
- Stages 1, 4 and 5 stay model-free. Finished jobs make two text-only model
  calls: emphasis (new) and spelling (`enhance`, run automatically). See
  "Emphasis" and "Spelling" below.
- **Licence.** qatf is Apache-2.0 and `docs/licensing.md` says no dependency
  blocks that. Remotion is source-available, not open source: free for
  individuals and teams of up to 3, a paid company licence for 4 or more. So
  the Remotion part lives in its own folder, `qatf-motion/`, is only used when
  Finished is chosen, and the licence is stated in the README,
  `docs/licensing.md` and `qatf-motion/README.md`. The core stays Apache-2.0.
  Pin Remotion to the version the promo uses (4.0.550), and list every
  `@remotion/*` package the template imports. `@remotion/effects` is installed
  in the promo but missing from its `package.json`.
- Fonts are bundled files, not Google Fonts at render time: Alexandria
  (weights 600 and 800, SIL OFL) next to the existing Tajawal, with its
  licence, NOTICE and `docs/licensing.md` updated.

## Design

### Shape

```text
             stages 0-4, unchanged
                      |
               stage 5, render
       finish = "captions" (default)      finish = "template"
       today's single ffmpeg pass         5d prepare: ffmpeg cut + reframe, no captions,
       (unchanged)                            1.2x size, loudness-normalised
                                          5e motion: HTTP to the motion service,
                                              which renders with Remotion
                                          5f deliver: remux to the job's codec tag
```

Today's path is untouched. The template path is new code beside it.

### The motion service, `qatf-motion/`

A new top-level folder, like `qatf-frontend/`.

- The template, as React components, taking one prop: the **manifest** (below).
  Port it from the test template. Replace the test's hard-coded values
  (`clip.ts`) with manifest fields. Fixed design values stay as constants.
- `server.mjs`: a small Node HTTP server using `@remotion/renderer`'s
  `selectComposition` and `renderMedia` against a bundle built when the image
  is built.
  - `POST /render` takes a manifest and streams newline-delimited JSON:
    progress readings, then the result or an error.
  - `GET /healthz` says whether the bundle and Chrome are ready.
  - Closing the request cancels the render, via `makeCancelSignal`.
- Its own `Dockerfile`: Node 22 slim, Chrome's system libraries, and
  `npx remotion browser ensure` at build time so Chrome is in the image.
- `docker-compose.yaml` gets a `motion` service. It mounts the same
  `./qatf-data:/data` volume, because the backend and the service pass files to
  each other there. **It publishes no port**: only the backend can reach it.
  The backend gets `QATF_MOTION_URL: http://motion:3001`.
- For the CLI without Docker: `cd qatf-motion && npm ci && npm start`, then
  `QATF_MOTION_URL=http://localhost:3001`.

### The manifest: everything the template knows

Built by a pure function in `pipeline/` so it can be tested with no service.
All times are seconds relative to the clip start, and all paths are relative to
the data root.

```json
{
  "version": 1,
  "template": "saffron",
  "fps": 29.97002997,
  "video": "<job>/.work/finish/01-prep.mp4",
  "audio": "<job>/.work/finish/01-voice.wav",
  "output": "<job>/.work/finish/01-motion.mp4",
  "duration": 24.4,
  "words": [{"text": "هل", "start": 0.04, "end": 0.32}],
  "timing_source": "captions",
  "direction": "rtl",
  "pauses": [[1.11, 1.34]],
  "face": {"x": 0.539, "y": 0.335, "source": "detected"},
  "title": "هل السعي وحده كافي لتحقيق النجاح؟",
  "title_accent": "وحده كافي",
  "emphasis": [{"from": 11, "to": 13}],
  "end_card": {"label": "الفيديو كامل على القناة", "title": "ليه ساعات بنسعى ومبنوصلش؟", "handle": "@qatf.team"},
  "scale": 1,
  "codec": "h265",
  "crf": 20
}
```

- `fps` is the **source's** rate, probed. Never a rounded 30: that is the NTSC
  micro-stutter gotcha in CLAUDE.md.
- `words` are the corrected words (fixups and per-word edits applied), the same
  ones the captions path uses. A blank word is skipped. A word ending in a
  tatweel is not captioned but keeps its timing, as today.
- `direction` comes from counting RTL words, not from the first character.
- `end_card` is omitted when it would be empty (see below).

### New deterministic steps

- **Pauses** (`audio.py`): ffmpeg `silencedetect` over the job's extracted
  audio, limited to the clip. Starting values: -34 dB, 0.18s, from the one clip
  measured. Put them in `core/constants.py` and mark them unmeasured. The
  opening's expand point is the first pause after 2s; with none, expand at 2.5s.
- **Face centre**: use cached stage 4b detections when they exist. Else, if
  OpenCV is available, run the detector at the `fast` tier on the clip. Else
  use (0.5, 0.35). The manifest records which one happened. The template
  zooms around this point and keeps the face inside the frame at the largest
  zoom.
- **Prepare** (stage 5d): reuse `encode.filtergraph` with no captions, at 1.2x
  the composition size (1296x2304 for 1080p), so zooms up to 1.24 stay sharp.
  Write H.264 CRF 14 `veryfast` with short GOPs, since Remotion seeks. Write the
  voice as a separate WAV, normalised with `loudnorm=I=-16:TP=-1.5`. The
  template plays that WAV; the prepared video is muted.
- **Deliver** (stage 5f): Remotion writes the job's codec at the job's CRF.
  Then remux with `-c copy` to set `-tag:v hvc1` for H.265 and BT.709 colour
  flags, and move the file to the job's output folder with today's name. That
  is one encode, not two.

### Emphasis: one new text-only model call

The big lines and the title highlight need someone to choose a phrase. Stage
3's prompt is not changed for this: its results were measured (8 of 8 clips in
range), and adding output fields could move them.

Instead, `pipeline/emphasis.py` makes **one** call for the whole plan, only
when a job renders Finished. For each clip it asks for:

- up to 2 phrases of 2 to 5 words, quoted exactly from that clip's text;
- the title words to highlight, quoted exactly from the title.

It goes through the configured provider with the same `complete_json` contract
and a JSON schema. The answer is **text only**. A deterministic matcher finds
each phrase in the clip's words (normalise alef forms, taa marbuta, tatweel
and diacritics, then do an exact token-sequence match) and stores word indexes.
A phrase that does not match is dropped and logged.

**When it is called:**

- If the job's options say Finished when it is created, the call is made right
  after stage 3, before `planned`. Then the plan review (`auto_render: false`)
  already shows the phrases.
- If a job is switched to Finished later (render options), the call is made at
  render start, for the clips that have never been asked.

**What is stored, and how it survives plan edits:**

- **Text is the authority, not word indexes.** The plan stores each phrase as
  text (`emphasis: ["اسعى وربنا يكرمك"]`, `title_accent: "وحده كافي"`). The
  matcher finds the words again at every render. A re-snap that moves a clip
  boundary by a word therefore cannot point a phrase at the wrong words.
- **`null` means never asked; `[]` means asked, and there is nothing.** A clip
  added by a plan edit arrives with `null`, so it is asked at the next render.
  A user who deletes every phrase leaves `[]`, and the phrases stay deleted.
- A phrase that no longer matches after an edit is skipped at render and
  logged, never moved.

If no provider is configured or the call fails, the clip renders without big
lines or a title highlight, the job says so, and the render does not fail.

The matcher runs on the corrected words (see Spelling, next), so a phrase is
quoted the way the caption will read.

### Spelling: fixed automatically on Finished jobs

Bigger, word-by-word captions make spelling mistakes easier to see. The owner
chose to fix them automatically (2026-12-18). This reuses stage 2f
(`enhance.py`) in a new **spelling mode** rather than adding a second
correction system.

**What the model may do.** It returns `(index, was, text)` triples, exactly
as `suggest` does. It never returns a transcript, so it cannot merge, split
or drop a word.

**What the server keeps.** A new `enhance.validate_spelling` decides, not the
prompt. A fix is kept only if all of these hold:

- `was` matches the word at that index (the existing drift guard);
- the new text is one token and not empty. A spelling fix never deletes a word;
- both spellings give the same key after normalising: alef forms
  (أ إ آ ٱ → ا), hamza seats (ؤ → و, ئ → ي), taa marbuta (ة → ه), alef
  maqsura (ى → ي), tatweel removed, diacritics removed, Latin case folded;
- the only diacritic it adds is tanween fath (ً), as in دايما → دايمًا.
  Every other vowel mark is refused, because a vowel can choose between two
  words: مَن "who" and مِن "from" are both written من.

So كفايه → كفاية, دايما → دايمًا and python → Python pass. من → مين, a deletion,
and من → مِن are refused.

**What the guard does not promise.** It keeps a fix inside one family of
spellings. A few families hold two real words: كتابه "his book" and كتابة
"writing", على "on" and علي "Ali", أن and إن. There, the model's reading of
the context decides. The guard narrows what can go wrong; it does not make it
impossible. That is why every fix is stored, shown and can be undone.

**Where the fixes go:**

- Into the existing `word_edits` overlay, as per-word edits. Never into the
  transcript cache, which keeps saying what Whisper heard.
- `Edit` gains `by: "hand" | "spelling"`. That is a new column on
  `word_edits`, so a migration in `core/db.py`; existing rows become `hand`.
- A word that already has an edit is skipped. A hand correction always wins.
- The transcript editor shows these edits marked as automatic. Putting the
  original text back removes the edit.

**When it runs:**

- Once per job, over the baseline words, keyed the same way `suggest` is.
  The job record gets `spelling`: `null` (never run) or
  `{fixed, refused, note}`. It does not run again, so an undone fix stays
  undone.
- At the same moment as the emphasis call (after stage 3, or at render start),
  and before it. These are two separate calls: they have different contracts,
  and one failing must not lose the other.
- Finished jobs only. Captions-only jobs are unchanged, and `suggest` stays
  operator-triggered there.

**Shared normalising.** The guard and the emphasis matcher need the same
key. It goes in one pure function in `core/` (for example `core/arabic.py`),
because pipeline stage modules do not import each other.

**Failure.** No provider, a failed call or a truncated reply: the render goes
ahead with the words as they are, and `spelling.note` says why. It never fails
the job.

**This changes a rule in `CLAUDE.md`.** It says `enhance` is
operator-triggered and never part of a job run. For Finished jobs it now is.
The core invariant still holds: it changes `Word.text` and nothing else, so it
cannot move a cut. Update that paragraph and the model-call count when this
ships.

### Music

The approved bed was scored by hand for one clip (`sound.mjs`: notes at fixed
seconds). The product cannot do that, so the motion service gets a small
composer that places the same kinds of sound on the clip's own events:

- a swell into the opening's expand, and a low hit plus chord on it;
- a low hit plus chord as each big line starts;
- sparse low plucks at the pauses between them, no more than one every 1.2s;
- a sweep into the end card, and the closing phrase on it.

Reuse `sound.mjs`'s synthesis functions (strings, drum, sweep, room). Then
duck the bed under the voice by the voice's own loudness, aiming for about
7 LU below it, as the test did (-23 against -16). The test used ffmpeg's
`sidechaincompress`; where the ducking runs is the builder's choice.

`JobOptions.music: bool`, default true for Finished. The owner watched the
test clip with this bed in it.

### End card content

- `label`: fixed text, Arabic or English by `direction`.
- `title`: the source video's title. For a YouTube job it comes from stage 0:
  store `Fetched.title` on the job as `source_title` (today it is only logged).
  For uploaded and local files it is absent.
- `handle`: a new job option, `channel_handle`, validated as `@` plus 1 to 30
  of `[A-Za-z0-9._-]`. It is never echoed in an error.
- With no title and no handle, there is no end card, and the clip ends when the
  speech ends.

### Job options, API and record

- `JobOptions.finish: "captions" | "template"`, default `"captions"`.
- `JobOptions.template: "saffron"`, the only value for now.
- `JobOptions.channel_handle: str | None`.
- `ClipModel` gains `emphasis` (phrases plus word indexes) and `title_accent`.
  `PUT /plan` accepts edits to them. They are text, not timing, so they do not
  trigger a re-snap and do not change a cut.
- The job record gains `finish_used` (`"template"`, or `"captions"` after a
  fallback) and `finish_note`, the reason in words. `caption_style_used` only
  logs its reason; this one is stored, because a fallback the record cannot
  explain looks like a bug.
- The job record gains `spelling` (see Spelling above), and the transcript
  response gives each edit's `by`.
- `GET /healthz` gains `motion_ready`. Probe the service the way the ffmpeg
  probe is done: primed at startup, served stale-while-refreshing. That keeps
  the `load_api.py` budgets.
- Every new route behaviour and field is documented in the decorator and
  docstring, with errors declared in `api/openapi.py`, as `smoke_api.py`
  requires.

### Failure behaviour

- Finished requested and the service not configured or not reachable when the
  render starts: **fall back to captions-only for the whole job**, set
  `finish_used: "captions"` with the reason, and log a warning. This is the
  `font_warning` policy: there is a correct, verified alternative. `/healthz`
  tells the operator in advance.
- The service fails partway through a clip: that clip falls back to
  captions-only, the job records which clips, and the others continue.
- Cancel: checked between clips, as today. Closing the HTTP stream also stops
  the clip in flight, which today's render cannot do.

### Settings and resolution

- `resolution`: 1080p renders at scale 1, 1440p at 1.333, 4k at 2. `source`
  and custom `WxH` use 1080p and say so in the job message.
- `preset`: Remotion has no x265 preset setting, so for Finished it only
  applies to H.264. Document that.
- `ten_bit`: not supported for Finished. Render 8-bit and say so.

**The measured clip was H.264 only.** The job default is H.265, Remotion gives
no preset control for H.265, and the project measured x265 at 3.06x x264. So
the first Docker task is a measurement, and it sets which route ships:

- Render one real clip, 1080p, as Finished in both ways: Remotion writing
  H.265 directly, and Remotion writing H.264 (CRF 14) that ffmpeg then
  re-encodes to H.265 at the job's preset. Time both against today's
  captions-only render of the same clip.
- **Rule:** use the direct route if it is within 4x of today's render.
  Otherwise use the H.264 route. It encodes twice, but that cost is known. The
  "one encode" goal gives way to the time budget, and the result goes in
  `docs/quality.md`.
- **4K:** measure it the same way. If 4K Finished is more than 8x today's 4K
  render, cap Finished at 1440p and say so in the job message, the way
  `source` falls back to 1080p.
- `reframe`: `crop`, `blur` and `track` all work, because 5d reuses today's
  filtergraph.

### Web UI

- New job: a **Finish** choice: "Captions only (fast)" or "Finished (about 3x
  slower)". It shows the channel handle field when Finished is picked. It is
  disabled, with a line explaining why, when `motion_ready` is false.
- Plan editor: shows each clip's emphasis phrases and title highlight as text
  fields. Times are never shown.
- Transcript editor: marks words fixed by the spelling pass, and the job page
  shows how many were fixed and refused.
- Mirror the new wire fields in `src/api/types.ts`, the copy in
  `src/i18n/en.ts` and `ar.ts`, and the rule mirrors (handle format) in
  `src/lib/rules.ts`, kept no stricter than the server.

### Security

- The motion service is a new trust boundary. Every path in a manifest is
  resolved and then checked to sit inside the data root, so symlinks are
  caught, before anything is read or written. The order is resolve, then check.
- The service publishes no port. Say so in `docs/security.md`: the backend has
  no auth, and this service must not be reachable from outside either.
- Caller text (titles, handle, words) reaches React as text children only.
  Never use `dangerouslySetInnerHTML` and never build HTML strings.
- `QATF_MOTION_URL` comes from the environment only. It is not an editable
  setting: like `llm_base_url`, it decides where job data is sent.
- **The service's root is its own setting, never the request's.** The service
  reads `MOTION_ROOT` from its environment at startup and refuses to start
  without it. In Docker it is `/data`. A request cannot supply or widen it: a
  root taken from the request would defeat the check.
- **The CLI** reads the same root as `QATF_MOTION_ROOT`. It sends paths
  relative to it, and refuses up front, with a message naming the setting,
  when `-o` is outside it. That is a refusal, not a fallback: the caller asked
  for Finished explicitly, and nothing correct can be done without the files.
- **Remotion licence key:** the service reads `REMOTION_LICENSE_KEY` from its
  environment and passes it to `renderMedia`. Unset means no key: no usage
  report is sent and rendering stays offline. Never hard-code
  `"free-license"`; that would claim every deployer qualifies. Document that a
  company key makes each render report usage to Remotion over the network,
  which is the one exception to "the render needs no internet".

## Testing

- `smoke_pipeline.py`:
  - the manifest builder: relative times, only the clip's pauses, the emphasis
    matcher (Arabic normalisation, no match, duplicates), the end-card rules,
    direction, and paths that never leave the data root;
  - the deliver step's remux flags, including `hvc1`;
  - the spelling guard: it accepts كفايه → كفاية, دايما → دايمًا and
    python → Python, and refuses من → مين, a deletion, two words, an added
    kasra (من → مِن) and a mismatched `was`;
  - the shared normalising key, with `core/` still importing nothing of ours.
- `smoke_llm.py`: the emphasis and spelling request shapes and schemas, and
  parsing a reply with unmatched or malformed phrases.
- `smoke_db.py`: the `word_edits` migration keeps every existing row, as
  `hand`.
- `smoke_api.py`:
  - the new options validate, and a bad handle gets a 422 that does not echo it;
  - the worker routes `finish: template` to the new path, and falls back with a
    recorded reason when the service is down;
  - `motion_ready` reaches `/healthz` as a real boolean;
  - plan edits to emphasis do not move a cut;
  - spelling fixes land as `by: "spelling"` edits with every timing and the
    plan unchanged; a hand edit at the same index survives; an undone fix is
    not re-applied by a second render; with the provider failing, the render
    completes and `spelling.note` is set;
  - the fake motion client **calls** the progress callback, as `fake_download`
    does.
- `qatf-motion`: unit tests (vitest) for the pure parts: line layout, shot
  schedule from pauses, the end-card rules, and manifest validation.
- `verify_render.py`, new **fixture E**. It skips without a reachable motion
  service. It renders a short synthetic clip and checks:
  - 1080x1920, the source's 30000/1001 rate kept, tagged `hvc1`, and a duration
    equal to the clip plus the end card;
  - on Arabic, the caption pill's centre moves right to left; on English, left
    to right;
  - **control**: the same clip rendered captions-only shows no zoom change.
    Measure the face box's size across a pause: it must grow in the template
    render and stay flat in the control.
- Run the whole thing once under `docker compose up` on a real job. Inspect
  frames at the opening, the expand, a big line, a zoom, and the end card, the
  way the test clip was inspected. Linux Chrome and fonts are not the Windows
  test.

## Documentation

- `CLAUDE.md`: a "Finished clips" section (the design, the anti-goals, the
  measured numbers), the new trust boundary, `verify_render` counts, the
  stage list, and the rule that `enhance` never runs in a job (it now does,
  for Finished jobs).
- `docs/architecture.md`, `docs/api.md`, `docs/cli.md`,
  `docs/operations.md` (the new container, the CLI without Docker),
  `docs/security.md`, `docs/licensing.md` (Remotion's terms, Alexandria),
  `docs/troubleshooting.md` (the service is down, a clip can't be opened on an
  iPhone), and the README's feature list and status.
- The timings above belong in `docs/quality.md` and nowhere else.

## Decided by the owner

- Build the finished look into qatf (2026-12-18).
- Approach B: ffmpeg prepares, Remotion finishes.
- The look of the test clip.
- Finished clips fix spelling automatically.

## Calls I made, open to correction

- Captions only stays the default, and Finished is opt-in per job.
- Remotion runs in its own container and is optional, so the core stays
  Apache-2.0.
- Emphasis comes from a separate text-only model call, not from changing stage
  3's prompt.
- The end card uses the YouTube title and a per-job channel handle, and is
  skipped when there is neither.
- A failed or missing service falls back to captions-only with a recorded
  reason, rather than failing the job.
- One template, named `saffron`.
- Music is on by default for Finished.
- The H.265 route is chosen by measurement: direct if within 4x of today's
  render, otherwise H.264 then ffmpeg.
- What counts as a spelling fix: same letters after normalising, no
  deletions, and tanween as the only diacritic it may add. It runs once per
  job, and a hand edit always wins.
- Spelling and emphasis are two calls, not one.

## Left to the builder

- Internal module names and file layout inside `qatf-motion/`, and whether
  the server uses Node's `http` or a small framework (prefer no new framework).
- The exact progress-line format, as long as it carries seconds rendered and
  the backend turns it into `render_progress`.
- How the test template's hard-coded positions adapt to a title that is one,
  two or three lines, and to `scale` above 1.
- The prompt wording for the emphasis and spelling calls, and whether a
  very long transcript is sent in parts.
- How the CLI's `word-edits.json` re-import treats spelling fixes. It must
  neither drop nor duplicate them; pick a rule and test it.

## Open risks

- **Render time on Linux in Docker is unmeasured.** The 2.8x figure is from
  Windows on 16 cores. Measure it in the container before quoting it.
- **Memory.** Remotion opens several Chrome tabs. Measure peak memory at the
  default concurrency, and cap concurrency if needed.
- **The composed music is new.** The owner watched the hand-scored test bed;
  nobody has heard the event-placed composer yet. Listen to it on three
  different clips before shipping.
- **Spelling fixes are unmeasured.** Nobody knows yet how often the model's
  fixes are right. On the first real Finished job, read every fix and put the
  right, wrong and refused counts in `docs/quality.md`.
- **Clip starts.** Most clips in the measured job start mid-sentence. A
  finished template makes that more visible, not less. It is a stage 3 / stage
  4 problem and out of scope here, but expect to hear about it.
