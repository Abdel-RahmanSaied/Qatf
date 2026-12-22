import { PRESETS } from "../../api/types";
import { useI18n } from "../../i18n/I18nProvider";
import type { JobOptions } from "../../api/types";
import { Group } from "./kit";
import type { FieldKit } from "./kit";

/** The picture: framing, size, format and quality. */
export function QualityFields({ kit }: { kit: FieldKit }) {
  const { value, set, errors, err, described, o, finished, promo } = kit;
  const { t } = useI18n();
  const reframeShort =
    value.reframe === "blur" ? o.reframeBlurShort :
    value.reframe === "track" ? o.reframeTrackShort :
    o.reframeCropShort;
  return (
    <Group
      title={o.qualityTitle}
      fields={["resolution", "crf"]}
      errors={errors}
      summary={<>{reframeShort} · <span className="mono">{value.codec} · {value.resolution}</span></>}
    >
      <div className="grid-3">
        <div className="field">
          <label className="field-label" htmlFor="opt-reframe">{o.reframe}</label>
          <select id="opt-reframe" value={value.reframe}
            onChange={(e) => set("reframe", e.target.value as JobOptions["reframe"])}>
            <option value="crop">{o.reframeCrop}</option>
            <option value="blur">{o.reframeBlur}</option>
            <option value="track">{o.reframeTrack}</option>
          </select>
        </div>
        <div className="field">
          <label className="field-label" htmlFor="opt-tier">{o.tier}</label>
          <select id="opt-tier" value={value.track_tier}
            disabled={value.reframe !== "track"}
            onChange={(e) => set("track_tier", e.target.value as JobOptions["track_tier"])}>
            <option value="fast">{o.tierFast}</option>
            <option value="balanced">{o.tierBalanced}</option>
            <option value="best">{o.tierBest}</option>
          </select>
          {value.reframe !== "track" && <div className="field-help">{o.tierHelp}</div>}
        </div>
        <div className="field">
          <label className="field-label" htmlFor="opt-resolution">{o.resolution}</label>
          <input id="opt-resolution" value={value.resolution} dir="ltr"
            aria-invalid={Boolean(errors.resolution)}
            aria-describedby={described("resolution", "opt-resolution-help")}
            onChange={(e) => set("resolution", e.target.value)} />
          <div className="field-help" id="opt-resolution-help">
            {o.resolutionHelp}{promo ? <> {t.promo.resolutionNote}</> : finished && <> {o.resolutionFinished}</>}
          </div>
          {err("resolution")}
        </div>
      </div>
      <div className="grid-3">
        <div className="field">
          <label className="field-label" htmlFor="opt-codec">{o.codec}</label>
          <select id="opt-codec" value={value.codec}
            onChange={(e) => set("codec", e.target.value as JobOptions["codec"])}>
            <option value="h265">h265 — {o.codecH265}</option>
            <option value="h264">h264 — {o.codecH264}</option>
          </select>
        </div>
        <div className="field">
          <label className="field-label" htmlFor="opt-preset">{o.preset}</label>
          <select id="opt-preset" value={value.preset} aria-describedby="opt-preset-help"
            onChange={(e) => set("preset", e.target.value)}>
            {PRESETS.map((p) => <option key={p} value={p}>{p}</option>)}
          </select>
          <div className="field-help" id="opt-preset-help">{o.presetHelp}</div>
        </div>
        <div className="field">
          <label className="field-label" htmlFor="opt-crf">{o.crf}</label>
          <input id="opt-crf" type="number" lang="en" dir="ltr" inputMode="numeric" min={0} max={51}
            value={value.crf} aria-invalid={Boolean(errors.crf)}
            aria-describedby={described("crf", "opt-crf-help")}
            onChange={(e) => set("crf", Number(e.target.value))} />
          <div className="field-help" id="opt-crf-help">{o.crfHelp}</div>
          {err("crf")}
        </div>
      </div>
      {!promo && <div className="field">
        <label className="switch" htmlFor="opt-tenbit">
          <input id="opt-tenbit" type="checkbox" className="toggle" checked={value.ten_bit}
            aria-describedby="opt-tenbit-help"
            onChange={(e) => set("ten_bit", e.target.checked)} />
          {o.tenBit}
        </label>
        <div className="field-help" id="opt-tenbit-help">
          {o.tenBitHelp}{finished && <> {o.tenBitFinished}</>}
        </div>
      </div>}
    </Group>
  );
}
