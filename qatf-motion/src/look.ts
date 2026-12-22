import { loadFont } from "@remotion/fonts";
import { useEffect, useState } from "react";
import { Easing, staticFile, useDelayRender } from "remotion";

export const fontFamily = "Alexandria";
const FONT_URL = staticFile("fonts/Alexandria[wght].ttf");
/** One variable file serves both weights; resolves once both faces are in. */
const waitUntilDone = () =>
  Promise.all(
    [...["600", "800"].map((weight) => loadFont({ family: fontFamily, url: FONT_URL, weight })),
      loadFont({ family: "Tajawal", url: staticFile("fonts/Tajawal-Bold.ttf"), weight: "700" })],
  ).then(() => undefined);
export const SAFFRON = "#F5A91E";
export const INK = "#17120A";
export const WHITE = "#FFFFFF";
export const OUT = Easing.bezier(0.16, 1, 0.3, 1);
export const IN_OUT = Easing.bezier(0.7, 0, 0.2, 1);
export const clamp = { extrapolateLeft: "clamp", extrapolateRight: "clamp" } as const;

/** What an element needs to be set in `direction`. `lang` "" means unknown, never the parent's. */
export const reads = (direction: "rtl" | "ltr") => ({ dir: direction, lang: direction === "rtl" ? "ar" : "" });

let ctx: CanvasRenderingContext2D | null = null;
/** Width of `text` in pixels, shaped by the same browser that draws it. */
export const widthOf = (text: string, size: number, weight: number, family = fontFamily) => {
  ctx ??= document.createElement("canvas").getContext("2d")!;
  ctx.direction = "rtl";
  ctx.font = `${weight} ${size}px "${family}"`;
  return ctx.measureText(text).width;
};

/**
 * What `text` really covers at weight 800, in ems: above and below the baseline,
 * and from the left of where it is set. Letters reach well past a line's own box
 * in Arabic, and a round number for it was wrong by a fifth of the type size.
 */
export const inkOf = (text: string) => {
  widthOf(text, 100, 800);
  ctx!.textAlign = "left";
  const b = ctx!.measureText(text);
  return {
    ascent: b.actualBoundingBoxAscent / 100, descent: b.actualBoundingBoxDescent / 100,
    left: -b.actualBoundingBoxLeft / 100, right: b.actualBoundingBoxRight / 100,
    font: { ascent: b.fontBoundingBoxAscent / 100, descent: b.fontBoundingBoxDescent / 100 },
  };
};

/** Measuring before the font is in would measure some other font. `load` resolves once it is in. */
export const useFontReady = (load: () => Promise<unknown> = waitUntilDone) => {
  const { delayRender, continueRender, cancelRender } = useDelayRender();
  const [ready, setReady] = useState(false);
  const [handle] = useState(() => delayRender("font"));
  useEffect(() => {
    // A face that fails to load fails the render: drawing in a fallback face is
    // the silent-and-wrong outcome, and every width measured would be wrong too.
    load().then(
      () => {
        setReady(true);
        continueRender(handle);
      },
      (err) => cancelRender(err),
    );
  }, [handle, load, continueRender, cancelRender]);
  return ready;
};
