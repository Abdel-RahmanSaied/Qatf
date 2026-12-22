import { useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import { thumbnailUrl, uploadThumbnail } from "../api/client";
import type { JobResponse } from "../api/types";
import { useI18n } from "../i18n/I18nProvider";
import { problemText } from "../lib/display";
import { dropThumbnail, heldThumbnail } from "../lib/heldThumbnail";
import { thumbnailTooBig } from "../lib/promo";
import { Icon } from "./Icon";
import "./ThumbnailField.css";
import { useToast } from "./Toasts";

interface PickerProps {
  id: string;
  /** What to show, or null for "none yet". */
  src: string | null;
  /** The picture is still on this computer, so nobody has checked it. */
  local?: boolean;
  disabled?: boolean;
  /** 0 to 1 while it is being sent. */
  progress?: number | null;
  onPick: (file: File) => void;
  onRemove?: () => void;
  children?: ReactNode;
}

/** The picture with a button beside it. Whoever uses it decides what a pick does. */
function ThumbnailPicker({
  id, src, local = false, disabled = false, progress = null, onPick, onRemove, children,
}: PickerProps) {
  const { t } = useI18n();
  const p = t.promo;
  const input = useRef<HTMLInputElement>(null);
  const [tooBig, setTooBig] = useState(false);
  // Remembered per address, so a new picture gets its own chance.
  const [broken, setBroken] = useState<string | null>(null);
  const shown = src !== null && broken !== src;
  const percent = progress === null ? null : Math.round(progress * 100);

  return (
    <div className="thumb-field">
      <div className={shown ? "thumb-frame" : "thumb-frame is-empty"}>
        {shown
          ? <img src={src} alt={p.thumbAlt} onError={() => setBroken(src)} />
          : <><Icon name="image" size={22} /><span>{p.thumbNoneYet}</span></>}
      </div>
      <div className="thumb-side">
        <input ref={input} id={id} type="file" hidden accept="image/png,image/jpeg,image/webp"
          onChange={(e) => {
            const file = e.target.files?.[0];
            // Emptied at once, or picking the same file again would say nothing.
            e.target.value = "";
            if (!file) return;
            setTooBig(thumbnailTooBig(file));
            if (!thumbnailTooBig(file)) onPick(file);
          }} />
        <div className="row">
          <button type="button" className="btn" disabled={disabled || percent !== null}
            aria-describedby={`${id}-hint`} onClick={() => input.current?.click()}>
            <Icon name="upload" size={16} />
            {src ? p.thumbReplace : p.thumbChoose}
          </button>
          {onRemove && src && (
            <button type="button" className="btn btn-ghost" disabled={disabled} onClick={onRemove}>
              {p.thumbRemove}
            </button>
          )}
        </div>
        <div className="field-help" id={`${id}-hint`}>{p.thumbHint}</div>
        {tooBig && <div className="field-error" role="alert">{p.thumbTooBig}</div>}
        {local && src && !shown && <div className="field-error" role="alert">{p.thumbUnreadable}</div>}
        {percent !== null && (
          <>
            <div className="progress progress-slim" role="progressbar" aria-label={p.thumbTitle}
              aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent}>
              <div style={{ width: `${percent}%` }} />
            </div>
            <div className="field-help">{p.thumbUploading(percent)}</div>
          </>
        )}
        {children}
      </div>
    </div>
  );
}

interface ChoiceProps {
  file: File | null;
  onChange: (file: File | null) => void;
  fromLink: boolean;
}

/** On New job: only chosen here, and sent once there is a job to send it to. */
export function ThumbnailChoice({ file, onChange, fromLink }: ChoiceProps) {
  const { t } = useI18n();
  const p = t.promo;
  const [src, setSrc] = useState<string | null>(null);
  useEffect(() => {
    if (!file) {
      setSrc(null);
      return;
    }
    const href = URL.createObjectURL(file);
    setSrc(href);
    return () => URL.revokeObjectURL(href);
  }, [file]);

  return (
    <section className="fieldset thumb-set">
      <h3 className="fieldset-title">{p.thumbTitle}</h3>
      <p className="thumb-about">{p.thumbSub} {fromLink ? p.thumbLinkNote : p.thumbNone}</p>
      <ThumbnailPicker id="new-thumbnail" src={src} local onPick={onChange}
        onRemove={() => onChange(null)} />
    </section>
  );
}

interface JobProps {
  job: JobResponse;
  /** Why the one chosen on New job did not arrive. */
  failed: string | null;
  onUploaded: () => void;
}

/** On the job's page: sent as soon as it is chosen. It is not part of the plan, so
 * *Save plan* has nothing to do with it. */
export function JobThumbnail({ job, failed, onUploaded }: JobProps) {
  const { t } = useI18n();
  const p = t.promo;
  const { push } = useToast();
  const [version, setVersion] = useState(0);
  const [progress, setProgress] = useState<number | null>(null);
  const [problem, setProblem] = useState<string | null>(failed);
  const [retry, setRetry] = useState<File | null>(() => heldThumbnail(job.id));
  const rendering = job.state === "rendering";

  async function send(file: File) {
    setProblem(null);
    setProgress(0);
    try {
      await uploadThumbnail(job.id, file, setProgress);
      setRetry(null);
      dropThumbnail(job.id);
      // The address never changes, so an image already on the page needs a new query.
      setVersion((n) => n + 1);
      push(p.thumbSaved, "ok");
      onUploaded();
    } catch (exc) {
      setRetry(file);
      setProblem(problemText(exc, t));
    } finally {
      setProgress(null);
    }
  }

  return (
    <section className="card anchor" id="thumbnail" aria-labelledby="thumbnail-title">
      <div className="card-head">
        <h2 className="card-title" id="thumbnail-title">{p.thumbTitle}</h2>
      </div>
      <p className="thumb-about">
        {p.thumbSub} {!job.has_thumbnail && p.thumbNone} {p.thumbInstant}
      </p>
      <ThumbnailPicker id="job-thumbnail" disabled={rendering} progress={progress} onPick={send}
        src={job.has_thumbnail ? `${thumbnailUrl(job.id)}?v=${version}` : null}>
        {problem && (
          <div className="thumb-problem" role="alert">
            <div className="field-error">
              <span>{p.thumbFailed} <span dir="auto">{problem}</span></span>
            </div>
            {retry && (
              <button type="button" className="btn btn-sm" disabled={rendering}
                onClick={() => send(retry)}>
                {p.retry}
              </button>
            )}
          </div>
        )}
        {rendering && <div className="field-help">{p.thumbBusy}</div>}
        {job.state === "done" && <div className="field-help">{p.thumbAgain}</div>}
      </ThumbnailPicker>
    </section>
  );
}
