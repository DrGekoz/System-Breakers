/**
 * SplitNodeVideo.tsx — THE main composition.
 *
 * Reads an episode manifest (JSON) describing the full video timeline:
 *
 * {
 *   "width": 1920, "height": 1080, "fps": 24,
 *   "audioMix": "static/audio/mix.wav",        // full narration+music mix
 *   "shots": [                                  // picture timeline
 *     { "image": "static/shots/ep013/001.png",
 *       "duration": 6.4,                        // on-screen seconds
 *       "motion": "zoom-in" | undefined         // auto-cycles if omitted
 *     }, ...
 *   ],
 *   "events": [                                 // title/SFX events (absolute seconds)
 *     { "kind": "chapter", "chapterNum": 1, "title": "The Beginning",
 *       "start": 12.3, "end": 18.0, "hasArtwork": true, "artwork": "..." },
 *     { "kind": "location", "text": "SYDNEY, AUSTRALIA", "start": 45.1 },
 *     { "kind": "person", "text": "JOHN SMITH", "start": 92.7 },
 *     { "kind": "keyword", "words": [{"text":"BITCOIN","start":100.2,"end":101.0}],
 *       "groupStart": 100.2, "groupEnd": 102.1 },
 *     { "kind": "sfx", "type": "chapter", "start": 12.3 }
 *   ]
 * }
 *
 * The manifest is written by a Python helper (render_manifest.py) that
 * adapts system_breakers.py's existing data (shots, title_events, mix).
 */
import React from "react";
import {
  AbsoluteFill,
  Audio,
  OffthreadVideo,
  Sequence,
  staticFile,
  useVideoConfig,
} from "remotion";
import { KenBurnsImage, motionForIndex } from "./components/KenBurnsImage";
import { ChapterCard } from "./components/ChapterCard";
import { TypewriterTitle } from "./components/TypewriterTitle";
import { KeywordHighlight } from "./components/KeywordHighlight";
import { AudioWaveform } from "./components/AudioWaveform";
import { SfxEngine } from "./components/SfxEngine";
import { ParallaxClip } from "./components/ParallaxClip";

export interface Shot {
  image: string;
  video?: string; // parallax clip (when pre-rendered)
  duration: number;
  motion?: string;
}

export interface TitleEvent {
  kind: "chapter" | "location" | "person" | "keyword" | "sfx";
  // chapter
  chapterNum?: number;
  title?: string;
  hasArtwork?: boolean;
  artwork?: string;
  artworkIsVideo?: boolean;
  disableText?: boolean;
  // typewriter
  text?: string;
  // keyword
  words?: { text: string; start: number; end: number }[];
  groupStart?: number;
  groupEnd?: number;
  // sfx
  type?: string;
  file?: string;
  volume?: number;
  // timing (absolute video seconds)
  start: number;
  end?: number;
}

export interface Manifest {
  width: number;
  height: number;
  fps: number;
  audioMix?: string;
  audioDuration?: number;
  backgroundVideo?: string; // single pre-concat parallax timeline (fast path)
  overlayOnly?: boolean; // transparent Remotion title/effects pass
  shots: Shot[];
  events: TitleEvent[];
}

interface Props {
  manifest: Manifest;
}

export const SplitNodeVideo: React.FC<Props> = ({ manifest }) => {
  const { fps } = useVideoConfig();
  const { width, height } = useVideoConfig();

  // Build a cumulative timeline of shot start frames
  const shotStarts: number[] = [];
  let acc = 0;
  for (const s of manifest.shots) {
    shotStarts.push(acc);
    acc += s.duration;
  }
  const totalDuration = acc;

  // Filter title events into per-kind groups (only those with real timing)
  const chapters = (manifest.events || []).filter((e) => e.kind === "chapter");
  const typewriters = (manifest.events || []).filter(
    (e) => e.kind === "location" || e.kind === "person"
  );
  const keywords = (manifest.events || []).filter((e) => e.kind === "keyword");
  // SFX events: explicit kind="sfx" OR auto-derive from chapter/typewriter/
  // keyword events so titles always get their sounds.
  const sfxEvents: { kind: "sfx"; type: string; start: number; file?: string; volume?: number }[] = [];
  for (const e of manifest.events || []) {
    if (e.kind === "sfx") {
      sfxEvents.push({ kind: "sfx", type: e.type ?? "chapter", start: e.start, file: e.file, volume: e.volume });
    } else if (e.kind === "chapter") {
      // chapter titles: typewriter reveal + typewriter clicks (Joe 2026-08-23)
      sfxEvents.push({ kind: "sfx", type: "typewriter", start: e.start });
    } else if (e.kind === "location" || e.kind === "person") {
      sfxEvents.push({ kind: "sfx", type: "typewriter", start: e.start });
    } else if (e.kind === "keyword") {
      // one "boom" per WORD, aligned to each word's spoken time (STT-matched)
      const words = (e.words ?? []).length > 0 ? e.words : [{ text: e.text ?? "", start: e.groupStart ?? e.start }];
      for (const w of words) {
        sfxEvents.push({ kind: "sfx", type: "keyword", start: w.start ?? e.start });
      }
    }
  }

  return (
    <AbsoluteFill style={{ backgroundColor: manifest.overlayOnly ? "transparent" : "#000" }}>
      {/* ---- FAST PATH: single pre-concat background video (Joe 2026-08-23) ----
          When manifest.backgroundVideo is set, the whole episode's parallax
          timeline is ONE video layer (hevc_nvenc concat). Chromium decodes ONE
          stream instead of 99 -> far less RAM, GPU-decode friendly. The
          per-shot sequences below then ONLY overlay effects; picture comes
          from the single video. */}
      {manifest.backgroundVideo ? (
        <OffthreadVideo
          src={staticFile(manifest.backgroundVideo)}
          style={{ position: "absolute", width: "100%", height: "100%", objectFit: "cover" }}
          muted
        />
      ) : null}

      {/* ---- PICTURE: parallax clip OR Ken Burns per shot, sequential ---- */}
      {!manifest.backgroundVideo && !manifest.overlayOnly &&
        manifest.shots.map((shot, i) => (
          <Sequence
            key={`shot-${i}`}
            from={Math.round(shotStarts[i] * fps)}
            durationInFrames={Math.round(shot.duration * fps)}
          >
            {shot.video ? (
              <ParallaxClip
                videoPath={shot.video}
                imagePath={shot.image}
                duration={shot.duration}
                motion={(shot.motion as any) ?? undefined}
                index={i}
              />
            ) : (
              <KenBurnsImage
                imagePath={shot.image}
                duration={shot.duration}
                motion={(shot.motion as any) ?? undefined}
                index={i}
              />
            )}
          </Sequence>
        ))}


      {/* ---- TYPEWRITER LOCATION / PERSON CARDS ---- */}
      {typewriters.map((ev, i) => (
        <Sequence
          key={`tw-${i}`}
          from={Math.round(ev.start * fps)}
          durationInFrames={Math.round(5.2 * fps)}
        >
          <TypewriterTitle
            text={ev.text ?? ""}
            start={0} // Sequence already rebases
            duration={5.2}
            kind={ev.kind as "location" | "person"}
            width={width}
            height={height}
          />
        </Sequence>
      ))}

      {/* ---- KEYWORD HIGHLIGHTS ---- */}
      {keywords.map((ev, i) => (
        <Sequence
          key={`kw-${i}`}
          from={Math.round((ev.groupStart ?? ev.start) * fps)}
          durationInFrames={Math.max(
            1,
            Math.round(((ev.groupEnd ?? ev.start + 1.5) - (ev.groupStart ?? ev.start)) * fps)
          )}
        >
          <KeywordHighlight
            words={ev.words ?? []}
            groupStart={ev.groupStart ?? ev.start}
            groupEnd={ev.groupEnd ?? ev.start + 1.5}
            width={width}
            height={height}
          />
        </Sequence>
      ))}

      {/* ---- CHAPTER CARDS: topmost visual layer over shots/events ---- */}
      {chapters.map((ev, i) => (
        <Sequence
          key={`chap-${i}`}
          from={Math.round(ev.start * fps)}
          durationInFrames={Math.max(
            1,
            Math.round(((ev.end ?? ev.start + 5) - ev.start) * fps)
          )}
        >
          <ChapterCard
            chapterNum={ev.chapterNum ?? i + 1}
            title={ev.title ?? ""}
            duration={(ev.end ?? ev.start + 5) - ev.start}
            hasArtwork={ev.hasArtwork}
            artworkPath={ev.artwork}
            artworkIsVideo={ev.artworkIsVideo}
            disableText={ev.disableText}
            width={width}
            height={height}
          />
        </Sequence>
      ))}

      {/* ---- AUDIO: full narration+music mix ---- */}
      {manifest.audioMix ? (
        <Audio src={staticFile(manifest.audioMix)} />
      ) : null}

      {/* ---- SFX engine: chapter whoosh, typewriter clicks, glitch ---- */}
      <SfxEngine events={sfxEvents} fps={fps} />

      {/* ---- AUDIO WAVEFORM at the bottom (replaces ffmpeg showwaves) ---- */}
      {manifest.audioMix ? (
        <AudioWaveform
          audioSrc={staticFile(manifest.audioMix)}
          barCount={64}
          height={90}
          color="#00D7FF"
          opacity={0.35}
        />
      ) : null}
    </AbsoluteFill>
  );
};
