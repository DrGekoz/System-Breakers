/**
 * SfxEngine.tsx — chapter/title sound effects (Remotion port of the
 * ffmpeg adelay+amix SFX pipeline). Plays the project's cinematic_sounds
 * library at the right frames:
 *
 *  - chapter card: whoosh/riser at card pop + impact hit
 *  - typewriter:   typewriter-clicks.wav during the 0.7s reveal
 *  - glitch-off:   glitch-off.wav during the 0.5s exit
 *
 * Files are resolved via staticFile() — the renderer CLI copies the SFX
 * into the public/ dir before rendering, or they're loaded from the
 * project's cinematic_sounds/ dir.
 */
import React from "react";
import { Audio, Sequence, staticFile } from "remotion";

interface SfxEvent {
  kind?: "chapter" | "typewriter" | "glitch" | "keyword" | "sfx" | "location" | "person";
  type?: string; // for kind="sfx": which sound
  start: number; // absolute seconds
  file?: string; // override sfx file
  volume?: number;
}

interface SfxEngineProps {
  events: SfxEvent[];
  fps?: number;
}

export const SfxEngine: React.FC<SfxEngineProps> = ({ events, fps = 24 }) => {
  return (
    <>
      {events.map((ev, i) => {
        const startFrame = Math.round(ev.start * fps);
        let file = ev.file;
        // sfx events carry their sound in ev.type; named kinds map directly
        let kind = ev.kind === "sfx" ? (ev.type ?? "chapter") : ev.kind;
        if (kind === "location" || kind === "person") kind = "typewriter";
        if (!file) {
          switch (kind) {
            case "chapter":
              file = "cinematic_sounds/mixkit-cinematic-trailer-riser-790.wav";
              break;
            case "typewriter":
              file = "cinematic_sounds/typewriter-clicks.wav";
              break;
            case "glitch":
              file = "cinematic_sounds/glitch-off.wav";
              break;
            case "keyword":
              // "boom" impact hit — big cinematic punch aligned to each word pop
              file = "cinematic_sounds/Cinematic Hits/Cinematic - Hit - (Nikko Hunt's S.D.Essentials).wav";
              break;
          }
        }
        if (!file) return null;
        return (
          <Sequence key={i} from={startFrame}>
            <Audio
              src={staticFile(file)}
              volume={ev.volume ?? (kind === "typewriter" ? 0.3155 : 0.5)}
            />
          </Sequence>
        );
      })}
    </>
  );
};
