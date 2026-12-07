/**
 * TerminalCharts.tsx — green-on-black data visualisation panels for the
 * Brain Hack / Terminal Prompt Meditation series.
 *
 * Every chart is pure SVG/CSS (no chart lib) so Remotion renders it with
 * zero network deps. All colors are shades of green on black (classic
 * terminal phosphor), with optional cyan accents.
 *
 * Chart types supported:
 *   line     — animated line graph (data points drawn progressively)
 *   bar      — bar chart
 *   pie      — donut / pie chart
 *   flow     — flow-chart (boxes + arrows) for "install skill" pipelines
 *   gauge    — circular gauge (progress / calibration readouts)
 *   scatter  — scatter plot (quantum state particles)
 *   radar    — radar / spider chart (skill allocation)
 *   matrix   — code / data matrix readout panel
 */
import React from "react";
import { useCurrentFrame, useVideoConfig } from "remotion";

// Theme-aware colors — imported as LIVE bindings from terminalThemes.ts.
// setTerminalTheme() reassigns them; every component reading them at
// render time sees the active theme. (Re-exported for compat with
// TerminalPromptVideo.tsx which imports GREEN etc. from this module.)
import {
  GREEN,
  GREEN_DIM,
  GREEN_BRIGHT,
  CYAN,
  terminalTheme,
  getTerminalTheme,
} from "../terminalThemes";
export { GREEN, GREEN_DIM, GREEN_BRIGHT, CYAN, terminalTheme, getTerminalTheme };

// Panel background / base colors — stay near-black for every theme.
const BLACK = "#000000";
const PANEL_BG = "#020a04";

/** Ping-pong time remap: 0..1..0..1 looping forever.
 * period = seconds for one full forward+back cycle.
 * Used so every chart animates forwards AND backwards in a loop (always
 * moving), instead of a one-shot sweep.
 */
const usePingPong = (period = 6): number => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const cycle = Math.max(1, Math.floor(period * fps));
  const t = (frame % cycle) / cycle; // 0..1 sawtooth
  // ping-pong: 0..1 forward, 1..0 back
  return t < 0.5 ? t * 2 : 2 - t * 2;
};

interface PanelProps {
  title?: string;
  x: number;
  y: number;
  w: number;
  h: number;
  children: React.ReactNode;
}

export const ChartPanel: React.FC<PanelProps> = ({ title, x, y, w, h, children }) => {
  const frame = useCurrentFrame();
  const opacity = Math.min(1, frame / 15); // fade in
  const glow = 0.35 + 0.15 * Math.sin(frame / 30);
  return (
    <div
      style={{
        position: "absolute",
        left: x,
        top: y,
        width: w,
        height: h,
        opacity,
        border: `1px solid ${GREEN_DIM}`,
        borderRadius: 6,
        background: PANEL_BG,
        boxShadow: `0 0 ${20 * glow}px rgba(34,197,94,${glow})`,
        padding: 8,
        boxSizing: "border-box",
        overflow: "hidden",
      }}
    >
      {title ? (
        <div
          style={{
            color: GREEN_BRIGHT,
            fontFamily: "monospace",
            fontSize: 14,
            letterSpacing: 1.5,
            textTransform: "uppercase",
            marginBottom: 6,
            borderBottom: `1px solid ${GREEN_DIM}`,
            paddingBottom: 4,
            whiteSpace: "nowrap",
            overflow: "hidden",
            textOverflow: "ellipsis",
          }}
        >
          {title}
        </div>
      ) : null}
      {children}
    </div>
  );
};

/** Draw a horizontal/vertical axis grid for plots. */
export const AxisGrid: React.FC<{ w: number; h: number; rows?: number; cols?: number }> = ({
  w,
  h,
  rows = 4,
  cols = 6,
}) => {
  const lines: React.ReactNode[] = [];
  for (let i = 1; i < rows; i++) {
    const y = (h / rows) * i;
    lines.push(
      <line key={`r${i}`} x1={0} y1={y} x2={w} y2={y} stroke={GREEN_DIM} strokeWidth={0.5} strokeDasharray="3 3" />
    );
  }
  for (let i = 1; i < cols; i++) {
    const x = (w / cols) * i;
    lines.push(
      <line key={`c${i}`} x1={x} y1={0} x2={x} y2={h} stroke={GREEN_DIM} strokeWidth={0.5} strokeDasharray="3 3" />
    );
  }
  return (
    <svg width={w} height={h} style={{ position: "absolute", left: 0, top: 0 }}>
      {lines}
    </svg>
  );
};

/** Line chart — points progressively drawn with a sweeping line (loops). */
export const LineChart: React.FC<{
  data: number[];
  labels?: string[];
  w: number;
  h: number;
  color?: string;
}> = ({ data, labels, w, h, color = GREEN }) => {
  const progress = usePingPong(7); // 0..1..0 loop
  const max = Math.max(...data, 1);
  const min = Math.min(...data, 0);
  const range = max - min || 1;
  const pts = data.map((v, i) => ({
    x: (i / (data.length - 1 || 1)) * w,
    y: h - ((v - min) / range) * h,
  }));
  const visibleCount = Math.max(1, Math.round(data.length * progress));
  const visible = pts.slice(0, visibleCount);
  const path =
    visible.length > 1
      ? visible.map((p, i) => `${i === 0 ? "M" : "L"}${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ")
      : "";
  return (
    <svg width={w} height={h} style={{ position: "absolute", left: 0, top: 0 }}>
      <AxisGrid w={w} h={h} />
      {path ? (
        <>
          <path d={path} fill="none" stroke={color} strokeWidth={2} />
          {visible.map((p, i) => (
            <circle key={i} cx={p.x} cy={p.y} r={2.5} fill={color} opacity={0.8} />
          ))}
          <circle cx={visible[visible.length - 1].x} cy={visible[visible.length - 1].y} r={4} fill={GREEN_BRIGHT}>
            <animate attributeName="opacity" values="1;0.3;1" dur="1s" repeatCount="indefinite" />
          </circle>
        </>
      ) : null}
    </svg>
  );
};

/** Bar chart — bars grow/contract in a loop. */
export const BarChart: React.FC<{
  data: number[];
  labels?: string[];
  w: number;
  h: number;
  color?: string;
}> = ({ data, labels, w, h, color = GREEN }) => {
  const frame = useCurrentFrame();
  const progress = usePingPong(6);
  const max = Math.max(...data, 1);
  const barW = w / data.length;
  const barH = h * 0.82;
  return (
    <svg width={w} height={h} style={{ position: "absolute", left: 0, top: 0 }}>
      <AxisGrid w={w} h={h} rows={3} />
      {data.map((v, i) => {
        // ping-pong growth per bar (staggered so they cascade)
        const stagger = (i / data.length) * 0.35;
        const grow = Math.max(0, Math.min(1, progress - stagger));
        const bh = barH * (v / max) * grow;
        const x = i * barW + barW * 0.2;
        return (
          <g key={i}>
            <rect
              x={x}
              y={h - bh}
              width={barW * 0.6}
              height={bh}
              fill={color}
              opacity={0.75 + 0.25 * Math.sin(frame / 20 + i)}
            />
            {labels && labels[i] ? (
              <text
                x={x + barW * 0.3}
                y={h - 4}
                fill={GREEN_DIM}
                fontSize={9}
                fontFamily="monospace"
                textAnchor="middle"
              >
                {labels[i]}
              </text>
            ) : null}
          </g>
        );
      })}
    </svg>
  );
};

/** Donut / pie chart — segments sweep in/out in a loop. */
export const PieChart: React.FC<{
  data: { label: string; value: number }[];
  w: number;
  h: number;
  colors?: string[];
}> = ({ data, w, h, colors = [GREEN, GREEN_BRIGHT, CYAN, GREEN_DIM] }) => {
  const progress = usePingPong(8); // sweep forward + back
  const total = data.reduce((s, d) => s + d.value, 0) || 1;
  const cx = w / 2;
  const cy = h / 2;
  const r = Math.min(w, h) / 2 - 10;
  const sweepProgress = progress;
  const segments: React.ReactNode[] = [];
  let angle = -Math.PI / 2;
  data.forEach((d, i) => {
    const frac = d.value / total;
    const segAngle = frac * Math.PI * 2;
    const drawAngle = segAngle * sweepProgress;
    const x1 = cx + r * Math.cos(angle);
    const y1 = cy + r * Math.sin(angle);
    const x2 = cx + r * Math.cos(angle + drawAngle);
    const y2 = cy + r * Math.sin(angle + drawAngle);
    const large = drawAngle > Math.PI ? 1 : 0;
    segments.push(
      <path
        key={i}
        d={`M${cx},${cy} L${x1},${y1} A${r},${r} 0 ${large} 1 ${x2},${y2} Z`}
        fill={colors[i % colors.length]}
        opacity={0.8}
      />
    );
    angle += segAngle;
  });
  // center hole for donut
  return (
    <div style={{ position: "absolute", left: 0, top: 0, width: w, height: h }}>
      <svg width={w} height={h}>
        {segments}
        <circle cx={cx} cy={cy} r={r * 0.55} fill={PANEL_BG} />
      </svg>
      {/* legend */}
      <div style={{ position: "absolute", right: 6, top: 6, fontSize: 9, fontFamily: "monospace", color: GREEN }}>
        {data.map((d, i) => (
          <div key={i} style={{ display: "flex", alignItems: "center", gap: 4, marginBottom: 2 }}>
            <span style={{ width: 8, height: 8, background: colors[i % colors.length], display: "inline-block" }} />
            <span style={{ color: GREEN_BRIGHT }}>{d.label}</span>
            <span style={{ color: GREEN_DIM }}>{Math.round((d.value / total) * 100)}%</span>
          </div>
        ))}
      </div>
    </div>
  );
};

/** Flow chart — boxes + arrows (e.g. INITIALIZE -> SCAN -> INSTALL). */
export const FlowChart: React.FC<{
  steps: string[];
  w: number;
  h: number;
}> = ({ steps, w, h }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const n = steps.length;
  const boxW = Math.min(150, (w - (n + 1) * 20) / n);
  const boxH = 44;
  const y = h / 2 - boxH / 2;
  return (
    <div style={{ position: "absolute", left: 0, top: 0, width: w, height: h }}>
      {steps.map((s, i) => {
        const x = 12 + i * (boxW + 22);
        const active = frame > (i + 1) * fps * 1.2;
        return (
          <React.Fragment key={i}>
            <div
              style={{
                position: "absolute",
                left: x,
                top: y,
                width: boxW,
                height: boxH,
                border: `1px solid ${active ? GREEN : GREEN_DIM}`,
                borderRadius: 4,
                background: active ? "rgba(34,197,94,0.08)" : "transparent",
                display: "flex",
                alignItems: "center",
                justifyContent: "center",
                color: active ? GREEN_BRIGHT : GREEN_DIM,
                fontFamily: "monospace",
                fontSize: 11,
                letterSpacing: 1,
                textTransform: "uppercase",
                boxShadow: active ? `0 0 12px rgba(34,197,94,0.4)` : "none",
              }}
            >
              {s}
            </div>
            {i < n - 1 ? (
              <svg
                width={22}
                height={20}
                style={{ position: "absolute", left: x + boxW, top: y + boxH / 2 - 10 }}
              >
                <line x1={0} y1={10} x2={18} y2={10} stroke={GREEN_DIM} strokeWidth={1.5} />
                <polygon points="18,10 12,5 12,15" fill={GREEN_DIM} />
              </svg>
            ) : null}
          </React.Fragment>
        );
      })}
    </div>
  );
};

/** Gauge — circular progress / calibration readout (loops 0-100%). */
export const Gauge: React.FC<{
  value: number; // 0..1
  label?: string;
  w: number;
  h: number;
}> = ({ value, label, w, h }) => {
  const progress = usePingPong(6);
  const cx = w / 2;
  const cy = h / 2;
  const r = Math.min(w, h) / 2 - 14;
  const angle = progress * 360;
  const x = cx + r * Math.cos(((angle - 90) * Math.PI) / 180);
  const y = cy + r * Math.sin(((angle - 90) * Math.PI) / 180);
  return (
    <svg width={w} height={h} style={{ position: "absolute", left: 0, top: 0 }}>
      <circle cx={cx} cy={cy} r={r} fill="none" stroke={GREEN_DIM} strokeWidth={6} />
      <circle
        cx={cx}
        cy={cy}
        r={r}
        fill="none"
        stroke={GREEN}
        strokeWidth={6}
        strokeDasharray={`${(angle / 360) * 2 * Math.PI * r} ${2 * Math.PI * r}`}
        strokeLinecap="round"
        transform={`rotate(-90 ${cx} ${cy})`}
      />
      <circle cx={x} cy={y} r={5} fill={GREEN_BRIGHT} />
      <text x={cx} y={cy + 4} fill={GREEN_BRIGHT} fontSize={16} fontFamily="monospace" textAnchor="middle">
        {Math.round(progress * 100)}%
      </text>
      {label ? (
        <text x={cx} y={cy + 24} fill={GREEN_DIM} fontSize={9} fontFamily="monospace" textAnchor="middle">
          {label}
        </text>
      ) : null}
    </svg>
  );
};

/** Scatter — quantum state particles drifting. */
export const ScatterPlot: React.FC<{
  n?: number;
  w: number;
  h: number;
  seed?: number;
}> = ({ n = 40, w, h, seed = 1 }) => {
  const frame = useCurrentFrame();
  const rnd = (i: number) => {
    const x = Math.sin(seed * 999 + i * 127.1) * 43758.5453;
    return x - Math.floor(x);
  };
  const pts: React.ReactNode[] = [];
  for (let i = 0; i < n; i++) {
    const px = rnd(i) * w;
    const py = rnd(i + 999) * h;
    const driftX = Math.sin(frame / 40 + i) * 4;
    const driftY = Math.cos(frame / 50 + i * 1.3) * 4;
    const size = 1 + rnd(i + 555) * 3;
    pts.push(
      <circle
        key={i}
        cx={px + driftX}
        cy={py + driftY}
        r={size}
        fill={rnd(i + 777) > 0.85 ? CYAN : GREEN}
        opacity={0.3 + rnd(i + 333) * 0.5}
      />
    );
  }
  return (
    <svg width={w} height={h} style={{ position: "absolute", left: 0, top: 0 }}>
      <AxisGrid w={w} h={h} />
      {pts}
    </svg>
  );
};

/** Radar / spider chart — skill allocation (pulses in/out in a loop). */
export const RadarChart: React.FC<{
  axes: string[];
  values: number[]; // 0..1
  w: number;
  h: number;
}> = ({ axes, values, w, h }) => {
  const progress = usePingPong(7);
  const cx = w / 2;
  const cy = h / 2;
  const r = Math.min(w, h) / 2 - 24;
  const n = axes.length;
  const pt = (i: number, scale: number) => {
    const ang = (i / n) * Math.PI * 2 - Math.PI / 2;
    return { x: cx + r * scale * Math.cos(ang), y: cy + r * scale * Math.sin(ang) };
  };
  const rings: React.ReactNode[] = [];
  for (let ring = 1; ring <= 3; ring++) {
    const pts = Array.from({ length: n }, (_, i) => pt(i, ring / 3));
    rings.push(
      <polygon
        key={ring}
        points={pts.map((p) => `${p.x},${p.y}`).join(" ")}
        fill="none"
        stroke={GREEN_DIM}
        strokeWidth={0.5}
      />
    );
  }
  const scaled = values.map((v, i) => pt(i, Math.max(0.05, v * progress)));
  const labels: React.ReactNode[] = axes.map((a, i) => {
    const p = pt(i, 1.18);
    return (
      <text key={i} x={p.x} y={p.y} fill={GREEN} fontSize={9} fontFamily="monospace" textAnchor="middle">
        {a}
      </text>
    );
  });
  return (
    <svg width={w} height={h} style={{ position: "absolute", left: 0, top: 0 }}>
      {rings}
      {axes.map((_, i) => {
        const p = pt(i, 1);
        return <line key={`ax${i}`} x1={cx} y1={cy} x2={p.x} y2={p.y} stroke={GREEN_DIM} strokeWidth={0.5} />;
      })}
      <polygon
        points={scaled.map((p) => `${p.x},${p.y}`).join(" ")}
        fill="rgba(34,197,94,0.15)"
        stroke={GREEN}
        strokeWidth={1.5}
      />
      {scaled.map((p, i) => (
        <circle key={`p${i}`} cx={p.x} cy={p.y} r={2.5} fill={GREEN_BRIGHT} />
      ))}
      {labels}
    </svg>
  );
};

/** Matrix — scrolling code/data matrix readout panel. */
export const MatrixPanel: React.FC<{
  lines: string[];
  w: number;
  h: number;
}> = ({ lines, w, h }) => {
  const frame = useCurrentFrame();
  const scroll = Math.floor(frame / 4);
  const visible: React.ReactNode[] = [];
  for (let i = 0; i < lines.length; i++) {
    const y = 12 + i * 13 - (scroll % (lines.length * 13));
    visible.push(
      <div
        key={i}
        style={{
          position: "absolute",
          left: 6,
          top: y,
          color: i % 5 === 0 ? GREEN_BRIGHT : i % 3 === 0 ? CYAN : GREEN,
          fontFamily: "monospace",
          fontSize: 10,
          whiteSpace: "nowrap",
          opacity: 0.9,
        }}
      >
        {lines[i]}
      </div>
    );
  }
  return (
    <div style={{ position: "absolute", left: 0, top: 0, width: w, height: h, overflow: "hidden" }}>
      {visible}
    </div>
  );
};

/**
 * MatrixRain — green falling-code rain (from the free Remotion template,
 * recolored green-on-black for the terminal aesthetic). Loops forever.
 */
export const MatrixRain: React.FC<{ w: number; h: number; density?: number }> = ({
  w,
  h,
  density = 1,
}) => {
  const frame = useCurrentFrame();
  const characters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789@#$%^&*<>{}[]/\\|";
  const columns = Math.floor((w / 24) * density);
  const drops = Array.from({ length: columns }).map((_, i) => ({
    x: i * 24,
    y: Math.sin(i * 999) * 0.5 + 0.5,
    speed: 3 + (Math.sin(i * 77) * 0.5 + 0.5) * 6,
    char: characters[Math.floor(Math.sin(i * 31) * 0.5 + 0.5) * characters.length % characters.length],
    len: 6 + Math.floor((Math.sin(i * 13) * 0.5 + 0.5) * 10),
  }));
  return (
    <div style={{ position: "absolute", left: 0, top: 0, width: w, height: h, overflow: "hidden", background: "transparent" }}>
      {drops.map((drop, i) => {
        const cycle = h / drop.speed;
        const y = ((drop.y * h) + (frame % cycle) * drop.speed) % (h + drop.len * 18) - 18;
        const chars = Array.from({ length: drop.len }).map((_, j) => {
          const c = characters[(drop.char.charCodeAt(0) + i * 7 + j * 3) % characters.length];
          return (
            <div
              key={j}
              style={{
                color: j === drop.len - 1 ? GREEN_BRIGHT : GREEN,
                opacity: 1 - j / drop.len,
                fontSize: 14,
                fontFamily: "monospace",
                lineHeight: "16px",
                textShadow: `0 0 6px ${GREEN}`,
              }}
            >
              {c}
            </div>
          );
        });
        return (
          <div key={i} style={{ position: "absolute", left: drop.x, top: y }}>
            {chars}
          </div>
        );
      })}
    </div>
  );
};

/**
 * Starfield — green warp-speed star tunnel (from the free Remotion
 * template, recolored). Loops forever.
 */
export const Starfield: React.FC<{ w: number; h: number; total?: number }> = ({
  w,
  h,
  total = 70,
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const cx = w / 2;
  const cy = h / 2;
  const stars = Array.from({ length: total }, (_, i) => {
    const seedAngle = ((i * 137.508) % 360) * (Math.PI / 180);
    const seedRadius = ((i * 31 + 17) % 50) / 50;
    const speed = 0.5 + ((i * 7 + 3) % 10) / 10;
    const baseSize = 1 + ((i * 13 + 5) % 3);
    const cycleLength = fps * 5;
    const rawProgress = ((frame * speed + i * 15) % cycleLength) / cycleLength;
    const progress = rawProgress;
    const maxRadius = Math.max(cx, cy) * 1.2;
    const radius = seedRadius * 20 + progress * maxRadius;
    const x = cx + Math.cos(seedAngle) * radius;
    const y = cy + Math.sin(seedAngle) * radius;
    const scale = 1 + progress * 2;
    const size = baseSize * scale;
    const opacity = Math.min(progress * 4, 1) * Math.max(1 - progress * 0.8, 0.2);
    return { x, y, size, opacity, key: i };
  });
  return (
    <div style={{ position: "absolute", left: 0, top: 0, width: w, height: h, overflow: "hidden", background: "transparent" }}>
      {stars.map((s) => (
        <div
          key={s.key}
          style={{
            position: "absolute",
            left: s.x,
            top: s.y,
            width: s.size,
            height: s.size,
            borderRadius: "50%",
            backgroundColor: s.opacity > 0.7 ? GREEN_BRIGHT : GREEN,
            opacity: s.opacity,
            boxShadow: `0 0 4px ${GREEN}`,
          }}
        />
      ))}
    </div>
  );
};

/** ProgressBars — horizontal skill bars pulsing (green, loops). */
export const ProgressBars: React.FC<{
  bars: { label: string; value: number }[];
  w: number;
  h: number;
}> = ({ bars, w, h }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const rowH = Math.min(34, (h - 10) / Math.max(1, bars.length));
  return (
    <div style={{ position: "absolute", left: 0, top: 0, width: w, height: h, padding: 6, boxSizing: "border-box" }}>
      {bars.map((b, i) => {
        const cycle = fps * 4;
        const t = ((frame + i * 10) % cycle) / cycle;
        const ping = t < 0.5 ? t * 2 : 2 - t * 2;
        const widthPx = Math.max(8, (b.value / 100) * (w - 70) * (0.75 + ping * 0.25));
        return (
          <div key={i} style={{ marginBottom: 6, height: rowH - 6 }}>
            <div style={{ color: GREEN_BRIGHT, fontFamily: "monospace", fontSize: 10, marginBottom: 2 }}>
              {b.label}
            </div>
            <div style={{ width: w - 70, height: 8, background: "rgba(34,197,94,0.12)", borderRadius: 4 }}>
              <div
                style={{
                  width: widthPx,
                  height: 8,
                  background: GREEN,
                  borderRadius: 4,
                  boxShadow: `0 0 8px ${GREEN}`,
                }}
              />
            </div>
          </div>
        );
      })}
    </div>
  );
};

/** StatCounter — big number counting up/down in a loop. */
export const StatCounter: React.FC<{
  label: string;
  value: number;
  prefix?: string;
  suffix?: string;
  w: number;
  h: number;
}> = ({ label, value, prefix = "", suffix = "", w, h }) => {
  const progress = usePingPong(5);
  const shown = Math.round(value * progress);
  return (
    <div
      style={{
        position: "absolute",
        left: 0,
        top: 0,
        width: w,
        height: h,
        display: "flex",
        flexDirection: "column",
        alignItems: "center",
        justifyContent: "center",
      }}
    >
      <div
        style={{
          color: GREEN_BRIGHT,
          fontFamily: "monospace",
          fontSize: Math.min(44, w / 6),
          fontWeight: "bold",
          textShadow: `0 0 12px ${GREEN}`,
        }}
      >
        {prefix}{shown.toLocaleString()}{suffix}
      </div>
      <div style={{ color: GREEN_DIM, fontFamily: "monospace", fontSize: 11, marginTop: 6, letterSpacing: 1 }}>
        {label}
      </div>
    </div>
  );
};

/** WealthCounter — the WEALTH SIGNAL panel. Counts $0 up toward
 * $1,000,000,000 with comma separators at a rate that takes EIGHT HOURS
 * to reach the target (1e9 / 28800s = ~34,722/s) — a slow, believable,
 * monotonic climb that spans the longest videos without maxing out.
 * No ping-pong: the number only ever goes UP.
 */
const WEALTH_RATE = 1_000_000_000 / (8 * 3600); // $1B in 8 hours

export const WealthCounter: React.FC<{
  label?: string;
  value?: number; // target dollar amount (default 1 billion)
  w: number;
  h: number;
}> = ({ label = "", value = 1_000_000_000, w, h }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const now = frame / fps;
  const shown = Math.min(value, Math.floor(now * WEALTH_RATE));
  const formatted = "$" + shown.toLocaleString("en-US");
  const fontSize = Math.min(52, w / 7);
  return (
    <div
      style={{
        position: "absolute",
        left: 0,
        top: 0,
        width: w,
        height: h,
        display: "flex",
        flexDirection: "column",
        alignItems: "center",
        justifyContent: "center",
      }}
    >
      <div
        style={{
          color: GREEN_BRIGHT,
          fontFamily: "monospace",
          fontSize,
          fontWeight: "bold",
          textShadow: `0 0 14px ${GREEN}`,
          whiteSpace: "nowrap",
        }}
      >
        {formatted}
      </div>
      <div style={{ color: GREEN_DIM, fontFamily: "monospace", fontSize: 11, marginTop: 6, letterSpacing: 1 }}>
        {label || "WEALTH SIGNAL"}
      </div>
    </div>
  );
};

/** ComparisonChart — two lines diverging/converging (loops). */
export const ComparisonChart: React.FC<{
  seriesA: number[];
  seriesB: number[];
  labelA?: string;
  labelB?: string;
  w: number;
  h: number;
}> = ({ seriesA, seriesB, labelA = "A", labelB = "B", w, h }) => {
  const progress = usePingPong(7);
  const all = [...seriesA, ...seriesB];
  const max = Math.max(...all, 1);
  const min = Math.min(...all, 0);
  const range = max - min || 1;
  const n = Math.max(seriesA.length, seriesB.length);
  const count = Math.max(1, Math.round(n * progress));
  const toPts = (data: number[]) =>
    data.slice(0, count).map((v, i) => ({
      x: (i / (n - 1 || 1)) * w,
      y: h - ((v - min) / range) * h,
    }));
  const ptsA = toPts(seriesA);
  const ptsB = toPts(seriesB);
  const pathA = ptsA.map((p, i) => `${i === 0 ? "M" : "L"}${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");
  const pathB = ptsB.map((p, i) => `${i === 0 ? "M" : "L"}${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");
  return (
    <svg width={w} height={h} style={{ position: "absolute", left: 0, top: 0 }}>
      <AxisGrid w={w} h={h} />
      {pathA ? <path d={pathA} fill="none" stroke={GREEN} strokeWidth={2} /> : null}
      {pathB ? <path d={pathB} fill="none" stroke={CYAN} strokeWidth={2} /> : null}
      <text x={6} y={12} fill={GREEN} fontSize={10} fontFamily="monospace">{labelA}</text>
      <text x={6} y={24} fill={CYAN} fontSize={10} fontFamily="monospace">{labelB}</text>
    </svg>
  );
};

/** AreaChart — filled area line chart (loops). */
export const AreaChart: React.FC<{
  data: number[];
  w: number;
  h: number;
}> = ({ data, w, h }) => {
  const progress = usePingPong(7);
  const max = Math.max(...data, 1);
  const min = Math.min(...data, 0);
  const range = max - min || 1;
  const count = Math.max(1, Math.round(data.length * progress));
  const pts = data.slice(0, count).map((v, i) => ({
    x: (i / (data.length - 1 || 1)) * w,
    y: h - ((v - min) / range) * h,
  }));
  const line = pts.map((p, i) => `${i === 0 ? "M" : "L"}${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");
  const area = pts.length
    ? `${line} L${pts[pts.length - 1].x.toFixed(1)},${h} L${pts[0].x.toFixed(1)},${h} Z`
    : "";
  return (
    <svg width={w} height={h} style={{ position: "absolute", left: 0, top: 0 }}>
      <AxisGrid w={w} h={h} />
      {area ? <path d={area} fill="rgba(34,197,94,0.18)" stroke="none" /> : null}
      {line ? <path d={line} fill="none" stroke={GREEN} strokeWidth={2} /> : null}
    </svg>
  );
};

/** GeometricPatterns — rotating/scaling geometric shapes (green, loops). */
export const GeometricPatterns: React.FC<{ w: number; h: number }> = ({ w, h }) => {
  const frame = useCurrentFrame();
  const patterns = Array.from({ length: 14 }).map((_, i) => {
    const speed = 0.02 + (i % 5) * 0.006;
    const rotation = (frame * speed * 60) % 360;
    const scale = 0.6 + 0.4 * Math.abs(Math.sin(frame / 40 + i));
    return {
      rotation,
      scale,
      index: i,
      x: ((i * 47 + 13) % (w - 60)) + 20,
      y: ((i * 83 + 7) % (h - 60)) + 20,
      size: 24 + (i % 4) * 12,
    };
  });
  return (
    <div style={{ position: "absolute", left: 0, top: 0, width: w, height: h, overflow: "hidden" }}>
      {patterns.map((p) => (
        <div
          key={p.index}
          style={{
            position: "absolute",
            left: p.x,
            top: p.y,
            width: p.size,
            height: p.size,
            border: `1px solid ${p.index % 3 === 0 ? GREEN_BRIGHT : GREEN_DIM}`,
            borderRadius: p.index % 2 === 0 ? "50%" : 4,
            transform: `rotate(${p.rotation}deg) scale(${p.scale})`,
            opacity: 0.5,
            boxShadow: `0 0 8px ${GREEN}44`,
          }}
        />
      ))}
    </div>
  );
};
