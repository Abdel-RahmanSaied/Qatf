import { useState } from "react";
import { suggestEdit, type EditProposal } from "../api/client";
import { useI18n } from "../i18n/I18nProvider";
import { clipForWire } from "../lib/emphasis";
import type { StudioProps } from "./ClipStudio";

export function EditorChat({clip, job, onChange}: StudioProps) {
  const {lang} = useI18n();
  const ar = lang === "ar";
  const [message,setMessage] = useState("");
  const [pending,setPending] = useState(false);
  const [error,setError] = useState("");
  const [history,setHistory] = useState<{question:string; reply:EditProposal; snapshot:string}[]>([]);
  const current = clipForWire(clip);
  const key = JSON.stringify(current);
  async function ask(review: boolean) {
    setPending(true);
    setError("");
    const question = review ? (ar ? "راجع جودة المقطع" : "Review clip quality") : message.trim();
    try {
      const previous = history.at(-1);
      const instruction = previous && !review ?
        ("Previous proposal " + JSON.stringify(previous.reply).slice(0,450) +
          "\nCurrent request " + question).slice(-1200) : question;
      const reply = await suggestEdit(job.id,current,lang,instruction,review);
      setHistory(h => [...h.slice(-4),{question,reply,snapshot:key}]);
      if (!review) setMessage("");
    } catch {
      setError(ar ? "تعذّر الحصول على اقتراح. راجع المزوّد ونص المقطع." : "Check provider access and clip transcript.");
    } finally {setPending(false);}
  }
  return <section className="studio-chat">
    <b>{ar ? "مساعد المونتاج" : "AI editor"}</b>
    <p className="field-help">{ar ? "يستلم المزوّد نص المقطع وطلبك. الاقتراحات تفضل مسوّدة لحد حفظ الخطة." :
      "Your provider receives the clip text and request. Changes stay in the draft until you save."}</p>
    {history.map(({question,reply,snapshot},i) => <div key={i} className="studio-answer">
      <b dir="auto">{question}</b>
      <p dir="auto">{reply.note}</p>
      <p dir="auto">{reply.title} · {reply.title_accent || "—"} · {reply.zoom}</p>
      <p>{reply.emphasis.join(" · ") || (ar ? "بدون جمل بارزة" : "No big lines")}</p>
      {reply.filtered > 0 && <p>{ar ? "اتشالت اقتراحات غير مطابقة للنص أو التوقيت." : "Unusable highlights were filtered."}</p>}
      {i === history.length-1 && (snapshot === key ?
        <div className="studio-actions">
          <button type="button" className="btn" onClick={() => onChange(c => ({...c,title:reply.title,
            title_accent:reply.title_accent,emphasis:reply.emphasis,lines:undefined,zoom:reply.zoom}))}>
            {ar ? "طبّق على المسوّدة" : "Apply to draft"}</button>
          <button type="button" className="btn btn-ghost" onClick={() => onChange(c => ({...c,
            title:reply.title,title_accent:reply.title_accent}))}>{ar ? "العنوان بس" : "Title only"}</button>
        </div> : <small>{ar ? "المسوّدة اتغيّرت" : "Draft changed"}</small>)}
    </div>)}
    <textarea aria-label={ar ? "طلب التعديل" : "Editing instruction"} rows={2} maxLength={700}
      placeholder={ar ? "اختصر العنوان وخلي حركة الكاميرا أهدى…" : "Shorten the title and soften camera movement…"}
      disabled={pending} value={message} onChange={e => setMessage(e.target.value)} />
    <div className="studio-actions">
      <button type="button" className="btn btn-primary" disabled={!message.trim() || pending}
        onClick={() => void ask(false)}>{ar ? "اقترح تعديل" : "Suggest edit"}</button>
      <button type="button" className="btn" disabled={pending || clip.end <= clip.start}
        onClick={() => void ask(true)}>{ar ? "مراجعة الجودة بالذكاء الاصطناعي" : "AI quality review"}</button>
      {pending && <span role="status">{ar ? "براجع النص…" : "Reading transcript…"}</span>}
    </div>
    {error && <p role="alert">{error}</p>}
  </section>;
}
