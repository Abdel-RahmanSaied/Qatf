import { WHISPER_MODELS } from "../../api/types";
import type { JobOptions } from "../../api/types";
import { useI18n } from "../../i18n/I18nProvider";
import { Icon } from "../Icon";
import { Group } from "./kit";
import type { FieldKit } from "./kit";

/** Speech to text: language, accuracy, special words and fixes. */
export function TextFields({ kit }: { kit: FieldKit }) {
  const { value, set, errors, err, described, o, fixupRows, setFixups } = kit;
  const { languageName } = useI18n();
  return (
    <Group
      title={o.textTitle}
      fields={["language"]}
      errors={errors}
      summary={o.textSummary(value.whisper, languageName(value.language) ?? o.autoLanguage)}
    >
      <div className="grid-3">
        <div className="field">
          <label className="field-label" htmlFor="opt-whisper">{o.whisper}</label>
          <select id="opt-whisper" value={value.whisper} aria-describedby="opt-whisper-help"
            onChange={(e) => set("whisper", e.target.value)}>
            {WHISPER_MODELS.map((m) => <option key={m} value={m}>{m}</option>)}
          </select>
          <div className="field-help" id="opt-whisper-help">{o.whisperHelp}</div>
        </div>
        <div className="field">
          <label className="field-label" htmlFor="opt-device">{o.device}</label>
          <select id="opt-device" value={value.device}
            onChange={(e) => set("device", e.target.value as JobOptions["device"])}>
            <option value="auto">{o.deviceAuto}</option>
            <option value="cuda">{o.deviceCuda}</option>
            <option value="cpu">{o.deviceCpu}</option>
          </select>
        </div>
        <div className="field">
          <label className="field-label" htmlFor="opt-language">{o.language}</label>
          <input id="opt-language" placeholder={o.languagePlaceholder} value={value.language ?? ""}
            dir="ltr" autoComplete="off" spellCheck={false}
            aria-invalid={Boolean(errors.language)}
            aria-describedby={described("language", "opt-language-help")}
            onChange={(e) => set("language", e.target.value || null)} />
          <div className="field-help" id="opt-language-help">{o.languageHelp}</div>
          {err("language")}
        </div>
      </div>
      <div className="grid-2">
        <div className="field">
          <label className="field-label" htmlFor="opt-source">{o.textSource}</label>
          <select id="opt-source" value={value.transcript_source}
            onChange={(e) =>
              set("transcript_source", e.target.value as JobOptions["transcript_source"])}>
            <option value="auto">{o.textSourceAuto}</option>
            <option value="captions">{o.textSourceCaptions}</option>
            <option value="whisper">{o.textSourceWhisper}</option>
          </select>
        </div>
        <div className="field">
          <label className="switch" htmlFor="opt-denoise">
            <input id="opt-denoise" type="checkbox" className="toggle" checked={value.denoise}
              aria-describedby="opt-denoise-help"
              onChange={(e) => set("denoise", e.target.checked)} />
            {o.denoise}
          </label>
          <div className="field-help" id="opt-denoise-help">{o.denoiseHelp}</div>
        </div>
      </div>
      <div className="field">
        <label className="field-label" htmlFor="opt-hotwords">{o.hotwords}</label>
        <textarea id="opt-hotwords" rows={2} value={value.hotwords ?? ""} dir="auto"
          placeholder={o.hotwordsPlaceholder} aria-describedby="opt-hotwords-help"
          onChange={(e) => set("hotwords", e.target.value || null)} />
        <div className="field-help" id="opt-hotwords-help">{o.hotwordsHelp}</div>
      </div>
      <div className="field">
        <label className="field-label" htmlFor="opt-prompt">{o.prompt}</label>
        <textarea id="opt-prompt" rows={2} value={value.initial_prompt ?? ""} dir="auto"
          aria-describedby="opt-prompt-help"
          onChange={(e) => set("initial_prompt", e.target.value || null)} />
        <div className="field-help" id="opt-prompt-help">{o.promptHelp}</div>
      </div>
      <div className="field">
        <span className="field-label">{o.fixups}</span>
        <div className="field-help">{o.fixupsHelp}</div>
        {fixupRows.map(([wrong, right], i) => (
          <div key={i} className="fixup-row">
            <input value={wrong} placeholder={o.fixHeard} dir="auto"
              aria-label={o.fixHeardAria(i + 1)}
              onChange={(e) => {
                const rows: [string, string][] = [...fixupRows];
                rows[i] = [e.target.value, right];
                setFixups(rows);
              }} />
            <Icon name="arrowRight" className="fixup-arrow" />
            <input value={right} placeholder={o.fixRight} dir="auto"
              aria-label={o.fixRightAria(i + 1)}
              onChange={(e) => {
                const rows: [string, string][] = [...fixupRows];
                rows[i] = [wrong, e.target.value];
                setFixups(rows);
              }} />
            <button type="button" className="btn btn-danger btn-sm btn-icon"
              aria-label={o.fixRemove(i + 1)}
              onClick={() => setFixups(fixupRows.filter((_, j) => j !== i))}>
              <Icon name="x" size={14} />
            </button>
          </div>
        ))}
        <button type="button" className="btn btn-sm btn-add"
          onClick={() => setFixups([...fixupRows, ["", ""]])}>
          <Icon name="plus" size={14} />
          {o.fixAdd}
        </button>
      </div>
    </Group>
  );
}
