import React from "react";
import {
  AbsoluteFill,
  Audio,
  Easing,
  Img,
  Sequence,
  interpolate,
  spring,
  staticFile,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";
import timeline from "./timeline.json";

/* Colours from the VELA design system (design_tokens.json, dark theme). */
const C = {
  bg: "#080B17",
  bg2: "#10152A",
  card: "#151B33",
  line: "#262E52",
  text: "#E6E9F5",
  dim: "#A9B0CF",
  cyan: "#00E5FF",
  magenta: "#FF4DCE",
  lime: "#C6FF3D",
  amber: "#FFB547",
  red: "#FF5A6E",
};
const SANS = '"Segoe UI Variable Display", "Segoe UI", system-ui, sans-serif';
const MONO = '"Cascadia Mono", Consolas, monospace';
const GRAD = `linear-gradient(100deg, ${C.cyan}, ${C.magenta})`;

const clamp = { extrapolateLeft: "clamp", extrapolateRight: "clamp" } as const;
const ease = Easing.bezier(0.16, 1, 0.3, 1);

const useLayout = () => {
  const { width, height } = useVideoConfig();
  const vertical = height > width;
  return { vertical, width, height, u: Math.min(width, height) / 1080 };
};

/* Spring entrance: opacity + offset. */
const useIn = (delay = 0, from = 40) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const p = spring({ frame: frame - delay, fps, config: { damping: 16, mass: 0.7 } });
  return { opacity: p, transform: `translateY(${(1 - p) * from}px)` };
};

const typed = (text: string, frame: number, start: number, cps = 1.4) =>
  text.slice(0, Math.max(0, Math.floor((frame - start) * cps)));

/* ---------------------------------------------------------------- background and global effects */
const Background: React.FC = () => {
  const frame = useCurrentFrame();
  const { u, width, height } = useLayout();
  const shift = (frame * 1.2) % 80;
  const dots = Array.from({ length: 70 }, (_, i) => {
    const x = (i * 137.5) % 100;
    const y = ((i * 61.8 + frame * (0.05 + (i % 5) * 0.03)) % 110) - 5;
    const s = 2 + (i % 3);
    return <div key={i} style={{ position: "absolute", left: `${x}%`, top: `${y}%`, width: s * u, height: s * u, borderRadius: 99, background: i % 2 ? C.cyan : C.magenta, opacity: 0.35 }} />;
  });
  return (
    <AbsoluteFill style={{ background: `radial-gradient(ellipse at 50% 30%, #18204A 0%, ${C.bg} 60%)` }}>
      <AbsoluteFill
        style={{
          backgroundImage: `linear-gradient(${C.line}55 1px, transparent 1px), linear-gradient(90deg, ${C.line}55 1px, transparent 1px)`,
          backgroundSize: `${80 * u}px ${80 * u}px`,
          backgroundPosition: `0 ${shift * u}px`,
          maskImage: "radial-gradient(ellipse at 50% 50%, black 30%, transparent 75%)",
          transform: `perspective(${900 * u}px) rotateX(55deg) translateY(${height * 0.18}px) scale(2)`,
          transformOrigin: "50% 100%",
          width,
          height,
        }}
      />
      {dots}
    </AbsoluteFill>
  );
};

const Overlay: React.FC = () => {
  const frame = useCurrentFrame();
  const flash = timeline.scenes
    .filter((s) => s.drop)
    .map((s) => interpolate(frame, [s.from, s.from + 8], [0.55, 0], clamp) * (frame >= s.from ? 1 : 0))
    .reduce((a, b) => Math.max(a, b), 0);
  const fadeOut = interpolate(frame, [timeline.durationInFrames - 20, timeline.durationInFrames], [0, 1], clamp);
  return (
    <AbsoluteFill style={{ pointerEvents: "none" }}>
      <AbsoluteFill style={{ backgroundImage: "repeating-linear-gradient(0deg, rgba(255,255,255,0.035) 0 1px, transparent 1px 3px)" }} />
      <AbsoluteFill style={{ background: "radial-gradient(ellipse at center, transparent 55%, rgba(0,0,0,0.65) 100%)" }} />
      <AbsoluteFill style={{ background: "#fff", opacity: flash }} />
      <AbsoluteFill style={{ background: "#000", opacity: fadeOut }} />
    </AbsoluteFill>
  );
};

/* RGB glitch on the frames listed in the timeline (the same as the glitch sounds). */
const Glitch: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const frame = useCurrentFrame();
  const hit = timeline.glitches.find((g) => frame >= g && frame < g + 4);
  if (hit === undefined) return <AbsoluteFill>{children}</AbsoluteFill>;
  const k = (frame - hit + 1) * 7 * (frame % 2 ? 1 : -1);
  return (
    <AbsoluteFill>
      <AbsoluteFill style={{ transform: `translateX(${k}px)`, filter: "drop-shadow(-6px 0 0 rgba(0,229,255,.8)) drop-shadow(6px 0 0 rgba(255,77,206,.8))" }}>
        {children}
      </AbsoluteFill>
      <AbsoluteFill style={{ background: `linear-gradient(transparent ${30 + (frame * 13) % 40}%, rgba(0,229,255,.18) 0, rgba(0,229,255,.18) ${34 + (frame * 13) % 40}%, transparent 0)` }} />
    </AbsoluteFill>
  );
};

/* ---------------------------------------------------------------- recurring elements */
const Sail: React.FC<{ size: number; progress?: number }> = ({ size, progress = 1 }) => (
  <svg width={size} height={size} viewBox="0 0 100 100" style={{ filter: `drop-shadow(0 0 ${size / 8}px ${C.cyan}88)` }}>
    <polygon points="48,8 48,72 14,72" fill={C.cyan} transform={`translate(${(1 - progress) * -40} 0)`} opacity={progress} />
    <polygon points="54,18 54,72 86,72" fill={C.magenta} transform={`translate(${(1 - progress) * 40} 0)`} opacity={progress} />
    <path d="M10 78 H90 L80 90 H20 Z" fill={C.text} opacity={progress} transform={`translate(0 ${(1 - progress) * 30})`} />
  </svg>
);

const Headline: React.FC<{ kicker: string; title: string; delay?: number; align?: "left" | "center" }> = ({ kicker, title, delay = 0, align = "left" }) => {
  const { u, vertical } = useLayout();
  const a = useIn(delay);
  const b = useIn(delay + 5);
  return (
    <div style={{ textAlign: vertical ? "center" : align }}>
      <div style={{ ...a, fontFamily: MONO, color: C.cyan, fontSize: 26 * u, letterSpacing: 4 * u, textTransform: "uppercase" }}>{kicker}</div>
      <div style={{ ...b, fontFamily: SANS, fontWeight: 800, color: C.text, fontSize: (vertical ? 92 : 84) * u, lineHeight: 1.02, marginTop: 14 * u, letterSpacing: -2 * u, whiteSpace: "pre-line" }}>{title}</div>
    </div>
  );
};

const Phone: React.FC<{ src: string; height: number; style?: React.CSSProperties }> = ({ src, height, style }) => (
  <div style={{ height, width: height * 0.45, borderRadius: height * 0.07, padding: height * 0.018, background: "#05070F", boxShadow: `0 0 0 2px ${C.line}, 0 ${height * 0.06}px ${height * 0.12}px rgba(0,0,0,.6), 0 0 ${height * 0.1}px ${C.cyan}33`, ...style }}>
    <Img src={staticFile(src)} style={{ width: "100%", height: "100%", objectFit: "cover", objectPosition: "top", borderRadius: height * 0.055 }} />
  </div>
);

const Desktop: React.FC<{ src: string; width: number; style?: React.CSSProperties }> = ({ src, width, style }) => (
  <div style={{ width, borderRadius: width * 0.012, overflow: "hidden", background: C.bg2, boxShadow: `0 0 0 2px ${C.line}, 0 ${width * 0.04}px ${width * 0.08}px rgba(0,0,0,.6), 0 0 ${width * 0.06}px ${C.magenta}33`, ...style }}>
    <div style={{ height: width * 0.022, display: "flex", alignItems: "center", gap: width * 0.006, paddingLeft: width * 0.01, background: "#0B0F1E" }}>
      {[C.red, C.amber, C.lime].map((c) => <div key={c} style={{ width: width * 0.008, height: width * 0.008, borderRadius: 99, background: c }} />)}
    </div>
    <Img src={staticFile(src)} style={{ width: "100%", display: "block" }} />
  </div>
);

const Chip: React.FC<{ color: string; children: React.ReactNode; style?: React.CSSProperties }> = ({ color, children, style }) => {
  const { u } = useLayout();
  return (
    <div style={{ display: "inline-flex", alignItems: "center", gap: 12 * u, padding: `${12 * u}px ${22 * u}px`, borderRadius: 999, background: `${color}1F`, border: `2px solid ${color}`, color, fontFamily: SANS, fontWeight: 700, fontSize: 30 * u, ...style }}>
      {children}
    </div>
  );
};

/* ---------------------------------------------------------------- scenes */
const Intro: React.FC = () => {
  const frame = useCurrentFrame();
  const { u, vertical } = useLayout();
  const lines = [
    "$ vela connect irc.example.net:6697 --tls",
    "> NICK u4817 · MODE +i",
    "> JOIN #channel",
    "> PRIVMSG Bot :xdcc send #42",
  ];
  const logo = spring({ frame: frame - 62, fps: 30, config: { damping: 12 } });
  const termOut = interpolate(frame, [58, 70], [1, 0], clamp);
  return (
    <AbsoluteFill style={{ alignItems: "center", justifyContent: "center" }}>
      <div style={{ opacity: termOut, fontFamily: MONO, color: C.lime, fontSize: (vertical ? 34 : 40) * u, lineHeight: 1.7, width: vertical ? "88%" : "60%" }}>
        {lines.map((l, i) => {
          const start = 4 + i * 12;
          const t = typed(l, frame, start, 3);
          return (
            <div key={l} style={{ color: i === 0 ? C.text : C.lime }}>
              {t}
              {frame >= start && t.length < l.length ? <span style={{ background: C.lime }}>&nbsp;</span> : null}
            </div>
          );
        })}
      </div>
      <AbsoluteFill style={{ alignItems: "center", justifyContent: "center", opacity: logo }}>
        <div style={{ transform: `scale(${interpolate(frame, [62, 120], [0.8, 1.15], clamp)})` }}>
          <Sail size={360 * u} progress={logo} />
        </div>
      </AbsoluteFill>
    </AbsoluteFill>
  );
};

const Tagline: React.FC = () => {
  const frame = useCurrentFrame();
  const { u, vertical } = useLayout();
  const ring = interpolate(frame, [0, 30], [0, 1], { ...clamp, easing: ease });
  const scale = interpolate(frame, [0, 120], [1.12, 1], { ...clamp, easing: ease });
  const sub = "Find the file. VELA does the rest.";
  return (
    <AbsoluteFill style={{ alignItems: "center", justifyContent: "center", textAlign: "center" }}>
      <div style={{ position: "absolute", width: 1400 * u * ring, height: 1400 * u * ring, borderRadius: 9999, border: `${6 * u}px solid ${C.cyan}`, opacity: 1 - ring }} />
      <div style={{ transform: `scale(${scale})` }}>
        <Sail size={170 * u} />
        <div style={{ fontFamily: SANS, fontWeight: 900, fontSize: (vertical ? 230 : 260) * u, lineHeight: 0.9, letterSpacing: -8 * u, backgroundImage: GRAD, WebkitBackgroundClip: "text", color: "transparent" }}>VELA</div>
        <div style={{ fontFamily: MONO, color: C.dim, fontSize: 30 * u, letterSpacing: 10 * u, marginTop: 10 * u }}>XDCC DOWNLOADER</div>
        <div style={{ fontFamily: SANS, color: C.text, fontWeight: 600, fontSize: (vertical ? 50 : 56) * u, marginTop: 50 * u, minHeight: 70 * u, padding: vertical ? `0 ${60 * u}px` : 0 }}>
          {typed(sub, frame, 30, 0.75)}
          <span style={{ color: C.cyan, opacity: frame % 16 < 8 ? 1 : 0 }}>|</span>
        </div>
      </div>
    </AbsoluteFill>
  );
};

const Search: React.FC = () => {
  const frame = useCurrentFrame();
  const { u, vertical, height } = useLayout();
  const q = typed("documentary 1080p", frame, 22, 0.45);
  const results = [
    ["Sample.Video.2026.1080p.mkv", "6,0 MB", "1080p"],
    ["Documentary.Sample.720p.mp4", "3,0 MB", "720p"],
    ["Demo Track 01.flac", "1,5 MB", "Audio"],
  ];
  const phoneIn = spring({ frame: frame - 10, fps: 30, config: { damping: 18 } });
  const left = (
    <div style={{ width: vertical ? "86%" : 860 * u, display: "flex", flexDirection: "column", gap: 26 * u }}>
      <Headline kicker="01 · Search" title="Your own index." />
      <div style={{ ...useIn(8), display: "flex", alignItems: "center", gap: 20 * u, padding: `${22 * u}px ${30 * u}px`, borderRadius: 26 * u, background: C.card, border: `2px solid ${C.cyan}`, boxShadow: `0 0 ${40 * u}px ${C.cyan}44`, fontFamily: SANS, color: C.text, fontSize: 38 * u }}>
        <span style={{ color: C.cyan }}>⌕</span>
        {q}
        <span style={{ color: C.cyan, opacity: frame % 14 < 7 ? 1 : 0 }}>|</span>
      </div>
      {results.map((r, i) => {
        const p = spring({ frame: frame - 64 - i * 6, fps: 30, config: { damping: 15 } });
        return (
          <div key={r[0]} style={{ opacity: p, transform: `translateX(${(1 - p) * -80 * u}px)`, display: "flex", justifyContent: "space-between", alignItems: "center", padding: `${18 * u}px ${26 * u}px`, borderRadius: 20 * u, background: C.card, border: `1px solid ${C.line}`, fontFamily: SANS }}>
            <div>
              <div style={{ color: C.text, fontWeight: 700, fontSize: 30 * u }}>{r[0]}</div>
              <div style={{ color: C.dim, fontSize: 22 * u, marginTop: 4 * u }}>TestBot · #{i + 1} · {r[1]}</div>
            </div>
            <div style={{ fontSize: 22 * u, fontWeight: 700, color: C.bg, background: C.cyan, borderRadius: 12 * u, padding: `${8 * u}px ${16 * u}px` }}>{r[2]}</div>
          </div>
        );
      })}
      <div style={{ ...useIn(84), fontFamily: MONO, color: C.dim, fontSize: 24 * u }}>Sources you choose · local SQLite index · nothing preloaded</div>
    </div>
  );
  return (
    <AbsoluteFill style={{ flexDirection: vertical ? "column" : "row", alignItems: "center", justifyContent: "center", gap: 90 * u, paddingTop: vertical ? 120 * u : 0 }}>
      {left}
      <Phone src="shots/and_results_light.png" height={vertical ? height * 0.36 : 820 * u} style={{ opacity: phoneIn, transform: `translateY(${(1 - phoneIn) * 200}px) rotate(${(1 - phoneIn) * 8 + (vertical ? 0 : -4)}deg)` }} />
    </AbsoluteFill>
  );
};

const Download: React.FC = () => {
  const frame = useCurrentFrame();
  const { u, vertical } = useLayout();
  const steps = ["Request", "Offer", "Transfer", "Verify", "Completed"];
  const pct = interpolate(frame, [20, 100], [0, 100], { ...clamp, easing: Easing.inOut(Easing.cubic) });
  const active = Math.min(steps.length - 1, Math.floor(interpolate(frame, [10, 104], [0, steps.length - 0.01], clamp)));
  const speed = (12.4 + Math.sin(frame / 5) * 1.8).toFixed(1);
  const done = pct >= 99.9;
  return (
    <AbsoluteFill style={{ alignItems: "center", justifyContent: "center", flexDirection: "column", gap: 44 * u, padding: `0 ${vertical ? 60 * u : 160 * u}px` }}>
      <Headline kicker="02 · Download" title="Pause. Resume. Verify." align="center" />
      <div style={{ ...useIn(6), width: vertical ? "100%" : 1300 * u, padding: 40 * u, borderRadius: 30 * u, background: C.card, border: `1px solid ${C.line}` }}>
        <div style={{ display: "flex", justifyContent: "space-between", fontFamily: SANS, color: C.text, fontSize: 34 * u, fontWeight: 700 }}>
          <span>Sample.Video.2026.1080p.mkv</span>
          <span style={{ color: done ? C.lime : C.cyan }}>{pct.toFixed(0)}%</span>
        </div>
        <div style={{ height: 22 * u, borderRadius: 99, background: C.line, marginTop: 24 * u, overflow: "hidden" }}>
          <div style={{ width: `${pct}%`, height: "100%", borderRadius: 99, background: done ? C.lime : GRAD, boxShadow: `0 0 ${30 * u}px ${C.magenta}` }} />
        </div>
        <div style={{ display: "flex", gap: 30 * u, marginTop: 22 * u, fontFamily: MONO, color: C.dim, fontSize: 26 * u, flexWrap: "wrap" }}>
          <span>{done ? "6.0 MB / 6.0 MB" : `${speed} MB/s`}</span>
          <span style={{ color: C.amber }}>DCC RESUME · resumed at byte 4,390,912</span>
        </div>
        <div style={{ display: "flex", gap: 14 * u, marginTop: 30 * u, flexWrap: "wrap" }}>
          {steps.map((s, i) => (
            <div key={s} style={{ fontFamily: SANS, fontWeight: 700, fontSize: 24 * u, padding: `${10 * u}px ${18 * u}px`, borderRadius: 999, color: i <= active ? C.bg : C.dim, background: i < active ? C.cyan : i === active ? (i === steps.length - 1 ? C.lime : C.magenta) : "transparent", border: `2px solid ${i <= active ? "transparent" : C.line}` }}>
              {i < active ? "✓ " : ""}{s}
            </div>
          ))}
        </div>
      </div>
      <div style={{ ...useIn(40, 80), fontFamily: SANS, color: C.dim, fontSize: 28 * u, textAlign: "center" }}>
        Files land in a private area and are published only after the size check.
      </div>
    </AbsoluteFill>
  );
};

const Security: React.FC = () => {
  const frame = useCurrentFrame();
  const { u, vertical, height } = useLayout();
  const rows: [string, string, string][] = [
    ["DCC from 192.168.1.20", "Local network host", "BLOCKED"],
    ["Unsolicited offer", "Unexpected bot", "REJECTED"],
    ["PASS ••••••••", "Credentials in logs", "MASKED"],
    ["setup.exe", "Automatic execution", "NEVER"],
  ];
  const scan = interpolate(frame, [0, 120], [-10, 110]);
  return (
    <AbsoluteFill style={{ alignItems: "center", justifyContent: "center", flexDirection: vertical ? "column" : "row", gap: 80 * u, padding: `0 ${80 * u}px` }}>
      <div style={{ display: "flex", flexDirection: "column", alignItems: vertical ? "center" : "flex-start", gap: 30 * u }}>
        <svg width={220 * u} height={250 * u} viewBox="0 0 100 114" style={{ filter: `drop-shadow(0 0 ${30 * u}px ${C.cyan})`, transform: `scale(${spring({ frame, fps: 30, config: { damping: 10 } })})` }}>
          <path d="M50 4 L92 20 V54 C92 82 72 100 50 110 C28 100 8 82 8 54 V20 Z" fill="none" stroke={C.cyan} strokeWidth="6" />
          <path d="M30 56 L45 71 L72 40" fill="none" stroke={C.lime} strokeWidth="8" strokeLinecap="round" strokeLinejoin="round" strokeDasharray="70" strokeDashoffset={interpolate(frame, [12, 34], [70, 0], clamp)} />
        </svg>
        <Headline kicker="03 · Security" title={vertical ? "Secure by default." : "Secure\nby default."} />
      </div>
      <div style={{ position: "relative", display: "flex", flexDirection: "column", gap: 20 * u, width: vertical ? "100%" : 900 * u }}>
        {rows.map((r, i) => {
          const p = spring({ frame: frame - 16 - i * 10, fps: 30, config: { damping: 14 } });
          const stamp = spring({ frame: frame - 26 - i * 10, fps: 30, config: { damping: 8, stiffness: 200 } });
          const color = i === 2 ? C.amber : C.red;
          return (
            <div key={r[0]} style={{ opacity: p, transform: `translateX(${(1 - p) * 120 * u}px)`, display: "flex", alignItems: "center", justifyContent: "space-between", padding: `${22 * u}px ${28 * u}px`, borderRadius: 20 * u, background: C.card, border: `1px solid ${C.line}` }}>
              <div>
                <div style={{ fontFamily: MONO, color: C.text, fontSize: 30 * u }}>{r[0]}</div>
                <div style={{ fontFamily: SANS, color: C.dim, fontSize: 22 * u, marginTop: 4 * u }}>{r[1]}</div>
              </div>
              <div style={{ fontFamily: MONO, fontWeight: 700, fontSize: 26 * u, color, border: `3px solid ${color}`, borderRadius: 10 * u, padding: `${6 * u}px ${14 * u}px`, transform: `scale(${2 - stamp}) rotate(-6deg)`, opacity: stamp }}>{r[2]}</div>
            </div>
          );
        })}
        <div style={{ position: "absolute", left: -20 * u, right: -20 * u, top: `${scan}%`, height: 4 * u, background: C.cyan, boxShadow: `0 0 ${30 * u}px ${C.cyan}`, opacity: 0.8 }} />
      </div>
      {vertical ? <div style={{ height: height * 0.02 }} /> : null}
    </AbsoluteFill>
  );
};

const Panel: React.FC = () => {
  const frame = useCurrentFrame();
  const { u, vertical, height } = useLayout();
  const raw = ":TestBot!bot@irc PRIVMSG u4817 :DCC SEND Sample.mkv 2130706433 4971 6291456";
  const parts: [string, string, string][] = [
    ["TestBot", "sender", C.magenta],
    ["DCC SEND", "file offer", C.cyan],
    ["Sample.mkv", "file name", C.text],
    ["127.0.0.1", "IP (2130706433)", C.amber],
    ["4971", "port", C.lime],
    ["6.0 MB", "6,291,456 bytes", C.dim],
  ];
  return (
    <AbsoluteFill style={{ alignItems: "center", justifyContent: "center", flexDirection: vertical ? "column" : "row", gap: 80 * u, padding: `0 ${70 * u}px` }}>
      <div style={{ display: "flex", flexDirection: "column", gap: 30 * u, width: vertical ? "100%" : 1000 * u }}>
        <Headline kicker="04 · Command panel" title="Every IRC command, explained." />
        <div style={{ ...useIn(8), fontFamily: MONO, fontSize: 25 * u, color: C.lime, background: "#05070F", border: `1px solid ${C.line}`, borderRadius: 18 * u, padding: 26 * u, wordBreak: "break-all" }}>
          {typed(raw, frame, 10, 2.4)}
        </div>
        <div style={{ display: "flex", flexWrap: "wrap", gap: 16 * u }}>
          {parts.map((p, i) => {
            const s = spring({ frame: frame - 48 - i * 6, fps: 30, config: { damping: 13 } });
            return (
              <div key={p[0]} style={{ opacity: s, transform: `translateY(${(1 - s) * 30 * u}px)`, padding: `${12 * u}px ${18 * u}px`, borderRadius: 16 * u, background: C.card, borderLeft: `${6 * u}px solid ${p[2]}` }}>
                <div style={{ fontFamily: MONO, color: p[2], fontSize: 28 * u, fontWeight: 700 }}>{p[0]}</div>
                <div style={{ fontFamily: SANS, color: C.dim, fontSize: 20 * u }}>{p[1]}</div>
              </div>
            );
          })}
        </div>
      </div>
      <Phone src="shots/and_panel_dark.png" height={vertical ? height * 0.3 : 780 * u} style={{ ...useIn(20, 120) }} />
    </AbsoluteFill>
  );
};

const Platforms: React.FC = () => {
  const frame = useCurrentFrame();
  const { u, vertical, height } = useLayout();
  const d = spring({ frame: frame - 4, fps: 30, config: { damping: 16 } });
  const p = spring({ frame: frame - 14, fps: 30, config: { damping: 14 } });
  const drift = interpolate(frame, [0, 120], [0, -30 * u]);
  return (
    <AbsoluteFill style={{ alignItems: "center", justifyContent: "center", flexDirection: "column", gap: 50 * u }}>
      <Headline kicker="05 · Two platforms" title="Android and Windows." align="center" />
      <div style={{ position: "relative", display: "flex", flexDirection: vertical ? "column" : "row", alignItems: "center", gap: 40 * u, transform: `translateY(${drift}px)` }}>
        <div style={{ opacity: d, transform: `perspective(${1600 * u}px) rotateY(${(1 - d) * -30 + (vertical ? 0 : 10)}deg)` }}>
          <Desktop src="shots/win_downloads_light_en.png" width={vertical ? 900 * u : 1080 * u} />
          <div style={{ fontFamily: MONO, color: C.dim, fontSize: 24 * u, marginTop: 16 * u, textAlign: "center" }}>Windows 10 / 11 · x64</div>
        </div>
        <div style={{ opacity: p, transform: `translateY(${(1 - p) * 160 * u}px)` }}>
          <Phone src="shots/and_downloads_dark.png" height={vertical ? height * 0.34 : 640 * u} />
          <div style={{ fontFamily: MONO, color: C.dim, fontSize: 24 * u, marginTop: 16 * u, textAlign: "center" }}>Android 10+</div>
        </div>
      </div>
    </AbsoluteFill>
  );
};

/* QR card of the end card: white tile (quiet zone included in the PNG), label and readable URL. */
const QrCard: React.FC<{ src: string; label: string; url: string; color: string; size: number; delay: number }> = ({ src, label, url, color, size, delay }) => {
  const { u } = useLayout();
  const frame = useCurrentFrame();
  const p = spring({ frame: frame - delay, fps: 30, config: { damping: 15 } });
  return (
    <div style={{ opacity: p, transform: `translateY(${(1 - p) * 40 * u}px)`, display: "flex", flexDirection: "column", alignItems: "center", gap: 14 * u }}>
      <div style={{ padding: 10 * u, borderRadius: 26 * u, background: "#FFFFFF", boxShadow: `0 0 ${50 * u}px ${color}55`, border: `3px solid ${color}` }}>
        <Img src={staticFile(src)} style={{ width: size, height: size, display: "block", imageRendering: "pixelated" }} />
      </div>
      <div style={{ fontFamily: SANS, fontWeight: 800, fontSize: 34 * u, color }}>{label}</div>
      <div style={{ fontFamily: MONO, fontSize: 19 * u, color: C.dim }}>{url}</div>
    </div>
  );
};

const Outro: React.FC = () => {
  const frame = useCurrentFrame();
  const { u, vertical } = useLayout();
  const l1 = "No ads.";
  const l2 = "No trackers.";
  const logo = spring({ frame: frame - 30, fps: 30, config: { damping: 14 } });
  const qrSize = (vertical ? 330 : 300) * u;
  const brand = (
    <div style={{ display: "flex", flexDirection: "column", alignItems: "center", gap: 26 * u }}>
      <div style={{ fontFamily: SANS, fontWeight: 900, fontSize: (vertical ? 92 : 96) * u, color: C.text, letterSpacing: -3 * u, lineHeight: 1.05 }}>
        <div>{typed(l1, frame, 0, 1.2)}</div>
        <div style={{ backgroundImage: GRAD, WebkitBackgroundClip: "text", color: "transparent" }}>{typed(l2, frame, 14, 1.2)}</div>
      </div>
      <div style={{ opacity: logo, transform: `scale(${0.85 + logo * 0.15})`, display: "flex", flexDirection: "column", alignItems: "center", gap: 16 * u }}>
        <div style={{ display: "flex", alignItems: "center", gap: 24 * u }}>
          <Sail size={96 * u} />
          <div style={{ fontFamily: SANS, fontWeight: 900, fontSize: 84 * u, color: C.text, letterSpacing: -3 * u }}>VELA</div>
        </div>
        <Chip color={C.cyan}>Open source · Apache-2.0</Chip>
      </div>
    </div>
  );
  const codes = (
    <div style={{ display: "flex", gap: (vertical ? 40 : 56) * u, alignItems: "flex-start" }}>
      <QrCard src="qr/guide.png" label="User guide" url="michele-tn.github.io/VELA-XDCC-Downloader" color={C.cyan} size={qrSize} delay={44} />
      <QrCard src="qr/repo.png" label="Source code" url="github.com/michele-tn/VELA-XDCC-Downloader" color={C.magenta} size={qrSize} delay={54} />
    </div>
  );
  return (
    <AbsoluteFill style={{ alignItems: "center", justifyContent: "center", textAlign: "center", flexDirection: "column", gap: (vertical ? 70 : 40) * u, padding: `0 ${50 * u}px` }}>
      <div style={{ display: "flex", flexDirection: vertical ? "column" : "row", alignItems: "center", gap: (vertical ? 80 : 110) * u }}>
        {brand}
        {codes}
      </div>
      <div style={{ opacity: logo, fontFamily: SANS, color: C.dim, fontSize: 24 * u }}>Only download content you are entitled to.</div>
    </AbsoluteFill>
  );
};

const SCENES: Record<string, React.FC> = {
  intro: Intro,
  tagline: Tagline,
  search: Search,
  download: Download,
  security: Security,
  panel: Panel,
  platforms: Platforms,
  outro: Outro,
};

/* Quick exit of each scene in the last 8 frames, so the cuts land on the audio impacts. */
const SceneShell: React.FC<{ duration: number; children: React.ReactNode }> = ({ duration, children }) => {
  const frame = useCurrentFrame();
  const out = interpolate(frame, [duration - 8, duration], [1, 0], clamp);
  const zoom = interpolate(frame, [duration - 8, duration], [1, 1.06], clamp);
  return <AbsoluteFill style={{ opacity: out, transform: `scale(${zoom})` }}>{children}</AbsoluteFill>;
};

export const Spot: React.FC = () => (
  <AbsoluteFill style={{ background: C.bg }}>
    <Background />
    <Glitch>
      {timeline.scenes.map((s) => {
        const Comp = SCENES[s.id];
        return (
          <Sequence key={s.id} from={s.from} durationInFrames={s.duration} name={s.id}>
            <SceneShell duration={s.id === "outro" ? s.duration + 20 : s.duration}>
              <Comp />
            </SceneShell>
          </Sequence>
        );
      })}
    </Glitch>
    <Overlay />
    <Audio src={staticFile("audio/spot.wav")} />
  </AbsoluteFill>
);
