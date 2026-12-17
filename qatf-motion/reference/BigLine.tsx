import { interpolate, useCurrentFrame } from "remotion";
import { bigLines, FPS, words } from "./clip";
import { clamp, fontFamily, OUT, SAFFRON, WHITE, widthOf } from "./look";

const WIDTH = 820, MAX_SIZE = 320, LEADING = 1.3;

/** One line of speech, set as large as the frame allows, arriving word by word. */
export const BigLine = () => {
  const frame = useCurrentFrame();
  const line = bigLines.find((b) => frame >= words[b.rows[0][0]].start * FPS - 2 && frame < b.until * FPS + 4);
  if (!line) return null;
  const out = interpolate(frame, [line.until * FPS, line.until * FPS + 4], [1, 0], clamp);
  const rows = line.rows.map(([a, z]) => {
    const list = words.slice(a, z + 1);
    const size = Math.min(MAX_SIZE, (WIDTH / widthOf(list.map((w) => w.text).join(" "), 100, 800)) * 100);
    return { list, size };
  });
  return (
    <div
      dir="rtl"
      lang="ar"
      style={{
        position: "absolute", inset: 0, display: "flex", flexDirection: "column", alignItems: "center",
        justifyContent: "center", fontFamily, fontWeight: 800, opacity: out,
      }}
    >
      {rows.map(({ list, size }, r) => (
        <div key={r} style={{ display: "flex", gap: size * 0.24, fontSize: size, lineHeight: LEADING, whiteSpace: "nowrap" }}>
          {list.map((w) => {
            const at = w.start * FPS - 1;
            return (
              <span
                key={w.start}
                style={{
                  color: r === rows.length - 1 ? SAFFRON : WHITE,
                  opacity: interpolate(frame, [at, at + 3], [0, 1], clamp),
                  scale: interpolate(frame, [at, at + 9], ["1.35", "1"], { ...clamp, easing: OUT }),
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
