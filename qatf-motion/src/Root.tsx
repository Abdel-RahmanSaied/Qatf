import { Composition } from "remotion";
import sample from "../sample/manifest.json";
import { Finished, type FinishedProps } from "./Finished";
import { validateManifest } from "./manifest.mjs";
import { totalSeconds } from "./schedule.mjs";

export const RemotionRoot = () => (
  <Composition
    id="Finished"
    component={Finished}
    width={1080}
    height={1920}
    defaultProps={{ manifest: validateManifest(sample) } satisfies FinishedProps}
    calculateMetadata={({ props }) => {
      // A bad manifest stops here, naming the field, before any frame is drawn.
      const m = validateManifest(props.manifest);
      return { fps: m.fps, durationInFrames: Math.ceil(totalSeconds(m) * m.fps) };
    }}
  />
);
