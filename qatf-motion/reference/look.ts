import { loadFont } from "@remotion/google-fonts/Alexandria";
import { useEffect, useState } from "react";
import { Easing, useDelayRender } from "remotion";

export const { fontFamily, waitUntilDone } = loadFont("normal", {
  weights: ["600", "800"],
  subsets: ["arabic", "latin"],
});
export const SAFFRON = "#F5A91E";
export const INK = "#17120A";
export const WHITE = "#FFFFFF";
export const OUT = Easing.bezier(0.16, 1, 0.3, 1);
export const IN_OUT = Easing.bezier(0.7, 0, 0.2, 1);
export const clamp = { extrapolateLeft: "clamp", extrapolateRight: "clamp" } as const;

let ctx: CanvasRenderingContext2D | null = null;
/** Width of `text` in pixels, shaped by the same browser that draws it. */
export const widthOf = (text: string, size: number, weight: number) => {
  ctx ??= document.createElement("canvas").getContext("2d")!;
  ctx.direction = "rtl";
  ctx.font = `${weight} ${size}px ${fontFamily}`;
  return ctx.measureText(text).width;
};

/** Measuring before the font is in would measure some other font. */
export const useFontReady = () => {
  const { delayRender, continueRender } = useDelayRender();
  const [ready, setReady] = useState(false);
  const [handle] = useState(() => delayRender("font"));
  useEffect(() => {
    waitUntilDone().then(() => {
      setReady(true);
      continueRender(handle);
    });
  }, [handle, continueRender]);
  return ready;
};
