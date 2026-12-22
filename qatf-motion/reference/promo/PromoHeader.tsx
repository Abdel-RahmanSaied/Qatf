import { loadFont as loadPlexArabic } from "@remotion/google-fonts/IBMPlexSansArabic";
import { loadFont as loadLalezar } from "@remotion/google-fonts/Lalezar";
import {
  Easing,
  Interactive,
  interpolate,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";

loadLalezar("normal", { weights: ["400"], subsets: ["arabic", "latin"] });
loadPlexArabic("normal", { weights: ["700"], subsets: ["arabic", "latin"] });

// What stays at the top of the promo while the cuts play: the show's name,
// the hook of the published thumbnail («تطبيق بـ٢٠٠٠ جنيه؟», same colours,
// same brush stroke), and a red pill that says the full episode is on
// YouTube. That last line is the point of the promo, so it is on screen from
// the first second, not only on the end card.
//
// It all sits above y = 520. Below that is the driver's face (see
// PromoSource.tsx), and the platforms' own buttons and captions cover the
// bottom of the frame.
//
// Entrance: the hook lands first, the brush draws under it from right to left,
// then the pill rises. Exit: everything fades as the end card arrives.
const PromoHeaderInner: React.FC = () => {
  const frame = useCurrentFrame();
  const { fps, durationInFrames } = useVideoConfig();

  return (
    <>
      <Interactive.Div
        name="Top shade"
        style={{
          position: "absolute",
          left: 0,
          top: 0,
          width: 1080,
          height: 760,
          background:
            "linear-gradient(to bottom, rgba(8, 10, 14, 0.85) 0%, rgba(8, 10, 14, 0.6) 45%, rgba(8, 10, 14, 0) 100%)",
          opacity: interpolate(
            frame,
            [durationInFrames - 10, durationInFrames],
            [1, 0],
            { extrapolateLeft: "clamp", extrapolateRight: "clamp" },
          ),
        }}
      />
      <Interactive.Div
        name="Title block"
        dir="rtl"
        lang="ar"
        style={{
          position: "absolute",
          left: 80,
          top: 112,
          width: 920,
          display: "flex",
          flexDirection: "column",
          alignItems: "center",
          opacity: interpolate(
            frame,
            [durationInFrames - 10, durationInFrames],
            [1, 0],
            { extrapolateLeft: "clamp", extrapolateRight: "clamp" },
          ),
        }}
      >
        <Interactive.Div
          name="Show name"
          style={{
            display: "flex",
            alignItems: "center",
            gap: 14,
            fontFamily: "IBM Plex Sans Arabic",
            fontWeight: 700,
            fontSize: 42,
            lineHeight: 1.4,
            color: "#ffffff",
            opacity: interpolate(frame, [0, 0.3 * fps], [0, 1], {
              extrapolateLeft: "clamp",
              extrapolateRight: "clamp",
            }),
            translate: interpolate(
              frame,
              [0, 0.4 * fps],
              ["0px -16px", "0px 0px"],
              {
                extrapolateLeft: "clamp",
                extrapolateRight: "clamp",
                easing: Easing.bezier(0.16, 1, 0.3, 1),
              },
            ),
          }}
        >
          <span dir="ltr" style={{ color: "#ff8a1f" }}>
            {"</>"}
          </span>
          {/* "#1" in its own left-to-right run: after Arabic letters the 1
              counts as an Arabic number and the line draws it as "1#". */}
          <span>
            السوفتوير فين؟ <span dir="ltr">#1</span>
          </span>
        </Interactive.Div>
        <Interactive.Div
          name="Hook"
          style={{
            fontFamily: "Lalezar",
            fontSize: 128,
            lineHeight: 1.2,
            color: "#ffffff",
            whiteSpace: "nowrap",
            filter:
              "drop-shadow(0px 5px 0px rgba(0, 0, 0, 0.5)) drop-shadow(0px 10px 28px rgba(0, 0, 0, 0.5))",
            opacity: interpolate(frame, [0.05 * fps, 0.25 * fps], [0, 1], {
              extrapolateLeft: "clamp",
              extrapolateRight: "clamp",
            }),
            scale: interpolate(frame, [0.05 * fps, 0.45 * fps], [1.35, 1], {
              extrapolateLeft: "clamp",
              extrapolateRight: "clamp",
              easing: Easing.bezier(0.34, 1.56, 0.64, 1),
              output: "perceptual-scale",
            }),
          }}
        >
          تطبيق <span style={{ color: "#ffd21f" }}>بـ٢٠٠٠ جنيه؟</span>
        </Interactive.Div>
        {/* A centred box as wide as the stroke. Right to left, the start of
            its row is the right edge, so the stroke is revealed from the
            right as the inner box widens. */}
        <div
          style={{
            width: 760,
            height: 40,
            marginTop: -22,
            display: "flex",
            justifyContent: "flex-start",
          }}
        >
          <Interactive.Div
            name="Brush stroke"
            style={{
              height: 40,
              overflow: "hidden",
              width: interpolate(frame, [0.35 * fps, 0.75 * fps], [0, 760], {
                extrapolateLeft: "clamp",
                extrapolateRight: "clamp",
                easing: Easing.bezier(0.65, 0, 0.35, 1),
              }),
            }}
          >
            <svg
              width="760"
              height="40"
              viewBox="0 0 760 40"
              style={{ display: "block" }}
            >
              <path
                d="M 754 7 C 590 0, 360 5, 10 23 C 3 27, 5 36, 14 36 C 330 29, 560 29, 750 34 C 761 29, 762 13, 754 7 Z"
                fill="#ff4a1c"
              />
              <path
                d="M 700 31 C 520 30, 300 32, 90 36 C 300 35, 520 35, 700 34 Z"
                fill="#ff4a1c"
                opacity={0.7}
              />
            </svg>
          </Interactive.Div>
        </div>
        <Interactive.Div
          name="YouTube pill"
          style={{
            marginTop: 24,
            display: "flex",
            alignItems: "center",
            gap: 16,
            padding: "8px 30px 12px",
            borderRadius: 999,
            backgroundColor: "#ff0033",
            color: "#ffffff",
            fontFamily: "IBM Plex Sans Arabic",
            fontWeight: 700,
            fontSize: 38,
            lineHeight: 1.4,
            boxShadow: "0px 10px 30px rgba(0, 0, 0, 0.35)",
            opacity: interpolate(frame, [0.55 * fps, 0.8 * fps], [0, 1], {
              extrapolateLeft: "clamp",
              extrapolateRight: "clamp",
            }),
            translate: interpolate(
              frame,
              [0.55 * fps, 0.95 * fps],
              ["0px 24px", "0px 0px"],
              {
                extrapolateLeft: "clamp",
                extrapolateRight: "clamp",
                easing: Easing.bezier(0.16, 1, 0.3, 1),
              },
            ),
          }}
        >
          <svg width="24" height="28" viewBox="0 0 24 28">
            <path d="M 0 0 L 24 14 L 0 28 Z" fill="#ffffff" />
          </svg>
          الحلقة كاملة على يوتيوب
        </Interactive.Div>
      </Interactive.Div>
    </>
  );
};

export const PromoHeader = Interactive.create({
  Component: PromoHeaderInner,
  layout: "absolute-fill",
});
