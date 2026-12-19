import { useCallback, useEffect, useRef, useState } from "react";
import { health, renderJob } from "../api/client";
import { usePolling } from "../api/poll";
import { DEFAULT_OPTIONS } from "../api/types";
import type { JobOptions, JobResponse } from "../api/types";
import { useI18n } from "../i18n/I18nProvider";
import { renderChanges, renderErrors } from "../lib/remake";
import { validateOptions } from "../lib/rules";
import { Icon } from "./Icon";
import { OptionsForm } from "./OptionsForm";
import "./RenderPanel.css";
import { useToast } from "./Toasts";
import { problemText } from "../lib/display";

interface Props {
  job: JobResponse;
  /** The clip list below has edits that were not saved. */
  unsaved: boolean;
  onStarted: (job: JobResponse) => void;
  onClose: () => void;
}

/** Change how the clips look, then make them. Opens on the job's own options;
 * only the ones changed here are sent, and the server keeps them for next time. */
export function RenderPanel({ job, unsaved, onStarted, onClose }: Props) {
  const { t } = useI18n();
  const tj = t.job;
  const { push } = useToast();
  // Defaults underneath, for a record written before an option existed.
  const [saved] = useState<JobOptions>(() => ({ ...DEFAULT_OPTIONS, ...job.options }));
  const [options, setOptions] = useState<JobOptions>(saved);
  const [motionReady, setMotionReady] = useState<boolean | null>(null);
  const [busy, setBusy] = useState(false);
  const title = useRef<HTMLHeadingElement>(null);

  const refreshHealth = useCallback(async () => {
    try {
      setMotionReady((await health()).motion_ready);
    } catch {
      setMotionReady(null);
    }
  }, []);
  usePolling(refreshHealth, 30_000);

  useEffect(() => title.current?.focus(), []);

  const errors = renderErrors(validateOptions(options));
  const errorCount = Object.keys(errors).length;
  const replaces = job.outputs.length > 0;

  async function submit() {
    setBusy(true);
    try {
      onStarted(await renderJob(job.id, renderChanges(saved, options)));
    } catch (exc) {
      push(problemText(exc, t));
      setBusy(false);
    }
  }

  return (
    <section className="card render-panel" id="render-panel" aria-labelledby="render-panel-title">
      <div className="card-head">
        <h2 className="card-title" id="render-panel-title" ref={title} tabIndex={-1}>
          {replaces ? tj.remake : tj.make}
        </h2>
        <p className="card-sub">{tj.remakeSub}</p>
      </div>

      {unsaved && (
        <div className="banner banner-warn" role="status">
          <Icon name="alert" />
          <span>{tj.remakeUnsaved} <a href="#plan">{tj.remakeToList}</a></span>
        </div>
      )}

      <OptionsForm value={options} onChange={setOptions} errors={errors}
        motionReady={motionReady} lookOnly />

      <div className="render-panel-foot">
        <p className={errorCount ? "render-panel-note is-error" : "render-panel-note"}>
          {errorCount ? t.newJob.needFix(errorCount) : replaces ? tj.remakeReplaces : null}
        </p>
        <div className="row">
          <button type="button" className="btn btn-ghost" onClick={onClose}>{t.common.cancel}</button>
          <button type="button" className="btn btn-primary" disabled={busy || errorCount > 0}
            onClick={submit}>
            <Icon name="film" size={16} />
            {busy ? t.newJob.starting : tj.make}
          </button>
        </div>
      </div>
    </section>
  );
}
