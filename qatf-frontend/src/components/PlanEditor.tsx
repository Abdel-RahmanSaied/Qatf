import { useEffect, useRef, useState } from "react";
import { putPlan } from "../api/client";
import { RUNNING_STATES } from "../api/types";
import type { ClipModel, JobResponse } from "../api/types";
import { ClipCard } from "./ClipCard";
import { DownloadAll } from "./DownloadAll";
import { HarvestStrip } from "./HarvestStrip";
import { Icon } from "./Icon";
import { useToast } from "./Toasts";
import { useI18n } from "../i18n/I18nProvider";
import "./PlanEditor.css";
import { filesFollowList, seedRows } from "../lib/clips";
import type { ClipRow } from "../lib/clips";
import { adoptEmphasis, clipForWire, lineFields, phraseTooLong } from "../lib/emphasis";
import type { DraftClip } from "../lib/emphasis";
import { planChanged } from "../lib/remake";
import { lengthIssue } from "../lib/rules";
import { formatSeconds } from "../lib/format";
import { problemText } from "../lib/display";

interface Props {
  jobId: string;
  job: JobResponse;
  onSaved: () => Promise<void>;
  /** Told whether the list has edits the server does not have yet: making the
   * clips uses the saved list, so the page has to be able to say so. */
  onUnsaved: (unsaved: boolean) => void;
}

/** The clip list: one card per clip, each with its video once it is made.
 *
 * Boundaries typed here are SEMANTIC guesses — the server re-snaps them onto
 * Whisper word times (snap is always true), and the saved response replaces the
 * draft so the user sees where the cuts actually landed. */
export function PlanEditor({ jobId, job, onSaved, onUnsaved }: Props) {
  // Row ids only have to differ, so a counter that never goes back is enough.
  const nextId = useRef(0);
  const seed = (clips: ClipModel[]): ClipRow[] => {
    const rows = seedRows(clips, nextId.current);
    nextId.current += clips.length;
    return rows;
  };

  const [rows, setRows] = useState<ClipRow[]>(() => seed(job.clips));
  const [saving, setSaving] = useState(false);
  const [snapped, setSnapped] = useState(false);
  const [added, setAdded] = useState<number | null>(null);
  const { push } = useToast();
  const { t } = useI18n();
  const p = t.plan;

  // The one thing a poll may put into the draft: big lines the server chose
  // after it was seeded. Anything typed or cleared stays — see adoptEmphasis.
  useEffect(() => {
    setRows((current) => {
      const clips = current.map((row) => row.clip);
      const adopted = adoptEmphasis(clips, job.clips);
      return adopted === clips
        ? current
        : current.map((row, i) => ({ ...row, clip: adopted[i] }));
    });
  }, [job.clips]);

  const draft = rows.map((row) => row.clip);
  const unsaved = planChanged(draft, job.clips);
  useEffect(() => onUnsaved(unsaved), [unsaved, onUnsaved]);

  // Mirror the server's rule, which is `not running` — NOT `planned or done`.
  // `PUT /plan` is accepted on a failed or cancelled job too, and being
  // stricter here locked the plan on exactly the job most likely to need
  // fixing: a failed one, whose Render button was offered while its list sat
  // read-only.
  const editable = !RUNNING_STATES.has(job.state);
  if (job.clips.length === 0) return null;

  // Every edit invalidates the snapped notice: the numbers on screen are no
  // longer the ones the server returned, so the notice would be describing
  // boundaries that no longer exist.
  const edit = (change: (rows: ClipRow[]) => ClipRow[]) => {
    setSnapped(false);
    setRows(change);
  };

  const replace = (id: number, change: (clip: DraftClip) => DraftClip) =>
    edit((current) => current.map((row) =>
      row.id === id ? { ...row, clip: change(row.clip) } : row));

  const move = (id: number, delta: number) =>
    edit((current) => {
      const i = current.findIndex((row) => row.id === id);
      const j = i + delta;
      if (i < 0 || j < 0 || j >= current.length) return current;
      const next = [...current];
      [next[i], next[j]] = [next[j], next[i]];
      return next;
    });

  const remove = (id: number) =>
    edit((current) => current.filter((row) => row.id !== id));

  const add = () => {
    const id = nextId.current++;
    setAdded(id);
    edit((current) => {
      const last = current[current.length - 1]?.clip;
      const start = last ? last.end + 1 : 0;
      return [...current, {
        id,
        origin: null,   // not in the saved list, so no file can be its own
        clip: {
          start, end: start + job.options.min_len,
          title: p.newTitle, hook: "", why: "", score: 0,
          // null, not []: never asked, so the server picks its big lines.
          emphasis: null, title_accent: null,
        },
      }];
    });
  };

  const undo = () => {
    setSnapped(false);
    setRows(seed(job.clips));
  };

  async function save() {
    for (const [i, clip] of draft.entries()) {
      if (!(clip.end > clip.start)) {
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
      setRows(seed(stored));
      setSnapped(true);
      push(p.toastSaved, "ok");
      await onSaved();
    } catch (exc) {
      push(problemText(exc, t));
    } finally {
      setSaving(false);
    }
  }

  const { min_len: minLen, max_len: maxLen } = job.options;
  const issues = draft.map((clip) => lengthIssue(clip, minLen, maxLen));
  const warnings = issues.filter(Boolean).length;
  // Red is for what stops a save. A clip outside the length asked for is still
  // saved and still made, so it is counted in words and not in colour.
  const blocked = issues.includes("order");
  const picked = draft.reduce((total, clip) => total + Math.max(0, clip.end - clip.start), 0);
  // The cards hold the videos only when the files are known to be this list's.
  const made = filesFollowList(job.state) && job.outputs.length > 0;

  return (
    <section className="section clip-list" aria-labelledby="clips-title">
      <div className="section-head">
        <h2 className="section-title" id="clips-title">
          {t.job.clipsTitle(rows.length)}
          {job.state === "rendering" && <em className="section-note"> {t.job.stillMaking}</em>}
        </h2>
        {made && <DownloadAll outputs={job.outputs} />}
      </div>
      <p className="clip-list-sub">{p.sub}</p>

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

      {draft.length > 0 && (
        <figure className="clip-map">
          <HarvestStrip clips={draft} />
          <figcaption className="field-help">{t.job.mapSub}</figcaption>
        </figure>
      )}

      {job.options.finish === "template" && draft.length > 0 && (
        <details className="clip-hint">
          <summary>{p.linesWhat}</summary>
          <p>{p.linesSub} {p.linesHow}</p>
          <p>{p.linesOpening}</p>
        </details>
      )}

      <ol className="clip-cards">
        {rows.map((row, i) => (
          <ClipCard
            key={row.id}
            row={row}
            index={i}
            count={rows.length}
            job={job}
            editable={editable}
            focusTitle={row.id === added}
            onChange={(change) => replace(row.id, change)}
            onMove={(delta) => move(row.id, delta)}
            onRemove={() => remove(row.id)}
          />
        ))}
      </ol>

      <div className="sticky-bar">
        <div className={blocked ? "sticky-bar-status is-error" : "sticky-bar-status"}>
          <span className="status-dot" aria-hidden="true" />
          <span>
            {draft.length === 0
              ? p.empty
              : <>
                  {p.status(draft.length, formatSeconds(picked))}
                  {warnings > 0 && p.statusWarn(warnings)}
                  {unsaved && p.statusUnsaved}
                </>}
          </span>
        </div>
        <div className="sticky-bar-actions">
          <button className="btn btn-ghost" disabled={!editable || !unsaved} onClick={undo}>
            {p.undo}
          </button>
          <button className="btn" disabled={!editable} onClick={add}>
            <Icon name="plus" size={16} />
            {p.add}
          </button>
          {/* Off until something changed: saving sends a finished video back
              to "waiting for your review", and its clips with it. */}
          <button className="btn btn-primary" disabled={!editable || saving || !unsaved} onClick={save}>
            {saving ? t.common.saving : p.save}
          </button>
        </div>
      </div>
    </section>
  );
}
