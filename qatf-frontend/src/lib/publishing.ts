import type { PublishRequest } from "../api/types";

export type Visibility = PublishRequest["privacy"] | "schedule";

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
