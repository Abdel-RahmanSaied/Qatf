// Everything the template is given. Title, words, pauses and video name come
// from data qatf already has; `bigLines` and `titleAccent` were marked by hand.
export const FPS = 30000 / 1001;
export const SPEECH_SECONDS = 24.4;
export const END_SECONDS = 3.2;

export const title = ["هل السعي", "وحده كافي", "لتحقيق النجاح؟"];
export const titleAccent = 1;
export const video = { name: "ليه ساعات بنسعى ومبنوصلش؟", handle: "@Abdel-RahmanSaied" };
/** Centre of the face, as a share of the frame. */
export const face = { x: 0.539, y: 0.335 };

export type Word = { text: string; start: number };
const raw =
  "0.04 هل|0.32 سعي|0.60 لوحده|0.88 كفاية؟|1.28 في|1.44 جملة|1.76 كده|2.00 دايمًا|2.32 بنسمعها|2.84 من|3.00 زمان|3.88 اسعى|4.16 وربنا|4.52 يكرمك.|5.64 الجملة|6.04 دي|7.04 جميلة|7.48 جميلة|7.84 جدًا|8.52 وفيها|8.96 جزء|9.20 كبير|9.44 قوي|9.64 فعلًا|9.88 من|10.04 الحقيقة|11.32 لكن|11.72 المشكلة|12.16 إن|12.36 ماحدش|12.80 بيقول|13.12 لك|13.60 إنك|13.88 ممكن|14.24 تسعى|15.52 وتتعب|16.96 وتعمل|17.56 أقصى|17.88 ما|18.00 بجهدك|19.04 وتعمل|19.52 كل|19.72 اللي|19.92 عليك|20.28 والنتيجة|20.72 في|20.84 الآخر|21.04 تتأخر|21.52 برضه|22.28 أو|22.60 تيجي|22.96 بشكل|23.28 غير|23.48 اللي|23.64 إنت|23.76 متوقعه";
export const words: Word[] = raw.split("|").map((w) => {
  const i = w.indexOf(" ");
  return { start: Number(w.slice(0, i)), text: w.slice(i + 1) };
});

/** Silences found by ffmpeg's silencedetect, in seconds. */
export const pauses: [number, number][] = [
  [1.11, 1.34], [3.31, 3.86], [4.99, 5.55], [8.15, 8.37], [10.37, 11.38],
  [13.34, 13.58], [18.53, 18.99], [21.68, 22.27], [24.28, 24.6],
];

/** Lines big enough to fill the screen: indexes into `words`, one row each. */
export const bigLines: { rows: [number, number][]; until: number }[] = [
  { rows: [[11, 11], [12, 12], [13, 13]], until: 5.5 },
  { rows: [[44, 44], [45, 46], [47, 47]], until: 21.5 },
];
