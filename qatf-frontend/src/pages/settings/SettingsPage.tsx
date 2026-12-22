import { useCallback, useEffect, useRef, useState } from "react";
import { clearSetting, getSettings, health, updateSettings } from "../../api/client";
import type { ProviderInfo, SettingItem } from "../../api/types";
import { Icon } from "../../components/Icon";
import { PageHeader } from "../../components/PageHeader";
import { YouTubeSettings } from "../../components/YouTubeSettings";
import { useI18n } from "../../i18n/I18nProvider";
import { problemText, providerName } from "../../lib/display";
import { EFFORTS, choices, groupSettings, numberOk, settingKind, toPatch } from "../../lib/settings";
import "./SettingsPage.css";

const ACRONYMS: Record<string, string> = { llm: "LLM", url: "URL", api: "API" };

/** `some_new_key` -> "Some new key", for a setting the dictionary does not
 * name yet. The raw key stays on screen beside it, because that is the name
 * the environment and the docs use. */
function humanize(key: string): string {
  const text = key.split("_").map((w) => ACRONYMS[w] ?? w).join(" ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** Server settings — the stage-3 provider, model and base URL, plus workers.
 *
 * Everything here applies to the NEXT job. A job already running keeps the
 * settings it started with, because it captured its own snapshot when it began;
 * the page says so rather than letting the operator assume a save applied
 * retroactively.
 *
 * No client-side mirror of the base_url rule. A mirror may only ever be looser
 * than the server, never stricter, and "does this host resolve entirely to a
 * private range" is not something to reimplement in TypeScript — the page shows
 * the server's 403. */
export default function SettingsPage() {
  const { t } = useI18n();
  const ts = t.settings;
  const [items, setItems] = useState<SettingItem[] | null>(null);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  // The services the server knows, for the list. Without them (an older
  // server, or the check failed) the provider stays a text box.
  const [providers, setProviders] = useState<ProviderInfo[]>([]);
  // A ref, not state: state updates are batched, so two fast clicks both read
  // the stale idle value and fire two writes. Same reason downloadClip uses one.
  const busy = useRef(false);

  const load = useCallback(async () => {
    try {
      const r = await getSettings();
      setItems(r.items);
      setDraft({});
      setError(null);
    } catch (e) {
      setError(problemText(e, t, ts.unreachable));
    }
  }, [ts.unreachable]);

  useEffect(() => void load(), [load]);
  useEffect(() => {
    health().then((info) => setProviders(info.providers ?? []), () => {});
  }, []);

  const dirty = Object.keys(draft);
  const { main, more } = groupSettings(items ?? []);
  const text = (item: SettingItem) => draft[item.key] ?? (item.value ?? "").toString();
  const badNumber = (items ?? []).some(
    (item) => item.key in draft && settingKind(item) === "number" && !numberOk(draft[item.key]),
  );
  const chosenProvider = (items ?? []).find((item) => item.key === "llm_provider");
  const usualModel = providers.find(
    (p) => p.key === (chosenProvider ? text(chosenProvider) : ""),
  )?.default_model;

  /** Change one value; putting the stored one back is not a change. */
  function change(item: SettingItem, next: string) {
    setDraft((d) => {
      const copy = { ...d };
      if (item.key === "llm_provider" && (next === "codex" || d[item.key] === "codex")) {
        for (const field of items ?? []) {
          if (!["llm_model", "llm_base_url"].includes(field.key)) continue;
          if (next === "codex" && field.value) copy[field.key] = "";
          else delete copy[field.key];
        }
      }
      if (next === (item.value ?? "").toString()) delete copy[item.key];
      else copy[item.key] = next;
      return copy;
    });
  }

  async function save() {
    if (busy.current) return;
    busy.current = true;
    setSaving(true);
    try {
      // Only what changed, each in the type the server stores it in.
      const patch = toPatch(items ?? [], draft);
      if (!patch) return;
      setItems((await updateSettings(patch)).items);
      setDraft({});
      setError(null);
    } catch (e) {
      setError(problemText(e, t, ts.saveFailed));
    } finally {
      busy.current = false;
      setSaving(false);
    }
  }

  async function reset(key: string) {
    try {
      setItems((await clearSetting(key)).items);
      setDraft((d) => {
        const next = { ...d };
        delete next[key];
        return next;
      });
      setError(null);
    } catch (e) {
      setError(problemText(e, t, ts.resetFailed));
    }
  }

  const sourceLabel = (source: SettingItem["source"]) =>
    source === "saved" ? ts.sourceSaved : source === "env" ? ts.sourceEnv : ts.sourceDefault;

  /** One setting. `withKey` adds the name the server's own files use, for the
   * rows only someone setting up the server reads. */
  function row(item: SettingItem, withKey: boolean) {
    const id = `set-${item.key}`;
    const changed = item.key in draft;
    const kind = settingKind(item);
    const value = text(item);
    const bad = changed && kind === "number" && !numberOk(value);
    const help =
      bad ? ts.numberBad
      : item.key === "llm_provider" && value === "codex" ? ts.codexHint
      : item.key === "llm_provider" && changed ? ts.providerHint
      : item.key === "llm_model" && usualModel ? ts.modelDefault(usualModel)
      : ts.help[item.key];
    const list =
      kind === "provider" && providers.length > 0
        ? choices(providers.map((p) => p.key), value).map((key) => [key, providerName(key)])
        : kind === "effort"
          ? choices(EFFORTS, value).map((key) => [key, ts.effort[key] ?? key])
          : null;
    return (
      <div className={changed ? "setting-row is-changed" : "setting-row"} key={item.key}>
        <div className="setting-name">
          <label className="setting-label" htmlFor={id}>
            {ts.labels[item.key] ?? humanize(item.key)}
          </label>
          {withKey && <span className="setting-key mono" dir="ltr">{item.key}</span>}
        </div>
        <div className="setting-control">
          {kind === "switch" ? (
            <label className="switch" htmlFor={id}>
              <input
                id={id}
                type="checkbox"
                className="toggle"
                checked={value === "true"}
                aria-describedby={help ? `${id}-help` : undefined}
                onChange={(e) => change(item, String(e.target.checked))}
              />
              {value === "true" ? ts.on : ts.off}
            </label>
          ) : list ? (
            <select
              id={id}
              className="input"
              value={value}
              aria-describedby={help ? `${id}-help` : undefined}
              onChange={(e) => change(item, e.target.value)}
            >
              {list.map(([key, name]) => <option key={key} value={key}>{name}</option>)}
            </select>
          ) : (
            <input
              id={id}
              className={kind === "number" ? "input input-number" : "input"}
              dir="ltr"
              inputMode={kind === "number" ? "numeric" : undefined}
              spellCheck={false}
              autoComplete="off"
              value={value}
              aria-invalid={bad || undefined}
              aria-describedby={help ? `${id}-help` : undefined}
              onChange={(e) => change(item, e.target.value)}
            />
          )}
          {help && (
            <div className={bad ? "field-help is-bad" : "field-help"} id={`${id}-help`}>{help}</div>
          )}
          <div className="setting-meta">
            <span className={`setting-source setting-source--${item.source}`}>
              {sourceLabel(item.source)}
            </span>
            {changed && <span className="setting-changed">{ts.unsaved}</span>}
            {item.restart_required && <span className="field-help">{ts.restart}</span>}
            {item.source === "saved" && (
              <button className="btn btn-ghost btn-sm" onClick={() => void reset(item.key)}>
                {ts.reset}
              </button>
            )}
          </div>
        </div>
      </div>
    );
  }

  const header = <PageHeader title={ts.title} lede={ts.lede} />;

  if (!items) {
    return (
      <div className="page">
        {header}
        {error
          ? (
            <div className="banner banner-error" role="alert">
              <Icon name="alert" />
              <span>{error}</span>
            </div>
          )
          : <div className="skeleton-row" aria-busy="true" />}
      </div>
    );
  }

  return (
    <div className="page">
      {header}

      <YouTubeSettings />

      {error && (
        <div className="banner banner-error" role="alert">
          <Icon name="alert" />
          <span>{error}</span>
        </div>
      )}

      <section className="card settings" aria-labelledby="settings-ai">
        <h2 className="card-title settings-title" id="settings-ai">{ts.groupAi}</h2>
        <p className="card-sub">{ts.keysNote}</p>
        {main.map((item) => row(item, false))}
      </section>

      {more.length > 0 && (
        <details className="card settings settings-more">
          <summary>
            <span className="card-title">{ts.groupMore}</span>
            <span className="settings-more-sub">{ts.moreSub}</span>
            <Icon name="chevron" size={16} />
          </summary>
          {more.map((item) => row(item, true))}
        </details>
      )}

      <div className="sticky-bar">
        <div className={`sticky-bar-status ${dirty.length ? "is-ready" : ""}`}>
          <span className="status-dot" aria-hidden="true" />
          {dirty.length ? ts.pending(dirty.length) : ts.allSaved}
        </div>
        <div className="sticky-bar-actions">
          {dirty.length > 0 && (
            <button className="btn btn-ghost" onClick={() => setDraft({})} disabled={saving}>
              {t.common.discard}
            </button>
          )}
          <button
            className="btn btn-primary"
            onClick={() => void save()}
            disabled={saving || dirty.length === 0 || badNumber}
          >
            {saving ? t.common.saving : dirty.length ? ts.save(dirty.length) : ts.nothing}
          </button>
        </div>
      </div>
    </div>
  );
}
