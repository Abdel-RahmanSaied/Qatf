import { useState } from "react";
import { formatSeconds, parseSeconds } from "../lib/format";

interface Props {
  id: string;
  label: string;
  /** Read out in place of the label, since every card has a "Starts at". */
  ariaLabel: string;
  /** null = no time yet, and the field is empty. */
  value: number | null;
  disabled: boolean;
  /** Shown under the field while what is typed is not a time. */
  badText: string;
  onChange: (seconds: number) => void;
}

/** A start or an end, typed as a time and held as seconds.
 *
 * The number is never read back from what is displayed: a field nobody typed
 * in leaves its exact value alone, so one decimal on screen cannot round a cut
 * that was not edited. Typing updates the clip as soon as the text is a time,
 * which keeps the length beside it honest; leaving the field rewrites the text
 * from the value, and that also puts the last good time back after a slip.
 *
 * Still a guess about meaning, never a precise cut: the server moves it onto a
 * word when the list is saved. */
export function TimeField({ id, label, ariaLabel, value, disabled, badText, onChange }: Props) {
  const [typed, setTyped] = useState<string | null>(null);
  const shown = value === null ? "" : formatSeconds(value);
  const bad = typed !== null && typed.trim() !== shown && parseSeconds(typed) === null;
  return (
    <div className="field clip-time">
      <label className="field-label" htmlFor={id}>{label}</label>
      {/* A time axis reads left to right in both languages, like the strip. */}
      <input id={id} className="mono" type="text" lang="en" dir="ltr"
        autoComplete="off" spellCheck={false}
        value={typed ?? shown}
        aria-label={ariaLabel}
        aria-invalid={bad}
        aria-describedby={bad ? `${id}-err` : undefined}
        disabled={disabled}
        onChange={(e) => {
          setTyped(e.target.value);
          const seconds = parseSeconds(e.target.value);
          if (seconds !== null) onChange(seconds);
        }}
        onBlur={() => setTyped(null)}
        onKeyDown={(e) => {
          if (e.key === "Enter") e.currentTarget.blur();
        }} />
      {bad && <div className="field-error" id={`${id}-err`} role="alert">{badText}</div>}
    </div>
  );
}
