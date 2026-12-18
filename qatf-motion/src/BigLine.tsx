import { interpolate, useCurrentFrame } from "remotion";
import { clamp, fontFamily, OUT, SAFFRON, WHITE, widthOf } from "./look";
import type { Manifest } from "./manifest.mjs";
import { BIG_ENTRANCE, BIG_FADE } from "./schedule.mjs";
import { bigAt, type Timeline } from "./timeline";

const WIDTH = 820, MAX_SIZE = 320, LEADING = 1.3;

/** One line of speech, set as large as the frame allows, arriving word by word. */
export const BigLine = ({ m, t }: { m: Manifest; t: Timeline }) => {
  const frame = useCurrentFrame();
  const { fps } = t;
  const line = bigAt(t, frame, 2, BIG_FADE);
  if (!line) return null;
  const out = interpolate(frame, [line.until * fps, line.until * fps + BIG_FADE], [1, 0], clamp);
  const rows = line.rows.map((indexes) => {
    const list = indexes.map((i) => m.words[i]);
    const size = Math.min(MAX_SIZE, (WIDTH / widthOf(list.map((w) => w.text).join(" "), 100, 800)) * 100);
    return { list, size };
  });
  return (
    <div
      dir={m.direction}
      lang={m.direction === "rtl" ? "ar" : undefined}
      style={{
        position: "absolute", inset: 0, display: "flex", flexDirection: "column", alignItems: "center",
        justifyContent: "center", fontFamily, fontWeight: 800, opacity: out,
      }}
    >
      {rows.map(({ list, size }, r) => (
        <div key={r} style={{ display: "flex", gap: size * 0.24, fontSize: size, lineHeight: LEADING, whiteSpace: "nowrap" }}>
          {list.map((w, n) => {
            const at = w.start * fps - 1;
            return (
              <span
                key={n}
                style={{
                  color: r === rows.length - 1 ? SAFFRON : WHITE,
                  opacity: interpolate(frame, [at, at + 3], [0, 1], clamp),
                  scale: `${interpolate(frame, [at, at + BIG_ENTRANCE], [1.35, 1], { ...clamp, easing: OUT })}`,
                }}
              >
                {w.text}
              </span>
            );
          })}
        </div>
      ))}
    </div>
  );
};
