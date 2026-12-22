import { Interactive, type InteractivitySchema } from "remotion";
import { GradedCamera } from "../episode/Footage";
import { PromoCaptions } from "./PromoCaptions";

// The camera clip for the vertical promo: the episode's graded picture seen
// through a 9:16 window, with the promo's word-by-word captions. Every cut in
// Promo.tsx shows a part of this one source, like the episode's cuts do, so
// the grade and the captions follow the camera clip's own clock.
//
// The 16:9 picture is drawn as tall as the promo (1920) and centred, which
// puts the driver's face in the middle of the window. `zoom` pushes in from
// the TOP edge: the face moves down and grows, away from the title above it,
// and the cut-off part is the lap and the steering wheel. From the 4K original
// the window is 1215 pixels wide, so up to about 1.12 there is no upscaling;
// 1.35 upscales by a fifth.
//
// The captions hold only the words the promo uses. Times are milliseconds of
// the camera clip, taken from Whisper's word times (edit/words.json), with the
// spelling of the corrected captions (src/episode/Captions.tsx).
const PromoSourceInner: React.FC<{ readonly zoom: number }> = ({ zoom }) => {
  return (
    <>
      <div
        style={{
          position: "absolute",
          top: 0,
          left: -1167,
          width: 3414,
          height: 1920,
          transformOrigin: "50% 0%",
          scale: zoom,
        }}
      >
        <GradedCamera />
      </div>
      <PromoCaptions
        name="Captions"
        highlightColor="#ffd21f"
        style={{
          position: "absolute",
          left: 110,
          top: 1270,
          width: 860,
          fontFamily: "Lalezar",
          fontSize: 104,
          lineHeight: 1.25,
          color: "#ffffff",
        }}
        captions={[
          {
            text: "تعال",
            startMs: 55960,
            endMs: 56140,
            timestampMs: 55960,
            confidence: null,
          },
          {
            text: " انا",
            startMs: 56140,
            endMs: 56380,
            timestampMs: 56140,
            confidence: null,
          },
          {
            text: " هعمله",
            startMs: 56380,
            endMs: 56800,
            timestampMs: 56380,
            confidence: null,
          },
          {
            text: " لك",
            startMs: 56800,
            endMs: 56980,
            timestampMs: 56800,
            confidence: null,
            pageBreakAfter: true,
          },
          {
            text: " بألفين",
            startMs: 56980,
            endMs: 57420,
            timestampMs: 56980,
            confidence: null,
          },
          {
            text: " جنيه.",
            startMs: 57420,
            endMs: 57960,
            timestampMs: 57420,
            confidence: null,
            pageBreakAfter: true,
          },
          {
            text: " وحاطط",
            startMs: 58740,
            endMs: 59480,
            timestampMs: 58740,
            confidence: null,
          },
          {
            text: " هاشتاج",
            startMs: 59480,
            endMs: 59940,
            timestampMs: 59480,
            confidence: null,
            pageBreakAfter: true,
          },
          {
            text: " كده",
            startMs: 59940,
            endMs: 60140,
            timestampMs: 59940,
            confidence: null,
          },
          {
            text: " جميل",
            startMs: 60140,
            endMs: 60480,
            timestampMs: 60140,
            confidence: null,
          },
          {
            text: " تحت.",
            startMs: 60480,
            endMs: 61000,
            timestampMs: 60480,
            confidence: null,
            pageBreakAfter: true,
          },
          {
            text: " وداعا",
            startMs: 61500,
            endMs: 62280,
            timestampMs: 61500,
            confidence: null,
          },
          {
            text: " لاستغلال",
            startMs: 62280,
            endMs: 62900,
            timestampMs: 62280,
            confidence: null,
          },
          {
            text: " المبرمجين.",
            startMs: 62900,
            endMs: 63800,
            timestampMs: 62900,
            confidence: null,
            pageBreakAfter: true,
          },
          {
            text: " كله",
            startMs: 175660,
            endMs: 175820,
            timestampMs: 175660,
            confidence: null,
          },
          {
            text: " تمام",
            startMs: 175820,
            endMs: 176040,
            timestampMs: 175820,
            confidence: null,
          },
          {
            text: " التمام.",
            startMs: 176040,
            endMs: 176600,
            timestampMs: 176040,
            confidence: null,
            pageBreakAfter: true,
          },
          {
            text: " لا.",
            startMs: 177260,
            endMs: 177560,
            timestampMs: 177260,
            confidence: null,
            pageBreakAfter: true,
          },
          {
            text: " كله",
            startMs: 177780,
            endMs: 177980,
            timestampMs: 177780,
            confidence: null,
          },
          {
            text: " مش",
            startMs: 177980,
            endMs: 178120,
            timestampMs: 177980,
            confidence: null,
          },
          {
            text: " تمام",
            startMs: 178120,
            endMs: 178340,
            timestampMs: 178120,
            confidence: null,
          },
          {
            text: " التمام.",
            startMs: 178340,
            endMs: 178820,
            timestampMs: 178340,
            confidence: null,
            pageBreakAfter: true,
          },
          {
            text: " جميل",
            startMs: 229740,
            endMs: 230020,
            timestampMs: 229740,
            confidence: null,
          },
          {
            text: " طيب،",
            startMs: 230020,
            endMs: 230340,
            timestampMs: 230020,
            confidence: null,
          },
          {
            text: " دفع.",
            startMs: 230340,
            endMs: 230880,
            timestampMs: 230340,
            confidence: null,
            pageBreakAfter: true,
          },
          {
            text: " البنك",
            startMs: 231500,
            endMs: 231760,
            timestampMs: 231500,
            confidence: null,
          },
          {
            text: " خصم",
            startMs: 231760,
            endMs: 232100,
            timestampMs: 231760,
            confidence: null,
          },
          {
            text: " الفلوس.",
            startMs: 232100,
            endMs: 232680,
            timestampMs: 232100,
            confidence: null,
            pageBreakAfter: true,
          },
          {
            text: " السيرفر",
            startMs: 233380,
            endMs: 233760,
            timestampMs: 233380,
            confidence: null,
          },
          {
            text: " وقع.",
            startMs: 233760,
            endMs: 234180,
            timestampMs: 233760,
            confidence: null,
            pageBreakAfter: true,
          },
          {
            text: " ماذا",
            startMs: 237160,
            endMs: 237480,
            timestampMs: 237160,
            confidence: null,
          },
          {
            text: " بعد؟",
            startMs: 237480,
            endMs: 237840,
            timestampMs: 237480,
            confidence: null,
            pageBreakAfter: true,
          },
          {
            text: " هتعمل",
            startMs: 238360,
            endMs: 238720,
            timestampMs: 238360,
            confidence: null,
          },
          {
            text: " ايه؟",
            startMs: 238720,
            endMs: 239260,
            timestampMs: 238720,
            confidence: null,
            pageBreakAfter: true,
          },
          {
            text: " ها؟",
            startMs: 239440,
            endMs: 239820,
            timestampMs: 239440,
            confidence: null,
            pageBreakAfter: true,
          },
          {
            text: " هتعمل",
            startMs: 240000,
            endMs: 240320,
            timestampMs: 240000,
            confidence: null,
          },
          {
            text: " ايه",
            startMs: 240320,
            endMs: 240480,
            timestampMs: 240320,
            confidence: null,
          },
          {
            text: " يا",
            startMs: 240480,
            endMs: 240640,
            timestampMs: 240480,
            confidence: null,
          },
          {
            text: " وحش؟",
            startMs: 240640,
            endMs: 241020,
            timestampMs: 240640,
            confidence: null,
            pageBreakAfter: true,
          },
        ]}
      />
    </>
  );
};

const promoSourceSchema = {
  zoom: {
    type: "number",
    min: 1,
    max: 1.5,
    step: 0.01,
    default: 1,
    description: "Camera zoom",
    hiddenFromList: false,
  },
} as const satisfies InteractivitySchema;

export const PromoSource = Interactive.create({
  Component: PromoSourceInner,
  layout: "absolute-fill",
  schema: promoSourceSchema,
});
