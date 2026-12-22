import { loadFont as loadPlexArabic } from "@remotion/google-fonts/IBMPlexSansArabic";
import { loadFont as loadLalezar } from "@remotion/google-fonts/Lalezar";
import {
  Easing,
  Img,
  Interactive,
  interpolate,
  staticFile,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";

loadLalezar("normal", { weights: ["400"], subsets: ["arabic", "latin"] });
loadPlexArabic("normal", { weights: ["700"], subsets: ["arabic", "latin"] });

// The promo's last five seconds: where to go. The published thumbnail as a
// video card with a play button, so it is the same picture people will see on
// YouTube, the call to action above it, the episode's title as published, and
// what to search for.
//
// public/promo/thumbnail.png is a copy of the thumbnail in final/. Replace it
// if the thumbnail on YouTube changes. To name the channel instead of the
// show in the last line, change its text here or in Studio.
//
// Also a composition of its own (PromoEndCard), for working on it alone.
const PromoEndCardInner: React.FC = () => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();

  return (
    <>
      <Img
        name="Backdrop"
        src={staticFile("promo/thumbnail.png")}
        style={{
          position: "absolute",
          left: -80,
          top: -80,
          width: 1240,
          height: 2080,
          objectFit: "cover",
          filter: "blur(40px) brightness(0.4) saturate(1.2)",
        }}
      />
      <Interactive.Div
        name="Content"
        dir="rtl"
        lang="ar"
        style={{
          position: "absolute",
          left: 80,
          top: 270,
          width: 920,
          display: "flex",
          flexDirection: "column",
          alignItems: "center",
          gap: 44,
        }}
      >
        <Interactive.Div
          name="Call to action"
          style={{
            fontFamily: "Lalezar",
            fontSize: 124,
            lineHeight: 1.15,
            color: "#ffffff",
            textAlign: "center",
            filter:
              "drop-shadow(0px 5px 0px rgba(0, 0, 0, 0.5)) drop-shadow(0px 10px 28px rgba(0, 0, 0, 0.5))",
            opacity: interpolate(frame, [0.1 * fps, 0.4 * fps], [0, 1], {
              extrapolateLeft: "clamp",
              extrapolateRight: "clamp",
            }),
            translate: interpolate(
              frame,
              [0.1 * fps, 0.6 * fps],
              ["0px 40px", "0px 0px"],
              {
                extrapolateLeft: "clamp",
                extrapolateRight: "clamp",
                easing: Easing.bezier(0.16, 1, 0.3, 1),
              },
            ),
          }}
        >
          شوف الحلقة كاملة
          <br />
          <span style={{ color: "#ffd21f" }}>على يوتيوب</span>
        </Interactive.Div>
        {/* The play button sits on the card's bottom edge, not in its
            middle, where it would cover the thumbnail's own hook. */}
        <Interactive.Div
          name="Video card"
          style={{
            position: "relative",
            width: 920,
            height: 518,
            marginBottom: 40,
            opacity: interpolate(frame, [0.25 * fps, 0.55 * fps], [0, 1], {
              extrapolateLeft: "clamp",
              extrapolateRight: "clamp",
            }),
            scale: interpolate(frame, [0.25 * fps, 0.9 * fps], [0.86, 1], {
              extrapolateLeft: "clamp",
              extrapolateRight: "clamp",
              easing: Easing.bezier(0.34, 1.56, 0.64, 1),
              output: "perceptual-scale",
            }),
            translate: interpolate(
              frame,
              [0.25 * fps, 0.9 * fps],
              ["0px 80px", "0px 0px"],
              {
                extrapolateLeft: "clamp",
                extrapolateRight: "clamp",
                easing: Easing.bezier(0.16, 1, 0.3, 1),
              },
            ),
          }}
        >
          <div
            style={{
              position: "absolute",
              inset: 0,
              borderRadius: 32,
              overflow: "hidden",
              boxShadow: "0px 30px 80px rgba(0, 0, 0, 0.6)",
            }}
          >
            <Img
              name="Thumbnail"
              src={staticFile("promo/thumbnail.png")}
              style={{ width: "100%", height: "100%", objectFit: "cover" }}
            />
            <Interactive.Div
              name="Duration"
              style={{
                position: "absolute",
                right: 18,
                bottom: 16,
                padding: "2px 12px 4px",
                borderRadius: 8,
                backgroundColor: "rgba(0, 0, 0, 0.8)",
                color: "#ffffff",
                fontFamily: "IBM Plex Sans Arabic",
                fontWeight: 700,
                fontSize: 32,
                lineHeight: 1.3,
              }}
            >
              9:03
            </Interactive.Div>
          </div>
          <div
            style={{
              position: "absolute",
              left: "50%",
              top: "100%",
              translate: "-50% -50%",
            }}
          >
            <Interactive.Div
              name="Play button"
              style={{
                width: 168,
                height: 118,
                borderRadius: 36,
                backgroundColor: "#ff0033",
                display: "flex",
                alignItems: "center",
                justifyContent: "center",
                boxShadow: "0px 12px 34px rgba(0, 0, 0, 0.45)",
                scale: interpolate(
                  frame,
                  [
                    1.1 * fps,
                    1.3 * fps,
                    1.55 * fps,
                    2.7 * fps,
                    2.9 * fps,
                    3.15 * fps,
                  ],
                  [1, 1.14, 1, 1, 1.14, 1],
                  {
                    extrapolateLeft: "clamp",
                    extrapolateRight: "clamp",
                    easing: Easing.bezier(0.45, 0, 0.55, 1),
                    output: "perceptual-scale",
                  },
                ),
              }}
            >
              <svg
                width="52"
                height="60"
                viewBox="0 0 52 60"
                style={{ marginLeft: 8 }}
              >
                <path d="M 0 0 L 52 30 L 0 60 Z" fill="#ffffff" />
              </svg>
            </Interactive.Div>
          </div>
        </Interactive.Div>
        <Interactive.Div
          name="Episode title"
          style={{
            fontFamily: "IBM Plex Sans Arabic",
            fontWeight: 700,
            fontSize: 46,
            lineHeight: 1.45,
            color: "#f5f1e8",
            textAlign: "center",
            textWrap: "balance",
            opacity: interpolate(frame, [0.6 * fps, 0.95 * fps], [0, 1], {
              extrapolateLeft: "clamp",
              extrapolateRight: "clamp",
            }),
          }}
        >
          حمادة همبكة ونهاية عصر المبرمجين | السوفتوير فين؟{" "}
          <span dir="ltr">#1</span>
        </Interactive.Div>
        <Interactive.Div
          name="Search hint"
          style={{
            display: "flex",
            alignItems: "center",
            gap: 16,
            padding: "10px 32px 14px",
            borderRadius: 999,
            backgroundColor: "rgba(255, 255, 255, 0.12)",
            border: "2px solid rgba(255, 255, 255, 0.35)",
            color: "#ffffff",
            fontFamily: "IBM Plex Sans Arabic",
            fontWeight: 700,
            fontSize: 38,
            lineHeight: 1.4,
            opacity: interpolate(frame, [0.85 * fps, 1.2 * fps], [0, 1], {
              extrapolateLeft: "clamp",
              extrapolateRight: "clamp",
            }),
            translate: interpolate(
              frame,
              [0.85 * fps, 1.3 * fps],
              ["0px 24px", "0px 0px"],
              {
                extrapolateLeft: "clamp",
                extrapolateRight: "clamp",
                easing: Easing.bezier(0.16, 1, 0.3, 1),
              },
            ),
          }}
        >
          <svg width="34" height="34" viewBox="0 0 34 34">
            <circle
              cx="14"
              cy="14"
              r="10.5"
              fill="none"
              stroke="#ffffff"
              strokeWidth="4"
            />
            <path
              d="M 22 22 L 31 31"
              stroke="#ffffff"
              strokeWidth="4.5"
              strokeLinecap="round"
            />
          </svg>
          ابحث على يوتيوب: السوفتوير فين؟
        </Interactive.Div>
      </Interactive.Div>
    </>
  );
};

export const PromoEndCard = Interactive.create({
  Component: PromoEndCardInner,
  layout: "absolute-fill",
});
