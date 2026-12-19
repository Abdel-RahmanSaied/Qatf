import { DEFAULT_OPTIONS, OFFERED_CAPTION_STYLES } from "../../api/types";
import type { JobOptions } from "../../api/types";
import { Group } from "./kit";
import type { FieldKit } from "./kit";

/** Captions: on or off, the style, the face and the line length. */
export function CaptionFields({ kit }: { kit: FieldKit }) {
  const { value, set, errors, err, described, o, finished } = kit;
  const captionStyle = value.caption_style ?? DEFAULT_OPTIONS.caption_style ?? "box";
  const styleShort = o.stylesShort[captionStyle] ?? captionStyle;
  return (
    <Group
      title={o.captionsTitle}
      fields={["per_line"]}
      errors={errors}
      summary={!value.captions ? o.captionsOff
        : finished ? o.captionsFinished
        : o.captionsSummary(styleShort, value.per_line)}
    >
      <div className="field">
        <label className="switch" htmlFor="opt-captions">
          <input id="opt-captions" type="checkbox" className="toggle" checked={value.captions}
            aria-describedby={finished ? "opt-captions-help" : undefined}
            onChange={(e) => set("captions", e.target.checked)} />
          {o.captions}
        </label>
        {finished && (
          <div className="field-help" id="opt-captions-help">
            {o.captionsOffFinished} {o.captionStyleFinished}
          </div>
        )}
      </div>
      <div className="grid-3">
        <div className="field">
          <label className="field-label" htmlFor="opt-font">{o.font}</label>
          {/* Empty means "the style's own face", sent as null — the server
              picks Tajawal for youtube and Noto Sans Arabic for pop. */}
          <input id="opt-font" value={value.font ?? ""} dir="auto" aria-describedby="opt-font-help"
            placeholder={o.fontDefault(captionStyle === "pop" ? "Noto Sans Arabic" : "Tajawal")}
            onChange={(e) => set("font", e.target.value.trim() ? e.target.value : null)} />
          <div className="field-help" id="opt-font-help">{o.fontHelp}</div>
        </div>
        <div className="field">
          <label className="field-label" htmlFor="opt-caption-style">{o.style}</label>
          <select id="opt-caption-style" value={captionStyle} aria-describedby="opt-style-help"
            onChange={(e) =>
              set("caption_style", e.target.value as JobOptions["caption_style"])}>
            {OFFERED_CAPTION_STYLES.map((s) => (
              <option key={s} value={s}>{o.styles[s]}</option>
            ))}
          </select>
          <div className="field-help" id="opt-style-help">{o.styleHelp}</div>
        </div>
        <div className="field">
          <label className="field-label" htmlFor="opt-per-line">{o.perLine}</label>
          <input id="opt-per-line" type="number" lang="en" dir="ltr" inputMode="numeric" min={1} max={8}
            value={value.per_line} aria-invalid={Boolean(errors.per_line)}
            aria-describedby={described("per_line")}
            onChange={(e) => set("per_line", Number(e.target.value))} />
          {err("per_line")}
        </div>
      </div>
    </Group>
  );
}
