/**
 * Remotion entry — title cards ONLY.
 *
 * render_title_batch.cjs bundles this entry (not src/index.tsx)
 * because src/index.tsx imports DRSShortVideo + LeaveColorFilter,
 * which do not exist on disk (the shorts pipeline renders via
 * ffmpeg + ASS subtitles now, so those components are dead).
 * Bundling the full index.tsx fails webpack with
 * "Field 'browser' doesn't contain a valid alias configuration".
 *
 * This entry registers just the compositions the title batch
 * and segment-card renders need:
 *   - RedditTitleCard   (master title + per-story title cards)
 *   - IntroCard         (Synctoon intro)
 *   - SubscribeLowerThird (outro subscribe CTA)
 */
import React from "react";
import { registerRoot, Composition } from "remotion";
import { RedditTitleCard, TitleCardProps } from "./RedditTitleCard";
import {
  SubscribeLowerThird,
  SubscribeLowerThirdProps,
} from "./SubscribeLowerThird";
import { IntroCard, IntroCardProps } from "./IntroCard";

const Root: React.FC<Record<string, unknown>> = () => (
  <>
    <Composition
      id="RedditTitleCard"
      component={RedditTitleCard}
      durationInFrames={300}
      fps={30}
      width={2560}
      height={1440}
      defaultProps={
        {
          text: "Title",
          revealSeconds: 2.5,
          warningRevealSeconds: 4.0,
          warningFadeSeconds: 5.0,
          glitchDurationSeconds: 3.119,
        } as TitleCardProps
      }
      calculateMetadata={({ props }) => {
        const p = props as TitleCardProps;
        const reveal =
          p.kind === "warning"
            ? (p.warningRevealSeconds ?? 4.0)
            : (p.revealSeconds ?? 2.5);
        const effects =
          reveal +
          (p.glitchHitOffsetSeconds ?? 1.287664) +
          (p.glitchDurationSeconds ?? 3.119) +
          3;
        const warningFade = p.warningFadeSeconds ?? 5.0;
        const duration =
          p.kind === "warning" && Number(p.audioDuration || 0) > 0
            ? Number(p.audioDuration) + warningFade
            : Math.max(effects, Number(p.audioDuration || 0));
        return {
          durationInFrames: Math.max(1, Math.ceil(duration * 30)),
        };
      }}
    />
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
  </>
);

registerRoot(Root);
