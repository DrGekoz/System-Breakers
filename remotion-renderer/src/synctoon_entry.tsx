import React from "react";
import { registerRoot, Composition } from "remotion";
import { SynctoonEffects, SynctoonEffectsProps } from "./SynctoonEffects";

const Root: React.FC<Record<string, unknown>> = (props) => (
  <Composition
    id="SynctoonEffects"
    component={SynctoonEffects}
    durationInFrames={10000}
    fps={30}
    width={2560}
    height={1440}
    defaultProps={{ video: "synctoon/input.mp4", ...props } as SynctoonEffectsProps}
  />
);

registerRoot(Root);
