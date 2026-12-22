import { useState } from "react";
import type { ReactNode } from "react";
import { DEFAULT_OPTIONS } from "../api/types";
import type { JobOptions } from "../api/types";
import { useI18n } from "../i18n/I18nProvider";
import type { FieldErrors } from "../lib/rules";
import { BrandKit } from "./BrandKit";
import { CaptionFields } from "./options/CaptionFields";
import { ClipsFields } from "./options/ClipsFields";
import type { FieldKit } from "./options/kit";
import { LookFields } from "./options/LookFields";
import { PromoFields } from "./options/PromoFields";
import { QualityFields } from "./options/QualityFields";
import { ReviewField } from "./options/ReviewField";
import { TextFields } from "./options/TextFields";
import "./OptionsForm.css";

interface Props {
  value: JobOptions;
  onChange: (next: JobOptions) => void;
  errors: FieldErrors;
  /** /healthz `motion_ready`. null = not known (still loading, or the request
   * failed), and then nothing is claimed either way. */
  motionReady: boolean | null;
  /** Making the clips again: the text and the choice of moments are over, so
   * only the options that change how a clip looks are shown. */
  lookOnly?: boolean;
  /** Shown under a promo's own fields: the thumbnail, which is a file and so not
   * one of the options. */
  thumbnail?: ReactNode;
}

/** Every JobOptions knob, grouped the way schemas.py groups them. Controlled;
 * the page owns submit. Empty text inputs map to null for nullable fields.
 *
 * Labels say what a setting DOES in everyday words; the technical value (a
 * model name, a codec) stays visible in the choice so nothing is hidden from
 * someone who knows it. */
export function OptionsForm({ value, onChange, errors, motionReady, lookOnly = false, thumbnail }: Props) {
  const { t } = useI18n();
  const o = t.options;
  const set = <K extends keyof JobOptions>(key: K, v: JobOptions[K]) =>
    onChange({ ...value, [key]: v });

  // `validateOptions` writes English, developer-facing messages. The screen
  // shows the plain-language one for the same field instead; min_len has two
  // causes, told apart by the only message that mentions max_len.
  const message = (key: string) => {
    const raw = errors[key];
    if (!raw) return null;
    if (key === "min_len" && raw.includes("max_len")) return t.errors.minOverMax;
    return t.errors[key] ?? raw;
  };
  const err = (key: string) => {
    const text = message(key);
    return text
      ? <div className="field-error" id={`err-${key}`} role="alert">{text}</div>
      : null;
  };
  const described = (key: string, help?: string) =>
    [help, errors[key] ? `err-${key}` : null].filter(Boolean).join(" ") || undefined;

  // Rows are LOCAL state, not derived from value.fixups: the record drops
  // empty keys, so a derived freshly-added blank row would vanish instantly.
  // Held here, above the sections, because putting the defaults back clears them.
  const [fixupRows, setFixupRows] = useState<[string, string][]>(
    () => Object.entries(value.fixups ?? {}));
  const setFixups = (rows: [string, string][]) => {
    setFixupRows(rows);
    const record: Record<string, string> = {};
    for (const [wrong, right] of rows) if (wrong) record[wrong] = right;
    set("fixups", Object.keys(record).length ? record : null);
  };
  const reset = () => {
    setFixupRows([]);
    // What to make is a choice of its own, further up the page.
    onChange({ ...DEFAULT_OPTIONS, kind: value.kind });
  };

  // Down BEFORE it was picked: not offered. Down AFTER: the choice stays the
  // reader's. The server falls back by itself and says so on the video page.
  const kit: FieldKit = {
    value, set, errors, err, described, o, fixupRows, setFixups, reset,
    finished: value.kind === "clips" && value.finish === "template",
    promo: value.kind === "promo",
    finishDown: motionReady === false,
  };

  // Making the clips again shows only what changes how a clip looks.
  return (
    <div className="options">
      {kit.promo && <PromoFields kit={kit} lookOnly={lookOnly} />}
      {kit.promo && thumbnail}
      {!kit.promo && !lookOnly && <ClipsFields kit={kit} />}
      {!kit.promo && <LookFields kit={kit} />}
      {kit.finished && <BrandKit value={value} onChange={onChange} />}
      {!lookOnly && <TextFields kit={kit} />}
      {!kit.promo && <CaptionFields kit={kit} />}
      <QualityFields kit={kit} />
      {!lookOnly && <ReviewField kit={kit} />}
    </div>
  );
}
