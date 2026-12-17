import { Video } from "@remotion/media";
import { vignette } from "@remotion/effects/vignette";
import { zoomBlur } from "@remotion/effects/zoom-blur";
import { AbsoluteFill, Img, interpolate, staticFile, useCurrentFrame } from "remotion";
import { bigLines, face, FPS, pauses, SPEECH_SECONDS, words } from "./clip";
import { clamp, IN_OUT, INK } from "./look";

// The opening window opens up during the first pause after two seconds, so the
// move lands in silence. The end window closes as the last word finishes.
const opening = pauses.find(([a]) => a > 2)!;
export const OPEN_AT = Math.round(opening[0] * FPS) - 1;
export const OPEN_FRAMES = 17;
export const CLOSE_AT = Math.round(SPEECH_SECONDS * FPS);
const CLOSE_FRAMES = 18;

const ZOOMS = [1, 1.17, 1.05, 1.24, 1.1];
const shots = pauses
  .filter(([a, b]) => a >= opening[0] && b < SPEECH_SECONDS)
  .map(([, b], i) => ({ at: Math.round(b * FPS) - 2, zoom: ZOOMS[i % ZOOMS.length] }));

const WINDOW = { x: 80, y: 850, w: 920, h: 930, r: 56, k: 0.93, fx: 460, fy: 400 };
const END_WINDOW = { x: 270, y: 340, w: 540, h: 540, r: 270, k: 0.7, fx: 270, fy: 242 };
const FULL = { x: 0, y: 0, w: 1080, h: 1920, r: 0, fx: 1080 * face.x, fy: 1920 * face.y };
const mixBox = (a: typeof FULL, b: typeof FULL, p: number) =>
  Object.fromEntries(
    (Object.keys(FULL) as (keyof typeof FULL)[]).map((key) => [key, a[key] + (b[key] - a[key]) * p]),
  ) as typeof FULL;

export const Speaker = () => {
  const frame = useCurrentFrame();
  const open = interpolate(frame, [OPEN_AT, OPEN_AT + OPEN_FRAMES], [0, 1], { ...clamp, easing: IN_OUT });
  const close = interpolate(frame, [CLOSE_AT, CLOSE_AT + CLOSE_FRAMES], [0, 1], { ...clamp, easing: IN_OUT });

  const i = shots.reduce((found, s, n) => (frame >= s.at ? n : found), -1);
  const shot = shots[i];
  const before = i > 0 ? shots[i - 1].zoom : 1;
  const snap = shot ? interpolate(frame, [shot.at, shot.at + 6], [0, 1], { ...clamp, easing: IN_OUT }) : 1;
  // A slow push on top of every shot keeps a locked-off camera alive.
  const push = shot ? Math.min((frame - shot.at) * 0.00035, 0.04) : 0;
  const zoom = shot ? before + (shot.zoom - before) * snap + push : 1;

  const big = bigLines.find((b) => {
    const start = words[b.rows[0][0]].start * FPS;
    return frame >= start - 3 && frame < b.until * FPS + 4;
  });
  const dim = big
    ? interpolate(
        frame,
        [words[big.rows[0][0]].start * FPS - 3, words[big.rows[0][0]].start * FPS + 3, big.until * FPS, big.until * FPS + 4],
        [0, 0.72, 0.72, 0],
        clamp,
      )
    : 0;

  const box = close > 0 ? mixBox(FULL, END_WINDOW, close) : mixBox(WINDOW, FULL, open);
  const k = close > 0 ? zoom + (END_WINDOW.k - zoom) * close : WINDOW.k + frame * 0.0004 * (1 - open) + (zoom - WINDOW.k) * open;
  const blur = shot && frame < shot.at + 6 ? Math.sin(snap * Math.PI) * 0.16 : 0;

  return (
    <div
      style={{
        position: "absolute", left: box.x, top: box.y, width: box.w, height: box.h,
        borderRadius: box.r, overflow: "hidden", background: INK,
      }}
    >
      <div
        style={{
          position: "absolute", width: 1080, height: 1920, transformOrigin: "0 0",
          translate: `${box.fx - 1080 * face.x * k}px ${box.fy - 1920 * face.y * k}px`, scale: `${k}`,
        }}
      >
        {frame < CLOSE_AT ? (
          <Video
            src={staticFile("speaker.mp4")}
            muted
            style={{ width: 1080, height: 1920 }}
            effects={[
              zoomBlur({ amount: blur, center: [face.x, face.y] }),
              vignette({ amount: 0.45 * open, radius: 0.72, feather: 0.5, color: INK }),
            ]}
          />
        ) : (
          <Img src={staticFile("last.jpg")} style={{ width: 1080, height: 1920 }} />
        )}
      </div>
      <AbsoluteFill style={{ background: INK, opacity: dim }} />
    </div>
  );
};
