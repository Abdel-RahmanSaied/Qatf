import { bidiRuns } from "../layout.mjs";
import { YELLOW } from "./look";

type Props = {
  text: string;
  /** The direction of the line this text is in. */
  direction: "rtl" | "ltr";
  /** The part drawn in yellow: from and to, in characters. */
  accent?: [number, number];
};

/** One line of text, its Latin and numbers kept the right way round. */
export const Runs = ({ text, direction, accent }: Props) =>
  bidiRuns(text, direction, accent).map((run, i) => (
    <span key={i} dir={run.ltr ? "ltr" : undefined}>
      {run.parts.map((part, k) => (
        <span key={k} style={part.accent ? { color: YELLOW } : undefined}>
          {part.text}
        </span>
      ))}
    </span>
  ));
