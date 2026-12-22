import { useEffect, useMemo, useRef, useState } from "react";
import { qualityChecks } from "../lib/quality";
import { EditorChat } from "./EditorChat";
import { getTranscript } from "../api/client";
import type { JobResponse, WordModel } from "../api/types";
import { useI18n } from "../i18n/I18nProvider";
import { emphasisOf, wordKey, wordKeys, type DraftClip } from "../lib/emphasis";
import "./ClipStudio.css";

export interface StudioProps {
  job: JobResponse;
  clip: DraftClip;
  onChange: (change: (c: DraftClip) => DraftClip) => void;
}

export function ClipStudio(props: StudioProps) {
  const [open, setOpen] = useState(false);
  const ar = useI18n().lang === "ar";
  return <details className="studio" onToggle={e => setOpen(e.currentTarget.open)}>
    <summary>{ar ? "معاينة وتحرير المقطع" : "Preview & edit clip"}</summary>
    {open && <Workspace {...props} />}
  </details>;
}

function Workspace({job, clip, onChange}: StudioProps) {
  const ar = useI18n().lang === "ar";
  const video = useRef<HTMLVideoElement>(null);
  const [time, setTime] = useState(clip.start);
  const [duration, setDuration] = useState(0);
  const [failed, setFailed] = useState(false);
  const [words, setWords] = useState<WordModel[]>([]);
  const [missing, setMissing] = useState(false);
  const {start, end} = clip;
  const finished = job.options.finish === "template";
  useEffect(() => {
    let stale = false;
    getTranscript(job.id).then(r => { if (!stale) setWords(r.words); },
      () => { if (!stale) setMissing(true); });
    return () => { stale = true; };
  }, [job.id, job.updated_at]);
  const speech = useMemo(() => words.filter(w => w.start >= start - .01 && w.end <= end + .01
    && wordKey(w.text.trim()) && !w.text.trim().endsWith("ـ")), [words, start, end]);
  const cues = useMemo(() => (emphasisOf(clip) ?? []).flatMap(line => {
    const parts = wordKeys(line);
    if (!parts.length) return [];
    const i = speech.findIndex((_, n) => parts.every((p,j) => speech[n+j] && wordKey(speech[n+j].text.trim()) === p));
    return i < 0 ? [] : [{line, at: speech[i].start, until: speech[i+parts.length-1].end + .45}];
  }), [speech, clip]);
  const cue = finished && cues.find(c => time >= c.at && time < c.until);
  const word = speech.find(w => w.start <= time && time < w.end);
  const seek = (value: number) => {
    if (video.current && duration) video.current.currentTime = Math.min(duration, value);
    setTime(value);
  };
  const [bounds, setBounds] = useState([Math.max(0,start-8), end+8]);
  const left = Math.min(bounds[0],start);
  const right = Math.max(end, Math.min(duration || Infinity, bounds[1]));
  const pct = (x: number) => ((x-left)/Math.max(.01,right-left)*100) + "%";
  const warnings = useMemo(() => qualityChecks(clip, job.options, words, duration, ar),
    [clip,job.options,words,duration,ar]);
  const zoom = clip.zoom ?? "auto";
  const labels = ar ? ["تلقائي", "هادي", "قوي", "ثابت"] : ["Auto", "Gentle", "Bold", "Static"];
  return <div className="studio-work">
    <div className="studio-screen">
      <video ref={video} playsInline controls preload="metadata" src={`/api/jobs/${job.id}/preview`}
        style={{transform: "scale(" + (cue ? {auto:1.1,soft:1.055,bold:1.16,off:1}[zoom] : 1) + ")"}}
        onLoadedMetadata={e => {setDuration(e.currentTarget.duration); e.currentTarget.currentTime = start;}}
        onError={() => setFailed(true)}
        onPlay={e => { if (e.currentTarget.currentTime < start || e.currentTarget.currentTime >= end) seek(start); }}
        onTimeUpdate={e => {
          const v = e.currentTarget;
          if (!v.paused && v.currentTime >= end) { v.pause(); seek(start); }
          else setTime(v.currentTime);
        }} />
      {failed ? <strong>{ar ? "المتصفح مش قادر يشغّل المصدر" : "Source playback unavailable"}</strong>
        : <strong dir="auto" style={{color:cue ? job.options.brand_color ?? "white" : "white"}}>{finished && time < start + 2.5 ? clip.title :
          cue ? cue.line : job.options.captions ? word?.text : ""}</strong>}
    </div>
    <div className="studio-controls">
      <p className="field-help">{ar ? "معاينة تقريبية من المصدر. احفظ الخطة لتثبيت القص على حدود الكلمات." :
        "Approximate source preview. Save the plan to snap cuts to word boundaries."}</p>
      <div className="studio-actions">
        <button type="button" className="btn" disabled={!duration || end <= start}
          onClick={() => {seek(start); void video.current?.play();}}>{ar ? "شغّل المقطع" : "Play clip"}</button>
        <output className="mono" dir="ltr">{Math.max(0,time-start).toFixed(2)}s / {(end-start).toFixed(2)}s</output>
        <button type="button" className="btn btn-ghost" disabled={!duration}
          onClick={() => setBounds([0,duration])}>{ar ? "المصدر كامل" : "Full source"}</button>
        <button type="button" className="btn btn-ghost"
          onClick={() => setBounds([Math.max(0,start-8),end+8])}>{ar ? "ركّز على المقطع" : "Focus clip"}</button>
      </div>
      <div className="studio-track" dir="ltr">
        <i style={{left:pct(start),width:pct(end-start+left)}} />
        {cues.map((c,i) => <b key={i} style={{left:pct(c.at)}} title={c.line} />)}
        <input aria-label={ar ? "موضع التشغيل" : "Playhead"} type="range" min={left} max={right}
          value={time} step=".01" onChange={e => seek(+e.target.value)} />
      </div>
      {(["start","end"] as const).map((side,i) => <label className="studio-trim" key={side}>
        {(ar ? ["البداية","النهاية"] : ["In","Out"])[i]}
        <input dir="ltr" type="range" min={left} max={right} step=".01" value={clip[side]}
          onChange={e => {
            const v = +e.target.value;
            if (i ? v <= start : v >= end) return;
            video.current?.pause(); seek(i ? Math.max(start,v-.5) : v);
            onChange(c => ({...c,[side]:v}));
          }} />
        <span className="mono" dir="ltr">{clip[side].toFixed(2)}s</span>
      </label>)}
      <label>{ar ? "حركة الكاميرا في الإخراج النهائي" : "Finished camera movement"}
        <select value={zoom} onChange={e => {const value = e.target.value as DraftClip["zoom"];
          onChange(c => ({...c,zoom:value}));}}>
          {["auto","soft","bold","off"].map((z,i) => <option key={z} value={z}>{labels[i]}</option>)}
        </select>
      </label>
      {missing && <p role="alert">{ar ? "تعذّر تحميل النص" : "Transcript unavailable"}</p>}
      <div className="studio-words" dir="auto">{speech.map((w,i) => <button type="button" key={i}
        aria-current={word === w} onClick={() => seek(w.start)}>{w.text}</button>)}</div>
    </div>
    {!!words.length && <section className="studio-review">
      <b>{ar ? "فحص النص والقص" : "Transcript & cut checks"}</b>
      {warnings.length ? <ul>{warnings.map(issue => <li key={issue}>{issue}</li>)}</ul> :
        <p>{ar ? "مفيش تحذيرات في الفحص المبدئي." : "No issues found in the initial checks."}</p>}
      <small>{ar ? "المراجعة بتعتمد على النص والتوقيت. شغّل الفيديو للتأكد من الصورة والصوت." :
        "Review uses text and timings. Play the video to check picture and sound."}</small>
    </section>}
    <EditorChat job={job} clip={clip} onChange={onChange} />
  </div>;
}
