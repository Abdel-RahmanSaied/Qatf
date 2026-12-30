import { useEffect, useRef, useState } from "react";
import { disconnectYouTube, startYouTube, youtubeConnection } from "../api/client";
import type { YouTubeConnection } from "../api/types";
import { useI18n } from "../i18n/I18nProvider";
import { problemText } from "../lib/display";
import { Icon } from "./Icon";
import "./Publishing.css";

export function YouTubeSettings() {
  const { t } = useI18n();
  const p = t.publishing;
  const [status, setStatus] = useState<YouTubeConnection | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const pending = useRef(false);
  async function load() {
    setError("");
    try { setStatus(await youtubeConnection()); }
    catch (e) { setError(problemText(e, t)); }
  }
  useEffect(() => { void load(); }, []);

  async function change() {
    if (pending.current || !status) return;
    if (status.channel && !window.confirm(p.confirm)) return;
    pending.current = true;
    setBusy(true);
    setError("");
    try {
      if (status.channel) {
        const result = await disconnectYouTube();
        await load();
        if (!result.revoked) setError(p.revoke);
      } else {
        const { url } = await startYouTube();
        window.location.assign(url);
        return;
      }
    } catch (e) {
      setError(problemText(e, t));
    }
    pending.current = false;
    setBusy(false);
  }

  const origin = status?.redirect_uri.replace(/\/youtube\/callback$/, "");
  const wrongSite = origin && origin !== window.location.origin;
  return (
    <section className="card yt-settings" id="youtube" aria-labelledby="youtube-heading">
      <div className="yt-settings-row">
        <div>
          <h2 id="youtube-heading" className="card-title">{p.heading}</h2>
          {status?.channel ? (
            <div className="yt-connected">
              <Icon name="check" size={16} />
              {p.channel} <bdi>{status.channel.title}</bdi>
            </div>
          ) : <p className="card-sub">{p.intro}</p>}
        </div>
        {status?.configured && !wrongSite && (
          <button className={status.channel ? "btn btn-sm" : "btn btn-primary"} disabled={busy}
            onClick={() => void change()}>
            <Icon name="link" size={16} />
            {status.channel ? p.disconnect : busy ? p.linking : p.connect}
          </button>
        )}
      </div>
      {status?.configured && !status.channel && <p className="field-help">{p.permission}</p>}
      {status?.channel && !status.channel.can_manage && <p className="field-help">{p.reconnect}</p>}
      {status && !status.configured && (
        <details className="yt-setup">
          <summary>{p.setup}</summary>
          <ol>
            <li><a href="https://console.cloud.google.com/apis/library/youtube.googleapis.com"
              target="_blank" rel="noreferrer">{p.enable}</a></li>
            <li><a href="https://console.cloud.google.com/auth/clients"
              target="_blank" rel="noreferrer">{p.create}</a>. {p.redirect}
              <code dir="ltr">{status.redirect_uri}</code>
            </li>
            <li>{p.credentials}
              <code dir="ltr">QATF_YOUTUBE_CLIENT_ID<br />QATF_YOUTUBE_CLIENT_SECRET</code>
            </li>
          </ol>
        </details>
      )}
      {wrongSite && <p className="field-help">{p.wrongSite} <bdi>{origin}</bdi></p>}
      {error && <div role="alert" className="yt-error">
        <span dir="auto">{error}</span>{" "}
        <button className="btn btn-ghost btn-sm" onClick={() => void load()}>{p.retryLoad}</button>
      </div>}
      {(status?.channel || error === p.revoke) &&
        <a className="field-help" href="https://myaccount.google.com/connections"
          target="_blank" rel="noreferrer">{p.google}</a>}
    </section>
  );
}
