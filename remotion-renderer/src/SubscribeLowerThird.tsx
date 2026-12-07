/**
 * SubscribeLowerThird — transparent YouTube "subscribe" lower third.
 *
 * Composited as the FINAL pass over an outro. It is channel/format specific but
 * NOT episode specific, so the pipeline renders it once into a cache and reuses
 * that file instead of rendering per episode:
 *
 *   npx remotion render SubscribeLowerThird out.mov --props=props.json \
 *     --codec=prores --prores-profile=4444 --pixel-format=yuva444p10le \
 *     --image-format=png --hardware-acceleration=if-possible
 *
 * Designed at a 1920x1080 reference and scaled by height/1080, so it renders
 * correctly at 2560x1440 or 1080p. 5 seconds at 30 fps by default.
 *
 * Animation contract (all frame-based — no CSS transitions):
 *   - white bar (avatar + channel name + button) slides up from the bottom
 *     centre with ease-out cubic
 *   - button presses in (scale 1 -> 0.93) with ease-out over pressLeadSeconds
 *   - button releases exactly on `toggleSeconds` -> spring back with a slight
 *     bounce, and the label flips Subscribe -> Subscribed on that exact frame
 *   - the bar then slides fully down and out with ease-in, FINISHING
 *     `exitLeadFrames` before the composition ends, so it is never cut off
 *
 * The composite pass offsets this cached overlay so `toggleSeconds` lands on the
 * frame the narrator says "subscribe".
 */
import React, { useEffect, useState } from "react";
import {
  AbsoluteFill,
  Easing,
  continueRender,
  delayRender,
  interpolate,
  spring,
  staticFile,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";

export type SubscribeLowerThirdProps = {
  /** Channel display name, e.g. "Split Node". */
  channelName: string;
  /** public/ path to the channel avatar. */
  avatar?: string;
  /** public/ path to the Roboto woff2 (variable, 100-900). */
  font?: string;
  /** Seconds the bar takes to slide in. */
  slideInSeconds?: number;
  /** Total length of this overlay. 5 s by default. */
  durationSeconds: number;
  /** Seconds INTO THIS COMPOSITION when the button flips to "Subscribed". */
  toggleSeconds: number;
  /** How long before the flip the button is pressed down. */
  pressLeadSeconds?: number;
  /** Length of the slide-down exit. */
  exitSeconds?: number;
  /** Frames of empty tail after the exit has fully finished. */
  exitLeadFrames?: number;
  buttonTextBefore?: string;
  buttonTextAfter?: string;
  fps?: number;
  width?: number;
  height?: number;
};

const REF_HEIGHT = 1080;

// Roboto is loaded from public/subscribe/ so no network fetch and no
// @remotion/google-fonts dependency is needed at render time.
const useRoboto = (font: string) => {
  const [handle] = useState(() => delayRender("Loading Roboto"));
  useEffect(() => {
    let cancelled = false;
    const face = new FontFace("Roboto", `url("${staticFile(font)}") format("woff2")`, {
      style: "normal",
      weight: "100 900",
    });
    face
      .load()
      .then((loaded) => {
        if (cancelled) return;
        (document.fonts as unknown as { add: (f: FontFace) => void }).add(loaded);
        continueRender(handle);
      })
      .catch(() => {
        // Never block a render on a font; fall back to the system stack.
        if (!cancelled) continueRender(handle);
      });
    return () => {
      cancelled = true;
    };
  }, [font, handle]);
};

export const SubscribeLowerThird: React.FC<SubscribeLowerThirdProps> = ({
  channelName,
  avatar = "subscribe/splitnode_avatar.jpg",
  font = "subscribe/roboto-latin.woff2",
  slideInSeconds = 0.7,
  durationSeconds,
  toggleSeconds,
  pressLeadSeconds = 0.18,
  exitSeconds = 0.75,
  exitLeadFrames = 3,
  buttonTextBefore = "Subscribe",
  buttonTextAfter = "Subscribed",
}) => {
  useRoboto(font);

  const frame = useCurrentFrame();
  const { fps, height, width } = useVideoConfig();
  const s = height / REF_HEIGHT; // uniform scale factor

  const totalFrames = Math.max(1, Math.round(durationSeconds * fps));
  const slideFrames = Math.max(1, Math.round(slideInSeconds * fps));
  const exitFrames = Math.max(2, Math.round(exitSeconds * fps));
  const lead = Math.max(0, Math.min(exitLeadFrames, Math.floor(totalFrames / 4)));
  const pressStart = Math.max(0, Math.round((toggleSeconds - pressLeadSeconds) * fps));
  const releaseFrame = Math.max(pressStart + 1, Math.round(toggleSeconds * fps));

  // ---- entrance: slide up from below the frame, ease-out cubic ----
  const slide = interpolate(frame, [0, slideFrames], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.out(Easing.cubic),
  });

  // ---- exit: slide fully down + fade, FINISHING before the composition ends ----
  const exitStart = Math.max(slideFrames + 1, totalFrames - exitFrames - lead);
  const exitEnd = Math.max(exitStart + 1, totalFrames - lead);
  const exit = interpolate(frame, [exitStart, exitEnd], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.in(Easing.cubic),
  });

  // ---- button: press (ease-out) then release (spring with a slight bounce) ----
  let buttonScale = 1;
  if (frame >= releaseFrame) {
    const bounce = spring({
      frame: frame - releaseFrame,
      fps,
      config: { damping: 9, stiffness: 220, mass: 0.55 },
      durationInFrames: Math.round(fps * 0.8),
    });
    // spring overshoots past 1 -> the button pops slightly above rest size.
    buttonScale = interpolate(bounce, [0, 1], [0.93, 1]);
  } else if (frame >= pressStart) {
    buttonScale = interpolate(frame, [pressStart, releaseFrame], [1, 0.93], {
      extrapolateLeft: "clamp",
      extrapolateRight: "clamp",
      easing: Easing.out(Easing.cubic),
    });
  }
  const pressDepth = interpolate(buttonScale, [0.93, 1], [1, 0], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  // Label swap is a 3-frame crossfade that FINISHES exactly on the release
  // frame, so "Subscribed" is fully in place on the frame the narrator says it.
  const beforeOpacity = interpolate(frame, [releaseFrame - 3, releaseFrame - 1], [1, 0], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const afterOpacity = interpolate(frame, [releaseFrame - 2, releaseFrame], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  // ---- layout metrics (1080p reference, scaled) ----
  const barW = 700 * s; // narrower bar: avatar + name + button only
  const barH = 124 * s;
  const bottomGap = 90 * s;
  const restTop = height - bottomGap - barH;
  const startTop = height + 40 * s;
  const exitTravel = bottomGap + barH + 40 * s; // fully clear of the frame
  const top = interpolate(slide, [0, 1], [startTop, restTop]) + exit * exitTravel;

  const avatarD = 88 * s;
  const btnW = 248 * s;
  const btnH = 54 * s;

  const dim = 1 - pressDepth * 0.08;

  return (
    <AbsoluteFill style={{ backgroundColor: "transparent" }}>
      <div
        style={{
          position: "absolute",
          left: (width - barW) / 2,
          top,
          width: barW,
          height: barH,
          opacity: 1 - exit,
          display: "flex",
          alignItems: "center",
          boxSizing: "border-box",
          paddingLeft: 20 * s,
          paddingRight: 20 * s,
          gap: 20 * s,
          background: "#ffffff",
          borderRadius: 14 * s,
          boxShadow: `0px ${10 * s}px ${40 * s}px rgba(0,0,0,0.42)`,
          fontFamily: '"Roboto", "Segoe UI", "Helvetica Neue", Arial, sans-serif',
        }}
      >
        {avatar ? (
          <img
            src={staticFile(avatar)}
            alt=""
            style={{
              width: avatarD,
              height: avatarD,
              borderRadius: "50%",
              objectFit: "cover",
              flexShrink: 0,
              boxShadow: `inset 0 0 0 ${1 * s}px rgba(0,0,0,0.08)`,
            }}
          />
        ) : null}

        <div
          style={{
            display: "flex",
            flexDirection: "column",
            justifyContent: "center",
            minWidth: 0,
            flex: 1,
          }}
        >
          <div
            style={{
              fontSize: 42 * s,
              fontWeight: 700,
              lineHeight: 1.05,
              color: "#0f0f0f",
              letterSpacing: -0.4 * s,
              whiteSpace: "nowrap",
              overflow: "hidden",
              textOverflow: "ellipsis",
            }}
          >
            {channelName}
          </div>
        </div>

        {/* Fixed-width black YouTube subscribe button. */}
        <div
          style={{
            width: btnW,
            height: btnH,
            flexShrink: 0,
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            borderRadius: btnH / 2,
            background: "#0f0f0f",
            filter: `brightness(${dim})`,
            transform: `scale(${buttonScale})`,
            transformOrigin: "50% 50%",
            boxShadow: `0px ${6 * s * (1 - pressDepth)}px ${18 * s * (1 - pressDepth)}px rgba(0,0,0,0.28)`,
            overflow: "hidden",
          }}
        >
          <span
            style={{
              position: "relative",
              fontSize: 25 * s,
              fontWeight: 500,
              color: "#ffffff",
              lineHeight: 1,
              letterSpacing: 0.1 * s,
              whiteSpace: "nowrap",
            }}
          >
            <span style={{ opacity: beforeOpacity, display: "inline-block" }}>
              {buttonTextBefore}
            </span>
            <span
              style={{
                position: "absolute",
                inset: 0,
                display: "flex",
                alignItems: "center",
                justifyContent: "center",
                opacity: afterOpacity,
              }}
            >
              {buttonTextAfter}
            </span>
          </span>
        </div>
      </div>
    </AbsoluteFill>
  );
};
