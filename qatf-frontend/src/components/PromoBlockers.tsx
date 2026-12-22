import type { PromoPlanModel } from "../api/types";
import { useI18n } from "../i18n/I18nProvider";
import { pieceNumbers } from "../lib/promo";
import type { Blocker, PromoDraft } from "../lib/promo";
import { Icon } from "./Icon";
import "./PromoBlockers.css";

interface Props {
  id: string;
  blockers: Blocker[];
  /** The plan the blockers were read from, for the numbers of its pieces. */
  plan: PromoPlanModel | PromoDraft;
}

/** Why *Make promo* is off, each with what to do about it. */
export function PromoBlockers({ id, blockers, plan }: Props) {
  const { t } = useI18n();
  const p = t.promo;
  if (blockers.length === 0) return null;
  return (
    <div className="banner banner-warn promo-blockers" id={id} role="status">
      <Icon name="alert" />
      <div>
        {p.cantMake}
        <ul>
          {blockers.map((blocker) => (
            <li key={blocker}>
              {p.blockers[blocker](
                blocker === "unplaced" || blocker === "noWords"
                  ? pieceNumbers(plan.pieces, blocker).map(p.pieceInList).join(p.comma) : "")}
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}
