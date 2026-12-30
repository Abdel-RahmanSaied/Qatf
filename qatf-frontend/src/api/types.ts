// Hand-written mirror of qatf-backend/qatf/api/schemas.py. If a field changes
// there, it changes here — grep for the field name in both places.

export interface YouTubeConnection {
  configured: boolean;
  redirect_uri: string;
  channel: { channel_id: string; title: string; can_manage: boolean } | null;
}

export interface PublishRequest {
  platform: "youtube";
  channel_id: string;
  name: string;
  render_id: string;
  title: string;
  description: string;
  privacy: "private" | "public" | "unlisted";
  publish_at: string | null;
  made_for_kids: boolean;
  contains_synthetic_media: boolean;
  retry_unknown: boolean;
}

export interface PublicationReceipt {
  platform: "youtube";
  name: string;
  state: "uploading" | "updating" | "uploaded" | "review" | "unknown" | "failed";
  privacy: string;
  publish_at: string | null;
  remote_id: string | null;
  error: string | null;
}

export type JobState =
  | "queued" | "fetching" | "extracting" | "transcribing" | "selecting"
  | "planned" | "rendering" | "done" | "failed" | "cancelled";

export const TERMINAL_STATES: ReadonlySet<JobState> =
  new Set<JobState>(["done", "failed", "cancelled"]);

/** States in which a worker holds the job — the mirror of `RUNNING_STATES` in
 * qatf-backend/qatf/jobs/model.py, and the set every mutating endpoint refuses.
 *
 * It is listed rather than derived from TERMINAL_STATES because `planned` is
 * neither running nor terminal: the job is parked for review. Three components
 * had each hand-rolled that distinction differently, which is how a mirror
 * drifts out of step with the server it mirrors. */
export const RUNNING_STATES: ReadonlySet<JobState> = new Set<JobState>([
  "queued", "fetching", "extracting", "transcribing", "selecting", "rendering",
]);

export const JOB_STATES: readonly JobState[] = [
  "queued", "fetching", "extracting", "transcribing", "selecting",
  "planned", "rendering", "done", "failed", "cancelled",
];

/** Mirrors `CAPTION_STYLES` in qatf/core/constants.py. Every style but `pop`
 * places each word itself and marks the spoken one; `pop` is the fallback. */
export type CaptionStyle = "box" | "pill" | "marker" | "youtube" | "pop";

/** The styles offered when adding a video, default first. `pop` stays a valid
 * value on the wire (the fallback, and older jobs) but is not offered. */
export const OFFERED_CAPTION_STYLES: CaptionStyle[] = ["box", "pill", "marker", "youtube"];

/** What a job makes. `promo` is one vertical trailer of the whole video, as a
 * single `promo.mp4`: it always needs the motion service, and ignores the
 * options that shape clips. A job keeps its kind for life. */
export type JobKind = "clips" | "promo";

export interface JobOptions {
  kind: JobKind;
  /** The next three are read on a promo only. Seconds of speech to aim for,
   * before the closing card. */
  promo_seconds: number;
  /** Read once, when the promo is planned. After that the title is the plan's. */
  episode_title: string | null;
  /** The show's name, over the promo's headline. */
  series: string | null;
  clips: number;
  min_len: number;
  max_len: number;
  reframe: "crop" | "blur" | "track";
  track_tier: "fast" | "balanced" | "best";
  codec: "h264" | "h265";
  preset: string;
  resolution: string;
  ten_bit: boolean;
  crf: number;
  /** `captions` burns captions in and nothing else. `template` is the Finished
   * look (title card, big lines, end card) and needs the motion service; where
   * that is unavailable the job falls back to captions and says so in
   * `finish_note`. */
  finish: "captions" | "template";
  /** The three below are ignored unless `finish` is `template`. */
  brand_color?: string | null;
  brand_font?: "Alexandria" | "Tajawal";
  brand_logo?: string | null;
  template: "saffron" | "pulse" | "cinema";
  /** HANDLE_PATTERN, checked whatever `finish` is. Null = no handle. Also read
   * on a promo. */
  channel_handle: string | null;
  music: boolean;
  whisper: string;
  device: "auto" | "cuda" | "cpu";
  language: string | null;
  denoise: boolean;
  fixups: Record<string, string> | null;
  hotwords: string | null;
  initial_prompt: string | null;
  /** Null = the caption style's own face: Tajawal for `youtube`, Noto Sans
   * Arabic for `pop` (server: `captions.font_for`). */
  font: string | null;
  captions: boolean;
  per_line: number;
  /** `youtube` (the server default) puts the spoken word in a filled capsule,
   * on Arabic as well as Latin; `pop` is the original one-line, per-word-colour
   * (Latin only) style. Every style but `pop` needs shaped word measurement on the
   * rendering host — see `caption_pill_ready` on Health — and falls back to
   * `pop` when that's unavailable, which is why the style actually used is
   * reported separately on JobResponse. Optional: a mirror of the wire, and a
   * record from before this field existed carries the server's own default. */
  caption_style?: CaptionStyle;
  transcript_source: "auto" | "captions" | "whisper";
  auto_render: boolean;
}

// Server defaults from schemas.py, EXCEPT auto_render: the server defaults to
// true; the UI defaults to false because reviewing the plan is its whole point.
export const DEFAULT_OPTIONS: JobOptions = {
  kind: "clips",
  promo_seconds: 20,
  episode_title: null,
  series: null,
  clips: 5,
  min_len: 30,
  max_len: 75,
  reframe: "crop",
  track_tier: "balanced",
  codec: "h265",
  preset: "medium",
  resolution: "1080p",
  ten_bit: false,
  crf: 20,
  finish: "captions",
  template: "saffron",
  channel_handle: null,
  music: true,
  whisper: "large-v3",
  device: "auto",
  language: null,
  denoise: false,
  fixups: null,
  hotwords: null,
  initial_prompt: null,
  font: null,
  captions: true,
  per_line: 4,
  caption_style: "box",
  transcript_source: "auto",
  auto_render: false,
};

// asr.MODEL_SIZES, ordered for a dropdown (most-used first).
export const WHISPER_MODELS: readonly string[] = [
  "large-v3", "large-v3-turbo", "turbo", "large-v2", "large-v1", "large",
  "medium", "medium.en", "small", "small.en", "base", "base.en",
  "tiny", "tiny.en",
  "distil-large-v3", "distil-large-v2", "distil-medium.en", "distil-small.en",
];

// encode.PRESETS, slowest first.
export const PRESETS: readonly string[] = [
  "veryslow", "slower", "slow", "medium", "fast", "faster",
  "veryfast", "superfast", "ultrafast",
];

export interface ClipModel {
  start: number;
  end: number;
  title: string;
  hook: string;
  why: string;
  score: number;
  /** Set when this clip misses the job's min_len/max_len by more than snapping
   * can account for. It is still in the plan and still gets rendered — the
   * label is for the operator to judge, not a refusal.
   *
   * Server-computed. Never derive it here: the server applies DURATION_SLACK,
   * so a naive `duration < min_len` would flag a 29.5s clip the server calls
   * fine, and a flag that cries wolf is a flag nobody reads. */
  /** Optional because the plan editor builds draft clips locally that the
   * server has not labelled yet. Present on anything that came off the wire. */
  out_of_range?: "short" | "long" | null;
  /** Up to two phrases the Finished look shows as a big line. `null` = never
   * asked, the server picks at the next render. `[]` = asked and none, or
   * cleared by a person, and it never asks again. Send it back unchanged unless
   * a person changed it — see lib/emphasis.ts. */
  emphasis: string[] | null;
  /** The part of `title` drawn in the accent colour. */
  title_accent: string | null;
  zoom?: "auto" | "off" | "soft" | "bold";
}

/** One editable server setting. Mirrors SettingItem.
 *
 * `source` is what makes "reset to environment" meaningful: it distinguishes a
 * value the operator chose from one the container handed them. Never carries a
 * credential — presets name an API key and read it from the environment. */
export interface SettingItem {
  key: string;
  value: string | number | boolean | null;
  source: "saved" | "env" | "default";
  restart_required: boolean;
}

export interface SettingsResponse {
  items: SettingItem[];
}

export interface WordModel {
  text: string;
  start: number;
  end: number;
}

/** One proposed correction. Nothing is applied until the transcript is PUT —
 * the suggest endpoint writes nothing. */
export interface SuggestionModel {
  index: number;
  was: string;
  /** Empty string means delete: the word is blanked, which keeps the word count
   * and every timing intact. */
  text: string;
  why: string;
}

export interface SuggestResponse {
  suggestions: SuggestionModel[];
  /** How many the SERVER refused — wrong index, no-op, or a replacement outside
   * the term list. A large number means the vocabulary is wrong or the model is
   * not up to this, and the UI should say so rather than show an empty result. */
  dropped: number;
  terms_used: number;
  model: string;
}

/** One stored per-word correction, and who made it. */
export interface EditModel {
  index: number;
  /** The word the transcript had there. Putting it back undoes the edit. */
  was: string;
  text: string;
  /** `spelling` = the automatic pass of a Finished job; once undone it stays
   * undone, because the pass runs once per job. */
  by: "hand" | "spelling";
}

export interface TranscriptResponse {
  language: string | null;
  language_probability: number | null;
  timing_source: "asr" | "captions";
  word_count: number;
  edits_applied: number;
  edits_stale: number;
  /** Every stored correction, the stale ones included. */
  edits: EditModel[];
  words: WordModel[];
}

export type PieceRole = "hook" | "turn" | "problem" | "cliffhanger" | "";

/** One piece of a promo, as the server sends it. Mirrors PieceModel. */
export interface PieceModel {
  /** Seconds into the source video. Null, like `end`, while it has no place. */
  start: number | null;
  end: number | null;
  /** The words it shows, read from the transcript as it stands. Always empty in
   * `GET /jobs`. */
  text: string;
  /** The line the model asked for. */
  quote: string;
  role: PieceRole;
  /** The one piece that gets the boom, on its last word. One at the most. */
  beat: boolean;
  /** `unmatched` stops a render, `overlap` does not. */
  problem: "unmatched" | "overlap" | null;
}

/** The lines a promo draws. */
export interface PromoTexts {
  hook: string;
  hook_accent: string;
  badge: string;
  cta: string;
  cta_accent: string;
  episode_title: string;
  /** `9:03`, `1:02:03` or empty. */
  length_label: string;
}

/** A promo's plan. Mirrors PromoPlanModel. */
export interface PromoPlanModel extends PromoTexts {
  pieces: PieceModel[];
  /** Seconds of speech, without the holds and the closing card. */
  total_seconds: number;
  /** A note about `promo_seconds`, not a refusal. */
  length: "short" | "long" | null;
}

/** The plan as it is sent. Mirrors PromoPlanIn, which needs every text. */
export interface PromoPlanIn extends PromoTexts {
  pieces: Pick<PieceModel, "start" | "end" | "quote" | "role" | "beat">[];
}

/** The picture as the server stored it, not the file that was sent. */
export interface ThumbnailModel {
  width: number;
  height: number;
  size_bytes: number;
}

export interface ClipOutput {
  name: string;
  size_bytes: number;
  url: string;
}

/** Stage 0 download progress. Mirrors FetchProgressModel.
 *
 * `total_bytes` may be yt-dlp's ESTIMATE, which can be overshot — clamp a bar
 * at 100% but leave the byte counts alone, because the bytes are measured and
 * the total may not be. `file_index` increments when a merged DASH fetch moves
 * from the video stream to the audio stream, and `downloaded_bytes` restarts
 * at zero when it does. */
export interface FetchProgressModel {
  downloaded_bytes: number;
  total_bytes: number | null;
  file_index: number;
}

/** Stage 5 encode progress, in seconds of OUTPUT encoded (ffmpeg's own
 * reading). Mirrors `RenderProgressModel` in qatf/api/schemas.py. Kept after the
 * render ends, so show it only while the job is `rendering`. */
export interface RenderProgressModel {
  clip_index: number;
  clip_count: number;
  clip_seconds: number;
  clip_duration: number;
  done_seconds: number;
  total_seconds: number;
}

/** What the automatic spelling pass did. Mirrors SpellingReport. */
export interface SpellingReport {
  fixed: number;
  refused: number;
  /** Why the pass did less than asked. Empty when there is nothing to say. */
  note: string;
}

export interface JobResponse {
  render_id: string;
  id: string;
  state: JobState;
  message: string;
  error: string | null;
  video: string;
  source: "upload" | "path" | "youtube";
  url: string;
  options: JobOptions;
  created_at: string;
  updated_at: string;
  language: string | null;
  device: string | null;
  /** The caption style stage 5a ACTUALLY used — may differ from
   * options.caption_style when a word-placed style fell back to `pop` (shaped word
   * measurement unavailable on the rendering host). Empty string when no
   * captions were burned in at all — that is NOT the same as "pop was used",
   * so never render "" as a style. Optional: absent on a record written
   * before this field existed. */
  caption_style_used?: string;
  word_count: number;
  transcript_cached: boolean;
  clips: ClipModel[];
  outputs: ClipOutput[];
  /** null on a job that never fetched — which is NOT the same as zero
   * bytes, so never render a bar for it. */
  fetch_progress: FetchProgressModel | null;
  /** Optional: absent on a server older than this field. */
  render_progress?: RenderProgressModel | null;
  /** The look ACTUALLY rendered: `template`, or `captions` after a fallback, or
   * `promo` once a promo was made.
   * Empty before a render and on older records — never read it as a look. */
  finish_used: string;
  /** Why the clips are not exactly the finish that was asked for. Server text. */
  finish_note: string;
  /** null = the pass never ran, which is NOT the same as fixing nothing. */
  spelling: SpellingReport | null;
  /** The title YouTube gave the video. Untrusted text, for display only. */
  source_title: string;
  has_srt: boolean;
  /** A promo job's plan. Null on a clips job, and until the pieces are picked. */
  promo: PromoPlanModel | null;
  /** Whether `GET /jobs/{id}/thumbnail` has a picture. */
  has_thumbnail: boolean;
}

export interface ProviderInfo {
  key: string;
  default_model: string;
  base_url: string | null;
  key_env: string | null;
  structured_output: "json_schema" | "json_object" | "prompt_only";
  context_tokens: number | null;
  note: string;
}

export interface Health {
  status: "ok" | "degraded";
  version: string;
  model: string;
  ffmpeg: boolean;
  media_root: string;
  max_workers: number;
  llm_provider: string;
  llm_ready: boolean;
  llm_error: string | null;
  providers: ProviderInfo[];
  cuda_devices: number;
  transcribe_device: string;
  /** Where clips are encoded: `gpu` or `cpu`. */
  encode_device: string;
  /** Whether the `youtube` pill caption style can actually render on this
   * host. False means uharfbuzz is missing or fontconfig cannot resolve the
   * default font, and every job that asks for it will silently fall back to
   * `pop` — see `captions.resolve_style` on the backend. Worth checking
   * before submitting a job rather than reading it off the rendered clips
   * afterwards. */
  caption_pill_ready: boolean;
  /** Whether the motion service is up to render Finished clips. An optional
   * service: false never makes `status` degraded. */
  motion_ready: boolean;
}
