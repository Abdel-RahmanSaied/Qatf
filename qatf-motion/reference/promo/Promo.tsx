import { Audio } from "@remotion/media";
import { linearTiming, TransitionSeries } from "@remotion/transitions";
import { fade } from "@remotion/transitions/fade";
import { staticFile, Track } from "remotion";
import { PromoEndCard } from "./PromoEndCard";
import { PromoHeader } from "./PromoHeader";
import { PromoSource } from "./PromoSource";

// The vertical promo for social media: about 25 seconds that end on a question
// only the episode answers, then where to watch it.
//
//   the hook      «تعال انا هعمله لك بألفين جنيه» and the hashtag
//   the turn      «كله تمام التمام. لا. كله مش تمام التمام.»
//   the problem   «دفع. البنك خصم الفلوس. السيرفر وقع.»
//   the question  «ماذا بعد؟ ... هتعمل ايه يا وحش؟»
//   the end card  the thumbnail, the title, «شوف الحلقة كاملة على يوتيوب»
//
// Each cut is named after its first words. trimBefore is the camera clip's
// frame it starts on, the same numbering as src/episode/Cuts.tsx. Where a cut
// ends, it ends where the episode's own cut does, because those were placed
// at pauses and listened through. Two exceptions, both into a pause the
// episode removed: «السيرفر وقع» holds about a second longer, for the
// boom, and «يا وحش؟» holds a breath longer before the end card.
//
// zoom alternates between cuts, so each jump cut reads as a deliberate
// punch-in rather than a skip, and pushes in hardest on «السيرفر وقع».
//
// If the total length changes, update durationInFrames of "Promo" in
// src/Composition.tsx: the sum of the sequences minus the 10-frame fade.
export const Promo: React.FC = () => {
  return (
    <>
      <TransitionSeries name="Cuts">
        <TransitionSeries.Sequence
          name="1 · تعال انا هعمله لك"
          trimBefore={1671}
          durationInFrames={59}
        >
          <PromoSource zoom={1.15} />
        </TransitionSeries.Sequence>
        <TransitionSeries.Sequence
          name="2 · وحاطط هاشتاج"
          trimBefore={1753}
          durationInFrames={156}
        >
          <PromoSource zoom={1.3} />
        </TransitionSeries.Sequence>
        <TransitionSeries.Sequence
          name="3 · كله تمام التمام"
          trimBefore={5259}
          durationInFrames={90}
        >
          <PromoSource zoom={1.12} />
        </TransitionSeries.Sequence>
        <TransitionSeries.Sequence
          name="4 · جميل طيب، دفع"
          trimBefore={6880}
          durationInFrames={106}
        >
          <PromoSource zoom={1.22} />
        </TransitionSeries.Sequence>
        <TransitionSeries.Sequence
          name="5 · السيرفر وقع"
          trimBefore={6986}
          durationInFrames={54}
        >
          <PromoSource zoom={1.38} />
        </TransitionSeries.Sequence>
        <TransitionSeries.Sequence
          name="6 · ماذا بعد؟"
          trimBefore={7102}
          durationInFrames={130}
        >
          <PromoSource zoom={1.15} />
        </TransitionSeries.Sequence>
        <TransitionSeries.Transition
          presentation={fade()}
          timing={linearTiming({ durationInFrames: 10 })}
        />
        <TransitionSeries.Sequence name="End card" durationInFrames={150}>
          <PromoEndCard />
        </TransitionSeries.Sequence>
      </TransitionSeries>
      <Track name="Graphics">
        <PromoHeader name="Header" durationInFrames={595} />
      </Track>
      <Track name="Sound effects">
        <Audio
          name="Boom · السيرفر وقع"
          src={staticFile("sfx/vine-boom.wav")}
          from={436}
          volume={0.45}
        />
        <Audio
          name="Whoosh · end card"
          src={staticFile("sfx/whoosh.wav")}
          from={583}
          volume={0.8}
        />
      </Track>
    </>
  );
};
