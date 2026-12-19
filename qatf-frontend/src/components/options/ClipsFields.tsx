import type { FieldKit } from "./kit";

/** How many clips and how long. The one group everyone changes, so it is never folded. */
export function ClipsFields({ kit }: { kit: FieldKit }) {
  const { value, set, errors, err, described, o } = kit;
  return (
    <section className="fieldset">
      <h3 className="fieldset-title">{o.clipsTitle}</h3>
      <div className="grid-3">
        <div className="field">
          <label className="field-label" htmlFor="opt-clips">{o.clips}</label>
          <input id="opt-clips" type="number" lang="en" dir="ltr" inputMode="numeric" min={1} max={50}
            value={value.clips} aria-invalid={Boolean(errors.clips)}
            aria-describedby={described("clips")}
            onChange={(e) => set("clips", Number(e.target.value))} />
          {err("clips")}
        </div>
        <div className="field">
          <label className="field-label" htmlFor="opt-min-len">{o.minLen}</label>
          <input id="opt-min-len" type="number" lang="en" dir="ltr" inputMode="numeric" min={1} max={600}
            value={value.min_len} aria-invalid={Boolean(errors.min_len)}
            aria-describedby={described("min_len")}
            onChange={(e) => set("min_len", Number(e.target.value))} />
          {err("min_len")}
        </div>
        <div className="field">
          <label className="field-label" htmlFor="opt-max-len">{o.maxLen}</label>
          <input id="opt-max-len" type="number" lang="en" dir="ltr" inputMode="numeric" min={1} max={600}
            value={value.max_len} aria-invalid={Boolean(errors.max_len)}
            aria-describedby={described("max_len", "opt-max-len-help")}
            onChange={(e) => set("max_len", Number(e.target.value))} />
          <div className="field-help" id="opt-max-len-help">{o.maxLenHelp}</div>
          {err("max_len")}
        </div>
      </div>
    </section>
  );
}
