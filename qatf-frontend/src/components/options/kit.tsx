import { useState } from "react";
import type { ReactNode } from "react";
import type { JobOptions } from "../../api/types";
import { useI18n } from "../../i18n/I18nProvider";
import type { Dict } from "../../i18n/en";
import type { FieldErrors } from "../../lib/rules";
import { Icon } from "../Icon";

/** What every section of the options form is handed: the options, how to
 * change one, and how to show a field's error. Built once in OptionsForm, so
 * the sections share one rule for which message a field shows. */
export interface FieldKit {
  value: JobOptions;
  set: <K extends keyof JobOptions>(key: K, v: JobOptions[K]) => void;
  errors: FieldErrors;
  /** The error under a field, or nothing. */
  err: (key: string) => ReactNode;
  /** `aria-describedby` for a field: its help, and its error while it has one. */
  described: (key: string, help?: string) => string | undefined;
  o: Dict["options"];
  /** The "heard wrong, should be" rows, blank ones included. */
  fixupRows: [string, string][];
  setFixups: (rows: [string, string][]) => void;
  /** Put every option back to its default. */
  reset: () => void;
  /** Finished was picked. */
  finished: boolean;
  /** The job makes a promo, which is never `finished`. */
  promo: boolean;
  /** The motion service is known to be down. */
  finishDown: boolean;
}

interface GroupProps {
  title: string;
  /** The group's current values in one line, readable while it is closed. */
  summary: ReactNode;
  /** Validation keys that live in this group. */
  fields: string[];
  errors: FieldErrors;
  children: ReactNode;
}

/** One collapsible group of advanced knobs.
 *
 * PROGRESSIVE DISCLOSURE WITH ONE HARD RULE: a group holding an error is open,
 * and stays open until the error is gone. An error inside a closed group is an
 * error the reader cannot see, and the Start button would sit disabled with
 * nothing on screen to explain it. The reader's own open/closed choice is kept
 * separately so fixing the field does not snap the group shut under them. */
export function Group({ title, summary, fields, errors, children }: GroupProps) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const bad = fields.filter((f) => errors[f]).length;
  return (
    <details
      className={bad ? "group has-error" : "group"}
      open={open || bad > 0}
      onToggle={(e) => setOpen(e.currentTarget.open)}
    >
      <summary className="group-head">
        <span className="group-title">{title}</span>
        <span className="group-summary">{bad > 0 ? t.options.groupNeedsFix(bad) : summary}</span>
        <Icon name="chevron" className="group-chevron" />
      </summary>
      <div className="group-body">{children}</div>
    </details>
  );
}
