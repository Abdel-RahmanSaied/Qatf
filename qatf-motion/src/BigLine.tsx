import { interpolate, useCurrentFrame } from "remotion";
import { looks, Rule } from "./ClipArt";
import { clamp, fontFamily, OUT, widthOf } from "./look";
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
  const pulse = m.template === "pulse";
  const cinema = m.template === "cinema";
  const look = looks[m.template];
  const enter = interpolate(frame, [line.start * fps - 1, line.start * fps + fps * 0.42], [0, 1], { ...clamp, easing: OUT });
  const out = interpolate(frame, [line.until * fps, line.until * fps + BIG_FADE], [1, 0], clamp);
  const rows = line.rows.map((indexes) => {
    const list = indexes.map((i) => m.words[i]);
    const measured = m.template === "saffron"
      ? widthOf(list.map((w) => w.text).join(" "), 100, 800, m.brand_font)
      : list.reduce((sum, word) => sum + widthOf(word.text, 100, 800, m.brand_font), 24 * (list.length - 1));
    const size = Math.min(cinema ? 230 : MAX_SIZE, (WIDTH / measured) * 100);
    return { list, size };
  });
  return (
    <div
      dir={m.direction}
      lang={m.direction === "rtl" ? "ar" : undefined}
      style={{
        position: "absolute", inset: 0, display: "flex", flexDirection: "column", alignItems: "center",
        justifyContent: "center", fontFamily: m.brand_font ?? fontFamily, fontWeight: 800, opacity: out,
        rotate: pulse ? "-4deg" : undefined,
        translate: cinema ? `0px ${(1 - enter) * 46}px` : undefined,
      }}
    >
      {cinema && <Rule top={960 - rows.reduce((sum, row) => sum + row.size * LEADING, 0) / 2 - 76} amount={enter} />}
      {rows.map(({ list, size }, r) => (
        <div key={r} style={{ display: "flex", gap: size * 0.24, fontSize: size, lineHeight: LEADING, whiteSpace: "nowrap" }}>
          {list.map((w, n) => {
            const at = w.start * fps - 1;
            const rise = interpolate(frame, [at, at + BIG_ENTRANCE], [0, 1], { ...clamp, easing: OUT });
            const accent = r === rows.length - 1;
            return (
              <span
                key={n}
                style={{
                  color: accent ? m.brand_color ?? look.accent : look.text,
                  textShadow: pulse ? `-7px 9px ${look.paper}` : undefined,
                  translate: pulse ? `${(r % 2 ? -1 : 1) * 155 * (1 - rise)}px 0px` : undefined,
                  opacity: interpolate(frame, [at, at + 3], [0, 1], clamp),
                  scale: cinema ? 0.96 + 0.04 * rise : pulse ? 0.8 + 0.2 * rise : 1.35 - 0.35 * rise,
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
