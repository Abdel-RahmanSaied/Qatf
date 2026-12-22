// A small promo for the tests: four pieces of the reference one (reference/promo/),
// with its words and spaces, on a promo's own timeline. The third is the beat.
const PIECES = /** @type {const} */ ([
  { length: 2.0, hold: 0, words: [["تعال", 0.05, 0.23], ["انا", 0.23, 0.47], ["هعمله", 0.47, 0.89], ["لك", 0.89, 1.07], ["بألفين", 1.07, 1.51], ["جنيه.", 1.51, 1.98]] },
  { length: 3.3, hold: 0, words: [["كله", 0.1, 0.26], ["تمام", 0.26, 0.48], ["التمام.", 0.48, 1.04], ["لا.", 1.7, 2.0], ["كله", 2.22, 2.42], ["مش", 2.42, 2.56], ["تمام", 2.56, 2.78], ["التمام.", 2.78, 3.25]] },
  { length: 1.0, hold: 0.9, words: [["السيرفر", 0.12, 0.5], ["وقع.", 0.5, 0.92]] },
  { length: 1.9, hold: 0.4, words: [["هـ", 0.1, 0.2], ["هتعمل", 0.3, 0.6], ["ايه", 0.6, 0.8], ["يا", 0.8, 0.95], ["وحش؟", 0.95, 1.55]] },
]);

const ms = (/** @type {number} */ x) => Math.round(x * 1000) / 1000;

/** What `promo_render.build_manifest` writes, field for field. @returns {Record<string, any>} */
export const promoSample = () => {
  /** @type {{ at: number, beat: boolean }[]} */
  const cuts = [];
  /** @type {{ text: string, start: number, end: number, caption: boolean }[]} */
  const words = [];
  let at = 0;
  PIECES.forEach((p, i) => {
    cuts.push({ at: ms(at), beat: i === 2 });
    for (const [text, a, b] of p.words) words.push({ text, start: ms(at + a), end: ms(at + b), caption: !text.endsWith("ـ") });
    at += p.length + p.hold;
  });
  return {
    version: 1,
    template: "promo",
    fps: 30000 / 1001,
    video: "job/promo/video.mp4",
    audio: "job/promo/voice.wav",
    output: "job/promo/motion.mp4",
    sfx: "job/promo/sfx.wav",
    frame: "job/promo/first.jpg",
    duration: ms(at),
    words,
    timing_source: "whisper",
    cuts,
    holds: PIECES.map((p) => p.hold),
    face: { x: 0.5, y: 0.3, source: "detected" },
    direction: "rtl",
    series: "</> السوفتوير فين؟ #1",
    hook: "تطبيق بـ2000 جنيه؟",
    hook_accent: "بـ2000 جنيه؟",
    hook_direction: "rtl",
    badge: "الحلقة كاملة على يوتيوب",
    cta: "شوف الحلقة كاملة على يوتيوب",
    cta_accent: "على يوتيوب",
    episode_title: "ليه تطبيقك هيقع؟",
    title_direction: "rtl",
    length_label: "9:03",
    search: "ابحث على يوتيوب: السوفتوير فين؟",
    scale: 1,
    codec: "h265",
    crf: 18,
    preset: "medium",
    thumbnail: "job/promo/thumb.jpg",
  };
};
