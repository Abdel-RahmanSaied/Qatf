import { clipUrl } from "../api/client";
import type { ClipOutput } from "../api/types";
import { useI18n } from "../i18n/I18nProvider";
import { formatBytes } from "../lib/format";
import { ClipDownload } from "./ClipDownload";
import { PublishButton } from "./Publishing";
import "./PromoVideo.css";

/** The promo that was made from the plan below. */
export function PromoVideo({ output, title }: { output: ClipOutput; title: string }) {
  const { t } = useI18n();
  const p = t.promo;
  return (
    <section className="promo-video" aria-labelledby="promo-video-title">
      <video src={clipUrl(output)} controls preload="metadata" playsInline aria-label={p.videoAria} />
      <div className="promo-video-side">
        <h2 className="promo-video-title" id="promo-video-title">{p.watchTitle}</h2>
        <p className="promo-video-text">{p.watchBody}</p>
        <div className="clip-meta">
          <span dir="ltr">{formatBytes(output.size_bytes)}</span>
          <ClipDownload output={output} />
        </div>
        <PublishButton file={output} title={title} />
      </div>
    </section>
  );
}
