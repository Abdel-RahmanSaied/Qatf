import { useLayoutEffect, useRef, useMemo } from "react";
import { AbsoluteFill, staticFile } from "remotion";
import { BigLine } from "./BigLine";
import { captionWidth, Captions } from "./Captions";
import { EndCard, Title } from "./Cards";
import { ClipArt, looks } from "./ClipArt";
import { useFontReady } from "./look";
import type { Manifest } from "./manifest.mjs";
import { Speaker } from "./Speaker";
import { timeline } from "./timeline";

function Logo({pixels}: {pixels: string}) {
  const ref = useRef<HTMLCanvasElement>(null);
  useLayoutEffect(() => {
    const rgba = Uint8ClampedArray.from(atob(pixels), c => c.charCodeAt(0));
    ref.current?.getContext("2d")?.putImageData(new ImageData(rgba,48,48),0,0);
  },[pixels]);
  return <canvas width={48} height={48} ref={ref}
    style={{position:"absolute",top:84,left:62,width:94,height:94}} />;
}

export type FinishedProps = { manifest: Manifest };

/**
 * One finished clip, drawn entirely from its manifest: no file system, so the
 * same component can go into a Player. No sound either; it is mixed afterwards.
 */
export const Finished = ({ manifest }: FinishedProps) => {
  const ready = useFontReady();
  return <AbsoluteFill style={{ background: looks[manifest.template].paper }}>{ready ? <Scene m={manifest} /> : null}</AbsoluteFill>;
};

/** Everything that measures text, so it is only ever mounted once the font is in. */
const Scene = ({ m }: { m: Manifest }) => {
  const t = useMemo(() => timeline(m, text => captionWidth(text, m.brand_font)), [m]);
  // The render server passes served URLs; Studio has only the public/ folder.
  const video = m.media?.video ?? staticFile(m.video);
  const lastFrame = m.media?.last_frame ?? staticFile(m.last_frame);
  return (
    <>
      <ClipArt template={m.template} t={t} />
      <Title m={m} t={t} />
      <Speaker zoomMode={m.zoom} t={t} template={m.template} face={m.face} video={video} lastFrame={lastFrame} />
      <BigLine m={m} t={t} />
      <Captions m={m} t={t} />
      {m.brand_logo && <Logo pixels={m.brand_logo} />}
      {m.end_card ? <EndCard template={m.template} end={m.end_card} t={t} rtl={m.direction === "rtl"} /> : null}
    </>
  );
};
