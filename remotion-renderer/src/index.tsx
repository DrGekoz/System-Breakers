/**
 * Remotion entry — registers the SplitNodeVideo + TerminalPromptVideo
 * compositions.
 *
 * The manifest IS the input props (--props=manifest.json passes the file
 * contents as top-level props). calculateMetadata computes the composition
 * duration from the manifest's shots / terminal lines.
 *
 * Usage:
 *   npx remotion render SplitNodeVideo out.mp4 --props=manifest.json
 *   npx remotion render TerminalPromptVideo out.mp4 --props=terminal_manifest.json
 */
import React from "react";
import { registerRoot, Composition } from "remotion";
import { SplitNodeVideo, Manifest } from "./SplitNodeVideo";
import { TerminalPromptVideo, TerminalManifest } from "./TerminalPromptVideo";
import { RedditTitleCard, TitleCardProps } from "./RedditTitleCard";
import { SynctoonEffects, SynctoonEffectsProps } from "./SynctoonEffects";
import {
  SubscribeLowerThird,
  SubscribeLowerThirdProps,
} from "./SubscribeLowerThird";
import { IntroCard, IntroCardProps } from "./IntroCard";
import { DRSShortVideo, DRSShortManifest } from "./DRSShortVideo";
import { LeaveColorBackground } from "./LeaveColorFilter";

type RootProps = {
  manifest?: Manifest | null;
};

// When --props=manifest.json is passed, the manifest file's JSON becomes the
// top-level props. Two shapes are supported:
//   { manifest: {...} }  (wrapped)
//   {...manifest}        (bare — the manifest is the props)
const RemotionRoot: React.FC<Record<string, unknown>> = (props) => {
  const manifest = (props.manifest as Manifest) ?? (props as unknown as Manifest);
  if (!manifest || !manifest.shots) return null;
  return <SplitNodeVideo manifest={manifest} />;
};

// TerminalPrompt composition — brain-hack videos. Bare-manifest shape only.
const TerminalRoot: React.FC<Record<string, unknown>> = (props) => {
  const manifest = (props as unknown as TerminalManifest);
  if (!manifest || !manifest.terminal) return null;
  return <TerminalPromptVideo manifest={manifest} />;
};

// DRSShort composition — 1080x1920 vertical shorts. Bare-manifest
// shape: the whole props object IS the short manifest.
const DRSShortRoot: React.FC<Record<string, unknown>> = (props) => {
  const manifest = (props as unknown as DRSShortManifest);
  if (!manifest || !manifest.duration_s) return null;
  return <DRSShortVideo manifest={manifest} />;
};

const Root: React.FC<Record<string, unknown>> = (props) => {
  const manifest = (props.manifest as Manifest) ?? (props as unknown as Manifest);
  const totalDur = Math.max(
    (manifest?.shots || []).reduce((s, sh) => s + (sh.duration || 0), 0),
    Number(manifest?.audioDuration || 0)
  );
  const fps = manifest?.fps ?? 24;
  return (
    <>
      <Composition
        id="SplitNodeVideo"
        component={RemotionRoot}
        durationInFrames={Math.max(1, Math.round(totalDur * fps))}
        fps={fps}
        width={manifest?.width ?? 1920}
        height={manifest?.height ?? 1080}
        defaultProps={{}}
        calculateMetadata={({ props }) => {
          const m = (props as Record<string, unknown>).manifest as Manifest | undefined;
          const bare = props as unknown as Manifest;
          const man = m ?? (bare.shots ? bare : null);
          if (!man) return {};
          const dur = Math.max(
            (man.shots || []).reduce((s, sh) => s + (sh.duration || 0), 0),
            Number((man as any).audioDuration || 0)
          );
          return {
            durationInFrames: Math.max(1, Math.round(dur * man.fps)),
            fps: man.fps,
            width: man.width,
            height: man.height,
          };
        }}
      />
      <Composition
        id="TerminalPromptVideo"
        component={TerminalRoot}
        durationInFrames={30}
        fps={24}
        width={1920}
        height={1080}
        defaultProps={{}}
        calculateMetadata={({ props }) => {
          const man = props as unknown as TerminalManifest;
          if (!man || !man.terminal || !man.terminal.lines) return {};
          const last = man.terminal.lines[man.terminal.lines.length - 1];
          const dur = Math.max(
            Number((man as any).audioDuration || 0),
            Number((man as any).durationInSeconds || 0),
            last ? last.end + 3 : 30
          );
          return {
            durationInFrames: Math.max(1, Math.round(dur * (man.fps ?? 24))),
            fps: man.fps ?? 24,
            width: man.width ?? 1920,
            height: man.height ?? 1080,
          };
        }}
      />
      <Composition id="RedditTitleCard" component={RedditTitleCard} durationInFrames={300} fps={30} width={2560} height={1440} defaultProps={{text:'Title', revealSeconds:2.5, warningRevealSeconds:4.0, warningFadeSeconds:5.0, glitchDurationSeconds:3.119} as TitleCardProps} calculateMetadata={({props})=>{const p=props as TitleCardProps; const reveal=p.kind==='warning'?(p.warningRevealSeconds??4.0):(p.revealSeconds??2.5); const effects=(reveal+(p.glitchHitOffsetSeconds??1.287664)+(p.glitchDurationSeconds??3.119)+3); const warningFade=p.warningFadeSeconds??5.0; const duration=p.kind==='warning'&&Number(p.audioDuration||0)>0?Number(p.audioDuration)+warningFade:Math.max(effects,Number(p.audioDuration||0)); return {durationInFrames:Math.max(1,Math.ceil(duration*30))};}} />
      <Composition id="SynctoonEffects" component={SynctoonEffects} durationInFrames={10000} fps={30} width={2560} height={1440} defaultProps={{video:'synctoon/input.mp4'} as SynctoonEffectsProps} />
      <Composition
        id="SubscribeLowerThird"
        component={SubscribeLowerThird}
        durationInFrames={150}
        fps={30}
        width={2560}
        height={1440}
        defaultProps={
          {
            channelName: "Split Node",
            durationSeconds: 5,
            toggleSeconds: 2,
            slideInSeconds: 0.7,
            pressLeadSeconds: 0.18,
            exitSeconds: 0.75,
            exitLeadFrames: 3,
            fps: 30,
            width: 2560,
            height: 1440,
          } as SubscribeLowerThirdProps
        }
        calculateMetadata={({ props }) => {
          const p = props as SubscribeLowerThirdProps;
          const fps = p.fps ?? 30;
          const dur = Number(p.durationSeconds ?? 5);
          return {
            durationInFrames: Math.max(1, Math.round(dur * fps)),
            fps,
            width: p.width ?? 2560,
            height: p.height ?? 1440,
          };
        }}
      />
      <Composition
        id="IntroCard"
        component={IntroCard}
        durationInFrames={90}
        fps={30}
        width={2560}
        height={1440}
        defaultProps={
          {
            logo: "gekz-radio/gekz-radio-logo.png",
            scaleInSeconds: 0.6,
            shimmerSeconds: 1.6,
            shimmerStartSeconds: 0.4,
            glowPeakSeconds: 2.2,
            fps: 30,
            width: 2560,
            height: 1440,
          } as IntroCardProps
        }
        calculateMetadata={({ props }) => {
          const p = props as IntroCardProps;
          const fps = p.fps ?? 30;
          return {
            durationInFrames: Math.max(1, Math.round(3 * fps)),
            fps,
            width: p.width ?? 2560,
            height: p.height ?? 1440,
          };
        }}
      />
      <Composition
        id="DRSShortVideo"
        component={DRSShortRoot}
        durationInFrames={30}
        fps={60}
        width={1080}
        height={1920}
        defaultProps={{}}
        calculateMetadata={({ props }) => {
          const man = (props as unknown as DRSShortManifest);
          if (!man || !man.duration_s) return {};
          return {
            durationInFrames: Math.max(1, Math.round(man.duration_s * man.fps)),
            fps: man.fps ?? 30,
            width: man.width ?? 1080,
            height: man.height ?? 1920,
          };
        }}
      />
    </>
  );
}

registerRoot(Root);
