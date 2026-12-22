import { useI18n } from "../../i18n/I18nProvider";
import type { FieldKit } from "./kit";

/** Whether the job stops for review: the biggest behavioural choice on the page, so it is never folded.
 * A promo always stops, so there it is said and not asked. */
export function ReviewField({ kit }: { kit: FieldKit }) {
  const { value, set, o, promo, reset } = kit;
  const { t } = useI18n();
  return (
    <section className="fieldset fieldset-row">
      {promo ? <div className="field field-flush">
        <strong className="review-title">{t.promo.reviewTitle}</strong>
        <div className="field-help">{t.promo.reviewHelp}</div>
      </div> : <div className="field field-flush">
        <label className="switch" htmlFor="opt-autorender">
          <input id="opt-autorender" type="checkbox" className="toggle" checked={value.auto_render}
            aria-describedby="opt-autorender-help"
            onChange={(e) => set("auto_render", e.target.checked)} />
          {o.autoRender}
        </label>
        <div className="field-help" id="opt-autorender-help">{o.autoRenderHelp}</div>
      </div>}
      <button type="button" className="btn btn-ghost btn-sm"
        onClick={reset}>
        {o.reset}
      </button>
    </section>
  );
}
