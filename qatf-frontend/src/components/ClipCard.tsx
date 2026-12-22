import { useEffect, useRef } from "react";
import { clipUrl } from "../api/client";
import type { JobResponse } from "../api/types";
import { useI18n } from "../i18n/I18nProvider";
import { fileFor, tileFor } from "../lib/clips";
import type { ClipRow } from "../lib/clips";
import {
  accentMissing, emphasisOf, lineFields, phraseTooLong, setLine,
} from "../lib/emphasis";
import type { DraftClip } from "../lib/emphasis";
import { formatBytes, formatSeconds } from "../lib/format";
import { lengthIssue } from "../lib/rules";
import { ClipStudio } from "./ClipStudio";
import { ClipDownload } from "./ClipDownload";
import { Icon } from "./Icon";
import { PublishButton } from "./Publishing";
import { TimeField } from "./TimeField";
import "./ClipCard.css";

interface Props {
  row: ClipRow;
  /** Its place in the list as it stands now, counted from zero. */
  index: number;
  count: number;
  job: JobResponse;
  editable: boolean;
  /** Put the cursor in the title once, for a clip that was just added. */
  focusTitle: boolean;
  onChange: (change: (clip: DraftClip) => DraftClip) => void;
  onMove: (delta: number) => void;
  onRemove: () => void;
}

/** One clip, whole: its video once it is made, and everything that can be
 * changed about it.
 *
 * The video is shown only when the file is known to be this clip's (see
 * `fileFor`). The big lines are text only, on purpose: the server finds each
 * phrase in the clip's own words at every render and takes its time from
 * there, so there is no time here to show and none to ask for. */
export function ClipCard({
  row, index, count, job, editable, focusTitle, onChange, onMove, onRemove,
}: Props) {
  const { t } = useI18n();
  const p = t.plan;
  const { clip } = row;
  const n = index + 1;
  const id = `clip-${row.id}`;
  const title = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!focusTitle) return;
    title.current?.focus();
    title.current?.select();
  }, [focusTitle]);

  const tile = tileFor(row.origin, job.state, job.outputs);
  const file = fileFor(row.origin, job.state, job.outputs);
  const issue = lengthIssue(clip, job.options.min_len, job.options.max_len);
  const issueText =
    issue === "order" ? p.endBeforeStart :
    issue === "short" ? p.tooShort(job.options.min_len) :
    issue === "long" ? p.tooLong(job.options.max_len) : null;

  return (
    <li className={tile ? "clip-card has-media" : "clip-card"}>
      <div className="clip-card-head">
        <span className="clip-card-idx mono" aria-hidden="true">{String(n).padStart(2, "0")}</span>
        <div className="field field-flush clip-card-title">
          <label className="field-label" htmlFor={`${id}-title`}>{p.titleLabel}</label>
          <input id={`${id}-title`} ref={title} dir="auto" value={clip.title}
            disabled={!editable} aria-label={p.titleAria(n)}
            onChange={(e) => onChange((c) => ({ ...c, title: e.target.value }))} />
        </div>
        <div className="clip-card-actions">
          <button className="btn btn-icon" disabled={!editable || index === 0}
            aria-label={p.up(n)} title={p.up(n)}
            onClick={() => onMove(-1)}><Icon name="arrowUp" size={16} /></button>
          <button className="btn btn-icon" disabled={!editable || index === count - 1}
            aria-label={p.down(n)} title={p.down(n)}
            onClick={() => onMove(1)}><Icon name="arrowDown" size={16} /></button>
          <button className="btn btn-icon btn-danger" disabled={!editable}
            aria-label={p.remove(n)} title={p.remove(n)}
            onClick={onRemove}><Icon name="trash" size={16} /></button>
        </div>
      </div>

      <div className="clip-card-body">
        {tile && (
          <div className="clip-card-media">
            {file ? (
              <video className="clip-card-video" src={clipUrl(file)} controls
                preload="metadata" playsInline aria-label={p.videoAria(n)} />
            ) : (
              <div className={`clip-tile is-${tile}`}>
                <Icon name={tile === "making" ? "film" : "clock"} size={20} />
                <span>
                  {tile === "making" ? p.tileMaking
                    : tile === "waiting" ? p.tileWaiting : p.tileMissing}
                </span>
              </div>
            )}
            {file && (
              <div className="clip-card-file">
                <div className="clip-name" dir="auto" title={file.name}>{file.name}</div>
                <div className="clip-meta">
                  {/* Latin letters after a number: left to right, or an Arabic
                      page shows "MB 15.4". */}
                  <span dir="ltr">{formatBytes(file.size_bytes)}</span>
                  <ClipDownload output={file} />
                </div>
                <PublishButton file={file} title={clip.title} />
              </div>
            )}
          </div>
        )}

        <div className="clip-card-fields">
          {/* The model's own words, in whatever language it wrote them. */}
          {(clip.hook || clip.why) && (
            <dl className="clip-notes">
              {clip.hook && (
                <div>
                  <dt>{p.hook}</dt>
                  <dd className="clip-hook" dir="auto">{clip.hook}</dd>
                </div>
              )}
              {clip.why && (
                <div>
                  <dt>{p.why}</dt>
                  <dd className="clip-why" dir="auto">{clip.why}</dd>
                </div>
              )}
            </dl>
          )}

          <div className="clip-times">
            <TimeField id={`${id}-start`} label={p.start} ariaLabel={p.startAria(n)}
              value={clip.start} disabled={!editable} badText={p.timeBad}
              onChange={(start) => onChange((c) => ({ ...c, start }))} />
            <TimeField id={`${id}-end`} label={p.end} ariaLabel={p.endAria(n)}
              value={clip.end} disabled={!editable} badText={p.timeBad}
              onChange={(end) => onChange((c) => ({ ...c, end }))} />
            <div className="clip-length">
              <span className="field-label">{p.length}</span>
              <span className="clip-length-value mono" dir="ltr">
                {formatSeconds(clip.end - clip.start)}
              </span>
            </div>
            {clip.score > 0 && (
              <span className="clip-rating" title={p.ratingTip}>
                {p.rating(Math.round(clip.score * 100))}
              </span>
            )}
          </div>

          {issueText && (
            <p className={`clip-issue is-${issue}`}>
              <Icon name="alert" size={16} />
              <span>{issueText}</span>
            </p>
          )}

          {/* Only a Finished job draws these. On any other job they still
              travel back unchanged with the rest of the clip. */}
          {job.options.finish === "template" && (
            <BigLineFields id={id} n={n} clip={clip} editable={editable} onChange={onChange} />
          )}
        </div>
      </div>
      {editable && <ClipStudio job={job} clip={clip} onChange={onChange} />}
    </li>
  );
}

interface LineProps {
  id: string;
  n: number;
  clip: DraftClip;
  editable: boolean;
  onChange: (change: (clip: DraftClip) => DraftClip) => void;
}

/** The words a Finished clip shows large, and the part of its title in colour. */
function BigLineFields({ id, n, clip, editable, onChange }: LineProps) {
  const { t } = useI18n();
  const p = t.plan;
  const fields = lineFields(clip);
  const emphasis = emphasisOf(clip);
  const state =
    emphasis === null ? p.linesAuto :
    emphasis.length === 0 ? p.linesNone : null;
  const missing = accentMissing(clip);

  return (
    <div className="clip-lines">
      {([0, 1] as const).map((which) => {
        const lineId = `${id}-line-${which}`;
        const long = phraseTooLong(fields[which]);
        return (
          <div className="field" key={which}>
            <label className="field-label" htmlFor={lineId}>{p.line(which + 1)}</label>
            <input id={lineId} dir="auto" value={fields[which]} disabled={!editable}
              aria-label={p.lineAria(n, which + 1)}
              aria-invalid={long}
              aria-describedby={[long ? `${lineId}-err` : "", state ? `${id}-lines-state` : ""]
                .filter(Boolean).join(" ") || undefined}
              onChange={(e) => onChange((c) => setLine(c, which, e.target.value))} />
            {long && (
              <div className="field-error" id={`${lineId}-err`} role="alert">{p.lineTooLong}</div>
            )}
          </div>
        );
      })}
      <div className="field">
        <label className="field-label" htmlFor={`${id}-accent`}>{p.accent}</label>
        <input id={`${id}-accent`} dir="auto" value={clip.title_accent ?? ""}
          disabled={!editable} aria-label={p.accentAria(n)}
          aria-describedby={missing ? `${id}-accent-help` : undefined}
          onChange={(e) => onChange((c) => ({ ...c, title_accent: e.target.value }))} />
        {missing && (
          <div className="field-help" id={`${id}-accent-help`}>{p.accentMissing}</div>
        )}
      </div>
      {state && <p className="clip-lines-state" id={`${id}-lines-state`}>{state}</p>}
    </div>
  );
}
