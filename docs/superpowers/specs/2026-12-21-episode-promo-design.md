# Episode promo: a short that sends people to the full episode

Status: design, 2026-12-21. Approach and source file decided by the owner. Not built.

## Intent

The owner publishes long episodes on YouTube and posts on social media to get
people to watch them. What they want a viewer to take away is: **this episode
exists, it is on YouTube, go watch it.**

On 2026-12-20 a promo for episode 1 of «السوفتوير فين؟» was made by hand in that
episode's own Remotion project. It took a long session of picking lines,
ordering them, tuning zooms and placing sounds. The owner asked for qatf to do
it. Today qatf makes many standalone clips from one video. A promo is a
different thing: **one** short that is a trailer for the whole episode.

The owner chose to build it into qatf as a new kind of job, and added one
requirement: the promo must be possible **before** the episode is on YouTube,
from an uploaded file, so it is ready when the episode goes live.

## The reference: what the hand-made promo does

Source: `E:\Youtube content\السوفتوير فين\1\src\promo\` (`Promo.tsx`,
`PromoSource.tsx`, `PromoHeader.tsx`, `PromoCaptions.tsx`, `PromoEndCard.tsx`).
Output: `...\1\final\promo-vertical.mp4`. That folder is not a repository.
**Copy the five source files into `qatf-motion/reference/promo/` before anything
else**, as was done for Finished clips. They are the reference for every visual
decision below.

1. **Six short pieces of the episode, in story order**, 1.8 to 5.2 s each, 19.9 s
   of speech in all. Each piece is a line of the speaker's own voice. Together
   they tell hook → turn → problem → cliffhanger and **stop before the answer**:
   «تعال انا هعمله لك بألفين جنيه» … «كله تمام التمام. لا.» … «السيرفر وقع» …
   «ماذا بعد؟ هتعمل ايه؟ ها؟ هتعمل ايه يا وحش؟». Hard cuts between pieces.
2. **A header** over the top of the frame for the whole montage: the show name
   (`</> السوفتوير فين؟ #1`), the hook from the thumbnail in large type
   («تطبيق بـ٢٠٠٠ جنيه؟», the price in yellow) with a brush stroke under it,
   and a red pill: «الحلقة كاملة على يوتيوب». A dark gradient behind it.
3. **Word-by-word captions** low on the chest: each word appears as it is
   spoken with a small pop, white with a heavy dark stroke, the spoken word yellow.
4. **A punch-in zoom per piece** (1.12 to 1.38), the face kept below the header.
5. **Two sound effects**: a low boom on the strongest beat («السيرفر وقع») and a
   whoosh into the end card. No music.
6. **An end card**, 5 s: the thumbnail blurred as the background, «شوف الحلقة
   كاملة على يوتيوب», the thumbnail itself as a video card with the episode's
   length (9:03) and a red play button, the episode title, and a search hint:
   «ابحث على يوتيوب: السوفتوير فين؟».

1080x1920, 30000/1001, H.264, 24.5 s.

## Goals

- One job, from an episode, gives one vertical promo in the reference's look,
  with the pieces chosen by the model and **reviewed by the owner before it
  renders**.
- Starts from a **YouTube link** (title, length and thumbnail read from YouTube)
  or from an **uploaded or server-side file** before the episode is published
  (title typed, thumbnail uploaded, length read from the file).
- Runs under `docker compose up` and from the CLI, Arabic first, English too.
- Progress, cancel and errors behave like every other render.

## Non-goals (not in this step)

- Posting to any platform. The owner downloads the file and posts it.
- More than one promo per job, or A/B variants. A second promo is a re-render
  after editing the plan, or a second job.
- Square or horizontal formats.
- A music bed. The reference has none.
- Reading the thumbnail's text. Every model call stays text-only, so the
  header's hook is proposed by the model and edited by the owner.
- Reusing another job's transcript, or a *Make a promo* button on a clips job.
  A promo job transcribes its own video, as every job does today. Sharing a
  source file and its word edits between jobs is its own piece of work.
- A live preview before rendering.
- Hiding captions burned into the source, for example by zooming them out of
  frame. That is a later step, if the YouTube-link path is wanted for videos
  that have them.

## Anti-goals: it fails if any of these happen, even if it works

- **A cut lands mid-word, or a model emits a time.** Piece edges come from
  Whisper's words through `cuts.snap`, as every clip edge does.
- **A promo with no way to the episode.** No end card, or a header without its
  YouTube label, defeats the point. A promo that cannot be drawn in full is
  **refused, not degraded** (see "When something is missing").
- **A piece the model picked disappears without a word.** A piece that cannot be
  placed is reported on the job, like `out_of_range` on clips. Never dropped
  silently, never moved somewhere else.
- **Captions-only or Finished jobs change.** Every existing check stays green,
  and qatf still runs with no Node and no motion service for every other job.
- **The render needs the internet.** Fonts and sounds are in the image.
- **A file an iPhone cannot open.** H.265 is tagged `hvc1`, as in 5f today.

## Approaches considered

| | How | Verdict |
| --- | --- | --- |
| **A** | **A new kind of qatf job: the model picks the pieces and the hook, `snap` sets the edges, the owner reviews, a new `promo` template in qatf-motion draws it** | **Chosen** by the owner, 2026-12-21. Biggest build; one click per episode after. |
| B | qatf picks and snaps the pieces, then writes a Remotion project like the episode's for the owner to finish in Studio | A hand step every episode, and Studio on the owner's machine. Not automation. |
| C | One Finished clip plus a thumbnail end card | Smallest, but one continuous stretch cannot jump to the crash and stop on the question, which is what made the reference work. |

## The design

### 1. A promo is a kind of job

`JobOptions.kind: "clips" | "promo"`, default `"clips"`. Every existing job is
`clips` and nothing about it changes. A promo job runs the same states:
`queued → (fetching) → extracting → transcribing → selecting → planned →
rendering → done`. `auto_render` defaults to **false** for a promo: the review
is part of the feature. A promo job produces **one** file, `promo.mp4`, in the
job's `clips/` directory, so downloads work unchanged.

New options, all optional, all caller text that reaches the template as text
only:

| Option | Meaning | Default |
| --- | --- | --- |
| `promo_seconds` | target length of the speech, before the end card | 20, allowed 10-45 |
| `episode_title` | the episode's title on the end card | from YouTube for a link job, else empty |
| `series` | the show's name over the hook | empty: no show line |
| `channel_handle` | already exists; shown on the end card | as today |

### 2. Where the inputs come from

| | YouTube link | Uploaded file / server path |
| --- | --- | --- |
| video | stage 0 download, as today | the file |
| title | `Fetched.title` (already read) | `episode_title`, typed |
| length on the card | `Fetched.duration` (already read) | probed from the file |
| thumbnail | stage 0 also asks yt-dlp for it (new) | uploaded by the owner (new endpoint) |

A thumbnail is optional everywhere. Without one, the end card uses a frame from
the first piece for both the background and the video card. The page says so.

**The video must not have captions burned in.** A vertical crop keeps the full
height, so captions burned into the bottom of the episode show under the
promo's own captions. The owner's published episodes have them:
`Episode` → `Footage` → `<EpisodeCaptions />`. The owner's decision
(2026-12-21): **upload a clean export**, the same edit with the captions left
out, so the length on the end card stays right. The episode project gets an
`npm run export:clean` command for it. That project is outside this
repository. A YouTube link therefore suits only videos without burned-in
captions. The New job page says so beside the link field.

### 3. Choosing the pieces (stage 3, a second prompt)

`select.py` gains a promo prompt next to the clips prompt. Same provider, same
tiers, same `parse_response` defence. The model sees the transcript blocks
exactly as today, plus the episode title when known, and is asked for:

```json
{
  "pieces": [
    {"at_mmss": "00:55", "quote": "تعال انا هعمله لك بألفين جنيه", "role": "hook", "beat": false}
  ],
  "hook": "تطبيق بـ2000 جنيه؟",
  "hook_accent": "بـ2000 جنيه؟"
}
```

The instructions, in substance: 3 to 7 pieces, in the order they should play,
each a line or two the speaker actually says; together about `promo_seconds`;
open on a hook, build to the problem, **end on the open question and never
include the answer**; a `hook` of a few words in the transcript's language for
the header, and the part of it to colour. `role` is one of `hook`, `turn`,
`problem`, `cliffhanger`. It is shown in the editor and is not otherwise used.

**Pieces are found by their words, not by their times.** A piece is often under
two seconds, and `MM:SS` cannot place it. So the model quotes the piece, and
the backend finds that run of words in the transcript nearest `at_mmss`. It
matches with the same token rule the big lines use (`emphasis.find_phrase`,
`arabic` spelling keys). The piece's edges are the first matched word's start and
the last's end, then `cuts.snap` makes them a real cut, exactly as for a clip.
The model still never gives a time. It gives a better pointer than `MM:SS`, and
Whisper's words still decide where the cut lands.

**Then each edge is kept off the neighbouring words.** `snap` pads a cut by
`SNAP_LEAD` (0.15 s) before and `SNAP_TAIL` (0.35 s) after, which assumes
silence around it. A published episode is usually cut down to its speech, so
the next word often starts inside that padding, and the piece would open or
close on a fragment of it. After `snap`, the promo pulls each edge back to no
further than the middle of the gap to the neighbouring word. This lives in
`promo.py`. `snap` itself does not change, so no clip and no measured number
moves. `snap` followed by this limit must be idempotent, like `snap` alone,
because `PUT /plan` runs it again over its own output.

After matching, the backend checks and **reports, never drops**:

- a quote that matches nothing near its `at_mmss` (the window is the builder's):
  the piece is kept with a `problem` naming it, and no times, so it shows in
  the editor and cannot render until fixed or deleted;
- two pieces that overlap;
- a total outside `promo_seconds` ± a slack, flagged like `out_of_range`.

### 4. The plan and the review

The promo's plan is stored on the job and returned by `GET /jobs/{id}`:

- `pieces`: an ordered list of `{start, end, text, role, beat, problem}`. `text` is
  the words the piece covers, read from the transcript, for display.
- the texts, every one editable:

  | Text | Where | Default |
  | --- | --- | --- |
  | `hook`, `hook_accent` | header, large, the accent in yellow | the model's |
  | `badge` | the header's red pill | «الحلقة كاملة على يوتيوب» / "Full episode on YouTube" |
  | `cta`, `cta_accent` | the end card's line, the accent in yellow | «شوف الحلقة كاملة على يوتيوب», accent «على يوتيوب» |
  | `episode_title` | end card, under the video card | from YouTube, or typed at creation |
  | `length_label` | the badge on the video card | the source's length, as `M:SS` or `H:MM:SS` |

  The defaults come from the transcript's language (Arabic or English). An
  accent is coloured only when it is found in its text, by the same rule
  `emphasis.accent_run` uses for a title.

The promo plan has its own routes, `GET` and `PUT /jobs/{id}/promo`, so that
a generated client gets one response type per route. On a promo job, `/plan`
answers 409 and names `/promo`. `PUT /jobs/{id}/promo` re-snaps by
default, like clips, so a hand-typed time is a guess and the saved response
shows where the cut really landed. The owner can reorder, delete and add
pieces, retime one, move the beat, and edit every text. `badge` and `cta` are
editable because a promo made before the episode is live may need to say
«الحلقة نازلة بكرة على يوتيوب» instead.

**The search hint** at the bottom of the end card reads «ابحث على يوتيوب:» /
"Search YouTube:" followed by the channel handle when there is one, else the
show name, else it is left out.

In the web UI the promo job's page shows the pieces as an ordered list (move
up and down, delete, add, times as `M:SS.d`), the four text fields, the
thumbnail with an upload or replace button, and *Make promo*. Once rendered,
the promo plays at the top of the page. *Save* follows the clip editor's rules.

### 5. Drawing it

**5d, in the backend.** Each piece is cut and reframed by ffmpeg with the same
`prepare_cmds` path as a Finished clip, with its own face position. The pieces
are then joined into **one** muted vertical video and **one** voice track, with
a few milliseconds of fade at each join so a cut never clicks. The voice is
loudness-normalised once, over the whole. The backend records where each piece
starts on the promo's own timeline and re-times every word into it.

**The manifest** gets `"template": "promo"` and its own fields, validated by
`manifest.mjs` with the same rules (relative paths, bounded times, bounded text,
errors name the field):

`video`, `audio`, `output`, `fps`, `duration`, `words` (promo time),
`cuts` (each piece's start, and whether it is the beat), `holds`, `frame` (the
first piece's first frame, for an end card with no thumbnail), `face`,
`direction`, `series`, `hook`, `hook_accent`, `hook_direction`, `badge`, `cta`,
`cta_accent`, `episode_title`, `title_direction`, `length_label` (`9:03`),
`thumbnail` (optional), `search` (the hint's text, or empty), `codec`, `crf`,
`preset`.

**qatf-motion** registers a second composition, `Promo`, chosen by
`manifest.template`. The server already renders any manifest it validates.
Its pieces follow the reference: header, captions, a zoom per cut, end card.
Their timings live in a pure `promo-schedule.mjs` with vitest checks, like
`schedule.mjs`. The fonts the reference uses (Lalezar, IBM Plex Sans Arabic,
both OFL) are bundled and listed in `docs/licensing.md`. The thumbnail reaches
Chrome through a `/media/<token>` URL like the video.

**The beat.** The **beat** is the one piece that gets the boom, on its last
word, as «وقع» got it in the reference. It is usually the problem, not the
cliffhanger. The model marks it with `"beat": true` on one piece. With none
marked there is no boom, and the owner can set or move it in the editor. The boom and the whoosh are
synthesised in `qatf-motion/music/` like the music bed, with no samples, and
mixed in 5f.

**Holds.** In the reference, the beat and the last piece run on for a moment
after their last word (about 0.9 s and 0.4 s), into pauses the raw camera clip
still had. A published episode has no such pauses, and running the video on
would play the next words. So a hold is the piece's **last frame, frozen**, with
the voice silent, frozen by ffmpeg in 5d. The boom rings over the beat's hold,
and the last piece's hold leads into the end card. Both lengths go in the manifest as `holds`. Words are
re-timed around the holds, never into them.

**The show line.** `series` is free text, so `</> السوفتوير فين؟ #1` is typed
as written. It is drawn in one colour. The template draws Latin and number runs
left to right inside the Arabic line, which is the `#1` → `1#` bug the
hand-made promo hit and fixed by hand. This is the same rule as
`textlayout.embed_rtl` on the backend.

**5f** is today's delivery: stream copy or re-encode, `hvc1`, BT.709, the voice
plus the two sounds padded to the video's length.

### 6. The thumbnail is caller bytes

`PUT /jobs/{id}/thumbnail` (multipart, one image) and `GET` for the page. The
same file is written by stage 0 for a link job. On the way in, the server
checks size and type by the bytes, decodes the image with ffmpeg, and stores
its own re-encoded JPEG, bounded in size, as `source/thumbnail.jpg`. **The
original bytes are never kept or served**, so Chrome only ever opens an image
qatf wrote. The upload page sends the thumbnail right after the video. Rendering
reads it at render time, so a thumbnail added after the plan is ready is used.

### 7. When something is missing

A promo **needs** the motion service. While `/healthz` reports `motion_ready:
false`, New job offers Promo disabled with the reason. A render that finds the
service gone **fails** with a clear error instead of falling back to captions
only, because a promo with no header and no end card sends nobody anywhere.
That is the `--device cuda` rule, not the `font_warning` rule: there is no
correct thing to fall back to.

A piece that cannot be cut (its words were edited away, it fails to snap) stops
the render with the piece named, before anything is drawn.

A promo whose end card gives nothing to look for (no `episode_title`, no
`series` and no handle) is **refused at render** with that reason. Any one of
the three is enough. The plan can still be saved without them, so a title not
yet decided does not block the review.

### 8. Front ends

- **API**: `kind` and the new options on every create route, the thumbnail
  routes, the promo plan on `GET/PUT /promo`. Each new route documented in its
  decorator and declared in `openapi.py`, as `smoke_api.py` requires.
- **Web UI**: New job asks first: *Clips* or *Promo*. Promo shows the title,
  show name, handle and thumbnail fields and hides the clip-count and length
  fields. Every new word lives in both `en.ts` and `ar.ts`.
- **CLI**: `--promo`, `--episode-title`, `--series`, `--thumbnail FILE`, with
  the Finished rules for `QATF_MOTION_URL` / `QATF_MOTION_ROOT`. `--plan-only`
  writes the promo plan, and `--plan` renders an edited one.

## Constraints

- Layering stays `api -> jobs -> pipeline -> llm -> core`. Matching, joining and
  the manifest live in `pipeline/` (a new `promo.py` is the natural home).
  Stages 1, 4 and 5 stay model-free.
- The promo adds one text-only model call (the promo prompt, in place of the
  clips prompt) and reuses the spelling pass Finished jobs run. No new kind of
  model call.
- No new Python dependency. Remotion stays pinned at the version qatf-motion
  already uses.
- Backend and qatf-motion deploy together: the promo manifest is a contract
  change.

## Calls made without the owner (correct any)

- One file per job, `promo.mp4`.
- Speech target 20 s by default, end card about 5 s, as in the reference.
- The model picks the beat. The owner can move it.
- No thumbnail means a frame from the first piece, not a refusal.
- `cta` is editable so a pre-launch promo can say "coming tomorrow".
- A promo job runs the spelling pass, as a Finished job does, because the promo
  shows captions.
- The CLI gets the feature too, as Finished did.
- Piece edges are kept off the neighbouring words by a limit after `snap`, not
  by changing `snap`.
- Holds are frozen frames with silence under them, because a published episode
  has no pauses to run on into.
- The header pill, the end-card line, its accent and the length label are all
  editable, and the search hint uses the handle, else the show name.
- A promo with no title, no show name and no handle is refused at render.
- The show line is one free-text field in one colour. The orange `</>` of the
  reference is not reproduced.

## Left to the builder

- How far from `at_mmss` a quote may be matched, and how loose the match is.
- The slack on `promo_seconds`.
- Exact sizes, positions and animation timings, taken from the reference files
  and checked by eye on a real render. The header must not cover the face, and
  the captions keep the existing rule of sitting above the platforms' buttons.
- The zoom list, and a prep scale that keeps the strongest zoom from upscaling
  the prepared video.
- Where the promo plan sits in the job record and the database (a new field or
  a reuse of `clips`), as long as `GET` and `PUT /promo` carry the shape above.

## How it is verified

- **vitest**: the promo manifest's bounds, `promo-schedule.mjs` (header, cuts,
  captions, end card never overlap wrongly; every word is on screen), the sounds.
- **smoke_pipeline**: quote matching (exact, spelling variants, no match, two
  matches, nearest wins), that piece edges come from words and pass through
  `snap`, joins and re-timing, the manifest, that a model response carrying
  times is ignored rather than used.
- **smoke_llm**: the promo request's shape on each tier, and `parse_response`
  on the promo shape.
- **smoke_api**: the job kind, both inputs, the thumbnail routes (wrong type,
  too big, re-encoded on the way in), the plan round trip with re-snap, the
  refusal when the service is down, an unplaceable piece reported and blocking.
- **verify_render**: a fixture that renders a short promo through the service
  and checks length, `hvc1`, BT.709, that the end card is there, and that the
  cuts are where the manifest says.
- **The real test**: episode 1 of «السوفتوير فين؟» run as a promo job, from
  the file and from its YouTube link, rendered, compared by eye with the
  hand-made promo, and listened to by the owner. Nothing in "Verification
  status" moves until that has happened.
