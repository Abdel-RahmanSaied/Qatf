import { loadFont } from "@remotion/fonts";
import { Easing, interpolate, staticFile } from "remotion";
import { clamp, OUT, widthOf } from "../look";

// The promo's look, from the hand-made one its owner approved (reference/promo/).

/** The thumbnail's own face: the hook, the captions and the end card's line. */
export const DISPLAY = "Lalezar";
/** Everything smaller. Bold only. */
export const TEXT = "IBM Plex Sans Arabic";
export const loadPromoFonts = () =>
  Promise.all([
    loadFont({ family: DISPLAY, url: staticFile("fonts/Lalezar-Regular.ttf"), weight: "400" }),
    loadFont({ family: TEXT, url: staticFile("fonts/IBMPlexSansArabic-Bold.ttf"), weight: "700" }),
  ]);
/** Widths at size 1, for `fitText` and `fitCaption`. */
export const displayWidth = (text: string) => widthOf(text, 100, 400, DISPLAY) / 100;
export const textWidth = (text: string) => widthOf(text, 100, 700, TEXT) / 100;

export const YELLOW = "#ffd21f";
export const RED = "#ff0033";
export const BRUSH = "#ff4a1c";
export const EDGE = "#0d0e11";
export const PAPER = "#f5f1e8";

/** The column every text sits in. */
export const COLUMN = { left: 80, width: 920 };
/** Under the hook and the end card's line: a hard edge and a soft shadow. */
export const TITLE_SHADOW = "drop-shadow(0px 5px 0px rgba(0, 0, 0, 0.5)) drop-shadow(0px 10px 28px rgba(0, 0, 0, 0.5))";
/** Lands a little past its size and settles. */
export const POP = Easing.bezier(0.34, 1.56, 0.64, 1);

/** An entrance: opacity over [from, faded], and a slide from `y` pixels away over [from, landed]. Frames. */
export const enter = (frame: number, from: number, faded: number, landed: number, y: number) => ({
  opacity: interpolate(frame, [from, faded], [0, 1], clamp),
  translate: interpolate(frame, [from, landed], [`0px ${y}px`, "0px 0px"], { ...clamp, easing: OUT }),
});
