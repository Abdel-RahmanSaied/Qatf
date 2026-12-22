import { useLayoutEffect, useRef, useState } from "react";
import type { JobOptions } from "../api/types";
import { useI18n } from "../i18n/I18nProvider";
import "./BrandKit.css";

type Kit = Pick<JobOptions,"brand_color"|"brand_logo"|"brand_font"|"template"|"channel_handle"|"music">;
type Profile = {name:string; kit: Kit};
const storageKey = "qatf.brands.v1";

function read(): Profile[] {
  try {
    const profiles = JSON.parse(localStorage.getItem(storageKey) || "[]");
    return Array.isArray(profiles) ? profiles.filter(p => p?.kit && typeof p.name === "string") : [];
  } catch { return []; }
}

function selectKit(o: Kit): Kit {
  return {brand_color:o.brand_color ?? null, brand_logo:o.brand_logo ?? null,
    brand_font:o.brand_font ?? "Alexandria",template:o.template,
    channel_handle:o.channel_handle,music:o.music};
}

export function BrandKit({value,onChange}:{value:JobOptions; onChange:(v:JobOptions)=>void}) {
  const ar = useI18n().lang === "ar";
  const [profiles,setProfiles] = useState(read);
  const [name,setName] = useState("");
  const [error,setError] = useState(false);
  const canvas = useRef<HTMLCanvasElement>(null);
  useLayoutEffect(() => {
    const ctx = canvas.current?.getContext("2d");
    ctx?.clearRect(0,0,48,48);
    if (value.brand_logo && /^[A-Za-z0-9+/]{12288}$/.test(value.brand_logo)) {
      const pixels = Uint8ClampedArray.from(atob(value.brand_logo), c => c.charCodeAt(0));
      ctx?.putImageData(new ImageData(pixels,48,48),0,0);
    }
  },[value.brand_logo]);
  function save(list: Profile[]) {
    try {
      localStorage.setItem(storageKey,JSON.stringify(list));
      setProfiles(list); setError(false);
    } catch { setError(true); }
  }
  const latest = useRef(value);
  latest.current = value;
  async function logo(file: File) {
    try {
      if (file.size > 5_000_000 || !["image/png","image/jpeg","image/webp"].includes(file.type)) throw Error();
      const image = await createImageBitmap(file);
      const size = 48/Math.max(image.width,image.height);
      const w = image.width*size, h = image.height*size;
      const target = document.createElement("canvas");
      target.width = target.height = 48;
      const ctx = target.getContext("2d")!;
      ctx.drawImage(image,(48-w)/2,(48-h)/2,w,h);
      image.close();
      const data = ctx.getImageData(0,0,48,48).data;
      onChange({...latest.current,brand_logo:btoa(String.fromCharCode(...data))});
      setError(false);
    } catch {setError(true);}
  }
  const others = profiles.filter(p => p.name !== name.trim());
  const exists = others.length !== profiles.length;
  return <details className="brand-kit">
    <summary>{ar ? "هوية القناة" : "Brand kit"} · {value.channel_handle || value.template}</summary>
    <p className="field-help">{ar ? "احفظ القالب وحساب القناة والموسيقى مع اللون والخط والشعار في المتصفح ده." :
      "Save template, channel handle and music with your brand in this browser."}</p>
    <div className="brand-fields">
      <label>{ar ? "هوية محفوظة" : "Saved kit"}
        <select value={exists ? name.trim() : ""} onChange={e => {
          const p = profiles.find(item => item.name === e.target.value);
          setName(p?.name ?? "");
          if (p) onChange({...value,...selectKit(p.kit)});
        }}>
          <option value="">{ar ? "هوية جديدة" : "New kit"}</option>
          {profiles.map(p => <option key={p.name}>{p.name}</option>)}
        </select>
      </label>
      <label>{ar ? "خط الترجمة والجمل" : "Caption & highlight font"}
        <select value={value.brand_font ?? "Alexandria"} onChange={e => onChange({...value,
          brand_font:e.target.value as Kit["brand_font"]})}><option>Alexandria</option><option>Tajawal</option></select>
      </label>
      <label>{ar ? "لون التمييز" : "Accent"}
        <input type="color" value={value.brand_color ?? "#f5a91e"}
          onChange={e => onChange({...value,brand_color:e.target.value})} />
      </label>
      <label>{ar ? "شعار القناة" : "Channel logo"}
        <input type="file" accept="image/png,image/jpeg,image/webp" onChange={e => {
          const file = e.target.files?.[0]; if (file) void logo(file); e.target.value = "";
        }} />
      </label>
      <canvas width={48} height={48} ref={canvas} hidden={!value.brand_logo} />
      <button type="button" className="btn btn-ghost" onClick={() => onChange({...value,brand_color:null,brand_logo:null})}>
        {ar ? "إزالة اللون والشعار" : "Reset color & logo"}</button>
      <label>{ar ? "اسم الهوية" : "Kit name"}<input value={name} maxLength={50} onChange={e => setName(e.target.value)} /></label>
      <button type="button" className="btn" disabled={!name.trim()} onClick={() => save([...others,
        {name:name.trim(),kit:selectKit(value)}])}>{exists ? (ar ? "تحديث الهوية" : "Update kit") : (ar ? "حفظ الهوية" : "Save kit")}</button>
      {exists && <button type="button" className="btn btn-ghost" onClick={() => {
        if (confirm(ar ? "حذف الهوية المحفوظة؟" : "Delete saved kit?")) save(others);
      }}>{ar ? "حذف الهوية" : "Delete kit"}</button>}
    </div>
    {error && <p role="alert">{ar ? "راجع مساحة المتصفح أو اختار صورة أصغر من ٥ ميجا." :
      "Check browser storage or use an image under 5 MB."}</p>}
  </details>;
}
