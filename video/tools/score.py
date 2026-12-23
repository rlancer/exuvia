"""The overview's music, made here from sines, saws and noise: no samples, no service.

    python tools/score.py       # audio/music.wav, as long as the film

96 bpm in D. Bars are counted from the start of `orbit`, and script.json's pads put
every scene on a beat, so the harmony, the drums and the swells turn with the
picture. When a line is voiced again the scenes move: line the pads up, run this
again, then `python tools/audio.py mix`. Needs numpy and scipy.
"""
import json
import subprocess
from pathlib import Path

import numpy as np
from scipy.signal import butter, fftconvolve, sosfilt

VIDEO = Path(__file__).resolve().parent.parent
SR = 48000
BEAT = 60 / 96
BAR = 4 * BEAT
rng = np.random.default_rng(34533)

script = json.loads((VIDEO / "script.json").read_text())
timings = json.loads((VIDEO / "audio" / "timings.json").read_text())
heard = VIDEO / "audio" / "marks.json"
marks = json.loads(heard.read_text()) if heard.exists() else {}
at, clock = {}, 0.0
for s in script["segments"]:
    at[s["id"]] = clock
    clock += s.get("lead", script["lead"]) + timings[s["id"]]["duration"] + s["pad"]
total = clock
ZERO = at["orbit"]
N = int((total + 1.5) * SR)
dry, wet = np.zeros((N, 2)), np.zeros((N, 2))


def said(scene, phrase):
    s = next(s for s in script["segments"] if s["id"] == scene)
    where = s["text"].index(phrase)
    share = timings[scene]["duration"] * where / len(s["text"])
    return at[scene] + s.get("lead", script["lead"]) + marks.get(scene, {}).get(str(where), share)


def hz(note):
    """'F#4' or a MIDI number to hertz."""
    if isinstance(note, str):
        names = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
        note = 12 * (int(note[-1]) + 1) + names[note[0]] + (note[1] == "#")
    return 440 * 2 ** ((note - 69) / 12)


def lay(sound, t, gain=1.0, pan=0.0, send=0.3):
    i = int(t * SR)
    if i >= N or i < 0:
        return
    if sound.ndim == 1:
        sound = np.stack([sound * np.cos((pan + 1) * np.pi / 4), sound * np.sin((pan + 1) * np.pi / 4)], axis=1) * 1.2
    sound = sound[: N - i] * gain
    dry[i : i + len(sound)] += sound * (1 - send * 0.5)
    wet[i : i + len(sound)] += sound * send


def band(x, kind, f):
    return sosfilt(butter(2, f, kind, fs=SR, output="sos"), x, axis=0)


def time(d):
    return np.arange(int(d * SR)) / SR


def pad(notes, d, bright=1400, attack=0.7, release=1.2):
    t = time(d + release)
    out = np.zeros((len(t), 2))
    for note in notes:
        for k, cents in enumerate((-9, -4, 3, 8)):
            f = hz(note) * 2 ** (cents / 1200)
            phase = rng.random() + f * t + 0.0016 * np.sin(2 * np.pi * (0.13 + 0.05 * k) * t) * f / 10
            saw = 2 * (phase % 1) - 1
            out[:, k % 2] += saw
            out[:, 1 - k % 2] += saw * 0.35
    out = band(band(out, "low", bright), "high", 190)
    env = np.minimum(1, t / attack) * np.where(t > d, np.exp(-(t - d) * 4 / release), 1)
    return out * env[:, None] / (len(notes) * 3)


def pluck(note, d=1.1, bright=1.0):
    t = time(d)
    f = hz(note)
    x = sum(np.sin(2 * np.pi * f * h * t) * a * np.exp(-t * (3.2 + 2.6 * h)) for h, a in ((1, 1), (2, 0.45 * bright), (3, 0.22 * bright), (4, 0.12 * bright), (6, 0.05 * bright)))
    return x * np.minimum(1, t / 0.004)


def bell(note, d=3.2):
    t = time(d)
    f = hz(note)
    x = np.sin(2 * np.pi * f * t + 1.6 * np.exp(-t * 5) * np.sin(2 * np.pi * f * 3.5 * t)) * np.exp(-t * 1.7)
    return x * np.minimum(1, t / 0.003)


def bass(note, d):
    t = time(d + 0.08)
    f = hz(note)
    x = np.sin(2 * np.pi * f * t) + 0.35 * np.sin(4 * np.pi * f * t) + 0.12 * np.sin(6 * np.pi * f * t)
    return np.tanh(x * 1.2) * np.minimum(1, t / 0.012) * np.where(t > d, np.exp(-(t - d) * 60), 1) * (0.55 + 0.45 * np.exp(-t * 3))


def kick():
    t = time(0.42)
    return np.sin(2 * np.pi * (46 * t + 9.5 * (1 - np.exp(-t * 26)) / 2.6)) * np.exp(-t * 9) + 0.12 * rng.normal(size=len(t)) * np.exp(-t * 320)


def hat(open_=False):
    t = time(0.3 if open_ else 0.08)
    return band(rng.normal(size=len(t)), "high", 8200) * np.exp(-t * (14 if open_ else 70))


def clap():
    t = time(0.3)
    x = band(rng.normal(size=len(t)), "band", (1100, 5200))
    return x * (np.exp(-t * 26) + 0.5 * np.exp(-((t - 0.012) ** 2) * 3e5))


def boom(f=41):
    t = time(2.8)
    x = np.sin(2 * np.pi * (f * t + 6 * (1 - np.exp(-t * 9)))) * np.exp(-t * 1.7)
    return x + 0.25 * band(rng.normal(size=len(t)), "low", 260) * np.exp(-t * 4)


def swell(d, up=True, low=300, high=6500):
    """Air rushing past as the dots fly, from one side to the other."""
    n = int(d * SR)
    x = rng.normal(size=n)
    k = np.linspace(0, 1, n)
    shape = k**2.6 * (1 - np.clip((k - 0.96) / 0.04, 0, 1)) if up else np.sin(np.pi * k**0.55) ** 2
    out = np.zeros(n)
    steps = 14
    for j in range(steps):  # the filter opens in steps that overlap
        centre = low * (high / low) ** (j / (steps - 1) if up else np.sin(np.pi * j / (steps - 1)))
        window = np.clip(1 - np.abs(k * (steps - 1) - j), 0, 1)
        out += band(x, "band", (centre * 0.7, min(centre * 1.5, 20000))) * window
    pan = np.linspace(-0.7, 0.7, n)
    out *= shape
    return np.stack([out * np.cos((pan + 1) * np.pi / 4), out * np.sin((pan + 1) * np.pi / 4)], axis=1)


# ---- harmony: a chord to a bar, from the start of `orbit` ------------------------------
CHORDS = {
    "Bm": ("B1", ["B3", "D4", "F#4", "A4"]),
    "G": ("G1", ["G3", "B3", "D4", "F#4"]),
    "D": ("D2", ["A3", "D4", "F#4", "A4"]),
    "A": ("A1", ["A3", "C#4", "E4", "B4"]),
    "Em": ("E2", ["G3", "B3", "E4", "F#4"]),
    "Asus": ("A1", ["A3", "D4", "E4", "B4"]),
}
SCALE = {"Bm": ["B4", "D5", "F#5", "A5"], "G": ["G4", "B4", "D5", "F#5"], "D": ["A4", "D5", "F#5", "A5"], "A": ["A4", "C#5", "E5", "B5"], "Em": ["G4", "B4", "E5", "F#5"], "Asus": ["A4", "D5", "E5", "B5"]}
LOOP = ["Bm", "G", "D", "A"]
bars = round((at["end"] - ZERO) / BAR)
order = list(at)


def scene(t):
    return max((s for s in order if at[s] <= t + 0.01), key=lambda s: at[s])


def chord(bar):
    s = scene(ZERO + bar * BAR)
    if s == "ask":
        return ["Em", "Asus"][bar % 2]
    if bar == bars - 1:
        return "Asus"  # leans on the chord the end answers
    return LOOP[bar % 4]


# How much of each part a scene has: pad, arpeggio, bass, kick, hats, clap, melody.
PARTS = {
    "orbit": (0.8, 0.35, 0.35, 0, 0, 0, 0),
    "app": (0.7, 0.6, 0.6, 0.55, 0.35, 0, 0),
    "ask": (0.9, 0, 0.3, 0, 0, 0, 0),
    "graph": (0.6, 0.85, 0.7, 0.6, 0.5, 0, 0),
    "code": (0.6, 0.7, 0.7, 0.6, 0.6, 0.35, 0),
    "agent": (0.6, 0.9, 0.85, 0.8, 0.75, 0.6, 0),
    "molt": (1.0, 0.25, 0.55, 0, 0, 0, 0),
    "climate": (0.85, 1.0, 1.0, 1.0, 0.9, 0.8, 0.8),
    "soccer": (0.85, 1.0, 1.0, 1.0, 1.0, 0.8, 0.9),
    "taxi": (0.85, 1.0, 1.0, 1.0, 1.0, 0.8, 0.9),
    "ship": (0.8, 0.7, 0.8, 0.65, 0.5, 0.4, 0),
    "number": (0, 0, 0, 0, 0, 0, 0),
}

# The opening: one low note, and air.
lay(pad(["D2", "A2"], ZERO - 0.4, 420, attack=2.4), 0, 0.75, send=0.5)
lay(pad(["D4", "A4", "E5"], ZERO - 2.2, 1500, attack=2.0), 1.6, 0.3, send=0.8)
lay(bell("A5"), 0.35, 0.16, send=0.9)

for bar in range(bars):
    t0 = ZERO + bar * BAR
    name = chord(bar)
    root, notes = CHORDS[name]
    s0 = scene(t0)
    late = s0 in ("climate", "soccer", "taxi")
    lay(pad(notes, BAR, 2600 if late else 1500), t0, 0.85 * PARTS[s0][0], send=0.45)
    for q in range(16):
        t = t0 + q * BEAT / 4
        if t > at["end"] - 0.02:
            break
        p_pad, p_arp, p_bass, p_kick, p_hat, p_clap, p_lead = PARTS[scene(t)]
        if p_arp and (q % 2 == 0 or p_arp > 0.8):
            run = SCALE[name]
            step = [0, 2, 1, 3, 2, 1, 3, 2][(q // (1 if p_arp > 0.8 else 2)) % 8]
            accent = 1.0 if q % 4 == 0 else 0.62
            lay(pluck(run[step], bright=0.6 + p_arp * 0.6), t, 0.18 * p_arp * accent, pan=0.55 * np.sin(q * 1.9 + bar), send=0.5)
        if p_bass and q in ((0, 6, 10) if p_kick else (0,)):
            length = BEAT * (1.4 if q == 0 else 0.9) if p_kick else BAR * 0.95
            lay(bass(root, length), t, 0.2 * p_bass * (1 if q == 0 else 0.75), send=0.04)
        if p_kick and q % 4 == 0:
            lay(kick(), t, 0.5 * p_kick, send=0.03)
        if p_hat and q % 2 == 0:
            lay(hat(q % 8 == 6), t, 0.2 * p_hat * (1.0 if q % 4 == 2 else 0.55), pan=0.25, send=0.12)
        if p_clap and q in (4, 12):
            lay(clap(), t, 0.34 * p_clap, send=0.35)

# The melody, once the apps come: climbing a little further each time round.
TUNE = [("F#5", 0, 1.5), ("A5", 1.5, 1), ("B5", 2.5, 1.5), ("D6", 4, 2), ("B5", 6, 1), ("A5", 7, 1), ("F#5", 8, 1.5), ("A5", 9.5, 1), ("D6", 10.5, 1.5), ("E6", 12, 2.5), ("C#6", 14.5, 1.5)]
for lap in range(3):
    for note, beat, _ in TUNE:
        t = at["climate"] + (lap * 16 + beat) * BEAT
        if t < at["ship"] - 0.05:
            lay(bell(note, 2.2), t, 0.24, pan=-0.2, send=0.6)
            lay(pluck(note, 1.4), t, 0.2, pan=0.2, send=0.6)

# Air under every change, and a low hit where a new thing lands.
for t in (at["orbit"], said("ask", "Where did") - 0.35, at["graph"], said("code", "You can read"), at["agent"], said("agent", "Use the one") - 0.7, at["molt"], at["climate"], at["soccer"], at["taxi"], at["ship"], said("ship", "Or run a hub") - 0.45, at["end"]):
    lay(swell(2.0, up=False), t - 0.25, 0.13, send=0.45)
lay(swell(2.3, up=False, low=500, high=9000), 1.0, 0.15, send=0.5)
for s, f, g in (("orbit", 41, 0.6), ("graph", 46, 0.35), ("climate", 37, 0.75), ("soccer", 41, 0.4), ("taxi", 41, 0.4), ("end", 37, 0.6)):
    lay(boom(f), at[s] + 0.02, g, send=0.25)
lay(swell(BAR, up=True), at["climate"] - BAR, 0.24, send=0.3)
lay(swell(BAR, up=True), at["orbit"] - BAR, 0.12, send=0.3)

# Each molt: a crack, and a note a step higher.
for k, (scene_, phrase, shift) in enumerate((("molt", "run it again", 0), ("molt", "by hand", 0.35), ("molt", "Each run leaves", 0), ("molt", "the exact code", -0.2))):
    t = said(scene_, phrase) + shift
    n = time(0.09)
    lay(band(rng.normal(size=len(n)), "band", (1800, 7000)) * np.exp(-n * 70), t, 0.3, send=0.6)
    lay(bell(["D5", "F#5", "A5", "D6"][k]), t + 0.03, 0.22, pan=-0.6 + 0.4 * k, send=0.7)

# The end: home, and one last note for the one dot.
t = at["end"]
lay(pad(["D3", "A3", "D4", "F#4", "A4", "E5"], total - 2.4 - t, 2200, attack=0.25, release=2.2), t, 0.95, send=0.55)
lay(bass("D2", 3.6), t, 0.36, send=0.05)
for k, note in enumerate(["D5", "A5", "F#5", "D6", "A5", "E6", "D6", "F#6"]):
    lay(pluck(note, 1.6), t + k * BEAT, 0.24 * (1 - k * 0.06), pan=0.5 * (-1) ** k, send=0.7)
lay(bell("A5", 3.0), total - 0.75, 0.2, send=0.9)

# A room: noise that dies away, darker as it goes.
t = time(3.4)
room = rng.normal(size=(len(t), 2)) * np.exp(-t * 2.1)[:, None]
room = band(band(room, "low", 5200), "high", 220)
room[: int(0.018 * SR)] = 0
room /= np.sqrt((room**2).sum(axis=0))
music = dry + np.stack([fftconvolve(wet[:, c], room[:, c])[:N] for c in (0, 1)], axis=1) * 0.75
music = band(music, "high", 34)

# Where nobody speaks for a while, the music comes forward.
quiet = np.ones(N)
clock = 0.0
for s in script["segments"]:
    lead = s.get("lead", script["lead"])
    quiet[int((clock + lead - 0.35) * SR) : int((clock + lead + timings[s["id"]]["duration"] + 0.25) * SR)] = 0
    clock += lead + timings[s["id"]]["duration"] + s["pad"]
slow = np.exp(-((np.arange(-SR, SR + 1) / (0.28 * SR)) ** 2))
music *= (1 + 0.9 * fftconvolve(quiet, slow / slow.sum(), mode="same"))[:, None]
music = np.tanh(music / np.abs(music).max() * 1.5) * 0.8

target = VIDEO / "audio" / "music.wav"
subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "f32le", "-ar", str(SR), "-ac", "2", "-i", "-", "-c:a", "pcm_s24le", str(target)], input=music.astype("<f4").tobytes(), check=True)
print(f"{target.name}: {len(music) / SR:.2f} s, {bars} bars")
