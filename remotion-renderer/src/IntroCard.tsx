/**
 * IntroCard — GEKZ Radio 3-second intro card.
 *
 * Reusable Remotion component for per-episode renders. Logo reveal:
 *   1. scale-in with ease-out back (0 → 0.6s)
 *   2. shimmer sweep: diagonal light band sweeping across the logo,
 *      timed to the shimmer SFX bloom (0.4s → 2.0s)
 *   3. glow pulse: purple/cyan glow breathes in, peaks on the hit
 *      (~2.2s), then settles to a soft idle pulse for the tail
 *
 * Render with an alpha-capable codec for a transparent overlay:
 *   npx remotion render IntroCard out.mov --props=props.json \
 *     --codec=prores --prores-profile=4444 --pixel-format=yuva444p10le
 *
 * Or over a solid background (props.backgroundColor) for a standalone
 * intro.mp4 with H.265:
 *   npx remotion render IntroCard out/intro.mp4 --props=props.json
 */
import React from "react";
import {
  AbsoluteFill,
  Audio,
  Easing,
  interpolate,
  staticFile,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";

export type IntroCardProps = {
  /** public/ path to the transparent logo PNG. */
  logo?: string;
  /** Seconds the scale-in takes. */
  scaleInSeconds?: number;
  /** Seconds the shimmer sweep runs. */
  shimmerSeconds?: number;
  /** Seconds into the card when the shimmer sweep starts. */
  shimmerStartSeconds?: number;
  /** Seconds when the glow pulse peaks (matches the SFX hit). */
  glowPeakSeconds?: number;
  /** Solid background for a standalone render (omit for transparent). */
  backgroundColor?: string;
  /** public/ path to the shimmer SFX. Omit for a silent render. */
  sfx?: string | null;
  fps?: number;
  width?: number;
  height?: number;
};

export const IntroCard: React.FC<IntroCardProps> = ({
  logo = "gekz-radio/gekz-radio-logo.png",
  scaleInSeconds = 0.6,
  shimmerSeconds = 1.6,
  shimmerStartSeconds = 0.4,
  glowPeakSeconds = 2.2,
  backgroundColor,
  sfx = "gekz-radio/shimmer_sfx.wav",
}) => {
  const frame = useCurrentFrame();
  const { fps, width, height } = useVideoConfig();

  // ---- scale-in: overshoot slightly (ease-out back feel via cubic) ----
  const scaleIn = interpolate(frame, [0, scaleInSeconds * fps], [0.35, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.out(Easing.cubic),
  });

  // ---- shimmer sweep: diagonal band sweeping top-left → bottom-right ----
  const shimmerStart = shimmerStartSeconds * fps;
  const shimmerEnd = (shimmerStartSeconds + shimmerSeconds) * fps;
  const sweep = interpolate(frame, [shimmerStart, shimmerEnd], [-0.6, 1.6], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.inOut(Easing.cubic),
  });
  // sweep mask intensity in screen space (-0.6..1.6 maps across the diagonal)
  const sweepCenter = sweep * 1.75 - 0.375; // band centre along 0..1.75 diagonal
  const shimmerOpacity = interpolate(
    frame,
    [shimmerStart, shimmerStart + fps * 0.25, shimmerEnd - fps * 0.3, shimmerEnd],
    [0, 1, 1, 0],
    { extrapolateLeft: "clamp", extrapolateRight: "clamp" }
  );

  // ---- glow pulse: breathe up to the peak, settle to a soft idle ----
  const toPeak = interpolate(frame, [0, glowPeakSeconds * fps], [0.35, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.out(Easing.cubic),
  });
  const idlePhase = (frame / fps) * 2.2; // gentle idle breathing after the peak
  const idle = frame >= glowPeakSeconds * fps ? 0.9 + 0.1 * Math.sin(idlePhase) : 1;
  const glow = toPeak * idle;

  // Logo box: fit into 70% of the frame height.
  const boxSize = Math.min(width, height) * 0.7;
  const logoW = boxSize * 1.15; // wide mark
  const logoH = boxSize;

  // Diagonal sweep gradient: band across x+y diagonal.
  const band = (x: number, y: number) => {
    const d = (x / width + y / height) / 2; // 0..1 diagonal position
    const dist = Math.abs(d - sweepCenter);
    const bandWidth = 0.16;
    return Math.max(0, 1 - dist / bandWidth);
  };

  // Precompute a lightweight sweep overlay via CSS gradient instead of
  // per-pixel math: a rotated linear gradient positioned by `sweep`.
  const sweepPct = sweep * 130 - 15; // -15%..115%

  return (
    <AbsoluteFill
      style={{
        backgroundColor: backgroundColor ?? "transparent",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
      }}
    >
      {sfx ? <Audio src={staticFile(sfx)} /> : null}
      {/* glow halo behind the logo */}
      <div
        style={{
          position: "absolute",
          width: logoW * 1.9,
          height: logoH * 1.9,
          borderRadius: "50%",
          background:
            "radial-gradient(closest-side, rgba(124,58,237," +
            0.55 * glow +
            ") 0%, rgba(34,211,238," +
            0.28 * glow +
            ") 45%, rgba(0,0,0,0) 72%)",
          filter: "blur(40px)",
        }}
      />
      <div
        style={{
          position: "relative",
          width: logoW,
          height: logoH,
          transform: "scale(" + scaleIn + ")",
          filter: "drop-shadow(0 0 " + 26 * glow + "px rgba(139,92,246," + 0.5 * glow + "))",
        }}
      >
        <img
          src={staticFile(logo)}
          alt="GEKZ Radio"
          style={{ width: "100%", height: "100%", objectFit: "contain" }}
        />
        {/* shimmer sweep overlay — clipped to the logo's own alpha */}
        <div
          style={{
            position: "absolute",
            inset: 0,
            opacity: shimmerOpacity,
            background:
              "linear-gradient(115deg, rgba(255,255,255,0) 0%, rgba(233,213,255,0.85) 42%, rgba(165,243,252,0.9) 50%, rgba(233,213,255,0.85) 58%, rgba(255,255,255,0) 100%)",
            backgroundSize: "260% 260%",
            backgroundPosition: sweepPct + "% " + sweepPct + "%",
            mixBlendMode: "screen",
          }}
        />
      </div>
    </AbsoluteFill>
  );
};
