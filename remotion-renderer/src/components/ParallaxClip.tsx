/**
 * ParallaxClip.tsx — plays a pre-rendered 2.5D parallax video clip
 * (from parallax-maker) as a shot, with per-shot cinematic motion on top.
 *
 * Motion (Joe 2026-08-20):
 *  - zoom-in only 5% (scale 1.00 -> 1.05)
 *  - slide left/right/up/down only 5% of the frame
 *  - NO black bars: the clip is magnified by OVERSCAN (1.15) so any slide or
 *    zoom stays inside the covered area — the screen is always fully covered.
 *    (The parallax clip itself is rendered edge-to-edge; magnifying it gives
 *    the headroom the slides need. 15% over-scan > 5% slide + 5% zoom.)
 *
 * Input (from the shot manifest):
 *   videoPath — parallax clip path (staticFile-relative)
 *   imagePath — still image fallback when the clip is missing
 *   duration  — shot on-screen seconds
 *   motion    — optional forced style ('zoom-in'|'slide-left'|...) for THIS shot
 *               default: auto-cycle from the shot index
 */
import React from "react";
import {
  AbsoluteFill,
  OffthreadVideo,
  Img,
  staticFile,
  interpolate,
  useCurrentFrame,
  useVideoConfig,
  Easing,
} from "remotion";
import { isRemoteOrAbsolute, motionForIndex, MotionStyle } from "./KenBurnsImage";

// Magnify the clip so slides never expose the edges (15% > 5% slide + 5% zoom).
const OVERSCAN = 1.15;
const ZOOM_IN = 1.05; // zoom-in tops out at +5% (Joe 2026-08-20)
const SLIDE_X = 96; // 5% of 1920
const SLIDE_Y = 54; // 5% of 1080

interface ParallaxClipProps {
  videoPath?: string;
  imagePath?: string;
  duration: number;
  motion?: MotionStyle;
  index?: number;
}

export const ParallaxClip: React.FC<ParallaxClipProps> = ({
  videoPath,
  imagePath,
  duration,
  motion,
  index = 0,
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const style = motion ?? motionForIndex(index);
  const totalFrames = Math.max(1, Math.round(duration * fps));
  const t = interpolate(frame, [0, totalFrames], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.inOut(Easing.cubic),
  });

  // Motion inside the over-scan: 5% zoom-in OR 5% slide (L/R/U/D).
  let scale = OVERSCAN;
  let tx = 0;
  let ty = 0;
  switch (style) {
    case "zoom-in":
      scale = interpolate(t, [0, 1], [OVERSCAN, OVERSCAN * ZOOM_IN]);
      break;
    case "zoom-out":
      scale = interpolate(t, [0, 1], [OVERSCAN * ZOOM_IN, OVERSCAN]);
      break;
    case "slide-left":
      scale = OVERSCAN;
      tx = interpolate(t, [0, 1], [0, -SLIDE_X]);
      break;
    case "slide-right":
      scale = OVERSCAN;
      tx = interpolate(t, [0, 1], [0, SLIDE_X]);
      break;
    case "slide-up":
      scale = OVERSCAN;
      ty = interpolate(t, [0, 1], [0, -SLIDE_Y]);
      break;
    case "slide-down":
      scale = OVERSCAN;
      ty = interpolate(t, [0, 1], [0, SLIDE_Y]);
      break;
  }

  const styleObj: React.CSSProperties = {
    position: "absolute",
    width: "100%",
    height: "100%",
    objectFit: "cover",
    transform: `scale(${scale}) translate(${tx}px, ${ty}px)`,
    willChange: "transform",
  };

  return (
    <AbsoluteFill style={{ backgroundColor: "#000", overflow: "hidden" }}>
      {videoPath ? (
        <OffthreadVideo src={staticFile(videoPath)} style={styleObj} muted />
      ) : imagePath ? (
        <Img
          src={isRemoteOrAbsolute(imagePath) ? imagePath : staticFile(imagePath)}
          style={styleObj}
        />
      ) : null}
    </AbsoluteFill>
  );
};
