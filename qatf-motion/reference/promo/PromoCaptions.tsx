import type { Caption } from "@remotion/captions";
import { loadFont as loadLalezar } from "@remotion/google-fonts/Lalezar";
import { useMemo } from "react";
import {
  Easing,
  Interactive,
  interpolate,
  useCurrentFrame,
  useVideoConfig,
  type InteractivitySchema,
} from "remotion";

loadLalezar("normal", { weights: ["400"], subsets: ["arabic", "latin"] });

// Word-by-word captions for the promo, in the published thumbnail's colours:
// white words, the word being spoken in the highlight colour, and a dark edge
// so they read over the car.
//
// Each caption is ONE word, timed in milliseconds of the camera clip, the same
// clock as the episode's captions, so the words stay with the voice through
// any cut. A word with pageBreakAfter ends a page. The words of a page appear
// one by one as they are spoken, and the page stays up until the next one
// starts, or for HOLD_MS after its last word, whichever comes first.
//
// The words are drawn from the data, so their colour and pop are computed
// here; the block's position, size and colours are editable in Studio.

const HOLD_MS = 500;

type Page = {
  readonly words: Caption[];
  readonly startMs: number;
  readonly endMs: number;
};

const toPages = (captions: Caption[]): Page[] => {
  const groups: Caption[][] = [[]];
  for (const caption of captions) {
    groups[groups.length - 1].push(caption);
    if (caption.pageBreakAfter) groups.push([]);
  }
  const filled = groups.filter((words) => words.length > 0);
  return filled.map((words, i) => {
    const last = words[words.length - 1];
    const next = filled[i + 1];
    return {
      words,
      startMs: words[0].startMs,
      endMs: Math.min(last.endMs + HOLD_MS, next ? next[0].startMs : Infinity),
    };
  });
};

// Which words stay in the highlight colour after they have been spoken, so
// the punchline is still marked when the rest of its page has gone white.
// `word` is the caption's text as written in PromoSource.tsx, with its
// leading space and any punctuation, such as " جنيه." or " وقع.".
// Returning false for every word keeps only the spoken word highlighted.
const staysHighlighted = (word: string): boolean => {
  // TODO: your call. See the note in the conversation.
  const keywords: string[] = [];
  return keywords.includes(word.trim());
};

const promoCaptionsSchema = {
  ...Interactive.captionsSchema,
  ...Interactive.textSchema,
  highlightColor: {
    type: "color",
    default: "#ffd21f",
    description: "Spoken word colour",
  },
} as const satisfies InteractivitySchema;

type PromoCaptionsProps = {
  readonly captions: Caption[];
  readonly highlightColor: string;
  readonly style?: React.CSSProperties;
};

const PromoCaptionsInner: React.FC<PromoCaptionsProps> = ({
  captions,
  highlightColor,
  style,
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const pages = useMemo(() => toPages(captions), [captions]);
  const nowMs = (frame / fps) * 1000;
  const page = pages.find((p) => nowMs >= p.startMs && nowMs < p.endMs);

  return (
    <div
      dir="rtl"
      lang="ar"
      style={{
        display: "flex",
        flexWrap: "wrap",
        justifyContent: "center",
        alignItems: "center",
        columnGap: 26,
        textAlign: "center",
        filter:
          "drop-shadow(0px 6px 0px rgba(0, 0, 0, 0.55)) drop-shadow(0px 10px 26px rgba(0, 0, 0, 0.45))",
        ...style,
      }}
    >
      {page?.words.map((word, i) => {
        const next = page.words[i + 1];
        const spoken = nowMs >= word.startMs;
        const speaking =
          spoken && nowMs < (next ? next.startMs : word.endMs);
        return (
          <span
            key={word.startMs}
            style={{
              display: "inline-block",
              // Unspoken words keep their place, so the line never reflows.
              opacity: spoken ? 1 : 0,
              color:
                speaking || (spoken && staysHighlighted(word.text))
                  ? highlightColor
                  : undefined,
              WebkitTextStroke: "12px #0d0e11",
              paintOrder: "stroke fill",
              scale: interpolate(nowMs - word.startMs, [0, 160], [0.72, 1], {
                extrapolateLeft: "clamp",
                extrapolateRight: "clamp",
                easing: Easing.bezier(0.34, 1.56, 0.64, 1),
              }),
            }}
          >
            {word.text.trim()}
          </span>
        );
      })}
    </div>
  );
};

export const PromoCaptions = Interactive.create({
  Component: PromoCaptionsInner,
  componentName: "<PromoCaptions>",
  layout: "none",
  schema: promoCaptionsSchema,
});
