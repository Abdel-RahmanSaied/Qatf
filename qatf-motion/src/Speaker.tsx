import { directedZoom } from "./director.mjs";
import type { Manifest } from "./manifest.mjs";
import { Video } from "@remotion/media";
import { vignette } from "@remotion/effects/vignette";
import { zoomBlur } from "@remotion/effects/zoom-blur";
import { AbsoluteFill, Img, interpolate, useCurrentFrame } from "remotion";
import { looks, type Template } from "./ClipArt";
import { coverOffset } from "./layout.mjs";
import { clamp, IN_OUT, INK, OUT } from "./look";
import { CLOSE_FRAMES, dimAt, OPEN_FRAMES, SNAP_FRAMES, type Timeline } from "./timeline";

// The opening window opens up during the first pause after two seconds, so the
// move lands in silence. The end window closes as the last word finishes.

type Box = { x: number; y: number; w: number; h: number; r: number; fx: number; fy: number };
const WINDOW = { x: 80, y: 850, w: 920, h: 930, r: 56, k: 0.93, fx: 460, fy: 400 };
const END_WINDOW = { x: 270, y: 340, w: 540, h: 540, r: 270, k: 0.7, fx: 270, fy: 242 };
const WINDOWS = {
  saffron: { intro: WINDOW, end: END_WINDOW },
  pulse: {
    intro: { x: 0, y: 786, w: 1080, h: 1134, r: 0, k: 1.08, fx: 540, fy: 510 },
    end: { x: 180, y: 248, w: 720, h: 630, r: 32, k: 0.83, fx: 360, fy: 307 },
  },
  cinema: {
    intro: { x: 0, y: 760, w: 1080, h: 1020, r: 0, k: 1, fx: 540, fy: 419 },
    end: { x: 0, y: 172, w: 1080, h: 650, r: 0, k: 1.02, fx: 540, fy: 310 },
  },
};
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
  zoomMode?: Manifest["zoom"];
  template: Template;
  /** Centre of the face, as a share of the frame. */
  face: { x: number; y: number };
  video: string;
  lastFrame: string;
};

export const Speaker = ({ t, template, zoomMode, face, video, lastFrame }: Props) => {
  const frame = useCurrentFrame();
  const { intro, end } = WINDOWS[template];
  const pulse = template === "pulse";
  const cinema = template === "cinema";
  const look = looks[template];
  const { openAt, closeAt, shots } = t;
  const FULL: Box = { x: 0, y: 0, w: 1080, h: 1920, r: 0, fx: 1080 * face.x, fy: 1920 * face.y };
  const open = interpolate(frame, [openAt, openAt + OPEN_FRAMES], [0, 1], { ...clamp, easing: pulse ? OUT : IN_OUT });
  // Without an end card the frame never closes (`closeAt` is Infinity, which interpolate refuses).
  const close = frame < closeAt ? 0 : interpolate(frame, [closeAt, closeAt + CLOSE_FRAMES], [0, 1], { ...clamp, easing: IN_OUT });

  const i = shots.reduce((found, s, n) => (frame >= s.at ? n : found), -1);
  const shot = shots[i];
  const before = i > 0 ? shots[i - 1].zoom : 1;
  const snap = shot ? interpolate(frame, [shot.at, shot.at + SNAP_FRAMES], [0, 1], { ...clamp, easing: IN_OUT }) : 1;
  // A slow push on top of every shot keeps a locked-off camera alive.
  const push = shot ? Math.min((frame - shot.at) * 0.00035, 0.04) : 0;
  const punch = Math.sin(snap * Math.PI);
  const baseZoom = cinema
    ? 1 + 0.09 * (1 - Math.cos(frame / t.fps * 0.48))
    : (shot ? before + (shot.zoom - before) * snap + push : 1) + (pulse ? 0.065 * punch : 0);

  const zoom = zoomMode ? directedZoom(frame / t.fps, t.big, zoomMode, baseZoom) : baseZoom;
  const dim = DIM * dimAt(t, frame);

  const box = close > 0 ? mixBox(FULL, end, close) : mixBox(intro, FULL, open);
  const k =
    close > 0
      ? zoom + (end.k - zoom) * close
      : intro.k + frame * 0.0004 * (1 - open) + (zoom - intro.k) * open;
  const blur = zoomMode !== "off" && !cinema && shot && frame < shot.at + SNAP_FRAMES ? punch * 0.16 : 0;
  const slant = pulse ? (1 - open) * 108 : 0;
  const edge = 1 - open + close;

  return (
    <div
      style={{
        position: "absolute", left: box.x, top: box.y, width: box.w, height: box.h,
        borderRadius: box.r, overflow: "hidden", background: look.dark,
        clipPath: slant ? `polygon(0 ${slant}px, 100% 0, 100% 100%, 0 100%)` : undefined,
        boxShadow: pulse && close > 0 ? `${16 * close}px ${16 * close}px ${look.accent}` : undefined,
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
      {cinema && (
        <AbsoluteFill style={{
          background: "linear-gradient(150deg, #ffaf5a24, transparent 45%, #003a4c3d)",
          borderBlock: `3px solid rgba(242,196,124,${edge})`,
        }} />
      )}
      {slant > 0 && (
        <div style={{ position: "absolute", inset: 0, background: look.accent,
          clipPath: `polygon(0 0,100% 0,100% ${edge * 16}px,0 ${slant + edge * 16}px)` }} />
      )}
      <AbsoluteFill style={{ background: look.dark, opacity: dim }} />
    </div>
  );
};
