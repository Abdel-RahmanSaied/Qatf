import type { JobOptions, WordModel } from "../api/types";
import { accentMissing, emphasisOf, wordKey, wordKeys, type DraftClip } from "./emphasis";
import { lengthIssue } from "./rules";

export function qualityChecks(c: DraftClip, opts: JobOptions, words: WordModel[], duration: number, ar: boolean) {
  const issues: string[] = [];
  const warn = (a: string, b: string) => issues.push(ar ? a : b);
  if (lengthIssue(c,opts.min_len,opts.max_len)) warn("راجع مدة المقطع.", "Check clip duration.");
  if (!c.title.trim() || c.title.length > 60) warn("راجع طول العنوان.", "Check headline length.");
  if (duration && c.end > duration + .05) warn("النهاية بعد آخر الفيديو.", "End exceeds source duration.");
  const cutsWord = (t: number) => words.some(w => w.start + .01 < t && t < w.end - .01);
  if (cutsWord(c.start) || cutsWord(c.end)) warn("القص داخل كلمة. راجع الحدود بعد الحفظ.", "Cut inside a word. Recheck after saving.");
  const speech = words.filter(w => w.start >= c.start-.01 && w.end <= c.end+.01 && w.text.trim());
  if (!speech.length) warn("مفيش كلام داخل المقطع.", "No speech in this clip.");
  if (speech.some((w,i) => i > 0 && speech[i-1].end > w.start+.1))
    warn("في تداخل في توقيت الكلمات.", "Overlapping word timings.");
  if (opts.finish === "template") {
    if (accentMissing(c)) warn("التمييز مش موجود في العنوان.", "Accent missing from title.");
    const visible = speech.filter(w => !w.text.trim().endsWith("ـ") && wordKey(w.text.trim()));
    const ranges: number[][] = [];
    for (const line of emphasisOf(c) ?? []) {
      const parts = wordKeys(line);
      const i = !parts.length ? -1 : visible.findIndex((_,n) => parts.every((p,j) => visible[n+j] && wordKey(visible[n+j].text.trim()) === p));
      if (i < 0) warn("جملة بارزة مش مطابقة للكلام.", "Highlight not found in speech.");
      else {
        if (visible[i].start-c.start < Math.min(2.5,(c.end-c.start)/2))
          warn("جملة بارزة ممكن تتغطى بالعنوان.", "Highlight may fall under the opening.");
        if (ranges.some(([a,b]) => i < b && i+parts.length > a))
          warn("في جمل بارزة متداخلة.", "Overlapping highlights.");
        ranges.push([i,i+parts.length]);
      }
    }
  }
  return [...new Set(issues)];
}
