import { Video } from "@remotion/media";
import { vignette } from "@remotion/effects/vignette";
import { zoomBlur } from "@remotion/effects/zoom-blur";
import { AbsoluteFill, Img, interpolate, useCurrentFrame } from "remotion";
import { coverOffset } from "./layout.mjs";
import { clamp, IN_OUT, INK } from "./look";
import { BIG_FADE, BIG_LEAD } from "./schedule.mjs";
import { CLOSE_FRAMES, OPEN_FRAMES, SNAP_FRAMES, type Timeline } from "./timeline";

// The opening window opens up during the first pause after two seconds, so the
// move lands in silence. The end window closes as the last word finishes.

type Box = { x: number; y: number; w: number; h: number; r: number; fx: number; fy: number };
const WINDOW = { x: 80, y: 850, w: 920, h: 930, r: 56, k: 0.93, fx: 460, fy: 400 };
const END_WINDOW = { x: 270, y: 340, w: 540, h: 540, r: 270, k: 0.7, fx: 270, fy: 242 };
const DIM = 0.72;
const mixBox = (a: Box, b: Box, p: number): Box => ({
  x: a.x + (b.x - a.x) * p,
  y: a.y + (b.y - a.y) * p,
  w: a.w + (b.w - a.w) * p,
  h: a.h + (b.h - a.h) * p,
  r: a.r + (b.r - a.r) * p,
  fx: a.fx + (b.fx - a.fx) * p,
  fy: a.fy + (b.fy - a.fy) * p,
});

type Props = {
  t: Timeline;
  /** Centre of the face, as a share of the frame. */
  face: { x: number; y: number };
  video: string;
  lastFrame: string;
};

export const Speaker = ({ t, face, video, lastFrame }: Props) => {
  const frame = useCurrentFrame();
  const { fps, openAt, closeAt, shots } = t;
  const FULL: Box = { x: 0, y: 0, w: 1080, h: 1920, r: 0, fx: 1080 * face.x, fy: 1920 * face.y };
  const open = interpolate(frame, [openAt, openAt + OPEN_FRAMES], [0, 1], { ...clamp, easing: IN_OUT });
  // Without an end card the frame never closes (`closeAt` is Infinity, which interpolate refuses).
  const close = frame < closeAt ? 0 : interpolate(frame, [closeAt, closeAt + CLOSE_FRAMES], [0, 1], { ...clamp, easing: IN_OUT });

  const i = shots.reduce((found, s, n) => (frame >= s.at ? n : found), -1);
  const shot = shots[i];
  const before = i > 0 ? shots[i - 1].zoom : 1;
  const snap = shot ? interpolate(frame, [shot.at, shot.at + SNAP_FRAMES], [0, 1], { ...clamp, easing: IN_OUT }) : 1;
  // A slow push on top of every shot keeps a locked-off camera alive.
  const push = shot ? Math.min((frame - shot.at) * 0.00035, 0.04) : 0;
  const zoom = shot ? before + (shot.zoom - before) * snap + push : 1;

  // The darkest of them all, so two lines close together do not flash the picture between them.
  const dim = t.big.reduce((most, b) => {
    const up = interpolate(frame, [b.start * fps - BIG_LEAD, b.start * fps + 3], [0, DIM], clamp);
    const down = interpolate(frame, [b.until * fps, b.until * fps + BIG_FADE], [DIM, 0], clamp);
    return Math.max(most, Math.min(up, down));
  }, 0);

  const box = close > 0 ? mixBox(FULL, END_WINDOW, close) : mixBox(WINDOW, FULL, open);
  const k =
    close > 0
      ? zoom + (END_WINDOW.k - zoom) * close
      : WINDOW.k + frame * 0.0004 * (1 - open) + (zoom - WINDOW.k) * open;
  const blur = shot && frame < shot.at + SNAP_FRAMES ? Math.sin(snap * Math.PI) * 0.16 : 0;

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
          translate: `${coverOffset(box.w, 1080 * k, box.fx, face.x)}px ${coverOffset(box.h, 1920 * k, box.fy, face.y)}px`, scale: `${k}`,
        }}
      >
        {frame < closeAt ? (
          <Video
            src={video}
            muted
            style={{ width: 1080, height: 1920 }}
            effects={[
              zoomBlur({ amount: blur, center: [face.x, face.y] }),
              vignette({ amount: 0.45 * open, radius: 0.72, feather: 0.5, color: INK }),
            ]}
          />
        ) : (
          <Img src={lastFrame} style={{ width: 1080, height: 1920 }} />
        )}
      </div>
      <AbsoluteFill style={{ background: INK, opacity: dim }} />
    </div>
  );
};
