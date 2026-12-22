import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { listJobs, publicationCalendar, youtubeConnection, type CalendarEntry } from "../api/client";
import type { JobResponse } from "../api/types";
import { useI18n } from "../i18n/I18nProvider";
import "./CalendarPage.css";

function dayKey(d: Date) {
  return [d.getFullYear(),String(d.getMonth()+1).padStart(2,"0"),String(d.getDate()).padStart(2,"0")].join("-");
}

export default function CalendarPage() {
  const {lang} = useI18n();
  const ar = lang === "ar";
  const [date,setDate] = useState(() => new Date());
  const [revision,setRevision] = useState(0);
  const [data,setData] = useState<{channel:string; entries:CalendarEntry[]; jobs:JobResponse[]}>();
  const [failed,setFailed] = useState(false);
  useEffect(() => {
    let active = true;
    setFailed(false);
    setData(undefined);
    Promise.all([youtubeConnection(),publicationCalendar(),listJobs("done")]).then(([info, entries, jobs]) => {
      if (active) setData({channel: info.channel?.title ?? "", entries: entries.sort((a,b) =>
        Date.parse(a.publish_at)-Date.parse(b.publish_at)), jobs: jobs.filter(j=>j.outputs.length)});
    },() => {if(active) setFailed(true);});
    return () => {active=false;};
  },[revision]);
  const year = date.getFullYear(), month = date.getMonth();
  const first = new Date(year,month,1);
  const current = dayKey(date), today = dayKey(new Date());
  const events = new Map<string,CalendarEntry[]>();
  for (const item of data?.entries ?? []) {
    const key = dayKey(new Date(item.publish_at));
    events.set(key,[...(events.get(key) ?? []),item]);
  }
  const selected = events.get(current) ?? [];
  const days = new Date(year,month+1,0).getDate();
  const clock = (s:string) => new Date(s).toLocaleTimeString(lang,{hour:"2-digit",minute:"2-digit"});
  const fmt = (d:Date) => d.toLocaleDateString(lang,{month:"long",day:"numeric"});
  const states = ar ? {uploading:"جاري الرفع",uploaded:"أكّد يوتيوب الموعد",review:"راجع يوتيوب",unknown:"غير مؤكد",failed:"فشل الرفع"}
    : {uploading:"Uploading",uploaded:"Schedule confirmed",review:"Review on YouTube",unknown:"Unconfirmed",failed:"Failed"};
  return <div className="page calendar">
    <h1>{ar ? "تقويم النشر" : "Publishing calendar"}</h1>
    <p className="field-help">{data?.channel && data.channel+" · "}{Intl.DateTimeFormat().resolvedOptions().timeZone} · {ar ?
      "المواعيد المسجلة في قطف. التعديلات اللاحقة على يوتيوب مش بتتزامن." :
      "Schedules recorded by Qatf. Later changes on YouTube are not synced."}</p>
    <div className="calendar-bar">
      <h2>{date.toLocaleDateString(lang,{month:"long",year:"numeric"})}</h2>
      <button className="btn" onClick={()=>setDate(new Date(year,month-1,1))}>{ar?"السابق":"Previous"}</button>
      <button className="btn" onClick={()=>setDate(new Date())}>{ar?"اليوم":"Today"}</button>
      <button className="btn" onClick={()=>setDate(new Date(year,month+1,1))}>{ar?"التالي":"Next"}</button>
      <button className="btn btn-ghost" onClick={()=>setRevision(n=>n+1)}>{ar?"تحديث":"Refresh"}</button>
    </div>
    {failed && <p role="alert">{ar?"تعذّر تحميل الجدول":"Could not load calendar"}</p>}
    {!data && !failed && <p role="status">{ar?"تحميل…":"Loading…"}</p>}
    {data && !data.channel && <Link to="/settings#youtube">{ar?"اربط قناة يوتيوب للجدولة":"Connect YouTube to schedule"}</Link>}
    <div className="calendar-layout">
      <div className="month-grid">
        {Array.from({length:7},(_,i)=><strong key={i}>{new Date(year,month,1-first.getDay()+i).toLocaleDateString(lang,{weekday:"short"})}</strong>)}
        {Array.from({length:first.getDay()},(_,i)=><span key={"pad"+i} />)}
        {Array.from({length:days},(_,i)=>{
          const d = new Date(year,month,i+1);
          const key = dayKey(d), rows = events.get(key) ?? [];
          return <button key={key} aria-pressed={key===current} aria-current={key===today?"date":undefined}
            aria-label={fmt(d)+" · "+rows.length} onClick={()=>setDate(d)}>
            <span>{i+1}</span>
            {rows.length>0 && <small>{clock(rows[0].publish_at)} {rows.length>1 && "+"+(rows.length-1)}</small>}
          </button>;
        })}
      </div>
      <section className="calendar-day">
        <h3>{fmt(date)}</h3>
        {data && !selected.length && <p className="field-help">{ar?"مفيش مواعيد مسجلة":"No schedules recorded"}</p>}
        {selected.map((item,i)=><article key={i}>
          <b>{clock(item.publish_at)} · {states[item.state]}</b>
          <Link to={"/jobs/"+item.job_id} dir="auto">{item.name}</Link>
          {item.remote_id && <a target="_blank" rel="noreferrer" href={"https://studio.youtube.com/video/"+encodeURIComponent(item.remote_id)+"/edit"}>YouTube Studio</a>}
        </article>)}
        {data?.channel && current>=today && <>
          <h3>{ar?"اختار فيديو للجدولة":"Choose a video to schedule"}</h3>
          <p className="field-help">{ar?"افتح الفيديو واضغط نشر على المقطع، وراجع الساعة قبل التأكيد.":"Open a video, select Publish on a clip and confirm the time."}</p>
          {data.jobs.map(j=><Link key={j.id} to={"/jobs/"+j.id} state={{scheduleDay:current}} dir="auto">
            {j.source_title || j.clips[0]?.title || j.outputs[0].name}</Link>)}
          {!data.jobs.length && <Link to="/new">{ar?"إضافة فيديو":"Add video"}</Link>}
        </>}
      </section>
    </div>
  </div>;
}
