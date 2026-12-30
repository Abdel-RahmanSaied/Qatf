import type { JobResponse, PublicationReceipt, PublishRequest } from "../api/types";
import { fileFor } from "./clips";

export type Visibility = PublishRequest["privacy"] | "schedule";

export function localInput(d: Date): string {
  const two = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())}T${two(d.getHours())}:${two(d.getMinutes())}`;
}

export function initialSlot(day?: string, now = new Date()): string {
  const start = localInput(now);
  const selected = day && /^\d{4}-\d\d-\d\d$/.test(day) ? day : start.slice(0, 10);
  const evening = selected + "T18:00";
  if (evening > start) return evening;
  return localInput(new Date(now.getTime() + 60 * 60 * 1000));
}

/** Offset the wall clock, so a daily slot keeps its hour across DST. A
 * skipped hour stays visible for correction and fails futureTime(). */
export function slotAt(first: string, hours: number, index: number): string {
  if (!/^\d{4}-\d\d-\d\dT\d\d:\d\d$/.test(first)) return "";
  const slot = new Date(first + "Z");
  slot.setUTCHours(slot.getUTCHours() + hours * index);
  return Number.isFinite(slot.getTime()) ? slot.toISOString().slice(0, 16) : "";
}

/** Unknown outcomes require the single-video Studio check before retrying. */
export function candidates(job: Pick<JobResponse, "clips" | "outputs" | "state">,
  receipts: PublicationReceipt[]) {
  return job.clips.flatMap((clip, index) => {
    const file = fileFor(index, job.state, job.outputs);
    if (!file?.name.endsWith(".mp4")) return [];
    const receipt = receipts.find((r) => r.name === file.name);
    if (receipt && receipt.state !== "failed") return [];
    return [{ name: file.name, title: clip.title }];
  });
}

/** datetime-local has no offset. Interpret it on this device, rejecting
 * normalized dates and times skipped during the spring DST transition. */
export function futureTime(local: string, now = Date.now()): string | null {
  if (!/^\d{4}-\d\d-\d\dT\d\d:\d\d$/.test(local)) return null;
  const date = new Date(local);
  if (!Number.isFinite(date.getTime()) || date.getTime() <= now) return null;
  const parts = local.split(/[-T:]/).map(Number);
  const actual = [date.getFullYear(), date.getMonth() + 1, date.getDate(), date.getHours(), date.getMinutes()];
  return parts.every((part, i) => part === actual[i]) ? date.toISOString() : null;
}

export function validMetadata(title: string, description: string): boolean {
  return title.trim().length > 0 && Array.from(title).length <= 100
    && !/[<>]/.test(title + description) && new TextEncoder().encode(description).length <= 5000;
}

export function visibilityFields(visibility: Visibility, date: string, now = Date.now()) {
  if (visibility !== "schedule") return { privacy: visibility, publish_at: null };
  const publish_at = futureTime(date, now);
  return publish_at ? { privacy: "private" as const, publish_at } : null;
}
