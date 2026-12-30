import { useEffect, useId, useRef, useState } from "react";
import type { FormEvent, ReactNode } from "react";
import { changeSchedule, scheduleClips, syncYouTube } from "../api/client";
import type { JobResponse, PublicationReceipt, PublishRequest, YouTubeConnection } from "../api/types";
import { useI18n } from "../i18n/I18nProvider";
import { problemText } from "../lib/display";
import { futureTime, initialSlot, localInput, slotAt, validMetadata } from "../lib/publishing";
import { Icon } from "./Icon";
import { useToast } from "./Toasts";
import "./Publishing.css";

type Channel = NonNullable<YouTubeConnection["channel"]>;
type Target = { channel: Channel; refresh: () => void };
type Clip = { name: string; title: string };

export function SyncButton({ channel, refresh }: Target) {
  const { t } = useI18n();
  const p = t.publishing;
  const { push } = useToast();
  const [busy, setBusy] = useState(false);
  async function sync() {
    setBusy(true);
    try {
      const { review } = await syncYouTube(channel.channel_id);
      refresh();
      push(review ? p.syncReview : p.synced, review ? "error" : "ok");
    } catch (e) {
      push(problemText(e, t));
    } finally {
      setBusy(false);
    }
  }
  return <button className="btn btn-sm" type="button" disabled={busy} onClick={sync}>
    {busy ? p.syncing : p.sync}
  </button>;
}

function ScheduleDialog({ title, channel, busy, close, children, submit, action, error, disabled }: {
  title: string; channel: Channel; busy: boolean; close: () => void; children: ReactNode;
  submit: (event: FormEvent<HTMLFormElement>) => void; action: string; error: string; disabled?: boolean;
}) {
  const { t } = useI18n();
  const ref = useRef<HTMLDialogElement>(null);
  const id = useId();
  useEffect(() => {
    const node = ref.current!;
    node.showModal();
    return () => node.close();
  }, []);
  return <dialog className="yt-dialog" ref={ref} aria-labelledby={id}
    onCancel={e => { e.preventDefault(); if (!busy) close(); }}>
    <form onSubmit={submit}>
      <header className="yt-dialog-head">
        <div>
          <h2 id={id} className="card-title">{title}</h2>
          <div className="yt-connected"><Icon name="check" size={15} /><bdi>{channel.title}</bdi></div>
        </div>
        <button className="btn btn-icon btn-ghost" type="button" disabled={busy}
          aria-label={t.app.close} onClick={close}><Icon name="x" /></button>
      </header>
      <fieldset className="yt-fields yt-schedule" disabled={busy}>{children}</fieldset>
      <footer className="yt-footer">
        {error && <div role="alert" className="yt-error" dir="auto">{error}</div>}
        <button className="btn btn-ghost" type="button" disabled={busy} onClick={close}>
          {t.publishing.close}
        </button>
        <button className="btn btn-primary" type="submit" disabled={busy || disabled}>
          <Icon name="clock" size={16} />{action}
        </button>
      </footer>
    </form>
  </dialog>;
}

export function ScheduleActions({ channel, row, refresh, onMoved }: Target & {
  row: PublicationReceipt; onMoved?: (time: string) => void;
}) {
  const { t, lang } = useI18n();
  const p = t.publishing;
  const { push } = useToast();
  const [mode, setMode] = useState<"edit" | "cancel" | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  if (!channel.can_manage || row.state !== "uploaded" || !row.remote_id || row.privacy !== "private"
      || (row.publish_at && Date.parse(row.publish_at) <= Date.now())) return null;
  const { remote_id, publish_at } = row;
  const cancel = mode === "cancel";
  const label = publish_at ? p.editTime : p.setTime;

  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (busy) return;
    const next = cancel ? null : futureTime(String(new FormData(e.currentTarget).get("time")));
    if (!cancel && !next) return setError(p.future);
    if (next && publish_at && Date.parse(next) === Date.parse(publish_at)) {
      setMode(null);
      return;
    }
    setBusy(true);
    try {
      await changeSchedule(channel.channel_id, remote_id, publish_at, next);
      if (next) onMoved?.(next);
      push(cancel ? p.canceled : p.changed, "ok");
    } catch (err) {
      push(problemText(err, t));
    } finally {
      setMode(null);
      setBusy(false);
      refresh();
    }
  }
  return <div className="yt-controls">
    <button className="btn btn-sm" type="button" onClick={() => { setError(""); setMode("edit"); }}>
      {label}
    </button>
    {publish_at && <button className="btn btn-sm btn-ghost" type="button"
      onClick={() => { setError(""); setMode("cancel"); }}>{p.cancelTime}</button>}
    {mode && <ScheduleDialog title={cancel ? p.cancelTime : label} channel={channel}
      close={() => setMode(null)} submit={submit} busy={busy} error={error}
      action={busy ? p.updating : cancel ? p.cancelTime : p.saveTime}>
      <strong dir="auto">{row.name}</strong>
      {publish_at && <time dateTime={publish_at}>
        {new Date(publish_at).toLocaleString(lang, { dateStyle: "full", timeStyle: "short" })}
      </time>}
      {cancel ? <p>{p.keepPrivate}</p> : <label>
        <span className="field-label">{p.date}</span>
        <input type="datetime-local" name="time" dir="ltr" required
          defaultValue={publish_at ? localInput(new Date(publish_at)) : initialSlot()} />
        <span className="field-help">{p.zone(Intl.DateTimeFormat().resolvedOptions().timeZone)}</span>
      </label>}
    </ScheduleDialog>}
  </div>;
}

export function BatchSchedule({ job, channel, clips, day, close, refresh }: Target & {
  job: JobResponse; clips: Clip[]; day?: string; close: () => void;
}) {
  const { t } = useI18n();
  const p = t.publishing;
  const { push } = useToast();
  const [first, setFirst] = useState(() => initialSlot(day));
  const [hours, setHours] = useState(24);
  const [rows, setRows] = useState(() => clips.map(c => ({ ...c, selected: true, custom: null as string | null })));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const count = rows.filter(r => r.selected).length;
  const all = count === rows.length;
  let index = 0;
  const preview = rows.map(row => {
    const auto = row.selected ? slotAt(first, hours, index++) : "";
    return { ...row, time: row.selected ? row.custom ?? auto : "" };
  });
  function patch(i: number, change: Partial<typeof rows[number]>) {
    setRows(list => list.map((row, k) => k === i ? { ...row, ...change } : row));
  }
  function redistribute() {
    setRows(list => list.map(row => ({ ...row, custom: null })));
  }
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (!count || busy) return;
    const form = new FormData(e.currentTarget);
    const description = String(form.get("description") ?? "");
    const batch: PublishRequest[] = [];
    for (const row of preview) {
      if (!row.selected) continue;
      const publish_at = futureTime(row.time);
      if (!publish_at) return setError(p.future);
      if (!validMetadata(row.title, description)) return setError(p.invalid);
      if (batch.some(c => c.publish_at === publish_at)) return setError(p.batchDuplicate);
      batch.push({
        platform: "youtube", channel_id: channel.channel_id, render_id: job.render_id,
        name: row.name, title: row.title, description, privacy: "private", publish_at,
        made_for_kids: form.get("audience") === "yes", contains_synthetic_media: form.has("synthetic"),
        retry_unknown: false,
      });
    }
    setBusy(true);
    setError("");
    try {
      await scheduleClips(job.id, batch);
      push(p.queued, "ok");
      close();
      refresh();
    } catch (err) {
      setError(problemText(err, t));
      setBusy(false);
    }
  }
  return <ScheduleDialog title={p.batch} channel={channel} close={close} submit={submit}
    action={busy ? p.uploading : p.batchSubmit(count)} disabled={!count} busy={busy} error={error}>
    <div className="grid-2">
      <label>
        <span className="field-label">{p.start}</span>
        <input dir="ltr" type="datetime-local" required value={first}
          onChange={e => { setFirst(e.target.value); redistribute(); }} />
      </label>
      <label>
        <span className="field-label">{p.spacing}</span>
        <select value={hours} onChange={e => { setHours(Number(e.target.value)); redistribute(); }}>
          {[3, 6, 12, 24, 48, 168].map(h => <option key={h} value={h}>{p.hours(h)}</option>)}
        </select>
      </label>
    </div>
    <div className="field-help">{p.zone(Intl.DateTimeFormat().resolvedOptions().timeZone)}</div>
    <div className="yt-selection">
      <strong aria-live="polite">{p.selected(count)}</strong>
      <button className="btn btn-sm btn-ghost" type="button"
        onClick={() => setRows(rows.map(r => ({ ...r, selected: !all })))}>
        {all ? p.none : p.all}
      </button>
    </div>
    <div className="yt-slots">
      {preview.map((row, i) => <div className="yt-slot" key={row.name}>
        <label><input type="checkbox" checked={row.selected}
          onChange={e => patch(i, { selected: e.target.checked })} />
          <bdi>{row.name}</bdi>
        </label>
        {row.selected && <>
          <input dir="auto" required aria-label={p.title + " " + (i + 1)} value={row.title}
            onChange={e => patch(i, { title: e.target.value })} />
          <input dir="ltr" type="datetime-local" required aria-label={p.date + " " + (i + 1)}
            value={row.time} onChange={e => patch(i, { custom: e.target.value })} />
        </>}
      </div>)}
    </div>
    <div className="field-help">{p.batchHelp}</div>
    <label><span className="field-label">{p.description}</span>
      <textarea dir="auto" rows={2} name="description" />
    </label>
    <label><span className="field-label">{p.audience}</span>
      <select name="audience" required defaultValue="">
        <option value="">{p.select}</option><option value="no">{p.no}</option><option value="yes">{p.yes}</option>
      </select>
    </label>
    <label className="switch"><input type="checkbox" name="synthetic" className="toggle" />{p.synthetic}</label>
    <div className="field-help">{p.notice} <a href="https://www.youtube.com/t/terms"
      target="_blank" rel="noreferrer">{p.terms}</a> {p.rights}</div>
  </ScheduleDialog>;
}
