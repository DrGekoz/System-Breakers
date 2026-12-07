/**
 * TypewriterTitle.tsx — bottom-left typewriter loc/person cards
 * (Remotion port of split_node_titles.py _typewriter_events).
 *
 * Behavior:
 *  - Myriad Pro Bold ~5.2% H, bottom-left
 *  - per-char reveal over 0.7s (staggered by char advance)
 *  - 4s hold with blinking block cursor
 *  - 0.5s glitch-off: staggered char exits + RGB-split ghost copies + flicker
 *
 * Props:
 *  text      — display text (upper-cased inside)
 *  start     — absolute video seconds when typewriter starts
 *  duration  — full window (start..start+5.2 typical)
 *  kind      — 'location' (RED) | 'person' (GOLD)
 *  width/height — comp dimensions
 */
import React from "react";
import {
  AbsoluteFill,
  interpolate,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";

interface TypewriterTitleProps {
  text: string;
  start: number;
  duration: number; // full window seconds (default 5.2)
  kind: "location" | "person";
  width?: number;
  height?: number;
}

const COLOR_LOC = "#FF5555"; // red
const COLOR_PERSON = "#FFD700"; // gold
const GHOST_COLOR = "#00FFFF"; // cyan RGB-split ghost

export const TypewriterTitle: React.FC<TypewriterTitleProps> = ({
  text,
  start,
  duration = 5.2,
  kind,
  width = 1920,
  height = 1080,
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();

  const upper = text.toUpperCase();
  const chars = upper.split("");
  const typeSec = 0.7;
  const holdEnd = start + 4.7;
  const glitchEnd = start + 5.2;

  const baseY = kind === "location" ? height - 184 : height - 110;
  const margin = 48;
  const fontSize = Math.round(height * 0.052);
  const color = kind === "location" ? COLOR_LOC : COLOR_PERSON;

  // estimate char advance (Myriad Pro Bold proportional; monospace-ish proxy)
  const charW = fontSize * 0.62;
  const step = typeSec / Math.max(chars.length, 1);

  // Only render during our window (frame is relative to composition start,
  // but the parent Sequence already shifts us to start)
  const localFrame = frame;

  return (
    <AbsoluteFill style={{ pointerEvents: "none" }}>
      <div
        style={{
          position: "absolute",
          left: margin,
          top: baseY,
          display: "flex",
          alignItems: "center",
          whiteSpace: "nowrap",
          fontFamily: "Myriad Pro, MyriadPro-Bold, sans-serif",
          fontWeight: 700,
          fontSize,
          lineHeight: 1,
          color,
        }}
      >
        {chars.map((ch, i) => {
          if (ch === " ") {
            return <span key={i} style={{ width: charW * 0.55 }} />;
          }
          const tShow = i * step; // relative to local start (frame 0)
          const showFrame = Math.round(tShow * fps);
          const exitFrame = Math.round((4.7 + (i / chars.length) * 0.5) * fps);
          // visible = typed and not yet glitched out
          const visible =
            localFrame >= showFrame && localFrame < exitFrame;
          // glitch flicker in last ~0.3s of life
          const flickerStart = exitFrame - Math.round(0.3 * fps);
          const flickering = localFrame >= flickerStart && localFrame < exitFrame;
          const flickerOn = flickering && Math.floor(localFrame / 2) % 2 === 0;

          return (
            <span
              key={i}
              style={{
                display: "inline-block",
                opacity: visible ? (flickerOn ? 0.4 : 1) : 0,
                transform: flickerOn ? `translateX(${Math.sin(i * 7) * 3}px)` : undefined,
                textShadow: `0 0 ${flickering ? 18 : 6}px ${color}`,
              }}
            >
              {ch}
            </span>
          );
        })}

        {/* Blinking block cursor during hold */}
        {(() => {
          const cursorStart = Math.round(0.7 * fps);
          const cursorEnd = Math.round(4.7 * fps);
          if (localFrame < cursorStart || localFrame >= cursorEnd) return null;
          const blinkOn = Math.floor((localFrame - cursorStart) / (fps * 0.4)) % 2 === 0;
          return (
            <span
              style={{
                display: "inline-block",
                width: fontSize * 0.6,
                height: fontSize * 0.85,
                marginLeft: 4,
                backgroundColor: blinkOn ? "#FFFFFF" : "transparent",
                opacity: 0.9,
              }}
            />
          );
        })()}
      </div>

      {/* RGB-split ghost copies during glitch window (chromatic aberration) */}
      {localFrame >= Math.round((holdEnd - 0.1) * fps) &&
        localFrame <= Math.round((holdEnd + 0.45) * fps) ? (
        <>
          <div
            style={{
              position: "absolute",
              left: margin - 7,
              top: baseY,
              fontFamily: "Myriad Pro, sans-serif",
              fontWeight: 700,
              fontSize,
              color: "#00FFFF",
              opacity: 0.55 * (1 - (localFrame - (holdEnd - 0.1) * fps) / (0.55 * fps)),
            }}
          >
            {upper}
          </div>
          <div
            style={{
              position: "absolute",
              left: margin + 7,
              top: baseY,
              fontFamily: "Myriad Pro, sans-serif",
              fontWeight: 700,
              fontSize,
              color: "#FF00FF",
              opacity: 0.4 * (1 - (localFrame - (holdEnd - 0.1) * fps) / (0.55 * fps)),
            }}
          >
            {upper}
          </div>
        </>
      ) : null}
    </AbsoluteFill>
  );
};
