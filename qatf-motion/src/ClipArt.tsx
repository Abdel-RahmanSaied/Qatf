import { AbsoluteFill, interpolate, useCurrentFrame } from "remotion";
import { clamp, INK, OUT, SAFFRON, WHITE } from "./look";
import type { Manifest } from "./manifest.mjs";
import type { Timeline } from "./timeline";

export type Template = Manifest["template"];
export const looks = {
  saffron: { paper: SAFFRON, text: INK, accent: SAFFRON, dark: INK },
  pulse: { paper: "#2939E5", text: WHITE, accent: "#E3FF55", dark: "#101330" },
  cinema: { paper: "#0B161B", text: "#FFF5DE", accent: "#F2C47C", dark: "#071115" },
};

/** A split rule, drawn outwards from a single point of light. */
export const Rule = ({ top, amount }: { top: number; amount: number }) => (
  <div style={{ position: "absolute", left: 540, top, color: looks.cinema.accent, opacity: amount }}>
    <div style={{ position: "absolute", width: 18, height: 18, left: -9, top: -9,
      rotate: "45deg", background: "currentColor", boxShadow: "0 0 32px #ffb956ac" }} />
    {[-1, 1].map((side) => (
      <div key={side} style={{ position: "absolute", top: -1, [side < 0 ? "right" : "left"]: 34,
        height: 2, width: 254 * amount, background: `linear-gradient(${side * 90}deg, currentColor, transparent)` }} />
    ))}
  </div>
);

/** Draw the paper only behind a window. The full-frame shot covers it entirely. */
export const ClipArt = ({ template, t }: { template: Template; t: Timeline }) => {
  const frame = useCurrentFrame();
  if (template === "saffron" || (frame > t.openAt + 20 && frame < t.closeAt)) return null;
  const end = frame >= t.closeAt;
  const age = (end ? frame - t.closeAt : frame) / t.fps;
  const draw = interpolate(age, [0, 0.82], [end ? 0 : 0.45, 1], { ...clamp, easing: OUT });
  if (template === "cinema") {
    return (
      <AbsoluteFill style={{ background: `radial-gradient(ellipse at ${12 + age * 7}% 0%, #97552d55, transparent 56%),
        radial-gradient(ellipse at 80% 65%, #25556377, transparent 70%)` }}>
        <Rule top={end ? 915 : 122} amount={draw} />
      </AbsoluteFill>
    );
  }
  return (
    <AbsoluteFill style={{ overflow: "hidden" }}>
      <AbsoluteFill style={{ background: "linear-gradient(150deg,#5261FF,transparent 40%,#121999)" }} />
      <div style={{ position: "absolute", left: -180, top: -260, width: 850, height: 950,
        background: "radial-gradient(#12178D 3px, transparent 4px) 0 0 / 22px 22px",
        maskImage: "radial-gradient(ellipse, black, transparent 66%)", translate: `${age * 28}px 0` }} />
      <svg width="1080" height="1920" viewBox="0 0 1080 1920" style={{ position: "absolute" }}>
        <path fill="#1826C1" d="M0 1220 1080 430V770L0 1600Z" />
        <path fill="#121A9D" d="M0 1510 1080 765V820L0 1620Z" />
        {[0, 1, 2].map((i) => (
          <path key={i} fill={looks.pulse.accent}
            transform={`translate(${80 + i * 50 + (draw - 1) * 100} 80)`} d="M0 64 36 0H66L30 64Z" />
        ))}
      </svg>
    </AbsoluteFill>
  );
};
