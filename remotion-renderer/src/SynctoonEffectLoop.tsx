import React from "react";
import { AbsoluteFill, useCurrentFrame } from "remotion";

type Props = {
  grainOpacity?: number;
  crtVignette?: number;
  speed?: number;
};

/** Test-only transparent effect layer; no footage, audio, text, or opaque fill. */
export const SynctoonEffectLoop: React.FC<Props> = ({
  grainOpacity = 0.28,
  crtVignette = 1.5,
  speed = 3,
}) => {
  const frame = useCurrentFrame();
  return (
    <AbsoluteFill style={{ background: "transparent", pointerEvents: "none" }}>
      <svg width="100%" height="100%" viewBox="0 0 100 100" preserveAspectRatio="none">
        <defs>
          <filter id="grain">
            <feTurbulence
              type="fractalNoise"
              baseFrequency=".8"
              numOctaves="3"
              seed={Math.floor(frame * speed)}
            />
          </filter>
          <radialGradient id="vignette">
            <stop offset="48%" stopColor="#000" stopOpacity="0" />
            <stop offset="100%" stopColor="#000" stopOpacity={Math.min(1, crtVignette * 0.5)} />
          </radialGradient>
        </defs>
        <rect width="100" height="100" filter="url(#grain)" opacity={grainOpacity} />
        <rect width="100" height="100" fill="url(#vignette)" />
        <rect width="100" height="100" fill="none" stroke="#000" strokeWidth=".5" opacity=".22" />
      </svg>
    </AbsoluteFill>
  );
};
