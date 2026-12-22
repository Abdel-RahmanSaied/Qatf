import { useCallback, useRef, useState } from "react";
import type { DragEvent, KeyboardEvent } from "react";
import { useNavigate } from "react-router-dom";
import {
  createJobFromPath,
  createJobFromUrl,
  health,
  uploadJob,
  uploadThumbnail,
} from "../../api/client";
import { usePolling } from "../../api/poll";
import { DEFAULT_OPTIONS } from "../../api/types";
import type { JobOptions } from "../../api/types";
import { HealthBanner } from "../../components/HealthBanner";
import { Icon } from "../../components/Icon";
import type { IconName } from "../../components/Icon";
import { KindField } from "../../components/options/KindField";
import { OptionsForm } from "../../components/OptionsForm";
import { PageHeader } from "../../components/PageHeader";
import { ThumbnailChoice } from "../../components/ThumbnailField";
import { useToast } from "../../components/Toasts";
import { useI18n } from "../../i18n/I18nProvider";
import { formatBytes } from "../../lib/format";
import { optionsForWire, validateOptions } from "../../lib/rules";
import { problemText } from "../../lib/display";
import { holdThumbnail } from "../../lib/heldThumbnail";
import type { ThumbnailFailed } from "../../lib/heldThumbnail";
import "./NewJobPage.css";

type Source = "upload" | "url" | "path";

const SOURCES: { key: Source; icon: IconName }[] = [
  { key: "upload", icon: "upload" },
  { key: "url", icon: "link" },
  { key: "path", icon: "folder" },
];

export default function NewJobPage() {
  const { t, languageName } = useI18n();
  const tn = t.newJob;
  const [source, setSource] = useState<Source>("upload");
  const [options, setOptions] = useState<JobOptions>({ ...DEFAULT_OPTIONS });
  const [file, setFile] = useState<File | null>(null);
  const [srt, setSrt] = useState<File | null>(null);
  const [dragging, setDragging] = useState(false);
  const [url, setUrl] = useState("");
  const [path, setPath] = useState("");
  const [mediaRoot, setMediaRoot] = useState<string | null>(null);
  // null until the server has answered, and again when it stops answering:
  // "not known" is not "not running".
  const [motionReady, setMotionReady] = useState<boolean | null>(null);
  const [progress, setProgress] = useState<number | null>(null);
  // A promo's thumbnail, and how much of it was sent once there is a job.
  const [thumbnail, setThumbnail] = useState<File | null>(null);
  const [thumbSent, setThumbSent] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const picker = useRef<HTMLInputElement>(null);
  const srtPicker = useRef<HTMLInputElement>(null);
  const sourceButtons = useRef<(HTMLButtonElement | null)[]>([]);
  const navigate = useNavigate();
  const { push } = useToast();

  const refreshHealth = useCallback(async () => {
    try {
      const info = await health();
      setMediaRoot(info.media_root);
      setMotionReady(info.motion_ready);
    } catch {
      // HealthBanner reports unreachability; the path hint just stays generic
      setMotionReady(null);
    }
  }, []);
  // As often as the banner: somebody who has just started the motion service is
  // looking at a disabled choice until the next answer.
  usePolling(refreshHealth, 30_000);

  const errors = validateOptions(options);
  const errorCount = Object.keys(errors).length;
  const isPromo = options.kind === "promo";
  const p = t.promo;

  /** The job exists by now and goes on without the picture, so a failure here is
   * carried to its page, with the file, and never stops anything. */
  async function sendThumbnail(jobId: string, picture: File): Promise<ThumbnailFailed | null> {
    setThumbSent(0);
    try {
      await uploadThumbnail(jobId, picture, setThumbSent);
      return null;
    } catch (exc) {
      holdThumbnail(jobId, picture);
      return { thumbnailFailed: problemText(exc, t) };
    }
  }

  async function submit() {
    if (errorCount) {
      push(tn.toastFix);
      return;
    }
    setBusy(true);
    const sent = optionsForWire(options);
    try {
      let job;
      if (source === "upload") {
        if (!file) {
          push(tn.toastFile);
          return;
        }
        setProgress(0);
        job = await uploadJob(file, sent, setProgress, srt);
      } else if (source === "url") {
        job = await createJobFromUrl(url.trim(), sent);
      } else {
        job = await createJobFromPath(path.trim(), sent);
      }
      const state = isPromo && thumbnail ? await sendThumbnail(job.id, thumbnail) : null;
      push(tn.toastStarted, "ok");
      navigate(`/jobs/${job.id}`, { state });
    } catch (exc) {
      push(problemText(exc, t));
    } finally {
      setBusy(false);
      setProgress(null);
      setThumbSent(null);
    }
  }

  // A radio group moves with the arrow keys and is ONE tab stop, which is what
  // a keyboard user expects from three mutually exclusive choices. In RTL the
  // horizontal arrows swap meaning, as they do in every native radio group.
  function onSourceKey(e: KeyboardEvent<HTMLDivElement>) {
    const rtl = t.dir === "rtl";
    const forward = ["ArrowDown", rtl ? "ArrowLeft" : "ArrowRight"];
    const back = ["ArrowUp", rtl ? "ArrowRight" : "ArrowLeft"];
    if (!forward.includes(e.key) && !back.includes(e.key)) return;
    e.preventDefault();
    const step = forward.includes(e.key) ? 1 : -1;
    const at = SOURCES.findIndex((s) => s.key === source);
    const next = (at + step + SOURCES.length) % SOURCES.length;
    setSource(SOURCES[next].key);
    sourceButtons.current[next]?.focus();
  }

  function chooseFiles(files: FileList | null, subtitlesOnly = false) {
    if (busy || !files?.length) return;
    const all = Array.from(files);
    const tracks = all.filter((f) => /\.srt$/i.test(f.name));
    const videos = all.filter((f) => !tracks.includes(f));
    const track = tracks[0];
    if (tracks.length > 1 || videos.length > 1) {
      push(tn.srtCount);
      return;
    }
    if ((subtitlesOnly && !track) || (track && (!track.size || track.size > 2 * 1024 * 1024))) {
      push(tn.srtInvalid);
      return;
    }
    if (videos[0]) {
      if (file) setSrt(null);
      setFile(videos[0]);
    }
    if (track) setSrt(track);
  }

  // Drag state is set on dragover and cleared only when the pointer actually
  // leaves the zone — a child element's dragleave would otherwise flicker it.
  function onDragOver(e: DragEvent<HTMLDivElement>) {
    e.preventDefault();
    if (!dragging) setDragging(true);
  }
  function onDragLeave(e: DragEvent<HTMLDivElement>) {
    const next = e.relatedTarget as Node | null;
    if (next && e.currentTarget.contains(next)) return;
    setDragging(false);
  }
  function onDrop(e: DragEvent<HTMLDivElement>) {
    e.preventDefault();
    setDragging(false);
    chooseFiles(e.dataTransfer.files);
  }
  function onZoneKey(e: KeyboardEvent<HTMLDivElement>) {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      picker.current?.click();
    }
  }

  const sourceReady =
    source === "upload" ? file !== null :
    source === "url" ? url.trim() !== "" :
    path.trim() !== "";

  const status =
    thumbSent !== null ? `${p.sendingThumb} ${p.thumbUploading(Math.round(thumbSent * 100))}` :
    errorCount ? tn.needFix(errorCount) :
    !sourceReady ? (source === "upload" ? tn.needFile : source === "url" ? tn.needUrl : tn.needPath) :
    tn.ready;

  const sourceLabel =
    source === "upload" ? (file ? file.name : tn.sumNoFile) :
    source === "url" ? (url.trim() || tn.sumNoUrl) :
    (path.trim() || tn.sumNoPath);

  const sourceText: Record<Source, { title: string; body: string }> = {
    upload: { title: tn.upload, body: tn.uploadSub },
    url: { title: tn.url, body: tn.urlSub },
    path: { title: tn.path, body: tn.pathSub },
  };

  const o = t.options;
  const captionStyle = options.caption_style ?? DEFAULT_OPTIONS.caption_style ?? "box";
  const reframe =
    options.reframe === "blur" ? o.reframeBlurShort :
    options.reframe === "track" ? o.reframeTrackShort :
    o.reframeCropShort;

  return (
    <div className="page">
      <PageHeader eyebrow={tn.eyebrow} title={tn.title} lede={isPromo ? p.lede : tn.lede} />
      <HealthBanner />

      <div className="compose">
        <div className="compose-main">
          <section className="step" aria-labelledby="step-kind">
            <div className="step-head">
              <span className="step-num" aria-hidden="true">1</span>
              <div>
                <h2 className="step-title" id="step-kind">{p.kindTitle}</h2>
                <p className="step-sub">{p.kindSub}</p>
              </div>
            </div>
            <KindField value={options.kind} motionReady={motionReady}
              onChange={(kind) => setOptions((current) => ({ ...current, kind }))} />
          </section>

          <section className="step" aria-labelledby="step-source">
            <div className="step-head">
              <span className="step-num" aria-hidden="true">2</span>
              <div>
                <h2 className="step-title" id="step-source">{tn.step1}</h2>
                <p className="step-sub">{tn.step1Sub}</p>
              </div>
            </div>

            <div className="source-grid" role="radiogroup" aria-label={tn.sourceGroup}
              onKeyDown={onSourceKey}>
              {SOURCES.map((s, i) => (
                <button
                  key={s.key}
                  ref={(el) => { sourceButtons.current[i] = el; }}
                  type="button"
                  role="radio"
                  aria-checked={source === s.key}
                  tabIndex={source === s.key ? 0 : -1}
                  className={source === s.key ? "source-card active" : "source-card"}
                  onClick={() => setSource(s.key)}
                >
                  <span className="source-icon" aria-hidden="true">
                    <Icon name={s.icon} size={20} />
                  </span>
                  <span className="source-title">{sourceText[s.key].title}</span>
                  <span className="source-body">{sourceText[s.key].body}</span>
                </button>
              ))}
            </div>

            <div className="panel">
              {source === "upload" && (
                <div>
                  <div
                    className={`dropzone ${dragging ? "is-dragging" : ""} ${file ? "has-file" : ""}`}
                    role="button"
                    tabIndex={0}
                    aria-label={tn.dropAria}
                    onClick={() => picker.current?.click()}
                    onKeyDown={onZoneKey}
                    onDragOver={onDragOver}
                    onDragLeave={onDragLeave}
                    onDrop={onDrop}>
                    <span className="dropzone-icon" aria-hidden="true">
                      <Icon name="upload" size={24} />
                    </span>
                    <div className="dropzone-title">{dragging ? tn.dropRelease : tn.dropTitle}</div>
                    <div className="dropzone-hint">{tn.dropHint}</div>
                  </div>
                  <input ref={picker} id="src-file" type="file" hidden multiple disabled={busy}
                    accept="video/*,.mkv,.mov,.m4v,.srt"
                    onChange={(e) => { chooseFiles(e.target.files); e.target.value = ""; }} />
                  {file && (
                    <div className="file-pill">
                      <Icon name="film" size={16} />
                      <span className="truncate" dir="auto">{file.name}</span>
                      <span className="mono muted">{formatBytes(file.size)}</span>
                      <button type="button" className="btn btn-ghost btn-sm btn-icon"
                        disabled={busy} aria-label={tn.remove(file.name)}
                        onClick={() => { setFile(null); setSrt(null); }}>
                        <Icon name="x" size={14} />
                      </button>
                    </div>
                  )}
                  <div className="srt-row">
                    <div>
                      <strong>{tn.srtLabel}</strong>
                      <p className="dropzone-hint" id="srt-hint">{tn.srtHint}</p>
                    </div>
                    <input ref={srtPicker} id="src-srt" type="file" hidden accept=".srt"
                      onChange={(e) => { chooseFiles(e.target.files, true); e.target.value = ""; }} />
                    <button type="button" className="btn btn-sm" aria-describedby="srt-hint"
                      disabled={busy} onClick={() => srtPicker.current?.click()}>
                      <Icon name="text" size={16} />
                      {srt ? tn.srtChange : tn.srtAdd}
                    </button>
                  </div>
                  {srt && (
                    <div className="file-pill" role="status">
                      <Icon name="text" size={16} />
                      <span className="truncate" dir="auto">{srt.name}</span>
                      <span className="mono muted">{formatBytes(srt.size)}</span>
                      <button type="button" className="btn btn-ghost btn-sm btn-icon"
                        disabled={busy} aria-label={tn.remove(srt.name)} onClick={() => setSrt(null)}>
                        <Icon name="x" size={14} />
                      </button>
                    </div>
                  )}
                  {progress !== null && (
                    <div className="field">
                      <div className="progress"><div style={{ width: `${progress * 100}%` }} /></div>
                      <div className="field-help mono">{tn.uploaded(Math.round(progress * 100))}</div>
                    </div>
                  )}
                </div>
              )}

              {source === "url" && (
                <div className="field field-flush">
                  <label className="field-label" htmlFor="src-url">{tn.urlLabel}</label>
                  <input id="src-url" type="url" inputMode="url" autoComplete="off" dir="ltr"
                    placeholder="https://youtu.be/…" value={url}
                    aria-describedby={isPromo ? "src-url-help src-url-note" : "src-url-help"}
                    onChange={(e) => setUrl(e.target.value)} />
                  <div className="field-help" id="src-url-help">{tn.urlHelp}</div>
                  {isPromo && (
                    <p className="link-note" id="src-url-note">
                      <Icon name="info" size={16} />
                      <span>{p.linkNote}</span>
                    </p>
                  )}
                </div>
              )}

              {source === "path" && (
                <div className="field field-flush">
                  <label className="field-label" htmlFor="src-path">{tn.pathLabel}</label>
                  <input id="src-path" autoComplete="off" spellCheck={false} dir="ltr"
                    placeholder="talks/keynote.mov" value={path}
                    aria-describedby="src-path-help"
                    onChange={(e) => setPath(e.target.value)} />
                  <div className="field-help" id="src-path-help">{tn.pathHelp(mediaRoot)}</div>
                </div>
              )}
            </div>
          </section>

          <section className="step" aria-labelledby="step-options">
            <div className="step-head">
              <span className="step-num" aria-hidden="true">3</span>
              <div>
                <h2 className="step-title" id="step-options">{tn.step2}</h2>
                <p className="step-sub">{tn.step2Sub}</p>
              </div>
            </div>
            <OptionsForm value={options} onChange={setOptions} errors={errors}
              motionReady={motionReady}
              thumbnail={<ThumbnailChoice file={thumbnail} onChange={setThumbnail}
                fromLink={source === "url"} />} />
          </section>
        </div>

        {/* The summary follows the reader down the page on wide screens, so
            what is about to run is always in view next to the button that
            runs it. On narrow screens it drops below the form. */}
        <aside className="compose-aside" aria-label={tn.summaryTitle}>
          <div className="summary">
            <div className="summary-title">{tn.summaryTitle}</div>
            <ol className={isPromo ? "summary-list is-promo" : "summary-list"}>
              <li>
                <span className="summary-k">{tn.sumVideo}</span>
                <span className="summary-v truncate" dir="auto" title={sourceLabel}>{sourceLabel}</span>
              </li>
              <li>
                <span className="summary-k">{tn.sumText}</span>
                <span className="summary-v">
                  {source === "upload" && srt && <span dir="ltr">SRT · </span>}
                  {languageName(options.language) ?? o.autoLanguage} ·{" "}
                  <span className="mono">{options.whisper}</span>
                </span>
              </li>
              {isPromo ? (
                <>
                  <li>
                    <span className="summary-k">{p.sumPromo}</span>
                    <span className="summary-v">{p.sumPromoValue(options.promo_seconds)}</span>
                  </li>
                  <li>
                    <span className="summary-k">{p.sumThumb}</span>
                    <span className="summary-v truncate" dir="auto" title={thumbnail?.name}>
                      {thumbnail ? thumbnail.name : p.sumThumbNone}
                    </span>
                  </li>
                </>
              ) : (
                <>
                  <li>
                    <span className="summary-k">{tn.sumClips}</span>
                    <span className="summary-v">
                      {tn.sumClipsValue(options.clips, options.min_len, options.max_len)}
                    </span>
                  </li>
                  <li>
                    <span className="summary-k">{tn.sumLook}</span>
                    <span className="summary-v">
                      {options.finish === "template" ? o.templates[options.template].name : o.finishCaptions}
                    </span>
                  </li>
                  <li>
                    <span className="summary-k">{tn.sumCaptions}</span>
                    <span className="summary-v">
                      {!options.captions ? tn.sumNoCaptions
                        : options.finish === "template" ? o.captionsFinished
                        : (o.styles[captionStyle] ?? captionStyle)}
                    </span>
                  </li>
                </>
              )}
              <li>
                <span className="summary-k">{tn.sumQuality}</span>
                <span className="summary-v">
                  {reframe} · <span className="mono">{options.resolution}</span>
                </span>
              </li>
              <li>
                <span className="summary-k">{tn.sumThen}</span>
                <span className="summary-v">
                  {isPromo ? p.sumStop : options.auto_render ? tn.sumRender : tn.sumStop}
                </span>
              </li>
            </ol>
          </div>
        </aside>
      </div>

      <div className="sticky-bar">
        <div className={`sticky-bar-status truncate ${errorCount ? "is-error" : sourceReady ? "is-ready" : ""}`}>
          <span className="status-dot" aria-hidden="true" />
          {status}
        </div>
        <div className="sticky-bar-actions">
          <button className="btn btn-primary btn-lg" disabled={busy || !sourceReady}
            onClick={submit}>
            {busy ? tn.starting : <>{tn.start} <Icon name="arrowRight" /></>}
          </button>
        </div>
      </div>
    </div>
  );
}
