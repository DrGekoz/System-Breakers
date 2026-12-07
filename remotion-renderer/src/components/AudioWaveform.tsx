/**
 * AudioWaveform.tsx — audio-reactive waveform at the bottom of the frame
 * (replaces the old ffmpeg showwaves filter). Uses @remotion/media-utils:
 *   1. useAudioData(audioSrc) -> AudioData (PCM samples)
 *   2. visualizeAudio({audioData, frame, fps, numberOfSamples})
 * Bars react to the REAL narration mix in real time.
 */
import React from "react";
import { AbsoluteFill, useCurrentFrame, useVideoConfig } from "remotion";
import {
  useAudioData,
  visualizeAudio,
} from "@remotion/media-utils";

interface AudioWaveformProps {
  audioSrc: string;
  barCount?: number; // MUST be a power of 2 (visualizeAudio requirement)
  height?: number; // px
  color?: string;
  opacity?: number;
  bottom?: number;
}

export const AudioWaveform: React.FC<AudioWaveformProps> = ({
  audioSrc,
  barCount = 64,
  height = 90,
  color = "#00D7FF",
  opacity = 0.35,
  bottom = 0,
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const audioData = useAudioData(audioSrc);

  // HIGH SENSITIVITY: strong gain + minimum floor so quiet speech drives
  // ALL bars (not just the left few). Uses the voice RMS envelope so the
  // whole bar field breathes with the audio, full width.
  const GAIN = 5.0;
  const MIN_FLOOR = 0.10;

  if (!audioData) {
    // Fallback: static flat bars so layout never collapses
    return (
      <AbsoluteFill style={{ pointerEvents: "none" }}>
        <div
          style={{
            position: "absolute",
            left: 0,
            right: 0,
            bottom,
            height,
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            gap: 4,
            background: "linear-gradient(to top, rgba(0,0,0,0.5), transparent)",
            opacity,
          }}
        >
          {Array.from({ length: barCount }).map((_, i) => (
            <div
              key={i}
              style={{
                width: 6,
                height: 20,
                backgroundColor: color,
                borderRadius: 3,
              }}
            />
          ))}
        </div>
      </AbsoluteFill>
    );
  }

  const frequencies = visualizeAudio({ audioData, frame, fps, numberOfSamples: barCount });
  const amp = Math.min(1, Math.max(MIN_FLOOR, Math.max(...frequencies, 0) * GAIN));

  return (
    <AbsoluteFill style={{ pointerEvents: "none" }}>
      <div
        style={{
          position: "absolute",
          left: 0,
          right: 0,
          bottom,
          height,
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          gap: 4,
          padding: "0 40px",
          background: "linear-gradient(to top, rgba(0,0,0,0.55), transparent)",
          opacity,
        }}
      >
        {Array.from({ length: barCount }).map((_, i) => {
          const spectrum = frequencies[i] ?? 0;
          const barAmp = Math.min(1, Math.max(MIN_FLOOR, spectrum * GAIN));
          return (
            <div
              key={i}
              style={{
                width: 6,
                                height: Math.max(4, barAmp * height * 0.9),
                                background: `hsl(${(i / barCount) * 360}, 85%, 58%)`,
                boxShadow: `0 0 8px ${color}`,
              }}
            />
          );
        })}
      </div>
    </AbsoluteFill>
  );
};
