/**
 * Each emphasis span comes from matched transcript words. Ease into the
 * phrase, then release. Overlapping envelopes never stack or exceed the cap.
 * @param {number} time
 * @param {{start:number, until:number}[]} spans
 * @param {"auto"|"soft"|"bold"|"off"} mode
 * @param {number} base
 */
export function directedZoom(time, spans, mode, base) {
  if (mode === "off") return 1;
  const ease = (/** @type {number} */ x) =>
    (1 - Math.cos(Math.PI * Math.max(0, Math.min(1, x)))) / 2;
  const emphasis = spans.reduce((peak, span) => Math.max(peak,
    ease((time - span.start + 0.55) / 0.72) * ease((span.until + 0.85 - time) / 0.85)), 0);
  const strength = mode === "bold" ? 0.16 : mode === "soft" ? 0.055 : 0.10;
  const drift = (base - 1) * (mode === "soft" ? 0.24 : 0.6);
  return 1 + Math.min(strength * 1.6, drift + strength * emphasis);
}
