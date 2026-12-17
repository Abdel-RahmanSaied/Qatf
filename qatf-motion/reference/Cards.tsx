import { interpolate, useCurrentFrame } from "remotion";
import { title, titleAccent, video } from "./clip";
import { clamp, fontFamily, INK, OUT, SAFFRON, widthOf } from "./look";
import { CLOSE_AT, OPEN_AT } from "./Speaker";

export const Title = () => {
  const frame = useCurrentFrame();
  if (frame > OPEN_AT + 12) return null;
  const size = Math.min(172, ...title.map((l) => (920 / widthOf(l, 100, 800)) * 100));
  return (
    <div
      dir="rtl"
      lang="ar"
      style={{
        position: "absolute", left: 80, width: 920, top: 100, fontFamily, fontWeight: 800, fontSize: size,
        lineHeight: 1.46, color: INK, whiteSpace: "nowrap",
        translate: interpolate(frame, [OPEN_AT - 2, OPEN_AT + 12], ["0px 0px", "0px -900px"], { ...clamp, easing: (t) => t * t * t }),
      }}
    >
      {title.map((line, i) => {
        const w = widthOf(line, size, 800);
        const on = i === titleAccent;
        // Fully readable on the first frame: that frame is the clip's thumbnail.
        const swipe = interpolate(frame, [9, 22], [0, 1], { ...clamp, easing: OUT });
        return (
          <div key={line} style={{ position: "relative", translate: interpolate(frame, [i * 2, 12 + i * 2], [`0px ${18 + i * 10}px`, "0px 0px"], { ...clamp, easing: OUT }) }}>
            {on ? (
              <div style={{ position: "absolute", right: -26, top: "15%", height: "84%", width: (w + 52) * swipe, background: INK, borderRadius: 30 }} />
            ) : null}
            <span style={{ position: "relative", color: on && swipe > 0.45 ? SAFFRON : INK }}>{line}</span>
          </div>
        );
      })}
    </div>
  );
};

export const EndCard = () => {
  const frame = useCurrentFrame() - CLOSE_AT;
  if (frame < 14) return null;
  const size = Math.min(124, (920 / widthOf("ليه ساعات بنسعى", 100, 800)) * 100);
  const rise = (at: number) => ({
    opacity: interpolate(frame, [at, at + 7], [0, 1], clamp),
    translate: interpolate(frame, [at, at + 15], ["0px 60px", "0px 0px"], { ...clamp, easing: OUT }),
  });
  return (
    <div dir="rtl" lang="ar" style={{ position: "absolute", left: 80, width: 920, top: 960, textAlign: "center", fontFamily, color: INK }}>
      <div style={{ fontWeight: 600, fontSize: 52, lineHeight: 1.4, ...rise(14) }}>الفيديو كامل على القناة</div>
      <div style={{ fontWeight: 800, fontSize: size, lineHeight: 1.28, marginTop: 26, textWrap: "balance", ...rise(18) }}>{video.name}</div>
      <div
        dir="ltr"
        style={{
          display: "inline-block", marginTop: 64, padding: "24px 44px", borderRadius: 999, background: INK, color: SAFFRON,
          fontWeight: 600, fontSize: 46, lineHeight: 1.2, ...rise(25),
        }}
      >
        {video.handle}
      </div>
    </div>
  );
};
