import type { SettingItem } from "../api/types";

/** How a setting is edited. Decided from the value's own type wherever that is
 * possible, so the next boolean or number the server adds gets the right
 * control without this file changing. */
export type SettingKind = "switch" | "provider" | "effort" | "number" | "text";

export function settingKind(item: SettingItem): SettingKind {
  if (typeof item.value === "boolean") return "switch";
  if (typeof item.value === "number") return "number";
  if (item.key === "llm_provider") return "provider";
  if (item.key === "llm_effort") return "effort";
  return "text";
}

/** The ones people change, in the order they are asked about. Everything else,
 * and anything the server adds later, goes under "More settings" in the order
 * the server lists it. */
const MAIN = ["llm_provider", "llm_model", "llm_thinking", "llm_effort"];

export function groupSettings(items: SettingItem[]): { main: SettingItem[]; more: SettingItem[] } {
  const main = MAIN.flatMap((key) => items.filter((item) => item.key === key));
  return { main, more: items.filter((item) => !MAIN.includes(item.key)) };
}

/** The choices to offer in a list: the known ones, plus the value in use when
 * it is not among them, so opening the page never changes a setting. */
export function choices(known: readonly string[], current: string): string[] {
  return current === "" || known.includes(current) ? [...known] : [current, ...known];
}

/** The effort levels the AI services take. The server accepts any text, so
 * this is what is offered, not a rule. */
export const EFFORTS = ["minimal", "low", "medium", "high"] as const;

/** A number setting holds a whole number above zero. */
export function numberOk(raw: string): boolean {
  return /^[0-9٠-٩]+$/.test(raw.trim()) && toNumber(raw) > 0;
}

function toNumber(raw: string): number {
  const western = raw.trim().replace(/[٠-٩]/g, (d) => String(d.charCodeAt(0) - 0x660));
  return Number(western);
}

/** What to send for the changed settings, each in the type the server stores:
 * a boolean as a JSON boolean (the string "false" would read as true), a
 * number as a number. null when a number is not one, so nothing is sent. */
export function toPatch(
  items: SettingItem[], draft: Record<string, string>,
): Record<string, unknown> | null {
  const patch: Record<string, unknown> = {};
  for (const item of items) {
    if (!(item.key in draft)) continue;
    const raw = draft[item.key];
    const kind = settingKind(item);
    if (kind === "switch") patch[item.key] = raw === "true";
    else if (kind === "number") {
      if (!numberOk(raw)) return null;
      patch[item.key] = toNumber(raw);
    } else patch[item.key] = raw.trim();
  }
  return patch;
}
