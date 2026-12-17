"""Original soundtrack of the spot, synthesised from scratch (no samples, no third-party tracks).

Reads src/timeline.json (same frames as the Remotion scenes) and writes public/audio/spot.wav
(48 kHz, stereo, 16 bit). Style: "cybersecurity" techno at 120 BPM, A minor.
Usage (from promo/): python tools/make_audio.py
"""
from __future__ import annotations

import json
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
SR = 48_000
RNG = np.random.default_rng(20261215)  # deterministic: same file on every run

tl = json.loads((ROOT / "src" / "timeline.json").read_text(encoding="utf-8"))
FPS = tl["fps"]
BEAT = 60.0 / tl["bpm"]
DUR = tl["durationInFrames"] / FPS
N = int(DUR * SR)
t_all = np.arange(N) / SR


def sec(frame: float) -> float:
    return frame / FPS


def env_exp(n: int, tau: float) -> np.ndarray:
    return np.exp(-np.arange(n) / SR / tau)


def lowpass(x: np.ndarray, cutoff: float, taps: int = 255) -> np.ndarray:
    """Windowed-sinc FIR (Blackman): enough for a synthetic mix, no dependencies beyond numpy."""
    fc = cutoff / SR
    k = np.arange(taps) - (taps - 1) / 2
    h = np.sinc(2 * fc * k) * np.blackman(taps)
    h /= h.sum()
    return np.convolve(x, h, mode="same")


def highpass(x: np.ndarray, cutoff: float) -> np.ndarray:
    return x - lowpass(x, cutoff)


def saw(freq: float | np.ndarray, t: np.ndarray) -> np.ndarray:
    phase = np.cumsum(np.broadcast_to(freq, t.shape)) / SR if np.ndim(freq) else freq * t
    return 2.0 * (phase - np.floor(phase + 0.5))


def add(buf: np.ndarray, start_s: float, sig: np.ndarray, gain: float = 1.0) -> None:
    i = int(start_s * SR)
    if i >= len(buf) or i + len(sig) <= 0:
        return
    j = min(len(buf), i + len(sig))
    buf[max(i, 0):j] += gain * sig[max(0, -i):j - i]


# --- instruments -----------------------------------------------------------------------------
def kick() -> np.ndarray:
    n = int(0.42 * SR)
    t = np.arange(n) / SR
    f = 45 + 110 * np.exp(-t / 0.035)
    body = np.sin(2 * np.pi * np.cumsum(f) / SR) * env_exp(n, 0.16)
    click = RNG.standard_normal(n) * env_exp(n, 0.003) * 0.4
    return np.tanh(1.8 * (body + click))


def hat(open_: bool = False) -> np.ndarray:
    n = int((0.16 if open_ else 0.045) * SR)
    return highpass(RNG.standard_normal(n), 7000) * env_exp(n, 0.05 if open_ else 0.012)


def clap() -> np.ndarray:
    n = int(0.25 * SR)
    noise = lowpass(highpass(RNG.standard_normal(n), 900), 5000)
    e = env_exp(n, 0.06)
    for d in (0.0, 0.011, 0.022):  # three close hits, like a handclap
        k = int(d * SR)
        e[k:k + 200] += 0.8
    return noise * e * 0.7


def impact() -> np.ndarray:
    n = int(2.2 * SR)
    t = np.arange(n) / SR
    boom = np.sin(2 * np.pi * (38 + 40 * np.exp(-t / 0.08)) * t) * env_exp(n, 0.55)
    crash = highpass(RNG.standard_normal(n), 3000) * env_exp(n, 0.45) * 0.35
    return np.tanh(1.4 * boom) + crash


def glitch() -> np.ndarray:
    n = int(0.12 * SR)
    t = np.arange(n) / SR
    sq = np.sign(np.sin(2 * np.pi * RNG.uniform(300, 1400) * t))
    gate = (np.floor(t * RNG.uniform(60, 140)) % 2 == 0).astype(float)
    crushed = np.round(sq * gate * 4) / 4
    return crushed * env_exp(n, 0.05) * 0.35


def click() -> np.ndarray:
    n = int(0.012 * SR)
    return highpass(RNG.standard_normal(n), 2500) * env_exp(n, 0.002) * 0.5


def pluck(freq: float, length: float = 0.22) -> np.ndarray:
    n = int(length * SR)
    t = np.arange(n) / SR
    sq = np.sign(np.sin(2 * np.pi * freq * t)) * 0.5 + saw(freq * 1.005, t) * 0.5
    return lowpass(sq, 3200, 63) * env_exp(n, 0.07)


# --- arrangement -------------------------------------------------------------------------
drums = np.zeros(N)
bass = np.zeros(N)
pad = np.zeros(N)
lead = np.zeros(N)
fx = np.zeros(N)
duck = np.ones(N)

scenes = tl["scenes"]
end_beats_s = sec(tl["durationInFrames"] - 30)  # the drums stop before the final tail
K, HO, HC, CL = kick(), hat(True), hat(False), clap()

for sc in scenes:
    s0, s1 = sec(sc["from"]), sec(sc["from"] + sc["duration"])
    nbeats = round((s1 - s0) / BEAT)
    for b in range(nbeats):
        tb = s0 + b * BEAT
        if tb >= end_beats_s:
            break
        if sc["drop"]:
            add(drums, tb, K, 0.95)
            d = np.ones(int(0.3 * SR))
            d[:] = 1 - 0.65 * np.exp(-np.arange(len(d)) / SR / 0.09)  # sidechain on the rest of the mix
            i = int(tb * SR)
            duck[i:i + len(d)] = np.minimum(duck[i:i + len(d)], d[: max(0, min(len(d), N - i))])
            add(drums, tb + BEAT / 2, HO, 0.22)
            if b % 2 == 1:
                add(drums, tb, CL, 0.55)
            for q in (0.25, 0.75):
                add(drums, tb + q * BEAT, HC, 0.12)
        elif sc["id"] == "panel":
            add(drums, tb + BEAT / 2, HC, 0.15)  # break: only ticks, tension rises towards the platforms
        elif sc["id"] == "intro" and b >= 4:
            add(drums, tb, HC, 0.1)

# bass in sixteenth notes, chords Am - F - C - G (one bar each)
ROOTS = [55.0, 43.65, 65.41, 49.0]
bar = 4 * BEAT
for sc in scenes:
    if sc["id"] == "intro":
        continue
    s0, s1 = sec(sc["from"]), min(sec(sc["from"] + sc["duration"]), end_beats_s)
    t = s0
    while t < s1 - 1e-6:
        root = ROOTS[int(round(t / bar)) % 4]
        n = int(BEAT / 4 * SR)
        tt = np.arange(n) / SR
        oct_ = 2.0 if int(round(t / (BEAT / 4))) % 4 == 3 else 1.0
        note = lowpass(saw(root * oct_, tt), 900 if sc["drop"] else 500, 63) * env_exp(n, 0.06)
        add(bass, t, note, 0.55 if sc["drop"] else 0.35)
        t += BEAT / 4

# pad: long chords over the whole duration, three slightly detuned voices for width
CHORDS = [(220.0, 261.63, 329.63), (174.61, 220.0, 261.63), (261.63, 329.63, 392.0), (196.0, 246.94, 293.66)]
nbars = int(np.ceil(DUR / bar))
for k in range(nbars):
    n = int(bar * SR)
    tt = np.arange(n) / SR
    sig = sum(saw(f * d, tt) for f in CHORDS[k % 4] for d in (0.996, 1.004))
    att = np.minimum(1, tt / 0.4) * np.minimum(1, (bar - tt) / 0.4)
    add(pad, k * bar, lowpass(sig, 1400, 127) * att, 0.07)

# "cyber" arpeggio in eighth notes in the drop scenes (A minor pentatonic)
PENTA = [440.0, 523.25, 587.33, 659.25, 783.99, 880.0]
for sc in scenes:
    if not sc["drop"] or sc["id"] == "tagline":
        continue
    s0, s1 = sec(sc["from"]), min(sec(sc["from"] + sc["duration"]), end_beats_s)
    step = 0
    t = s0
    while t < s1 - 1e-6:
        f = PENTA[(step * 3 + (step // 4)) % len(PENTA)]
        add(lead, t, pluck(f), 0.16)
        step += 1
        t += BEAT / 2

# crescendo: opening noise + rising sine
for r in tl["risers"]:
    a, b = sec(r["from"]), sec(r["to"])
    n = int((b - a) * SR)
    tt = np.arange(n) / SR
    x = tt / (b - a)
    noise = highpass(RNG.standard_normal(n), 1500) * x ** 2 * 0.35
    tone = np.sin(2 * np.pi * np.cumsum(200 + 1800 * x ** 2) / SR) * x ** 3 * 0.18
    add(fx, a, noise + tone)

for sc in scenes:
    if sc["drop"]:
        add(fx, sec(sc["from"]), impact(), 0.75 if sc["id"] in ("tagline", "outro") else 0.45)
for g in tl["glitches"]:
    add(fx, sec(g), glitch())
for ty in tl["typing"]:
    t = sec(ty["from"])
    while t < sec(ty["to"]):
        add(fx, t, click(), 0.6)
        t += RNG.uniform(0.05, 0.11)

# --- mix ----------------------------------------------------------------------------------
music = (bass + pad + lead) * duck
mono = drums + music + fx
fade = np.ones(N)
fade_n = int(1.5 * SR)
fade[-fade_n:] = np.linspace(1, 0, fade_n) ** 2
fade[: int(0.02 * SR)] = np.linspace(0, 1, int(0.02 * SR))

# stereo: pad and arpeggio widened with a slight delay between channels
delay = int(0.012 * SR)
wide = pad + lead
left = mono + 0.25 * np.concatenate([np.zeros(delay), wide[:-delay]])
right = mono + 0.25 * wide
stereo = np.stack([left, right], axis=1) * fade[:, None]
stereo = np.tanh(1.3 * stereo / np.max(np.abs(stereo)))
stereo *= 0.89 / np.max(np.abs(stereo))  # peak at about -1 dBFS

out = ROOT / "public" / "audio" / "spot.wav"
out.parent.mkdir(parents=True, exist_ok=True)
with wave.open(str(out), "wb") as w:
    w.setnchannels(2)
    w.setsampwidth(2)
    w.setframerate(SR)
    w.writeframes((stereo * 32767).astype("<i2").tobytes())
print(f"written {out} ({DUR:.1f} s, {SR} Hz, stereo)")
