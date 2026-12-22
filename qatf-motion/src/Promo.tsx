import { Video } from "@remotion/media";
import { AbsoluteFill, Sequence, staticFile, useCurrentFrame } from "remotion";
import { useFontReady } from "./look";
import { Captions } from "./promo/Captions";
import { EndCard } from "./promo/EndCard";
import { Header } from "./promo/Header";
import { EDGE, loadPromoFonts } from "./promo/look";
import type { PromoManifest } from "./promo-manifest.mjs";
import { endCardAt, HEADER_FADE, zoomAt } from "./promo-schedule.mjs";

export type PromoProps = { manifest: PromoManifest };

/**
 * One promo, drawn entirely from its manifest: no file system, as in `Finished`. No
 * sound either; the voice and the two effects are mixed afterwards.
 */
export const Promo = ({ manifest }: PromoProps) => {
  const ready = useFontReady(loadPromoFonts);
  return <AbsoluteFill style={{ background: EDGE }}>{ready ? <Scene m={manifest} /> : null}</AbsoluteFill>;
};

/** Everything that measures text, so it is only ever mounted once the fonts are in. */
const Scene = ({ m }: { m: PromoManifest }) => {
  const frame = useCurrentFrame();
  // The render server passes served URLs; Studio has only the public/ folder.
  const video = m.media?.video ?? staticFile(m.video);
  const first = m.media?.frame ?? staticFile(m.frame);
  const thumbnail = m.thumbnail === undefined ? undefined : (m.media?.thumbnail ?? staticFile(m.thumbnail));
  const end = Math.round(endCardAt(m) * m.fps);
  return (
    <>
      {frame < end ? (
        // Zoomed from the top edge: the face grows and moves down, away from the header.
        <AbsoluteFill style={{ transformOrigin: "50% 0%", scale: `${zoomAt(m, frame / m.fps)}` }}>
          <Video src={video} muted style={{ width: 1080, height: 1920 }} />
        </AbsoluteFill>
      ) : null}
      <Captions m={m} />
      {/* It fades in while the header fades out, over the silent hold that ends the speech. */}
      <Sequence from={Math.max(0, end - HEADER_FADE)}>
        <EndCard m={m} thumbnail={thumbnail} frame={first} />
      </Sequence>
      <Header m={m} end={end} />
    </>
  );
};
