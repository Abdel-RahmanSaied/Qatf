import { Composition } from "remotion";
import sample from "../sample/manifest.json";
import promoSample from "../sample/promo-manifest.json";
import { Finished, type FinishedProps } from "./Finished";
import { validateManifest } from "./manifest.mjs";
import { Promo, type PromoProps } from "./Promo";
import { validatePromoManifest } from "./promo-manifest.mjs";
import { promoTotal } from "./promo-schedule.mjs";
import { totalSeconds } from "./schedule.mjs";

const clipMetadata = ({ props }: { props: FinishedProps }) => {
  const m = validateManifest(props.manifest);
  return { fps: m.fps, durationInFrames: Math.ceil(totalSeconds(m) * m.fps) };
};

export const RemotionRoot = () => (
  <>
    <Composition
      id="Finished"
      component={Finished}
      width={1080}
      height={1920}
      defaultProps={{ manifest: validateManifest(sample) }}
      calculateMetadata={clipMetadata}
    />
    <Composition
      id="Pulse"
      component={Finished}
      width={1080}
      height={1920}
      defaultProps={{ manifest: validateManifest({ ...sample, template: "pulse" }) }}
      calculateMetadata={clipMetadata}
    />
    <Composition
      id="Cinema"
      component={Finished}
      width={1080}
      height={1920}
      defaultProps={{ manifest: validateManifest({ ...sample, template: "cinema" }) }}
      calculateMetadata={clipMetadata}
    />
    <Composition
      id="Promo"
      component={Promo}
      width={1080}
      height={1920}
      defaultProps={{ manifest: validatePromoManifest(promoSample) } satisfies PromoProps}
      calculateMetadata={({ props }) => {
        const m = validatePromoManifest(props.manifest);
        return { fps: m.fps, durationInFrames: Math.ceil(promoTotal(m) * m.fps) };
      }}
    />
  </>
);
