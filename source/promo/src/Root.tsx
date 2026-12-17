import React from "react";
import { Composition } from "remotion";
import { Spot } from "./Spot";
import timeline from "./timeline.json";

export const RemotionRoot: React.FC = () => (
  <>
    <Composition
      id="SpotHorizontal"
      component={Spot}
      durationInFrames={timeline.durationInFrames}
      fps={timeline.fps}
      width={1920}
      height={1080}
    />
    <Composition
      id="SpotVertical"
      component={Spot}
      durationInFrames={timeline.durationInFrames}
      fps={timeline.fps}
      width={1080}
      height={1920}
    />
  </>
);
