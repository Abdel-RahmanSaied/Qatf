import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { listJobs, publicationCalendar, youtubeConnection, type CalendarEntry } from "../api/client";
import type { JobResponse, YouTubeConnection } from "../api/types";
import { ScheduleActions, SyncButton } from "../components/YouTubeSchedule";
import { useI18n } from "../i18n/I18nProvider";
import "./CalendarPage.css";

function dayKey(d: Date) {
  return [d.getFullYear(),String(d.getMonth()+1).padStart(2,"0"),String(d.getDate()).padStart(2,"0")].join("-");
}

export default function CalendarPage() {
  const {lang, t} = useI18n();
  const p = t.publishing;
  const ar = lang === "ar";
  const [date,setDate] = useState(() => new Date());
  const [revision,setRevision] = useState(0);
  const [data,setData] = useState<{channel:YouTubeConnection["channel"]; entries:CalendarEntry[]; jobs:JobResponse[]}>();
  const refresh = () => setRevision(n=>n+1);
  const [failed,setFailed] = useState(false);
  useEffect(() => {
    let active = true;
    setFailed(false);
    let timer: number;
    async function load() {
      try {
        const info = await youtubeConnection();
        const channel = info.configured ? info.channel : null;
        const [entries, jobs] = channel ? await Promise.all([publicationCalendar(),listJobs("done")]) : [[], []];
        if (!active) return;
        setData({channel, entries: entries.sort((a,b) =>
          Date.parse(a.calendar_at)-Date.parse(b.calendar_at)), jobs: jobs.filter(j=>j.outputs.length)});
        if (entries.some(e=>e.state==="uploading" || e.state==="updating")) {
          timer = window.setTimeout(load, 3000);
        }
      } catch {
        if (active) { setData(undefined); setFailed(true); }
      }
    }
    void load();
    return () => {active=false; window.clearTimeout(timer);};
  },[revision]);
  const year = date.getFullYear(), month = date.getMonth();
  const first = new Date(year,month,1);
  const current = dayKey(date), today = dayKey(new Date());
  const events = new Map<string,CalendarEntry[]>();
  for (const item of data?.entries ?? []) {
    const key = dayKey(new Date(item.calendar_at));
    events.set(key,[...(events.get(key) ?? []),item]);
  }
  const active = (r: CalendarEntry) =>
    r.state === "uploaded" && r.publish_at !== null && Date.parse(r.publish_at) > Date.now();
  const selected = [...(events.get(current) ?? [])].sort((a,b)=>Number(active(b))-Number(active(a)));
  const days = new Date(year,month+1,0).getDate();
  const clock = (s:string) => new Date(s).toLocaleTimeString(lang,{hour:"2-digit",minute:"2-digit"});
  const fmt = (d:Date) => d.toLocaleDateString(lang,{month:"long",day:"numeric"});
  function status(item: CalendarEntry) {
    if (item.state !== "uploaded") return p[item.state];
    if (item.publish_at) return Date.parse(item.publish_at) <= Date.now() ? p.past : p.scheduled;
    return item.privacy === "public" ? p.released : item.privacy === "unlisted" ? p.unlisted : p.unscheduled;
  }
  return <div className="page calendar">
    <div className="calendar-top">
      <div>
        <h1>{p.calendar}</h1>
        <div className="field-help">{data?.channel && <><bdi>{data.channel.title}</bdi> · </>}
          <bdi>{Intl.DateTimeFormat().resolvedOptions().timeZone}</bdi>
        </div>
      </div>
      {data?.channel && <SyncButton channel={data.channel} refresh={refresh} />}
    </div>
    {data?.channel && <p className="field-help">{p.syncHint}</p>}
    {data?.channel && !data.channel.can_manage && <Link to="/settings#youtube">{p.reconnect}</Link>}
    <div className="calendar-bar">
      <h2>{date.toLocaleDateString(lang,{month:"long",year:"numeric"})}</h2>
      <button className="btn" onClick={()=>setDate(new Date(year,month-1,1))}>{ar?"السابق":"Previous"}</button>
      <button className="btn" onClick={()=>setDate(new Date())}>{ar?"اليوم":"Today"}</button>
      <button className="btn" onClick={()=>setDate(new Date(year,month+1,1))}>{ar?"التالي":"Next"}</button>
      {!data?.channel && <button className="btn btn-ghost" onClick={refresh}>{ar?"تحديث":"Refresh"}</button>}
    </div>
    {failed && <p role="alert">{ar?"تعذّر تحميل الجدول":"Could not load calendar"}</p>}
    {!data && !failed && <p role="status">{ar?"تحميل…":"Loading…"}</p>}
    {data && !data.channel && <Link className="btn btn-primary" to="/settings#youtube">{p.connect}</Link>}
    <div className="calendar-layout">
      <div className="month-grid">
        {Array.from({length:7},(_,i)=><strong key={i}>{new Date(year,month,1-first.getDay()+i).toLocaleDateString(lang,{weekday:"short"})}</strong>)}
        {Array.from({length:first.getDay()},(_,i)=><span key={"pad"+i} />)}
        {Array.from({length:days},(_,i)=>{
          const d = new Date(year,month,i+1);
          const key = dayKey(d), rows = events.get(key) ?? [];
          const scheduled = rows.filter(active);
          const review = rows.some(r=>["review","failed","unknown"].includes(r.state));
          return <button key={key} aria-pressed={key===current} aria-current={key===today?"date":undefined}
            aria-label={fmt(d)+" · "+p.scheduled+" "+scheduled.length+(review ? " · "+p.syncReview : "")}
            onClick={()=>setDate(d)}>
            <span>{i+1}</span>
            {scheduled.length>0 && <small>
              {clock(scheduled[0].calendar_at)} {scheduled.length>1 && <bdi>+{scheduled.length-1}</bdi>}
            </small>}
            {review ? <small className="needs-review">!</small> :
              !scheduled.length && rows.length>0 && <small className="past-slot">{status(rows[0])}</small>}
          </button>;
        })}
        {Array.from({length:(7-(first.getDay()+days)%7)%7},(_,i)=><span key={"end"+i} />)}
      </div>
      <section className="calendar-day">
        <h3>{fmt(date)}</h3>
        {data && !selected.length && <p className="field-help">{ar?"مفيش مواعيد مسجلة":"No schedules recorded"}</p>}
        {selected.map((item,i)=><article key={item.remote_id ?? i}>
          <div className="calendar-meta">
            <time dateTime={item.calendar_at} className={!item.publish_at ? "past-slot" : ""}>
              {clock(item.calendar_at)}
            </time>
            <span className={item.state==="uploaded" ? "field-help" : "yt-error"}>{status(item)}</span>
          </div>
          <Link to={"/jobs/"+item.job_id} dir="auto">{item.title || item.name}</Link>
          {data?.channel && <ScheduleActions key={item.publish_at} channel={data.channel} row={item} refresh={refresh}
            onMoved={next => setDate(new Date(next))} />}
          {item.remote_id && <a target="_blank" rel="noreferrer" href={"https://studio.youtube.com/video/"+encodeURIComponent(item.remote_id)+"/edit"}>YouTube Studio</a>}
        </article>)}
        {data?.channel && current>=today && <>
          <h3>{ar?"اختار فيديو للجدولة":"Choose a video to schedule"}</h3>
          <p className="field-help">{ar?"افتح الفيديو لجدولة مقطع واحد أو عدّة مقاطع بدايةً من هذا اليوم.":"Open a video to schedule one or more clips starting on this day."}</p>
          {data.jobs.map(j=><Link key={j.id} to={"/jobs/"+j.id} state={{scheduleDay:current}} dir="auto">
            {j.source_title || j.clips[0]?.title || j.outputs[0].name}</Link>)}
          {!data.jobs.length && <Link to="/new">{ar?"إضافة فيديو":"Add video"}</Link>}
        </>}
      </section>
    </div>
  </div>;
}
