/**
 * TerminalPromptVideo.tsx — THE Brain Hack / Terminal Prompt Meditation
 * composition for CONSCIOUSNESS PROTOCOL.
 *
 * Visual style: black screen, green phosphor terminal, the ENTIRE script
 * types out in a terminal window in SYNC with the AI voice (faster-whisper
 * word timings), surrounded by green-on-black data visualisation panels
 * (charts, gauges, flow diagrams) whose layout is LLM-chosen per video.
 *
 * Manifest shape (in addition to the standard fields):
 * {
 *   "width": 1920, "height": 1080, "fps": 24,
 *   "audioMix": "audio/mix.wav",
 *   "terminal": {
 *     "lines": [                       // one line per spoken paragraph
 *       { "text": "...", "start": 12.3, "end": 18.9, "prompt": ">>" }
 *     ],
 *     "cursorBlink": true
 *   },
 *   "charts": [                        // LLM-chosen layout panels
 *     { "type": "line", "title": "SYSTEM LOAD", "x": 60, "y": 80,
 *       "w": 520, "h": 280, "data": [10, 40, 30, 80, 55, 90, 75],
 *       "labels": ["t1","t2","t3","t4","t5","t6","t7"] },
 *     { "type": "pie", ... },
 *     { "type": "flow", "steps": ["INITIALIZE","SCAN","LOAD","INSTALL","VERIFY"] },
 *     { "type": "gauge", "value": 0.82, "label": "INSTALL" },
 *     { "type": "bar", ... },
 *     { "type": "radar", "axes": [...], "values": [...] },
 *     { "type": "scatter", "n": 40 },
 *     { "type": "matrix", "lines": ["0x7F3A ...", ...] }
 *   ]
 * }
 *
 * The terminal window sits on the LEFT; the chart panels fill the rest of
 * the screen. Everything is shades of green on black.
 */
import React from "react";
import {
  AbsoluteFill,
  Audio,
  Sequence,
  staticFile,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";
import { useAudioData, visualizeAudio } from "@remotion/media-utils";
import {
  ChartPanel,
  LineChart,
  BarChart,
  PieChart,
  FlowChart,
  Gauge,
  ScatterPlot,
  RadarChart,
  MatrixPanel,
  MatrixRain,
  Starfield,
  ProgressBars,
  StatCounter,
  WealthCounter,
  ComparisonChart,
  AreaChart,
  GeometricPatterns,
} from "./components/TerminalCharts";
// Direct import from terminalThemes — re-exporting through TerminalCharts
// breaks the live `let` bindings under the Remotion webpack bundle, so the
// terminal border/text stayed default green no matter which theme was picked.
import { GREEN, GREEN_BRIGHT, GREEN_DIM, CYAN } from "./terminalThemes";
import { setTerminalTheme } from "./terminalThemes";
import { AudioWaveform } from "./components/AudioWaveform";

export interface TerminalLine {
  text: string;
  start: number;
  end: number;
  prompt?: string;
  kind?: "input" | "output" | "status" | "system";
  /** Pre-formatted display text (title-cased, punctuation-suffixed). Falls
   * back to raw text when missing. */
  displayText?: string;
  /** Optional word-level timings (faster-whisper sync). Each word has its
   * own reveal timestamp relative to the line's start, so the terminal types
   * WORD BY WORD in exact sync with the voice. When absent, the line types
   * char-by-char over its spoken duration. Supports two shapes:
   *   {word, start, end} — legacy cp_terminal_manifest.py output
   *   {w, t}             — compact form                       */
  words?: Array<{ word?: string; w?: string; start?: number; t?: number; end?: number }>;
}

export interface ChartSpec {
  type: "line" | "bar" | "pie" | "flow" | "gauge" | "scatter" | "radar" | "matrix"
    | "matrixRain" | "starfield" | "progressBars" | "statCounter" | "wealthCounter"
    | "comparison" | "area" | "geometric";
  title?: string;
  x: number;
  y: number;
  w: number;
  h: number;
  data?: number[];
  labels?: string[];
  steps?: string[];
  value?: number;
  label?: string;
  axes?: string[];
  values?: number[];
  n?: number;
  seed?: number;
  lines?: string[];
  bars?: { label: string; value: number }[];
  prefix?: string;
  suffix?: string;
  seriesA?: number[];
  seriesB?: number[];
  labelA?: string;
  labelB?: string;
  density?: number;
  total?: number;
}

export interface TerminalManifest {
  width: number;
  height: number;
  fps: number;
  audioMix?: string;
  voiceOnly?: string;
  terminalSide?: "left" | "right";
  /** Terminal color theme name (see terminalThemes.ts). Defaults to green. */
  theme?: string;
  terminal?: {
    lines?: TerminalLine[];
    cursorBlink?: boolean;
    title?: string;
  };
  charts?: ChartSpec[];
}

/** A monospace terminal window with a prompt + typed text.
 * Each line is one sentence (exact TTS text), typing out over its spoken
 * duration. When lines fill the available text area, the block scrolls UP
 * by one line-height so the newest line always sits just above the
 * waveform zone (never overlapping it).
 */
const TerminalWindow: React.FC<{
  lines: TerminalLine[];
  fps: number;
  x?: number;
  side?: "left" | "right";
  title?: string;
  cursorBlink?: boolean;
}> = ({ lines, fps, x = 24, side = "left", title = "CONSCIOUSNESS_PROTOCOL.exe", cursorBlink = true }) => {
  const frame = useCurrentFrame();
  const { height: screenH } = useVideoConfig();
  const now = frame / fps;
  const cursor = cursorBlink ? (Math.floor(frame / 20) % 2 === 0 ? "█" : "") : "█";

  const fontSize = 19;
  const lineHeight = fontSize + 7;
  const TITLEBAR = 30;
  // Waveform zone: 70px tall + 16px offset from panel bottom. Text must
  // never overlap it, so the text area ends above it.
  const WAVEFORM_ZONE = 70 + 16 + 6;
  // Terminal panel: top 24, bottom 24 on screen.
  const panelH = screenH - 24 - 24;
  const textAreaH = panelH - TITLEBAR - WAVEFORM_ZONE;

  const wrapWidthChars = 58;
  const wrapText = (text: string) => {
    const words = text.split(/\s+/).filter(Boolean);
    const out: string[] = [];
    let line = "";
    for (const word of words) {
      const next = line ? `${line} ${word}` : word;
      if (next.length > wrapWidthChars && line) { out.push(line); line = word; }
      else line = next;
    }
    if (line) out.push(line);
    return out.length ? out : [text];
  };
  const layout = React.useMemo(() => {
    const rows: number[] = [];
    const cumulative: number[] = [];
    let total = 0;
    for (const line of lines) {
      const n = wrapText(`${line.prompt ?? ">>"} ${line.displayText ?? line.text}`).length;
      rows.push(n); total += n; cumulative.push(total);
    }
    return { rows, cumulative, total };
  }, [lines]);
  let startedCount = 0;
  while (startedCount < lines.length && now >= lines[startedCount].start) startedCount++;
  const started = lines.slice(0, startedCount);
  const totalRows = layout.cumulative[startedCount - 1] ?? 0;
  const totalHeight = totalRows * lineHeight;
  const overflow = Math.max(0, totalHeight - textAreaH);
  const scrollTop = TITLEBAR + 14 - overflow;

  // Each line types out proportional to its spoken duration. When the line
  // carries whisper word timings (line.words), reveal WORD BY WORD at each
  // word's own timestamp — exact voice sync. Otherwise fall back to
  // char-by-char over the line's spoken duration.
  // Virtualize long episodes: retain full timing math, mount only the latest
  // 80 lines so Chromium does not accumulate thousands of DOM nodes.
  const visibleStart = Math.max(0, started.length - 80);
  const visibleLines = started.slice(visibleStart);
  const priorRows = layout.cumulative[visibleStart - 1] ?? 0;
  const rendered: React.ReactNode[] = [];
  let y = scrollTop + priorRows * lineHeight;
  for (const [i, line] of visibleLines.entries()) {
    const prompt = line.prompt ?? ">>";
    const lineDur = Math.max(0.1, (line.end || line.start + 2) - line.start);
    const elapsed = now - line.start;
    // Base text: formatted displayText if present, else raw text
    const baseText = line.displayText ?? line.text;
    let shown = "";

    if (line.words && line.words.length > 0) {
      // Word-by-word reveal — handle both old ({word,start,end}) and new ({w,t})
      // shapes. Count how many words' end-time is <= elapsed.
      // Typewriter interpolation keeps every existing word timestamp intact.
      const wordArr = baseText.split(/\s+/).filter(Boolean);
      const typedParts: string[] = [];
      for (let wi = 0; wi < wordArr.length; wi++) {
        const wd = line.words[wi];
        if (!wd) break;
        const endTime = wd.end !== undefined ? wd.end : (wd.t ?? Infinity);
        const prevWd = wi > 0 ? line.words[wi - 1] : undefined;
        const startTime = prevWd ? (prevWd.end !== undefined ? prevWd.end : (prevWd.t ?? 0)) : 0;
        const progress = Math.max(0, Math.min(1, (elapsed - startTime) / Math.max(0.08, endTime - startTime)));
        if (elapsed >= endTime) typedParts.push(wordArr[wi]);
        else {
          const chars = Math.floor(progress * wordArr[wi].length);
          if (chars > 0) typedParts.push(wordArr[wi].slice(0, chars));
          break;
        }
      }
      shown = typedParts.join(" ");
    } else {
      // Char-by-char typing over the line's spoken duration
      const chars = baseText.length;
      const charsPerSec = Math.max(chars, 1) / lineDur;
      const typed = Math.max(0, Math.min(chars, Math.floor(elapsed * charsPerSec)));
      shown = baseText.slice(0, typed);
    }
    const isActive = now < (line.end || line.start + lineDur);
    const color =
      line.kind === "status" ? GREEN_BRIGHT : line.kind === "system" ? CYAN : GREEN;
    const textLines = wrapText(`${prompt} ${shown}${isActive ? cursor : ""}`);
    rendered.push(
      <div
        key={i}
        style={{
          position: "absolute",
          // This div is rendered inside the terminal panel, so left must be
          // relative to the panel. Adding the global x here pushes right-side
          // terminal text completely off-screen.
          left: 18,
          top: y,
          color,
          fontFamily: "'Consolas','Courier New',monospace",
          fontSize,
          whiteSpace: "pre-wrap",
          wordBreak: "normal",
          overflowWrap: "break-word",
          lineHeight: `${lineHeight}px`,
          textShadow: `0 0 8px ${color}88`,
          width: 710,
        }}
      >
        {textLines.join("\n")}
      </div>
    );
    y += textLines.length * lineHeight;
  }

  return (
    <div
      style={{
        position: "absolute",
        left: x,
        top: 24,
        bottom: 24,
        width: 780,
        border: `1px solid ${GREEN_DIM}`,
        borderRadius: 8,
        background: "#010703",
        boxShadow: `0 0 30px rgba(34,197,94,0.15)`,
        overflow: "hidden",
      }}
    >
      {/* title bar */}
      <div
        style={{
          height: TITLEBAR,
          background: "#04120a",
          borderBottom: `1px solid ${GREEN_DIM}`,
          display: "flex",
          alignItems: "center",
          paddingLeft: 12,
          color: GREEN_BRIGHT,
          fontFamily: "monospace",
          fontSize: 13,
          letterSpacing: 1,
        }}
      >
        <span style={{ color: GREEN_DIM, marginRight: 8 }}>●</span>
        {title}
      </div>
      {rendered}
    </div>
  );
};

/** Renders one chart spec into a positioned panel. */
const ChartRenderer: React.FC<{ spec: ChartSpec }> = ({ spec }) => {
  const { w, h } = spec;
  // Charts render inside the panel's content area BELOW the title bar.
  // The title occupies ~40px at the top; shrink + offset the chart so it
  // never covers the box title.
  const contentW = Math.max(80, w - 16);
  const contentH = Math.max(60, h - 52);
  const inner = (() => {
    switch (spec.type) {
      case "line":
        return <LineChart data={spec.data ?? []} labels={spec.labels} w={contentW} h={contentH} />;
      case "bar":
        return <BarChart data={spec.data ?? []} labels={spec.labels} w={contentW} h={contentH} />;
      case "pie": {
        const data =
          spec.data && spec.labels
            ? spec.labels.map((l, i) => ({ label: l, value: spec.data![i] ?? 1 }))
            : [{ label: "A", value: 60 }, { label: "B", value: 40 }];
        return <PieChart data={data} w={contentW} h={contentH} />;
      }
      case "flow":
        return <FlowChart steps={spec.steps ?? ["INIT", "SCAN", "LOAD", "RUN"]} w={contentW} h={contentH} />;
      case "gauge":
        return <Gauge value={spec.value ?? 0.5} label={spec.label} w={contentW} h={contentH} />;
      case "scatter":
        return <ScatterPlot n={spec.n ?? 40} w={contentW} h={contentH} seed={spec.seed ?? 1} />;
      case "radar":
        return (
          <RadarChart
            axes={spec.axes ?? ["A", "B", "C", "D", "E"]}
            values={spec.values ?? [0.8, 0.6, 0.9, 0.4, 0.7]}
            w={contentW}
            h={contentH}
          />
        );
      case "matrix":
        return (
          <MatrixPanel
            lines={spec.lines ?? ["0x0000 ready", "0x7F3A LOAD", "0x9B21 RUN"]}
            w={contentW}
            h={contentH}
          />
        );
      case "matrixRain":
        return <MatrixRain w={contentW} h={contentH} density={spec.density ?? 1} />;
      case "starfield":
        return <Starfield w={contentW} h={contentH} total={spec.total ?? 60} />;
      case "progressBars":
        return (
          <ProgressBars
            bars={spec.bars ?? [{ label: "A", value: 80 }, { label: "B", value: 60 }]}
            w={contentW}
            h={contentH}
          />
        );
      case "statCounter":
        return (
          <StatCounter
            label={spec.label ?? ""}
            value={spec.value ?? 100}
            prefix={spec.prefix ?? ""}
            suffix={spec.suffix ?? ""}
            w={contentW}
            h={contentH}
          />
        );
      case "wealthCounter":
        return (
          <WealthCounter
            label={spec.label ?? "WEALTH SIGNAL"}
            value={spec.value ?? 1_000_000_000}
            w={contentW}
            h={contentH}
          />
        );
      case "comparison":
        return (
          <ComparisonChart
            seriesA={spec.seriesA ?? [20, 40, 30, 60]}
            seriesB={spec.seriesB ?? [60, 40, 50, 20]}
            labelA={spec.labelA ?? "A"}
            labelB={spec.labelB ?? "B"}
            w={contentW}
            h={contentH}
          />
        );
      case "area":
        return <AreaChart data={spec.data ?? [10, 20, 15, 30]} w={contentW} h={contentH} />;
      case "geometric":
        return <GeometricPatterns w={contentW} h={contentH} />;
      default:
        return null;
    }
  })();
  return (
    <ChartPanel title={spec.title} x={spec.x} y={spec.y} w={spec.w} h={spec.h}>
      <div style={{ position: "absolute", left: 8, top: 40, width: contentW, height: contentH }}>
        {inner}
      </div>
    </ChartPanel>
  );
};

export const TerminalPromptVideo: React.FC<{ manifest: TerminalManifest }> = ({
  manifest,
}) => {
  const { fps } = useVideoConfig();
  const { width, height } = useVideoConfig();
  // Apply the chosen terminal color theme to ALL terminal elements
  // (text, borders, panels, wealth counter) BEFORE first render.
  setTerminalTheme(manifest.theme);
  const lines = manifest.terminal?.lines ?? [];
  const charts = manifest.charts ?? [];
  // Waveform reacts to the VOICE ONLY (not the music bed).
  const voiceSrc = manifest.voiceOnly ?? manifest.audioMix;
  // Terminal side: 'left' (default) or 'right' — randomized per video.
  const termSide = manifest.terminalSide === "right" ? "right" : "left";
  const termX = termSide === "left" ? 24 : width - 24 - 780;

  return (
    <AbsoluteFill style={{ backgroundColor: "#000" }}>
      {/* ---- GREEN GRID PULSE BACKGROUND (behind all cards) ---- */}
      <GridPulse />

      {/* ---- faint scanline overlay for CRT feel ---- */}
      <Scanlines />

      {/* ---- TERMINAL WINDOW (side, script types in sync with voice) ---- */}
      <TerminalWindow
        lines={lines}
        fps={fps}
        x={termX}
        side={termSide}
        title={manifest.terminal?.title ?? "CONSCIOUSNESS_PROTOCOL.exe"}
        cursorBlink={manifest.terminal?.cursorBlink ?? true}
      />

      {/* ---- CHART PANELS (green-on-black, randomized layout) ---- */}
      {charts.map((c, i) => (
        <ChartRenderer key={`chart-${i}`} spec={c} />
      ))}

      {/* ---- AUDIO: full voice+music mix ---- */}
      {manifest.audioMix ? <Audio src={staticFile(manifest.audioMix)} /> : null}

      {/* ---- VOICE-REACTIVE WAVEFORM (green, reacts to voice only) ---- */}
      {/* anchored INSIDE the terminal panel, bottom of it */}
      {voiceSrc ? (
        <div style={{position:"absolute",left:termX,top:height-24-16-70,width:780,height:70,overflow:"hidden"}}>
          <AudioWaveform audioSrc={staticFile(voiceSrc)} barCount={64} height={70} opacity={0.9} bottom={0} />
        </div>
      ) : null}

      {/* ---- LINE PROGRESS BAR (resets per TTS clip / terminal line) ---- */}
      <LineProgressBar lines={lines} x={termX} width={780} bottom={10} />
      {/* ---- subtle footer status bar ---- */}
      <div
        style={{
          position: "absolute",
          left: 0,
          right: 0,
          bottom: 0,
          height: 26,
          background: "#010703",
          borderTop: `1px solid ${GREEN_DIM}`,
          color: GREEN_DIM,
          fontFamily: "monospace",
          fontSize: 11,
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          paddingLeft: 12,
          paddingRight: 12,
        }}
      >
        <span>CONSCIOUSNESS_PROTOCOL // INSTALL SESSION</span>
        <span style={{ color: GREEN }}>● REC</span>
      </div>
    </AbsoluteFill>
  );
};

/** Green audio-reactive waveform at the bottom of the TERMINAL PANEL.
 * Anchored INSIDE the terminal window (not full screen), and much more
 * sensitive: uses a strong gain multiplier + minimum floor + full-spectrum
 * bin mapping so quiet voice drives ALL bars, not just the left few.
 */
const VoiceWaveform: React.FC<{
  audioSrc: string;
  x: number;      // terminal panel left (px)
  width: number;  // terminal panel width (px)
  height?: number;
  bottom?: number; // distance from terminal panel bottom (px)
  barCount?: number;
}> = ({ audioSrc, x, width, height = 70, bottom = 16, barCount = 64 }) => {
  const frame = useCurrentFrame();
  const { fps, height: screenH } = useVideoConfig();


  // High sensitivity: strong gain so quiet speech drives full bar height.
  const GAIN = 5.0;
  const MIN_FLOOR = 0.10; // minimum visible bar so it never looks dead

  const barW = width / barCount;
  // Terminal panel spans top:24 .. bottom:24 on screen. The waveform sits
  // just above the panel's BOTTOM edge (panel_bottom - bottom - height).
  const panelBottom = screenH - 24;
  const topPos = panelBottom - bottom - height;

  {
    // Deterministic animated fallback. Loading a multi-hour audio waveform
    // into media-utils makes Chromium time out before frame 0.
    const bars = Array.from({ length: barCount }).map((_, i) => {
      const seed = i * 1000;
      const h = Math.abs(Math.sin(frame / 10 + i / 2)) * 40 + 10;
      return { height: h, hue: (i / barCount) * 180 + frame };
    });
    return (
      <div
        style={{
          position: "absolute",
          left: x,
          top: topPos,
          width,
          height,
          display: "flex",
          alignItems: "flex-end",
          justifyContent: "flex-start",
          gap: 3,
          pointerEvents: "none",
          padding: `0 ${8}px`,
          boxSizing: "border-box",
        }}
      >
        {bars.map((bar, i) => (
          <div
            key={i}
            style={{
              width: barW - 3,
              height: `${bar.height}px`,
              background: `hsla(${bar.hue}, 80%, 55%, 0.8)`,
              borderRadius: 4,
              boxShadow: `0 0 8px hsla(${bar.hue}, 80%, 55%, 0.5)`,
            }}
          />
        ))}
      </div>
    );
  }
};

/** Per-line progress bar: a thin bar at the bottom of the terminal (under
 * the waveform) that fills from 0->100% over each TTS clip's duration,
 * resetting for every line. Indicates which sentence is being spoken.
 */
const LineProgressBar: React.FC<{
  lines: TerminalLine[];
  x: number;
  width: number;
  bottom?: number;
  height?: number;
}> = ({ lines, x, width, bottom = 10, height = 5 }) => {
  const frame = useCurrentFrame();
  const { fps, height: screenH } = useVideoConfig();
  const now = frame / fps;
  const panelBottom = screenH - 24;
  const top = panelBottom - bottom - height;

  // find the ACTIVE line (the one currently being spoken)
  let active: TerminalLine | null = null;
  for (const line of lines) {
    if (now >= line.start && now < (line.end || line.start + 2)) {
      active = line;
      break;
    }
  }
  if (!active) return null;

  const dur = Math.max(0.1, (active.end || active.start + 2) - active.start);
  const progress = Math.min(1, Math.max(0, (now - active.start) / dur));

  return (
    <div
      style={{
        position: "absolute",
        left: x + 18,
        top,
        width: width - 36,
        height,
        background: "rgba(34,197,94,0.12)",
        borderRadius: 3,
        overflow: "hidden",
      }}
    >
      <div
        style={{
          width: `${progress * 100}%`,
          height: "100%",
          background: GREEN_BRIGHT,
          borderRadius: 3,
          boxShadow: `0 0 8px ${GREEN}`,
        }}
      />
    </div>
  );
};

/** CRT scanlines overlay (very subtle). */
const Scanlines: React.FC = () => {
  const { height } = useVideoConfig();
  const lines: React.ReactNode[] = [];
  for (let y = 0; y < height; y += 4) {
    lines.push(
      <div key={y} style={{ position: "absolute", left: 0, top: y, width: "100%", height: 1, background: "rgba(0,0,0,0.25)" }} />
    );
  }
  return <div style={{ position: "absolute", left: 0, top: 0, right: 0, bottom: 0, pointerEvents: "none" }}>{lines}</div>;
};

/**
 * GridPulse — green dot-grid background with a wave pulse radiating from
 * the center. Sits BEHIND the terminal panel and chart cards (adapted from
 * the free Remotion Grid Pulse template, recolored green).
 */
const GridPulse: React.FC<{ cols?: number; rows?: number; dotSize?: number; opacity?: number }> = ({
  cols = 14,
  rows = 9,
  dotSize = 10,
  opacity = 1,
}) => {
  const frame = useCurrentFrame();
  const { width, height, fps } = useVideoConfig();
  const spacingX = width / (cols + 1);
  const spacingY = height / (rows + 1);
  const centerCol = (cols - 1) / 2;
  const centerRow = (rows - 1) / 2;
  const t = frame / fps;
  const dots: React.ReactNode[] = [];
  for (let row = 0; row < rows; row++) {
    for (let col = 0; col < cols; col++) {
      const x = spacingX * (col + 1);
      const y = spacingY * (row + 1);
      const dx = col - centerCol;
      const dy = row - centerRow;
      const distance = Math.sqrt(dx * dx + dy * dy);
      const wave = Math.sin(t * 3 - distance * 0.8);
      const normalizedWave = wave * 0.5 + 0.5;
      const dotOpacity = 0.12 + normalizedWave * 0.7;
      const scale = 0.4 + normalizedWave * 0.6;
      dots.push(
        <div
          key={row * cols + col}
          style={{
            position: "absolute",
            left: x,
            top: y,
            width: dotSize,
            height: dotSize,
            borderRadius: "50%",
            backgroundColor: GREEN,
            opacity: dotOpacity * opacity,
            transform: `translate(-50%, -50%) scale(${scale})`,
            boxShadow: `0 0 6px ${GREEN}66`,
          }}
        />
      );
    }
  }
  return (
    <div style={{ position: "absolute", left: 0, top: 0, right: 0, bottom: 0, background: "#020804", overflow: "hidden" }}>
      {dots}
    </div>
  );
};

export type { TerminalManifest as Manifest };
