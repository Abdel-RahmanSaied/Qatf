import type { JobKind } from "../../api/types";
import { useI18n } from "../../i18n/I18nProvider";
import { Icon } from "../Icon";

interface Props {
  value: JobKind;
  onChange: (kind: JobKind) => void;
  /** /healthz `motion_ready`. null = not known, and then nothing is claimed. */
  motionReady: boolean | null;
}

/** Clips or a promo: the first choice, because it decides what the rest asks.
 *
 * A promo needs the motion service. Down BEFORE it was picked: not offered. Down
 * AFTER: the choice stays the reader's, since the service has until the review is
 * over to come back. */
export function KindField({ value, onChange, motionReady }: Props) {
  const { t } = useI18n();
  const p = t.promo;
  const down = motionReady === false;
  const promo = value === "promo";
  return (
    <>
      <div className="finish-grid" role="radiogroup" aria-label={p.kindTitle}>
        <label className="finish-card" htmlFor="kind-clips">
          <input id="kind-clips" type="radio" name="kind" checked={!promo}
            aria-describedby="kind-clips-help" onChange={() => onChange("clips")} />
          <span className="finish-name">{p.kindClips}</span>
          <span className="finish-body" id="kind-clips-help">{p.kindClipsHelp}</span>
        </label>
        <label className={down && !promo ? "finish-card is-off" : "finish-card"} htmlFor="kind-promo">
          <input id="kind-promo" type="radio" name="kind" checked={promo} disabled={down && !promo}
            aria-describedby={down ? "kind-promo-help kind-down" : "kind-promo-help"}
            onChange={() => onChange("promo")} />
          <span className="finish-name">{p.name}</span>
          <span className="finish-body" id="kind-promo-help">{p.kindPromoHelp}</span>
        </label>
      </div>
      {down && (
        <p className="finish-down" id="kind-down" role="status">
          <Icon name="info" size={16} />
          <span>{promo ? p.kindDownPicked : p.kindDown}</span>
        </p>
      )}
    </>
  );
}
