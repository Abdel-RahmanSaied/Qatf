import { useI18n } from "../i18n/I18nProvider";
import {
  accentMissing, emphasisOf, lineFields, phraseTooLong, setLine,
} from "../lib/emphasis";
import type { DraftClip } from "../lib/emphasis";
import "./BigLines.css";

interface Props {
  clips: DraftClip[];
  editable: boolean;
  onChange: (index: number, change: (clip: DraftClip) => DraftClip) => void;
}

/** The words a Finished clip shows large, and the part of its title in colour.
 *
 * Text only, on purpose: the server finds each phrase in the clip's own words
 * at every render and takes its time from there. So there is no time here to
 * show, and none to ask for. */
export function BigLines({ clips, editable, onChange }: Props) {
  const { t } = useI18n();
  const p = t.plan;
  return (
    <section className="lines" aria-labelledby="lines-title">
      <h3 className="lines-title" id="lines-title">{p.linesTitle}</h3>
      <p className="lines-help">{p.linesSub} {p.linesHow}</p>
      <p className="lines-help">{p.linesOpening}</p>

      <ol className="lines-list">
        {clips.map((clip, i) => {
          const fields = lineFields(clip);
          const emphasis = emphasisOf(clip);
          const state =
            emphasis === null ? p.linesAuto :
            emphasis.length === 0 ? p.linesNone : null;
          return (
            <li className="lines-clip" key={i}>
              <div className="lines-clip-head">
                <span className="lines-idx mono">{String(i + 1).padStart(2, "0")}</span>
                <span className="lines-name" dir="auto">{clip.title}</span>
              </div>
              <div className="grid-3">
                {([0, 1] as const).map((n) => {
                  const id = `line-${i}-${n}`;
                  const long = phraseTooLong(fields[n]);
                  return (
                    <div className="field" key={n}>
                      <label className="field-label" htmlFor={id}>{p.line(n + 1)}</label>
                      <input id={id} dir="auto" value={fields[n]} disabled={!editable}
                        aria-label={p.lineAria(i + 1, n + 1)}
                        aria-invalid={long}
                        aria-describedby={[long ? `${id}-err` : "", state ? `lines-state-${i}` : ""]
                          .filter(Boolean).join(" ") || undefined}
                        onChange={(e) => onChange(i, (c) => setLine(c, n, e.target.value))} />
                      {long && (
                        <div className="field-error" id={`${id}-err`} role="alert">{p.lineTooLong}</div>
                      )}
                    </div>
                  );
                })}
                <div className="field">
                  <label className="field-label" htmlFor={`accent-${i}`}>{p.accent}</label>
                  <input id={`accent-${i}`} dir="auto" value={clip.title_accent ?? ""}
                    disabled={!editable} aria-label={p.accentAria(i + 1)}
                    aria-describedby={accentMissing(clip) ? `accent-${i}-help` : undefined}
                    onChange={(e) => onChange(i, (c) => ({ ...c, title_accent: e.target.value }))} />
                  {accentMissing(clip) && (
                    <div className="field-help" id={`accent-${i}-help`}>{p.accentMissing}</div>
                  )}
                </div>
              </div>
              {state && <p className="lines-state" id={`lines-state-${i}`}>{state}</p>}
            </li>
          );
        })}
      </ol>
    </section>
  );
}
