import { ApiError } from "../api/client";
import type { JobKind, JobResponse, JobState } from "../api/types";
import type { Dict } from "../i18n/en";

type Named = Pick<JobResponse, "id" | "video"> &
  Partial<Pick<JobResponse, "source" | "url" | "source_title">>;

/** A name a person recognises for a job: the video's file name when there is
 * one, else the job id. `video` may be a server path, so only the last segment
 * is shown. Pure, so it lives here beside the other tested helpers.
 *
 * A `youtube` job's `video` never names anything a person chose: it is the
 * server's `<pending fetch>` placeholder until stage 0 finishes, and then
 * `<data>/<id>/source/source.<ext>` — every URL job would be titled
 * "source.mp4". So a URL job is named by the title YouTube gave it, and by its
 * short link while the server has none (before the download, and on jobs made
 * before the title was kept). */
export function videoName(job: Named): string {
  if (job.source === "youtube") {
    const title = (job.source_title ?? "").trim();
    if (title !== "") return title;
    const video = youtubeId(job.url ?? "");
    return video ? `youtu.be/${video}` : job.id;
  }
  const name = (job.video ?? "").split(/[\\/]/).filter(Boolean).pop();
  return name && name.trim() !== "" ? name : job.id;
}

const VIDEO_ID = /^[A-Za-z0-9_-]{6,20}$/;
const ID_IN_PATH = new Set(["shorts", "live", "embed"]);

/** The video id inside a YouTube link, or null when there is none to find.
 *
 * The shapes the server's allowlist lets through:
 *   https://youtu.be/Wal49rZjHMM?si=9PvHGJQCwftMQjWC
 *   https://www.youtube.com/watch?v=Wal49rZjHMM&t=42
 *   https://www.youtube.com/shorts/Wal49rZjHMM   (also /live/ and /embed/)
 *
 * The id is checked against the characters an id can hold, because it is put
 * on screen as part of a name and the URL is text a caller typed. */
export function youtubeId(url: string): string | null {
  let parsed: URL;
  try {
    parsed = new URL(url);
  } catch {
    return null;
  }
  const parts = parsed.pathname.split("/").filter(Boolean);
  const found =
    parsed.hostname === "youtu.be" ? parts[0]
    : parts[0] === "watch" ? parsed.searchParams.get("v")
    : ID_IN_PATH.has(parts[0] ?? "") ? parts[1]
    : null;
  return found && VIDEO_ID.test(found) ? found : null;
}

/** The address to put in a link's `href`, or null when it must stay text.
 *
 * The server only accepts https links, but the page does not take its word for
 * it: an `href` is where a `javascript:` address would run. */
export function safeLink(url: string | null | undefined): string | null {
  try {
    const parsed = new URL(url ?? "");
    return parsed.protocol === "https:" ? parsed.href : null;
  } catch {
    return null;
  }
}

/** What the server's `finish_note` is about, which decides the sentence before it.
 *
 * A note is not a fallback: a Finished clip can leave out a big line, or come out
 * at another size, and still be Finished. `caption_style_used` is set on a
 * `template` render only when some clip was made with captions instead. */
export function finishNoteKind(
  job: Pick<JobResponse, "finish_used" | "caption_style_used">,
): "finished" | "partly" | "captions" | "promo" | "unknown" {
  // A promo is made whole or not at all, so its note is never about a fallback.
  if (job.finish_used === "promo") return "promo";
  if (job.finish_used === "template") return job.caption_style_used ? "partly" : "finished";
  return job.finish_used === "captions" ? "captions" : "unknown";
}

/** Where a job stands, in the terms the page has a sentence for.
 *
 * `planned` is three different moments for a person: the first list is ready,
 * the model picked nothing, or the list or the text was saved again after the
 * clips were made (the server sends a done job back to `planned` and keeps its
 * files). */
export type StatusKind = JobState | "plannedEmpty" | "plannedChanged";

export function statusKind(
  job: {
    state: JobState;
    clips: readonly unknown[];
    outputs: readonly unknown[];
    promo?: { pieces: readonly unknown[] } | null;
  },
): StatusKind {
  if (job.state !== "planned") return job.state;
  if ((job.promo?.pieces ?? job.clips).length === 0) return "plannedEmpty";
  return job.outputs.length > 0 ? "plannedChanged" : "planned";
}

/** The one moment the job is waiting on the READER rather than the server: the
 * picking is over and nothing has been made from it yet. An empty list counts. The
 * model can pick nothing, and the page still has to say that it is the reader's turn. */
export function awaitsReview(job: { state: JobState; outputs: readonly unknown[] }): boolean {
  return job.state === "planned" && job.outputs.length === 0;
}

/** A state in words. Two of them are not about clips on a promo job. */
export function stateName(
  t: Pick<Dict, "state" | "promo">, state: JobState, kind: JobKind,
): string {
  return (kind === "promo" ? t.promo.state[state] : undefined) ?? t.state[state];
}

/** Why a job failed, as one of the reasons the page can explain. */
export type FailureKind =
  | "restart" | "download" | "noSpeech" | "srt"
  | "aiSetup" | "aiRequest" | "aiBusy" | "aiAnswer" | "thinking" | "tooLong"
  | "words" | "setup" | "tool" | "disk" | "memory"
  | "promoPlan" | "thumbnail" | "motionDown" | "motion" | "unknown";

/** The server records a failure as `ClassName: message`. Its own classes are
 * named in `qatf/core/errors.py`; the rest are the ones both AI client
 * libraries raise, which reach the record unwrapped. A Map, not an object:
 * `constructor` is a name an object would answer to. */
const FAILURES = new Map<string, FailureKind>([
  ["SourceNotFetchable", "download"],
  ["UnsupportedSourceUrl", "download"],
  ["NoSpeechFound", "noSpeech"],
  ["InvalidSrt", "srt"],
  ["ProviderNotConfigured", "aiSetup"],
  ["AuthenticationError", "aiSetup"],
  ["PermissionDeniedError", "aiSetup"],
  ["BadRequestError", "aiRequest"],
  ["NotFoundError", "aiRequest"],
  ["UnprocessableEntityError", "aiRequest"],
  ["RateLimitError", "aiBusy"],
  ["APIConnectionError", "aiBusy"],
  ["APITimeoutError", "aiBusy"],
  ["InternalServerError", "aiBusy"],
  ["OverloadedError", "aiBusy"],
  ["ServiceUnavailableError", "aiBusy"],
  ["ModelResponseError", "aiAnswer"],
  ["ModelRefused", "aiAnswer"],
  ["ThinkingRequired", "thinking"],
  ["TranscriptTooLong", "tooLong"],
  ["SeedTooLong", "words"],
  ["FFmpegNotFound", "setup"],
  ["FetcherNotAvailable", "setup"],
  ["TranscriberNotAvailable", "setup"],
  ["DetectorNotAvailable", "setup"],
  ["ReframeNotConfigured", "setup"],
  ["CommandFailed", "tool"],
  ["PromoNotReady", "promoPlan"],
  ["ThumbnailInvalid", "thumbnail"],
  // Only a promo fails on these two: Finished clips fall back to captions.
  ["MotionNotAvailable", "motionDown"],
  ["MotionFailed", "motion"],
]);

/** Sort a job's `error` text into a reason. Anything not recognised is
 * `unknown`, never a guess: the page then says so and shows the server's own
 * words. What the text says wins over the class that carried it, so a video
 * tool that stopped because the disk was full is a full disk. */
export function failureKind(error: string | null | undefined): FailureKind {
  const text = (error ?? "").trim();
  if (text === "") return "unknown";
  if (/interrupted by a server restart/i.test(text)) return "restart";
  if (/no space left on device/i.test(text)) return "disk";
  if (/out of memory|^MemoryError\b/i.test(text)) return "memory";
  const name = /^([A-Za-z_]\w*):(?:\s|$)/.exec(text)?.[1];
  return (name ? FAILURES.get(name) : undefined) ?? "unknown";
}

/** `cuda` and `cpu` are the server's names for a graphics card and a
 * processor. null for anything else, which is then shown as it came. */
export function deviceKind(device: string | null | undefined): "gpu" | "cpu" | null {
  const name = (device ?? "").trim().toLowerCase();
  if (name === "cuda" || name.startsWith("cuda:") || name === "gpu") return "gpu";
  return name === "cpu" ? "cpu" : null;
}

const PROVIDERS = new Map([
  ["codex", "OpenAI Codex"],
  ["anthropic", "Anthropic"],
  ["openai", "OpenAI"],
  ["openai-legacy", "OpenAI (older models)"],
  ["kimi", "Kimi"],
  ["glm", "GLM"],
  ["ollama", "Ollama"],
  ["vllm", "vLLM"],
  ["openrouter", "OpenRouter"],
]);

/** The AI service's name as its maker writes it. An unknown key is shown as is. */
export function providerName(key: string): string {
  return PROVIDERS.get(key) ?? key;
}

/** What to tell a person when a request failed.
 *
 * Status 0 is the client's own mark for "the browser never got an answer", so
 * there is no server text and the page says it in its own language. Any other
 * `ApiError` carries the server's reason, which is the specific one and is
 * shown as it came. Anything else is a fault in the page: its text would mean
 * nothing to a person, so they get `fallback`. */
export function problemText(exc: unknown, t: Pick<Dict, "common">, fallback?: string): string {
  if (exc instanceof ApiError) return exc.status === 0 ? t.common.unreachable : exc.message;
  return fallback ?? t.common.genericError;
}

/** A line that tells two jobs made from the same file apart: the title of the
 * first clip picked from it. null when there is none to show. */
export function firstClipTitle(clips: readonly { title: string }[]): string | null {
  for (const clip of clips) {
    const title = clip.title.trim();
    if (title !== "") return title;
  }
  return null;
}
