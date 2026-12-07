/**
 * KeywordHighlight.tsx — per-word key-word on-screen highlights
 * (Remotion port of split_node_titles.py _keyword_events).
 *
 * Words pop in CENTRED on a row at 0.62H the instant each is SPOKEN
 * (whisper-matched), Bahnschrift white core + cyan glow, stay until the
 * phrase ends. Contiguous layout, never overlapping.
 */
import React from "react";
import {
  AbsoluteFill,
  interpolate,
  useCurrentFrame,
  useVideoConfig,
  spring,
} from "remotion";

interface Word {
  text: string;
  start: number; // absolute video seconds
  end: number;
}

interface KeywordHighlightProps {
  words: Word[];
  groupStart: number; // absolute seconds phrase starts
  groupEnd: number; // absolute seconds phrase ends (+0.9 hold)
  width?: number;
  height?: number;
}

export const KeywordHighlight: React.FC<KeywordHighlightProps> = ({
  words,
  groupStart,
  groupEnd,
  width = 1920,
  height = 1080,
}) => {
  const frame = useCurrentFrame(); // relative to Sequence (already shifted)
  const { fps } = useVideoConfig();

  if (!words || words.length === 0) return null;

  const fontSize = Math.round(height * 0.05);
  const cy = Math.round(height * 0.62);
  const gap = Math.round(fontSize * 0.35);

  // Use the browser's real font metrics via flex layout. The old renderer
  // guessed each word's width (0.55em), which caused longer keyword phrases
  // to collide and display as WATER'SDRYINGUP. Each word still keeps its own
  // whisper-timed pop, but the row now has reliable spacing and centering.
  const entries = words.map((w) => ({
    text: w.text.toUpperCase(),
    start: w.start - groupStart,
    end: w.end - groupStart,
  }));

  const activeIndex = entries.findIndex((e, i) => {
    const nextStart = entries[i + 1]?.start ?? Infinity;
    return frame >= Math.max(0, e.start) && frame < nextStart;
  });
  const hasActive = activeIndex >= 0;

  return (
    <AbsoluteFill style={{ pointerEvents: "none" }}>
      {hasActive ? (
        <div
          style={{
            position: "absolute",
            inset: 0,
            backdropFilter: "blur(1.5px)",
            WebkitBackdropFilter: "blur(1.5px)",
          }}
        />
      ) : null}
      <div
        style={{
          position: "absolute",
          left: width / 2,
          top: cy,
          transform: "translate(-50%, -50%)",
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          gap,
          fontFamily: "Bahnschrift, sans-serif",
          fontSize,
          fontWeight: 700,
          whiteSpace: "nowrap",
        }}
      >
      {entries.map((e, i) => {

        const startFrame = Math.round(e.start * fps);
        const visible = i === activeIndex;

        const popScale = spring({
          frame: Math.max(0, frame - startFrame),
          fps,
          config: { damping: 11, stiffness: 120, mass: 0.5 },
        });
        const scale = interpolate(popScale, [0, 1], [0.6, 1.1], {
          extrapolateLeft: "clamp",
          extrapolateRight: "clamp",
        });
        const settleScale = interpolate(frame - startFrame, [6, 12], [1.1, 1], {
          extrapolateLeft: "clamp",
          extrapolateRight: "clamp",
        });

        // fade out near group end
        const endFrame = Math.round((e.end >= 0 ? e.end : groupEnd - groupStart) * fps);
        const fadeOut = interpolate(frame, [endFrame - 6, endFrame], [1, 0], {
          extrapolateLeft: "clamp",
          extrapolateRight: "clamp",
        });

        return (
          <div
            key={i}
            style={{
              position: "absolute",
              transform: `scale(${scale * settleScale})`,
              opacity: visible ? fadeOut : 0,
              fontFamily: "Bahnschrift, sans-serif",
              fontSize,
              fontWeight: 700,
              color: "#FFFFFF",
              whiteSpace: "nowrap",
              textShadow: `0 0 12px rgba(0,215,255,0.9), 0 0 30px rgba(0,215,255,0.5)`,
            }}
          >
            {e.text}
          </div>
        );
      })}
      </div>
    </AbsoluteFill>
  );
};
