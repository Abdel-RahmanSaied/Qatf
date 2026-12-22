import { useI18n } from "../../i18n/I18nProvider";
import { keepText } from "../../lib/promo";
import { PROMO_SECONDS_RANGE } from "../../lib/rules";
import type { FieldKit } from "./kit";

/** What a promo asks for, in place of the clips' count, lengths and look.
 *
 * `lookOnly` is making it again: the title is part of the plan by then, and the
 * length was only ever a wish for choosing the pieces. */
export function PromoFields({ kit, lookOnly }: { kit: FieldKit; lookOnly: boolean }) {
  const { value, set, errors, err, described, o } = kit;
  const { t } = useI18n();
  const p = t.promo;
  const [least, most] = PROMO_SECONDS_RANGE;
  return (
    <section className="fieldset">
      <h3 className="fieldset-title">{p.fieldsTitle}</h3>
      {!lookOnly && (
        <div className="field">
          <label className="field-label" htmlFor="opt-episode-title">{p.title}</label>
          <input id="opt-episode-title" value={value.episode_title ?? ""} dir="auto" autoComplete="off"
            aria-invalid={Boolean(errors.episode_title)}
            aria-describedby={described("episode_title", "opt-episode-title-help")}
            onChange={(e) => set("episode_title", keepText(e.target.value))} />
          <div className="field-help" id="opt-episode-title-help">{p.titleHelp}</div>
          {err("episode_title")}
        </div>
      )}
      <div className={lookOnly ? "grid-2" : "grid-3"}>
        <div className="field">
          <label className="field-label" htmlFor="opt-series">{p.series}</label>
          <input id="opt-series" value={value.series ?? ""} dir="auto" autoComplete="off"
            aria-invalid={Boolean(errors.series)}
            aria-describedby={described("series", "opt-series-help")}
            onChange={(e) => set("series", keepText(e.target.value))} />
          <div className="field-help" id="opt-series-help">{p.seriesHelp}</div>
          {err("series")}
        </div>
        <div className="field">
          <label className="field-label" htmlFor="opt-handle">{o.handle}</label>
          <input id="opt-handle" value={value.channel_handle ?? ""} dir="ltr"
            placeholder="@yourchannel" autoComplete="off" autoCapitalize="none" spellCheck={false}
            aria-invalid={Boolean(errors.channel_handle)}
            aria-describedby={described("channel_handle", "opt-handle-help")}
            onChange={(e) => set("channel_handle", e.target.value.trim() || null)} />
          <div className="field-help" id="opt-handle-help">{p.handleHelp}</div>
          {err("channel_handle")}
        </div>
        {!lookOnly && (
          <div className="field">
            <label className="field-label" htmlFor="opt-promo-seconds">{p.seconds}</label>
            <input id="opt-promo-seconds" type="number" lang="en" dir="ltr" inputMode="numeric"
              min={least} max={most} value={value.promo_seconds}
              aria-invalid={Boolean(errors.promo_seconds)}
              aria-describedby={described("promo_seconds", "opt-promo-seconds-help")}
              onChange={(e) => set("promo_seconds", Number(e.target.value))} />
            <div className="field-help" id="opt-promo-seconds-help">{p.secondsHelp}</div>
            {err("promo_seconds")}
          </div>
        )}
      </div>
    </section>
  );
}
