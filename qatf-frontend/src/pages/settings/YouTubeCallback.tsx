import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { finishYouTube } from "../../api/client";
import { useI18n } from "../../i18n/I18nProvider";
import { problemText } from "../../lib/display";

/** Consume the code once, including under React StrictMode. */
export default function YouTubeCallback() {
  const { t } = useI18n();
  const [error, setError] = useState("");
  const started = useRef(false);
  useEffect(() => {
    if (started.current) return;
    started.current = true;
    const query = new URLSearchParams(window.location.search);
    window.history.replaceState(null, "", "/youtube/callback");
    const code = query.get("code");
    const state = query.get("state");
    if (!code || !state || query.has("error")) {
      setError(t.publishing.cancel);
      return;
    }
    void finishYouTube(code, state)
      .then(() => window.location.replace("/settings#youtube"))
      .catch((e) => setError(problemText(e, t)));
  }, [t]);

  return (
    <div className="page">
      <h1>{t.publishing.heading}</h1>
      {error ? <>
        <p role="alert" dir="auto">{error}</p>
        <Link to="/settings#youtube">{t.publishing.back}</Link>
      </> : <p role="status">{t.publishing.linking}</p>}
    </div>
  );
}
