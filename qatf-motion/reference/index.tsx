import { Audio } from "@remotion/media";
import { AbsoluteFill, Composition, registerRoot, staticFile } from "remotion";
import { BigLine } from "./BigLine";
import { Captions } from "./Captions";
import { EndCard, Title } from "./Cards";
import { END_SECONDS, FPS, SPEECH_SECONDS } from "./clip";
import { SAFFRON, useFontReady } from "./look";
import { Speaker } from "./Speaker";

const Clip = () => {
  const ready = useFontReady();
  return (
    <AbsoluteFill style={{ background: SAFFRON }}>
      <Audio src={staticFile("voice.wav")} />
      <Audio src={staticFile("bed.wav")} />
      {ready ? (
        <>
          <Title />
          <Speaker />
          <BigLine />
          <Captions />
          <EndCard />
        </>
      ) : null}
    </AbsoluteFill>
  );
};

registerRoot(() => (
  <Composition id="Clip" component={Clip} width={1080} height={1920} fps={FPS} durationInFrames={Math.round((SPEECH_SECONDS + END_SECONDS) * FPS)} />
));
