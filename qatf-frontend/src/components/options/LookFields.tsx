import { Icon } from "../Icon";
import type { FieldKit } from "./kit";
import "./LookFields.css";

function TemplatePicker({ kit: { o, value, set } }: { kit: FieldKit }) {
  return (
    <div className="template-picker">
      <div className="field-label" id="template-title">{o.templateTitle}</div>
      <div role="radiogroup" aria-labelledby="template-title" className="template-grid">
        {(["saffron", "pulse", "cinema"] as const).map((key) => (
          <label key={key} className="template-choice">
            <input type="radio" name="template" value={key}
              checked={(value.template ?? "saffron") === key}
              aria-describedby={`template-${key}-hint`}
              onChange={() => set("template", key)} />
            <span className={`template-art template-art--${key}`} aria-hidden="true">
              <span>{o.templateSample[0]}</span>
              <strong>{o.templateSample[1]}</strong>
            </span>
            <span className="finish-name">{o.templates[key].name}</span>
            <span className="finish-body" id={`template-${key}-hint`}>{o.templates[key].detail}</span>
          </label>
        ))}
      </div>
    </div>
  );
}

/** Captions only, or Finished. Never folded: it changes what every clip looks like. */
export function LookFields({ kit }: { kit: FieldKit }) {
  const { value, set, errors, err, described, o, finished } = kit;
  const { finishDown } = kit;
  return (
    <section className="fieldset">
      <h3 className="fieldset-title" id="finish-title">{o.finishTitle}</h3>
      <div className="finish-grid" role="radiogroup" aria-labelledby="finish-title">
        <label className="finish-card" htmlFor="opt-finish-captions">
          <input id="opt-finish-captions" type="radio" name="finish" checked={!finished}
            aria-describedby="opt-finish-captions-help"
            onChange={() => set("finish", "captions")} />
          <span className="finish-name">{o.finishCaptions}</span>
          <span className="finish-body" id="opt-finish-captions-help">{o.finishCaptionsHelp}</span>
        </label>
        <label className={finishDown && !finished ? "finish-card is-off" : "finish-card"}
          htmlFor="opt-finish-template">
          <input id="opt-finish-template" type="radio" name="finish" checked={finished}
            disabled={finishDown && !finished}
            aria-describedby={finishDown ? "opt-finish-template-help opt-finish-down"
              : "opt-finish-template-help"}
            onChange={() => set("finish", "template")} />
          <span className="finish-name">{o.finishTemplate}</span>
          <span className="finish-body" id="opt-finish-template-help">{o.finishTemplateHelp}</span>
        </label>
      </div>
      {finishDown && (
        <p className="finish-down" id="opt-finish-down" role="status">
          <Icon name="info" size={16} />
          <span>{finished ? o.finishDownPicked : o.finishDown}</span>
        </p>
      )}
      {finished && <TemplatePicker kit={kit} />}
      {finished && (
        <div className="grid-2">
          <div className="field">
            <label className="field-label" htmlFor="opt-handle">{o.handle}</label>
            <input id="opt-handle" value={value.channel_handle ?? ""} dir="ltr"
              placeholder="@yourchannel" autoComplete="off" autoCapitalize="none" spellCheck={false}
              aria-invalid={Boolean(errors.channel_handle)}
              aria-describedby={described("channel_handle", "opt-handle-help")}
              onChange={(e) => set("channel_handle", e.target.value.trim() || null)} />
            <div className="field-help" id="opt-handle-help">{o.handleHelp}</div>
            {err("channel_handle")}
          </div>
          <div className="field">
            <label className="switch" htmlFor="opt-music">
              <input id="opt-music" type="checkbox" className="toggle" checked={value.music}
                aria-describedby="opt-music-help"
                onChange={(e) => set("music", e.target.checked)} />
              {o.music}
            </label>
            <div className="field-help" id="opt-music-help">{o.musicHelp}</div>
          </div>
        </div>
      )}
    </section>
  );
}
