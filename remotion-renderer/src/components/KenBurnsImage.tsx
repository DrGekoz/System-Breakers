/**
 * KenBurnsImage.tsx — cinematic still-image motion.
 *
 * Cycles through motion styles each shot: zoom-in, zoom-out, slide-left,
 * slide-right, slide-up, slide-down (~5% movement, matching the old ffmpeg
 * zoompan feel but smoother, eased). Uses transform scale+translate so the
 * image never re-rasterizes per frame (GPU compositing).
 *
 * Input (from the shot manifest):
 *   imagePath  — absolute path to the image (loaded via staticFile/import)
 *   duration   — shot on-screen seconds
 *   motion     — optional forced style ('zoom-in'|'zoom-out'|'slide-left'|...)
 *                default: auto-cycle based on shot index
 *   zoom       — zoom intensity (default 1.12 = 12%, ~= old zoompan 5%+)
 */
import React from "react";
import {
  AbsoluteFill,
  Img,
  interpolate,
  useCurrentFrame,
  useVideoConfig,
  staticFile,
} from "remotion";
import { Easing } from "remotion";

export const isRemoteOrAbsolute = (p: string) =>
  /^(https?:|data:|file:)/.test(p) || p.startsWith("/") || /^[A-Za-z]:[\\/]/.test(p);

export type MotionStyle =
  | "zoom-in"
  | "zoom-out"
  | "slide-left"
  | "slide-right"
  | "slide-up"
  | "slide-down";

const MOTION_SEQ: MotionStyle[] = [
  "zoom-in",
  "slide-right",
  "zoom-out",
  "slide-left",
  "zoom-in",
  "slide-up",
  "zoom-out",
  "slide-down",
];

export const motionForIndex = (i: number): MotionStyle =>
  MOTION_SEQ[i % MOTION_SEQ.length];

interface Props {
  imagePath: string;
  duration: number;
  motion?: MotionStyle;
  zoom?: number; // 1.12 default (12%)
  slidePx?: number; // ~5% of 1920 = 96px default
  index?: number;
}

export const KenBurnsImage: React.FC<Props> = ({
  imagePath,
  duration,
  motion,
  zoom = 1.12,
  slidePx = 96,
  index = 0,
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const style = motion ?? motionForIndex(index);

  const totalFrames = Math.max(1, Math.round(duration * fps));
  // Ease in/out so motion feels cinematic, not linear
  const t = interpolate(frame, [0, totalFrames], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.inOut(Easing.cubic),
  });

  let scale = 1;
  let tx = 0;
  let ty = 0;

  switch (style) {
    case "zoom-in":
      scale = interpolate(t, [0, 1], [1, zoom]);
      break;
    case "zoom-out":
      scale = interpolate(t, [0, 1], [zoom, 1]);
      break;
    case "slide-left":
      scale = zoom * 0.94; // keep edges covered while sliding
      tx = interpolate(t, [0, 1], [0, -slidePx]);
      break;
    case "slide-right":
      scale = zoom * 0.94;
      tx = interpolate(t, [0, 1], [0, slidePx]);
      break;
    case "slide-up":
      scale = zoom * 0.94;
      ty = interpolate(t, [0, 1], [0, -slidePx * 0.56]); // 16:9 -> vertical ~5%
      break;
    case "slide-down":
      scale = zoom * 0.94;
      ty = interpolate(t, [0, 1], [0, slidePx * 0.56]);
      break;
  }

  return (
    <AbsoluteFill style={{ backgroundColor: "#000", overflow: "hidden" }}>
      <Img
        src={isRemoteOrAbsolute(imagePath) ? imagePath : staticFile(imagePath)}
        style={{
          position: "absolute",
          width: "100%",
          height: "100%",
          objectFit: "cover",
          transform: `scale(${scale}) translate(${tx}px, ${ty}px)`,
          // render at higher res internally so scale never blurs
          willChange: "transform",
        }}
      />
    </AbsoluteFill>
  );
};
