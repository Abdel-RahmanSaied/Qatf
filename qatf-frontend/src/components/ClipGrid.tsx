import { clipUrl } from "../api/client";
import type { ClipOutput } from "../api/types";
import { formatBytes } from "../lib/format";
import { ClipDownload } from "./ClipDownload";
import "./ClipGrid.css";

interface Props {
  outputs: ClipOutput[];
}

/** Made videos that cannot be tied to the clip list (see `earlierFiles`), so
 * each is shown as what it is and nothing more: a file, its size and a way to
 * keep it. No number, title or length from the list goes on one, because the
 * list may have changed since it was made. `preload="metadata"` fetches a
 * first frame without pulling the file. */
export function ClipGrid({ outputs }: Props) {
  if (outputs.length === 0) return null;
  return (
    <div className="clips">
      {outputs.map((output) => (
        <div key={output.name} className="clip">
          <video
            className="clip-video"
            src={clipUrl(output)}
            controls
            preload="metadata"
            playsInline
            aria-label={output.name}
          />
          <div className="clip-name" dir="auto" title={output.name}>{output.name}</div>
          <div className="clip-meta">
            <span dir="ltr">{formatBytes(output.size_bytes)}</span>
            <ClipDownload output={output} />
          </div>
        </div>
      ))}
    </div>
  );
}
