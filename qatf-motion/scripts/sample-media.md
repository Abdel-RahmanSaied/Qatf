# Sample media

`sample/manifest.json` names two files under `public/`, which the `Finished`
composition loads through `staticFile()` when the manifest carries no `media`
URLs (Remotion Studio, `npx remotion still`). They are video, so they are
git-ignored (`public/sample/`) and filled by hand:

| File | What it is |
| --- | --- |
| `public/sample/prep.mp4` | the approved test clip's speaker track: vertical, 1296x2304 (1.2x of 1080x1920), 30000/1001 fps, no audio |
| `public/sample/last.jpg` | its last frame, shown while the end card closes |

## Route 1: copy them (what was done on 2026-12-18)

The approved test clip was made in a scratch project whose `public/` still holds
both files:

```bash
S="C:/Users/abdoa/AppData/Local/Temp/claude/s/386029790300/scratchpad/finish/public"
mkdir -p public/sample
cp "$S/speaker.mp4" public/sample/prep.mp4
cp "$S/last.jpg"    public/sample/last.jpg
```

## Route 2: regenerate them (when that folder is gone)

Run the prepare step (stage 5d, `finish.prepare_cmds`, Task 13) on job
`67fcc5b35378` clip 01, first 24.4 seconds, with `out_size=(1080, 1920)`. Its
first command writes the video-only `prep.mp4` and its third writes `last.jpg`;
copy both into `public/sample/`. The voice WAV it also writes is not needed
here: the composition has no audio.

## Check

```bash
npx remotion still src/index.ts Finished out/f0.png --frame=0 --gl=angle
```

Frame 0 must show the saffron title card with the speaker in the rounded window.

# The promo's sample media

`sample/promo-manifest.json` is the hand-made promo in `reference/promo/`, as the backend
would describe it. It names three files, also git-ignored:

| File | What it is |
| --- | --- |
| `public/sample/promo/video.mp4` | the six pieces joined: 595 frames, 1512x2688 (1.4x of 1080x1920), 30000/1001 fps, no audio |
| `public/sample/promo/first.jpg` | its first frame, for an end card with no thumbnail |
| `public/sample/promo/thumb.jpg` | the episode's thumbnail, 1280x720 |

Any vertical video of that length and rate will do to look at the layout. For the real one,
cut the pieces from the episode's camera clip. The first frame and the length of each are
`trimBefore` and `durationInFrames` in `reference/promo/Promo.tsx`. Per piece, with a full
ffmpeg (Remotion's own has no `setpts`), then join them with `concat`:

```text
-ss <(trimBefore - 0.5) / fps> -i <camera clip>
trim=end_frame=<durationInFrames>,setpts=N/(30000/1001)/TB,crop=1216:2160,scale=1512:2688
```

`setpts` matters. Without it the pieces join with small gaps, and a cut lands a frame after
its zoom.
