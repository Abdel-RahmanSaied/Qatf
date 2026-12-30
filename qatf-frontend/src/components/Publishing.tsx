import { createContext, useContext, useEffect, useRef, useState } from "react";
import type { FormEvent, ReactNode } from "react";
import { Link, useLocation } from "react-router-dom";
import { clipUrl, publications, publish, youtubeConnection } from "../api/client";
import type { ClipOutput, JobResponse, PublicationReceipt, YouTubeConnection } from "../api/types";
import { useI18n } from "../i18n/I18nProvider";
import { problemText } from "../lib/display";
import { candidates, initialSlot, validMetadata, visibilityFields } from "../lib/publishing";
import type { Visibility } from "../lib/publishing";
import { Icon } from "./Icon";
import { BatchSchedule, ScheduleActions, SyncButton } from "./YouTubeSchedule";
import "./Publishing.css";

type Channel = NonNullable<YouTubeConnection["channel"]>;
type Selection = { file: ClipOutput; title: string; channel: Channel; retry: boolean };

const Context = createContext<{
  receipts: PublicationReceipt[];
  channel: Channel;
  open: (selection: Selection) => void;
  reload: () => void;
} | null>(null);

/** One poll per job, independent of the render loop (already stopped at done). */
export function Publishing({ job, children }: { job: JobResponse; children: ReactNode }) {
  const { t } = useI18n();
  const [items, setItems] = useState<PublicationReceipt[]>([]);
  const [connection, setConnection] = useState<YouTubeConnection | null>(null);
  const [selection, setSelection] = useState<Selection | null>(null);
  const [refresh, setRefresh] = useState(0);
  const [failed, setFailed] = useState(false);
  const [batch, setBatch] = useState(false);
  const day = useLocation().state?.scheduleDay;
  const reload = () => setRefresh(n => n + 1);
  const p = t.publishing;
  const ready = job.state === "done" && job.outputs.length > 0;
  const channel = ready && connection?.configured ? connection.channel : null;
  const clips = channel && !job.promo ? candidates(job, items) : [];

  useEffect(() => {
    let active = true;
    let timer: number;
    setSelection(null);
    setBatch(false);
    setFailed(false);
    setConnection(null);
    setItems([]);
    if (!ready) return;
    async function load() {
      try {
        const info = await youtubeConnection();
        const rows = info.channel ? await publications(job.id) : [];
        if (!active) return;
        setItems(rows);
        setConnection(info);
        setFailed(false);
        if (rows.some((row) => row.state === "uploading" || row.state === "updating")) {
          timer = window.setTimeout(load, 2000);
        }
      } catch {
        if (active) setFailed(true);
      }
    }
    void load();
    return () => { active = false; window.clearTimeout(timer); };
  }, [job.id, job.render_id, ready, refresh]);

  return (
    <Context.Provider value={channel ? {
      receipts: items, channel, open: setSelection, reload,
    } : null}>
      {ready && connection && (!connection.configured || !connection.channel) && (
        <div className="yt-invite">
          <span>{t.publishing.intro}</span>
          <Link className="btn btn-sm" to="/settings#youtube">
            <Icon name="link" size={16} />{t.publishing.connect}
          </Link>
        </div>
      )}
      {channel && <div className="yt-invite">
        <span className="yt-connected"><Icon name="check" size={16} /><bdi>{channel.title}</bdi></span>
        {!channel.can_manage && <Link to="/settings#youtube">{p.reconnect}</Link>}
        <Link to="/calendar" className="btn btn-sm btn-ghost">{p.calendar}</Link>
        {items.some(row => row.remote_id) && <SyncButton channel={channel} refresh={reload} />}
        {clips.length > 1 && <button type="button" className="btn btn-primary btn-sm"
          onClick={() => setBatch(true)}><Icon name="clock" size={16} />{p.batch}</button>}
      </div>}
      {batch && channel && <BatchSchedule job={job} clips={clips} day={day} channel={channel}
        close={() => setBatch(false)} refresh={reload} />}
      {failed &&
        <button className="btn btn-sm" onClick={() => setRefresh((n) => n + 1)}>
          {t.publishing.retryLoad}
        </button>}
      {children}
      {ready && selection &&
        <UploadDialog selection={selection} job={job} close={() => setSelection(null)}
          sent={() => setRefresh((n) => n + 1)} />}
    </Context.Provider>
  );
}

export function PublishButton({ file, title }: { file: ClipOutput; title: string }) {
  const context = useContext(Context);
  const { t, lang } = useI18n();
  const p = t.publishing;
  if (!context) return null;
  const { receipts, channel, open, reload } = context;
  const row = receipts.find((r) => r.name === file.name && r.platform === "youtube");
  if (row?.state === "uploading")
    return <span className="yt-status" role="status"><Icon name="upload" size={16} />{p.uploading}</span>;
  if (row?.state === "updating") return <span className="yt-status" role="status">{p.updating}</span>;
  if (row?.remote_id) {
    const scheduled = row.state === "uploaded" ? row.publish_at : null;
    return (
      <div className="yt-result" role="status">
        <a href={`https://youtu.be/${encodeURIComponent(row.remote_id)}`} target="_blank" rel="noreferrer">
          <Icon name={scheduled ? "clock" : "check"} size={16} />{" "}
          {scheduled ? (Date.parse(scheduled) <= Date.now() ? p.past : p.scheduled) : p.uploaded} · {p.choose}
        </a>
        {scheduled && <time dateTime={scheduled}>
          {new Date(scheduled).toLocaleString(lang, { dateStyle: "medium", timeStyle: "short" })}
        </time>}
        {!scheduled && row.state === "uploaded" &&
          (row.privacy === "private" || row.privacy === "public" || row.privacy === "unlisted") &&
          <span>{p[row.privacy]}</span>}
        <ScheduleActions key={row.publish_at} channel={channel} row={row} refresh={reload} />
        {row.state === "review" &&
          <a className="yt-error" target="_blank" rel="noreferrer"
            href={`https://studio.youtube.com/video/${encodeURIComponent(row.remote_id)}/edit`}>{p.review}</a>}
      </div>
    );
  }
  return (
    <div className="yt-result">
      {row && <div className="yt-error" role="alert">
        {row.state === "unknown" ? p.unknown : p.failed}
        <div dir="auto">{row.error}</div>
        <Link to="/settings#youtube">{t.app.navSettings}</Link>
      </div>}
      <button type="button" className="btn btn-sm yt-action"
        onClick={() => open({ file, title, channel, retry: row?.state === "unknown" })}>
        <Icon name="upload" size={16} />{row ? p.retry : p.heading}
      </button>
    </div>
  );
}

function UploadDialog({ selection, job, close, sent }: {
  selection: Selection; job: JobResponse; close: () => void; sent: () => void;
}) {
  const { file, channel, retry } = selection;
  const { t } = useI18n();
  const p = t.publishing;
  const dialog = useRef<HTMLDialogElement>(null);
  const sending = useRef(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [title, setTitle] = useState(selection.title);
  const [description, setDescription] = useState("");
  const day = useLocation().state?.scheduleDay;
  const date = typeof day === "string" && /^\d{4}-\d\d-\d\d$/.test(day) ? day : "";
  const [visibility, setVisibility] = useState<Visibility>(date ? "schedule" : "private");
  const [audience, setAudience] = useState("");
  const [synthetic, setSynthetic] = useState(false);
  const actions = { private: p.uploadPrivate, unlisted: p.uploadUnlisted,
    public: p.uploadPublic, schedule: p.uploadScheduled };

  useEffect(() => {
    const node = dialog.current!;
    node.showModal();
    return () => node.close();
  }, []);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (sending.current) return;
    if (!validMetadata(title, description)) return setError(p.invalid);
    const local = new FormData(event.currentTarget).get("publish_at");
    const fields = visibilityFields(visibility, String(local ?? ""));
    if (!fields) return setError(p.future);
    if (!audience) return setError(p.select);
    sending.current = true;
    setBusy(true);
    setError("");
    try {
      await publish(job.id, {
        platform: "youtube", name: file.name, render_id: job.render_id, channel_id: channel.channel_id,
        title, description, ...fields, made_for_kids: audience === "yes",
        contains_synthetic_media: synthetic, retry_unknown: retry,
      });
      sent();
    } catch (e) {
      sending.current = false;
      setBusy(false);
      setError(problemText(e, t));
    }
  }

  return (
    <dialog ref={dialog} className="yt-dialog" aria-labelledby="yt-title"
      onCancel={(e) => { e.preventDefault(); if (!busy) close(); }}>
      <form onSubmit={submit}>
        <header className="yt-dialog-head">
          <div>
            <h2 className="card-title" id="yt-title">{p.heading}</h2>
            <div className="yt-connected"><Icon name="check" size={15} /><bdi>{channel.title}</bdi></div>
          </div>
          <button type="button" className="btn btn-icon btn-ghost" disabled={busy} aria-label={t.app.close}
            onClick={close}><Icon name="x" /></button>
        </header>
        <div className="yt-body">
          <div className="yt-preview">
            <video src={clipUrl(file)} preload="metadata" controls playsInline aria-label={file.name} />
            <span dir="auto">{file.name}</span>
          </div>
          <div className="yt-fields">
            <label>
              <span className="field-label">{p.title}</span>
              <input required dir="auto" value={title} onChange={(e) => setTitle(e.target.value)} />
            </label>
            <label>
              <span className="field-label">{p.description}</span>
              <textarea rows={3} dir="auto" value={description} onChange={(e) => setDescription(e.target.value)} />
            </label>
            <label>
              <span className="field-label">{p.visibility}</span>
              <select value={visibility} onChange={(e) => setVisibility(e.target.value as Visibility)}>
                {(["private", "unlisted", "public", "schedule"] as const).map((v) =>
                  <option key={v} value={v}>{p[v]}</option>)}
              </select>
            </label>
            {visibility === "schedule" && <label className="yt-time">
              <span className="field-label">{p.date}</span>
              <input type="datetime-local" defaultValue={date ? initialSlot(date) : ""} name="publish_at" required dir="ltr" />
              <span className="field-help">{p.zone(Intl.DateTimeFormat().resolvedOptions().timeZone)}</span>
            </label>}
            <label>
              <span className="field-label">{p.audience}</span>
              <select required value={audience} onChange={(e) => setAudience(e.target.value)}>
                <option value="">{p.select}</option>
                <option value="no">{p.no}</option>
                <option value="yes">{p.yes}</option>
              </select>
            </label>
            <label className="switch">
              <input type="checkbox" className="toggle" checked={synthetic}
                onChange={(e) => setSynthetic(e.target.checked)} />{p.synthetic}
            </label>
            {retry && <div>
              <a href="https://studio.youtube.com/" target="_blank" rel="noreferrer">{p.studio}</a>
              <label className="switch"><input type="checkbox" required />{p.checked}</label>
            </div>}
          </div>
        </div>
        <footer className="yt-footer">
          <p>{p.notice} <a href="https://www.youtube.com/t/terms" target="_blank"
            rel="noreferrer">{p.terms}</a> {p.rights}</p>
          <button className="btn btn-primary" type="submit" disabled={busy}>
            <Icon name={visibility === "schedule" ? "clock" : "upload"} size={16} />
            {busy ? p.uploading : actions[visibility]}
          </button>
          {error && <div className="yt-error" dir="auto" role="alert">{error}</div>}
        </footer>
      </form>
    </dialog>
  );
}
