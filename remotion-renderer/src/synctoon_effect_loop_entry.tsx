import React from "react";
import { Composition, registerRoot } from "remotion";
import { SynctoonEffectLoop } from "./SynctoonEffectLoop";

const Root: React.FC = () => (
  <Composition
    id="SynctoonEffectLoop"
    component={SynctoonEffectLoop}
    durationInFrames={900}
    fps={30}
    width={2560}
    height={1440}
  />
);

registerRoot(Root);
