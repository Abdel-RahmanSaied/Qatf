import { useEffect, useState } from "react";
import { ApiError, putPlan } from "../api/client";
import { RUNNING_STATES } from "../api/types";
import type { ClipModel, JobResponse } from "../api/types";
import { BigLines } from "./BigLines";
import { Icon } from "./Icon";
import { useToast } from "./Toasts";
import { useI18n } from "../i18n/I18nProvider";
import "./PlanEditor.css";
import { adoptEmphasis, clipForWire, lineFields, phraseTooLong } from "../lib/emphasis";
import type { DraftClip } from "../lib/emphasis";
import { planChanged } from "../lib/remake";
import { durationWarning } from "../lib/rules";
import { formatSeconds } from "../lib/format";

interface Props {
  jobId: string;
  job: JobResponse;
  onSaved: () => Promise<void>;
  /** Told whether the list has edits the server does not have yet: making the
   * clips uses the saved list, so the page has to be able to say so. */
  onUnsaved: (unsaved: boolean) => void;
}

/** Edit the plan the model produced. Boundaries typed here are SEMANTIC
 * guesses — the server re-snaps them onto Whisper word times (snap is always
 * true), and the saved response replaces the draft so the user sees where the
 * cuts actually landed. */
export function PlanEditor({ jobId, job, onSaved, onUnsaved }: Props) {
  const [draft, setDraft] = useState<DraftClip[]>(() =>
    job.clips.map((clip) => ({ ...clip })));
  const [saving, setSaving] = useState(false);
  const [snapped, setSnapped] = useState(false);
  const { push } = useToast();
  const { t } = useI18n();
  const p = t.plan;

  // The one thing a poll may put into the draft: big lines the server chose
  // after it was seeded. Anything typed or cleared stays — see adoptEmphasis.
  useEffect(() => {
    setDraft((current) => adoptEmphasis(current, job.clips));
  }, [job.clips]);

  const unsaved = planChanged(draft, job.clips);
  useEffect(() => onUnsaved(unsaved), [unsaved, onUnsaved]);

  // Mirror the server's rule, which is `not running` — NOT `planned or done`.
  // `PUT /plan` is accepted on a failed or cancelled job too, and being
  // stricter here locked the plan on exactly the job most likely to need
  // fixing: a failed one, whose Render button was offered while its table sat
  // read-only.
  const editable = !RUNNING_STATES.has(job.state);
  if (job.clips.length === 0) return null;

  // Every edit invalidates the snapped notice: the numbers on screen are no
  // longer the ones the server returned, so the notice would be describing
  // boundaries that no longer exist.
  const replace = (i: number, change: (clip: DraftClip) => DraftClip) => {
    setSnapped(false);
    setDraft((current) => current.map((c, j) => (j === i ? change(c) : c)));
  };
  const update = (i: number, patch: Partial<ClipModel>) =>
    replace(i, (clip) => ({ ...clip, ...patch }));

  const move = (i: number, delta: number) => {
    setSnapped(false);
    setDraft((current) => {
      const j = i + delta;
      if (j < 0 || j >= current.length) return current;
      const next = [...current];
      [next[i], next[j]] = [next[j], next[i]];
      return next;
    });
  };

  const remove = (i: number) => {
    setSnapped(false);
    setDraft((current) => current.filter((_, j) => j !== i));
  };

  const add = () => {
    setSnapped(false);
    setDraft((current) => {
      const last = current[current.length - 1];
      const start = last ? last.end + 1 : 0;
      return [...current, {
        start, end: start + job.options.min_len,
        title: p.newTitle, hook: "", why: "", score: 0,
        // null, not []: never asked, so the server picks its big lines.
        emphasis: null, title_accent: null,
      }];
    });
  };

  async function save() {
    for (const [i, clip] of draft.entries()) {
      if (clip.end <= clip.start) {
        push(p.toastOrder(i + 1));
        return;
      }
      if (lineFields(clip).some(phraseTooLong)) {
        push(p.toastLineTooLong(i + 1));
        return;
      }
    }
    if (draft.length === 0) {
      push(p.toastEmpty);
      return;
    }
    setSaving(true);
    try {
      const stored = await putPlan(jobId, draft.map(clipForWire));
      setDraft(stored.map((clip) => ({ ...clip })));
      setSnapped(true);
      push(p.toastSaved, "ok");
      await onSaved();
    } catch (exc) {
      push(exc instanceof ApiError ? exc.message : String(exc));
    } finally {
      setSaving(false);
    }
  }

  const maxLen = job.options.max_len;
  // `durationWarning` decides WHETHER to warn — it mirrors the server's rule —
  // but writes developer English, so the words shown come from the dictionary.
  const warningText = (clip: ClipModel) => {
    if (!durationWarning(clip, maxLen)) return null;
    return clip.end - clip.start <= 0 ? p.endBeforeStart : p.tooLong(maxLen);
  };
  const warnings = draft.reduce((n, clip) => n + (warningText(clip) ? 1 : 0), 0);
  const picked = draft.reduce((total, clip) => total + Math.max(0, clip.end - clip.start), 0);

  return (
    <div className="card">
      <div className="card-head">
        <h2 className="card-title">{p.title}</h2>
        <p className="card-sub">{p.sub}</p>
      </div>

      {!editable && (
        <div className="banner banner-warn">
          <Icon name="clock" />
          <span>{p.locked}</span>
        </div>
      )}
      {snapped && (
        <div className="banner banner-info" role="status">
          <Icon name="check" />
          <span>{p.snapped}</span>
        </div>
      )}

      <div className="card-body">
        <table className="plan">
          <thead>
            <tr>
              <th>#</th>
              <th>{p.colStart}</th>
              <th>{p.colEnd}</th>
              <th>{p.colLength}</th>
              <th>{p.colTitle}</th>
              <th title={p.colScoreTip}>{p.colScore}</th>
              <th><span className="visually-hidden">{p.colActions}</span></th>
            </tr>
          </thead>
          <tbody>
            {draft.map((clip, i) => {
              const warning = warningText(clip);
              return (
                <tr key={i}>
                  <td className="plan-idx mono">{String(i + 1).padStart(2, "0")}</td>
                  <td className="plan-num">
                    <input type="number" lang="en" step={0.01} min={0} value={clip.start} dir="ltr"
                      aria-label={p.startAria(i + 1)}
                      disabled={!editable}
                      onChange={(e) => update(i, { start: Number(e.target.value) })} />
                  </td>
                  <td className="plan-num">
                    <input type="number" lang="en" step={0.01} min={0} value={clip.end} dir="ltr"
                      aria-label={p.endAria(i + 1)}
                      disabled={!editable}
                      onChange={(e) => update(i, { end: Number(e.target.value) })} />
                  </td>
                  <td className="plan-num">
                    {formatSeconds(Math.max(0, clip.end - clip.start))}
                    {warning && <div className="plan-warn">{warning}</div>}
                  </td>
                  <td>
                    <input value={clip.title} dir="auto" disabled={!editable}
                      aria-label={p.titleAria(i + 1)}
                      title={clip.hook ? `${clip.hook}
${clip.why}` : undefined}
                      onChange={(e) => update(i, { title: e.target.value })} />
                  </td>
                  <td className="plan-score mono" title={p.colScoreTip}>{clip.score.toFixed(2)}</td>
                  <td>
                    <div className="row row-tight">
                      <button className="btn btn-sm btn-icon" disabled={!editable || i === 0}
                        aria-label={p.up(i + 1)} title={p.up(i + 1)}
                        onClick={() => move(i, -1)}><Icon name="arrowUp" size={14} /></button>
                      <button className="btn btn-sm btn-icon" disabled={!editable || i === draft.length - 1}
                        aria-label={p.down(i + 1)} title={p.down(i + 1)}
                        onClick={() => move(i, 1)}><Icon name="arrowDown" size={14} /></button>
                      <button className="btn btn-sm btn-icon btn-danger" disabled={!editable}
                        aria-label={p.remove(i + 1)} title={p.remove(i + 1)}
                        onClick={() => remove(i)}><Icon name="trash" size={14} /></button>
                    </div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      <p className="field-help">{p.help}</p>

      {/* Only a Finished job draws these. On any other job they still travel
          back unchanged with the rest of the clip. */}
      {job.options.finish === "template" && draft.length > 0 && (
        <BigLines clips={draft} editable={editable} onChange={replace} />
      )}

      <div className="sticky-bar">
        <div className={`sticky-bar-status ${warnings > 0 ? "is-error" : ""}`}>
          <span className="status-dot" aria-hidden="true" />
          <span>
            {draft.length === 0
              ? p.empty
              : <>
                  {p.status(draft.length, formatSeconds(picked))}
                  {warnings > 0 && p.statusLong(warnings, maxLen)}
                </>}
          </span>
        </div>
        <div className="sticky-bar-actions">
          <button className="btn btn-ghost" disabled={!editable}
            onClick={() => {
              setDraft(job.clips.map((clip) => ({ ...clip })));
              setSnapped(false);
            }}>
            {p.undo}
          </button>
          <button className="btn" disabled={!editable} onClick={add}>
            <Icon name="plus" size={16} />
            {p.add}
          </button>
          <button className="btn btn-primary" disabled={!editable || saving} onClick={save}>
            {saving ? t.common.saving : p.save}
          </button>
        </div>
      </div>
    </div>
  );
}
