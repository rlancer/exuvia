"""The Sloppies' sound: a score written here, note by note, the theatre's noises, and the mix.

    python tools/audio.py --script help/the-sloppies/script.json     # the voices (ElevenLabs), first
    python help/the-sloppies/sound.py                                # the score, the noises, the mix, the captions

No music is bought or borrowed. Every tune is composed below, but for Auld Lang Syne, which is traditional. FluidSynth
plays them on the FluidR3 soundfont (MIT): `apt install fluidsynth fluid-soundfont-gm`, `pip install mido numpy scipy`.
Applause, crickets and fireworks are made from noise. Writes audio/mix.wav, audio/levels.json (how loud each
voice is, 30 times a second: the hosts' mouths) and out/help/the-sloppies.srt.
"""
import json
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import mido
import numpy as np
from scipy.signal import butter, lfilter

HOME = Path(__file__).resolve().parent
AUDIO = HOME / "audio"
OUT = HOME.parent.parent / "out" / "help"
FONT = "/usr/share/sounds/sf2/FluidR3_GM.sf2"
SR = 48000
script = json.loads((HOME / "script.json").read_text(encoding="utf-8"))
timings = json.loads((AUDIO / "timings.json").read_text(encoding="utf-8"))  # film.ts goes by these too: a decoded mp3 is a little shorter
marks = json.loads((AUDIO / "marks.json").read_text(encoding="utf-8"))
rng = np.random.default_rng(2026)

PIANO, MUSICBOX, GLOCK, MARIMBA, XYLO, BELLS = 0, 10, 9, 12, 13, 14
BASS, STRINGS, PIZZ, HARP, TIMPANI, CHOIR = 32, 48, 45, 46, 47, 52
TRUMPET, TROMBONE, HORN, BRASS, TENOR, CLARINET, FLUTE, BASSOON, SQUARE, SAW = 56, 57, 60, 61, 66, 71, 73, 70, 80, 81


def read(path):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-f", "f32le", "-ac", "2", "-ar", str(SR), "-"], capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.float32).reshape(-1, 2).astype(np.float64)


# Where every line is, as film.ts lays them out.
lines, begin, total = {}, {}, 0.0
for s in script["segments"]:
    voice = read(AUDIO / f"voice-{s['id']}.mp3")
    begin[s["id"]] = total
    lead = s.get("lead", script["lead"])
    lines[s["id"]] = {"at": total + lead, "voice": voice, "end": total + lead + timings[s["id"]]["duration"], "who": s["who"], "s": s}
    total += lead + timings[s["id"]]["duration"] + s["pad"]
stop = {**{a: begin[b] for a, b in zip(list(begin), list(begin)[1:], strict=False)}, list(begin)[-1]: total}


def word(name, phrase):
    s = lines[name]["s"]
    text = s.get("say", s["text"])
    i = text.index(phrase)
    return lines[name]["at"] + marks[name][str(i)]


class Cue:
    """A piece of music: notes in seconds from its start, at its own level."""

    def __init__(self, name, at, end, level=0.0, fade=1.2, rise=0.02):
        self.name, self.at, self.end, self.level, self.fade, self.rise, self.notes = name, at, end, level, fade, rise, []

    def note(self, t, pitch, long, loud=80, voice=PIANO, pan=64):
        if 0 <= t < self.end - self.at:
            self.notes.append((t, pitch, max(0.04, long), int(max(1, min(127, loud))), voice, pan))

    def chord(self, t, pitches, long, loud=80, voice=PIANO, pan=64):
        for p in pitches:
            self.note(t, p, long, loud + rng.integers(-4, 5), voice, pan)

    def render(self):
        voices = sorted({(n[4], n[5]) for n in self.notes if n[4] != "drums"})
        channels = {v: c for v, c in zip(voices, [c for c in range(16) if c != 9], strict=False)}
        assert len(voices) <= 15, self.name
        events = []
        for (program, pan), c in channels.items():
            events += [(0, 0, mido.Message("program_change", channel=c, program=program)), (0, 0, mido.Message("control_change", channel=c, control=10, value=pan))]
        for t, p, long, loud, v, pan in self.notes:
            c = 9 if v == "drums" else channels[v, pan]
            events += [(t, 2, mido.Message("note_on", channel=c, note=int(p), velocity=loud)), (t + long, 1, mido.Message("note_off", channel=c, note=int(p)))]
        events.sort(key=lambda e: (e[0], e[1]))
        midi = mido.MidiFile(ticks_per_beat=1000)
        track = mido.MidiTrack([mido.MetaMessage("set_tempo", tempo=1_000_000)])
        now = 0
        for t, _, message in events:
            tick = round(t * 1000)
            track.append(message.copy(time=tick - now))
            now = tick
        midi.tracks.append(track)
        path = AUDIO / f"score-{self.name}.mid"
        midi.save(path)
        wav = path.with_suffix(".wav")
        subprocess.run(["fluidsynth", "-ni", "-g", "0.5", "-r", str(SR), "-F", str(wav), FONT, str(path)], check=True, capture_output=True)
        sound = read(wav)[: round((self.end - self.at + 2.5) * SR)]
        wav.unlink()
        path.unlink()
        t = np.arange(len(sound)) / SR
        shape = np.clip((self.end - self.at + self.fade * 0.5 - t) / self.fade, 0, 1) * np.clip(t / self.rise, 0, 1)
        return sound * shape[:, None] * 10 ** (self.level / 20)


def triad(root, kind=""):
    return [root + i for i in {"": (0, 4, 7), "6": (0, 4, 7, 9), "7": (0, 4, 7, 10), "m": (0, 3, 7), "m7": (0, 3, 7, 10), "maj7": (0, 4, 7, 11), "dim": (0, 3, 6, 9)}[kind]]


C, D, E, F, G, A, B = 48, 50, 52, 53, 55, 57, 59
# The show's own tune, in eighths of a swung bar: (step, pitch, steps held).
TUNE = [(0, 67, 1), (1, 69, 1), (2, 72, 3), (6, 69, 1), (7, 72, 1), (8, 76, 3), (12, 74, 1), (13, 72, 2), (16, 69, 1), (17, 72, 1), (18, 74, 3), (22, 72, 1), (23, 69, 1), (24, 67, 6),
        (32, 67, 1), (33, 69, 1), (34, 72, 3), (38, 69, 1), (39, 72, 1), (40, 77, 3), (44, 76, 1), (45, 74, 2), (48, 74, 1), (49, 76, 1), (50, 79, 3), (54, 76, 1), (55, 74, 1), (56, 72, 6)]
CHANGES = [(C, "6"), (A, "m7"), (D, "m7"), (G, "7"), (C, "6"), (F, "6"), (G, "7"), (C, "6")]


def swing(cue, start, bars, bpm=132, tune=True, drive=1.0, first=0):
    """The house band: walking bass, brushes, piano, and the tune on a muted section."""
    beat = 60 / bpm
    at = lambda bar, step: start + (bar * 4 + step // 2 + (0.64 if step % 2 else 0)) * beat  # noqa: E731
    for bar in range(bars):
        root, kind = CHANGES[(bar + first) % 8]
        tones, after = triad(root, kind), CHANGES[(bar + first + 1) % 8][0]
        for i, p in enumerate([root - 12, tones[1] - 12, tones[2] - 12, after - 12 + (1 if after < root else -1)]):
            cue.note(at(bar, i * 2), p, beat * 0.9, 84 * drive, BASS)
        for step in (0, 2, 3, 4, 6, 7):
            cue.note(at(bar, step), 51, 0.2, (58 if step % 4 else 46) * drive, "drums")
        for step in (2, 6):
            cue.note(at(bar, step), 44, 0.1, 62 * drive, "drums")
        for step in (3, 6) if bar % 2 else (1, 5):
            cue.chord(at(bar, step), [p + 12 for p in tones[1:]], beat * 0.4, 58 * drive, PIANO, 44)
    if tune:
        for step, p, long in TUNE:
            bar = step // 8 - first
            if 0 <= bar < bars:
                cue.note(at(bar, step % 8), p, long * beat * 0.46, 82 * drive, TENOR, 84)
                cue.note(at(bar, step % 8), p + 12, long * beat * 0.4, 48 * drive, XYLO, 84)


def hit(cue, t, root=C, long=0.5, loud=112):
    """The whole band at once."""
    cue.chord(t, [root + 12, root + 16, root + 19, root + 24], long, loud, BRASS)
    cue.chord(t, [root + 24, root + 28, root + 31], long, loud - 6, TRUMPET, 80)
    cue.chord(t, [root, root + 7], long, loud - 8, TROMBONE, 48)
    cue.note(t, root - 12, long, loud, TIMPANI)
    cue.note(t, 49, 1.5, loud - 8, "drums")
    cue.note(t, 36, 0.3, loud, "drums")


def fanfare(cue, t, quick=0.13, root=C):
    """Ta-ta-ta-TAAA."""
    for i in range(3):
        cue.chord(t + i * quick, [root + 19, root + 24], quick * 0.8, 104, TRUMPET, 76)
        cue.chord(t + i * quick, [root + 12, root + 16], quick * 0.8, 96, BRASS, 52)
    hit(cue, t + 3 * quick, root, 1.5)
    for i, p in enumerate((0, 4, 7, 12, 16, 19, 24)):
        cue.note(t + 3 * quick + i * 0.045, root + 24 + p, 0.6, 84, GLOCK, 90)


def roll(cue, start, end, loud=88, drum=38):
    n = max(2, int((end - start) * 17))
    for i in range(n):
        cue.note(start + (end - start) * i / n, drum, 0.05, 26 + (loud - 26) * (i / n) ** 1.4 + rng.integers(-5, 6), "drums")


cues = []


def cue(name, at, end, **more):
    cues.append(Cue(name, at, end, **more))
    return cues[-1]


def reveal(name, line, winner, end):
    """A drum roll up to the winner's name, then the band."""
    c = cue(name, begin[line], end, level=0, fade=1.6)
    c.at -= 0.15
    named = word(line, winner) - c.at
    roll(c, 0.1, named - 0.05)
    fanfare(c, lines[line]["end"] - c.at - 0.05)
    return c


# 1. Curtain up.
c = cue("open", 0, begin["born"], fade=1.0)
roll(c, 0.1, 1.5, 70, 38)
for i in range(22):
    c.note(0.1 + i * 0.065, 36, 0.1, 30 + i * 3, TIMPANI)
hit(c, 1.6, C, 0.35)
hit(c, 2.0, F, 0.3)
hit(c, 2.3, G, 0.3)
hit(c, 2.65, C + 12, 1.3)
tie = begin["tie"]
swing(c, 4.0, int((tie - 4.0) / (240 / 132)) + 1, tune=True, drive=0.9)
c.notes = [n for n in c.notes if n[0] < tie - 0.05]
for i, p in enumerate((60, 57, 53, 50)):  # the band falls down the stairs when the pig speaks
    c.note(tie + 0.05 + i * 0.16, p, 0.2, 74, BASSOON)
hit(c, begin["tonight"] + 0.02, G, 0.2, 98)
swing(c, begin["tonight"] + 0.45, 3, drive=0.85, tune=True)
c.notes = [n for n in c.notes if not (begin["shipped"] - 0.05 < n[0])]
for i, p in enumerate((48, 55, 60, 64, 67)):
    c.note(word("shipped", "So we") + i * 0.32, p + 12, 2.2, 62, HARP)
fanfare(c, lines["shipped"]["end"] - 0.35, 0.1)

# 2. The nature film: marimba, pizzicato, a bassoon walking behind them.
c = cue("nature", begin["born"], begin["rules"], level=1)
beat, bar = 60 / 104, 0
while bar * 4 * beat < c.end - c.at:
    root, kind = [(A, "m7"), (F, "maj7"), (C, "maj7"), (G, "")][bar % 4]
    tones = triad(root, kind)
    for i, k in enumerate((0, 2, 1, 2, 0, 2, 1, 2)):
        c.note((bar * 4 + i / 2) * beat, tones[k] + 12, 0.25, 66 if i % 4 else 78, MARIMBA, 40 + i * 6)
    c.note(bar * 4 * beat, root - 12, 0.5, 76, PIZZ)
    c.note((bar * 4 + 2) * beat, root - 5, 0.5, 66, PIZZ)
    if bar % 4 in (1, 3):
        for i, p in enumerate((76, 74, 72, 69) if bar % 4 == 1 else (71, 74, 79)):
            c.note((bar * 4 + 1 + i * 0.75) * beat, p, 0.5, 62, FLUTE, 90)
    bar += 1

# 3. The awards: the band under the nominees, a roll, a fanfare.
AWARDS = [("rules", "field", "birdsong", "Birdsong", "body", 0), ("body", "hardware", "echomuse", "Echo Muse", "sleep", 2), ("could", "nobody", "tabernetes", "Taber", "midnight", 4), ("worlds", "worlds", "beamng", "Beam", "games", 0)]
for i, (first, _, line, winner, end, phase) in enumerate(AWARDS):
    c = cue(f"band{i}", begin[first], begin[line] - 0.1, level=-1.5, fade=0.5)
    bpm = (126, 138, 144, 120)[i]
    swing(c, 0.05, int((c.end - c.at) / (240 / bpm)) + 1, bpm, True, 0.8, phase)
    c = reveal(f"win{i}", line, winner, begin[end] if line != "echomuse" else begin["drawer"])
c = cue("worldwide", begin["fullsize"], begin["games"], level=0, fade=1.8, rise=0.8)
for i, (root, kind) in enumerate([(C, ""), (G, ""), (A, "m"), (F, "maj7")] * 3):
    c.chord(i * 2.1, [p + 12 for p in triad(root, kind)], 2.3, 66, STRINGS)
    c.note(i * 2.1, root - 12, 2.2, 66, STRINGS)
    c.note(i * 2.1 + 0.05, [76, 74, 72, 77][i % 4], 1.9, 70, HORN, 50)
c = cue("easy", begin["plate"], begin["body"], level=-1, fade=1.5, rise=0.8)
for i in range(18):
    root, kind = [(F, "maj7"), (D, "m7"), (G, "7"), (C, "maj7")][i % 4]
    for k, p in enumerate(triad(root, kind)):
        c.note(i * 1.5 + k * 0.19, p + 12, 1.2, 60, HARP, 40 + k * 14)
    c.note(i * 1.5 + 0.75, (84, 86, 83, 88)[i % 4], 0.12, 52, FLUTE, 96)
    c.note(i * 1.5 + 0.95, (88, 81, 86, 91)[i % 4], 0.1, 48, FLUTE, 96)
c.notes = [n for n in c.notes if n[0] < begin["absent"] - c.at]
c = cue("drawer", begin["drawer"], begin["sleep"], level=-1, rise=0.5)
for i in range(16):
    c.note(i * 0.9, [45, 52, 50, 53][i % 4], 0.5, 64, PIZZ)
    c.note(i * 0.9 + 0.45, [60, 59, 57, 64][i % 4], 0.3, 54, CLARINET, 86)
for i, p in enumerate((60, 64, 67, 72, 76)):
    c.note(word("drawer", "wakes") - c.at + i * 0.09, p + 12, 0.9, 74, GLOCK)

# 4. It does not appear to sleep; then the stampede.
c = cue("pace", begin["sleep"], begin["stampede"], level=0, fade=0.4)
t, step = 0.0, 0
while t < c.end - c.at:
    c.note(t, 76 if step % 2 else 77, 0.05, 74, "drums")
    c.note(t, [45, 57, 52, 57, 48, 57, 52, 60][step % 8], 0.12, 58 + step // 3, PIZZ)
    t += 0.42 - 0.27 * min(1, t / (c.end - c.at))
    step += 1
c = cue("stampede", begin["stampede"], begin["someone"] - 0.6, level=1, fade=0.9)
beat = 60 / 168
for i in range(int((c.end - c.at) / beat)):
    root = [A, A, F, G][i // 4 % 4]
    for k, off in enumerate((0, 0.5, 0.75)):
        c.note((i + off) * beat, root - 12 + (7 if k == 1 else 0), 0.1, 88, PIZZ)
        c.note((i + off) * beat, 37 if k else 36, 0.05, 84 - k * 14, "drums")
    c.chord((i + 0.5) * beat, [p + 12 for p in triad(root, "m" if root == A else "")], 0.1, 70, STRINGS)
    if i % 16 in (0, 1, 2, 4, 5, 6, 8, 9, 10, 12, 14):
        c.note(i * beat, {0: 81, 1: 81, 2: 84, 4: 81, 5: 79, 6: 76, 8: 77, 9: 81, 10: 84, 12: 86, 14: 83}[i % 16], beat * 0.8, 92, TRUMPET, 78)

# 5. Made for Someone. Nothing, and then a piano.
c = cue("someone", begin["transcriber"] + 0.2, begin["condensation"] - 0.2, level=1, fade=2.2, rise=0.4)
for i, (root, kind, high) in enumerate([(C, "maj7", 76), (A, "m7", 72), (F, "maj7", 69), (G, "", 71), (C, "maj7", 79), (A, "m7", 76), (F, "maj7", 72), (C, "", 72)]):
    t = 0.6 + i * 2.75
    c.note(t, root - 12, 2.8, 50, PIANO)
    for k, p in enumerate(triad(root, kind)[1:]):
        c.note(t + 0.35 + k * 0.34, p + 12, 2.2, 42, PIANO)
    c.note(t + 0.02, high, 2.6, 60, PIANO)
    c.note(t + 1.72, high - 2 if i % 2 else high + 3, 0.9, 50, PIANO)

# 6. The games cupboard, on the wrong machine.
c = cue("games", begin["games"], begin["door"] - 0.3, level=-7, fade=0.5)
beat = 60 / 150
for i in range(int((c.end - c.at) / (beat / 2))):
    root, kind = [(C, ""), (A, "m"), (F, ""), (G, "")][i // 16 % 4]
    c.note(i * beat / 2, triad(root, kind)[i % 3] + 24, 0.09, 66, SQUARE, 50)
    if i % 2 == 0:
        c.note(i * beat / 2, root - 12, 0.14, 78, SAW, 64)
        c.note(i * beat / 2, 42 if i % 4 else 36, 0.05, 72, "drums")
    if i % 16 in (0, 3, 6, 8, 11, 14):
        c.note(i * beat / 2, [79, 0, 0, 76, 0, 0, 84, 0, 81, 0, 0, 79, 0, 0, 76, 0][i % 16] + (0 if i // 16 % 2 else -3 * (i // 16 % 4 == 2)), 0.2, 82, SQUARE, 84)

# 7. The gentleman at the door.
c = cue("door", begin["door"], begin["could"] - 0.1, level=1, fade=1.0)
for i in range(int((c.end - c.at) / 0.46)):
    c.note(i * 0.46, [40, 0, 43, 0, 46, 0, 45, 43][i % 8] or 40, 0.2, 80 if i % 2 == 0 else 34, PIZZ)
    if i % 8 in (5, 6, 7):
        c.note(i * 0.46, [0, 0, 0, 0, 0, 70, 69, 64][i % 8], 0.34, 58, CLARINET, 88)
c.chord(word("door", "do not install") - c.at - 0.25, [40, 46, 52, 58], 1.2, 88, TROMBONE)
for name in ("cluster",):
    c = cue(name, begin[name], begin["midnight"], level=-1, fade=0.8, rise=0.5)
    for i in range(int((c.end - c.at) / 0.24)):
        c.note(i * 0.24, triad([C, F, A, G][i // 8 % 4], ["", "", "m", ""][i // 8 % 4])[i % 3] + 24, 0.12, 58, MARIMBA, 34 + (i % 4) * 20)
        if i % 8 == 0:
            c.note(i * 0.24, [C, F, A, G][i // 8 % 4] - 12, 0.5, 74, BASS)

# 8. The countdown.
c = cue("count", begin["midnight"], begin["newyear"] + 0.15, level=1, fade=0.1)
ticks = [word("ten", w) for w in ("Ten", "Nine", "Eight", "Seven", "Six", "Five", "Four")] + [word("three", w) for w in ("Three", "Two", "One")]
roll(c, ticks[0] - c.at, c.end - c.at - 0.1, 104)
for i in range(8):
    c.chord(i * 0.55, [57 + i, 60 + i, 64 + i], 0.3, 62 + i * 3, STRINGS)
for i, t in enumerate(ticks):
    c.note(t - c.at, 36, 0.4, 90 + i * 3, TIMPANI)
    c.chord(t - c.at, [48 + i, 55 + i, 60 + i], 0.4, 70 + i * 5, BRASS)
    c.note(t - c.at, 84, 0.4, 96, BELLS)
AULD = [(60, 1), (65, 1.5), (65, 0.5), (65, 1), (69, 1), (67, 1.5), (65, 0.5), (67, 1), (69, 1), (65, 1.5), (65, 0.5), (69, 1), (72, 1), (74, 3), (74, 1),
        (72, 1.5), (69, 0.5), (69, 1), (65, 1), (67, 1.5), (65, 0.5), (67, 1), (69, 1), (65, 1.5), (62, 0.5), (62, 1), (60, 1), (65, 3)]
HARMONY = [(F, ""), (C, "7"), (F, ""), (B - 1, ""), (F, ""), (C, "7"), (D, "m"), (F, "")]
c = cue("newyear", begin["newyear"], begin["diamond"] + 0.3, level=2, fade=0.7)
hit(c, 0.1, F, 1.0, 122)
for i, (root, _) in enumerate([(F, ""), (C, ""), (F, "")]):
    c.chord(0.1 + i * 1.2, [root + 12, root + 16, root + 19], 1.1, 100, BRASS)
t = 0.1
for p, n in AULD[1:9]:
    c.chord(t, [p, p + 12], n * 0.36, 112, TRUMPET, 76)
    c.note(t, p + 24, n * 0.4, 90, BELLS)
    t += n * 0.38
c = cue("diamond", begin["diamond"] + 0.35, begin["skylight"], level=2, fade=1.4)
named = word("diamond", "Skylight") - c.at
roll(c, 0, named - 0.05, 100)
fanfare(c, lines["diamond"]["end"] - c.at - 0.1, 0.12, F)
hit(c, lines["diamond"]["end"] - c.at + 1.5, F + 5, 0.4)
hit(c, lines["diamond"]["end"] - c.at + 1.9, F, 1.2)
# The same old song, on a music box, with the roof off.
c = cue("sky", begin["skylight"], begin["goodnight"] + 1.0, level=3, fade=2.5, rise=0.6)
pace = (c.end - c.at - 1.0) / 32.5
t = 0.4
for p, n in AULD:
    c.note(t, p + 12, n * pace * 1.1, 70, MUSICBOX, 74)
    c.note(t, p, n * pace, 44, STRINGS, 60)
    t += n * pace
for i, (root, kind) in enumerate(HARMONY):
    start = 0.4 + pace * (1 + i * 4)
    c.chord(start, [p + 12 for p in triad(root, kind)], pace * 4.1, 42, STRINGS, 50)
    c.note(start, root - 12, pace * 4, 52, STRINGS, 64)
    for k, p in enumerate(triad(root, kind)[:3]):
        c.note(start + k * pace, p + 24, pace, 40, HARP, 96)
# 9. It sleeps. The terminal does not.
c = cue("end", begin["goodnight"] + 0.6, total, level=0, fade=3.0, rise=0.8)
for i in range(7):
    root, kind = [(C, "maj7"), (F, "maj7")][i % 2]
    for k, p in enumerate(triad(root, kind)):
        c.note(i * 1.9 + k * 0.4, p + 12, 1.8, 48, PIANO)
last = lines["onemore"]["end"] + 0.6 - c.at
swing(c, last, 2, 120, True, 0.75, 6)
hit(c, last + 8 * 0.5, C + 12, 0.25, 96)
c.note(last + 9 * 0.5, 96, 0.8, 80, GLOCK)


# The theatre's own noises.
def band(x, low, high):
    b, a = butter(2, [low / (SR / 2), high / (SR / 2)], "band")
    return lfilter(b, a, x, axis=0)


def applause(long, people=70, swell=0.25):
    """Hands: each one a short burst of noise, at its own pace."""
    out = np.zeros((round((long + 0.3) * SR), 2))
    clap = [band(rng.normal(size=2200), f, f * 2.3) * np.exp(-np.arange(2200) / 330) for f in rng.uniform(750, 1500, 24)]
    for _ in range(people):
        side, loud, every = rng.uniform(0.1, 0.9), rng.uniform(0.3, 1), rng.uniform(0.17, 0.27)
        t = rng.uniform(0, swell + 0.2)
        while t < long:
            i, one = round(t * SR), clap[rng.integers(24)]
            env = min(1, t / swell) * min(1, (long - t) / (long * 0.5))
            out[i : i + 2200] += (one * loud * env)[:, None] * [1 - side, side]
            t += every * rng.uniform(0.9, 1.12)
    return out / (np.abs(out).max() + 1e-9)


def cheer(long):
    t = np.arange(round(long * SR)) / SR
    out = np.zeros((len(t), 2))
    for f, w in ((520, 180), (980, 300), (1500, 400), (2500, 700)):
        n = band(rng.normal(size=(len(t), 2)), f - w / 2, f + w / 2)
        out += n * (1 + 0.35 * np.sin(2 * np.pi * rng.uniform(2, 5) * t + rng.uniform(0, 6)))[:, None]
    env = np.clip(t / 0.25, 0, 1) * np.clip((long - t) / (long * 0.6), 0, 1)
    return out * env[:, None] / np.abs(out).max()


def crickets(long):
    t = np.arange(round(long * SR)) / SR
    out = np.sin(2 * np.pi * 4300 * t) * (np.sin(2 * np.pi * 31 * t) > 0.1) * ((t % 0.72) < 0.3)
    return np.stack([out * 0.7, out], 1) * np.clip((long - t) / 0.3, 0, 1)[:, None]


def boom(size=1.0):
    t = np.arange(round(1.8 * SR)) / SR
    low = np.sin(2 * np.pi * (45 * t + 30 * (1 - np.exp(-t * 9)) / 9)) * np.exp(-t * 5)
    fizz = band(rng.normal(size=(len(t), 2)), 2500, 9000) * (np.exp(-t * 3.4) * (rng.random(len(t)) > 0.93))[:, None] * 5
    return (low[:, None] * 0.9 + fizz * 0.5) * size


def whoosh(long=0.6):
    t = np.linspace(0, 1, round(long * SR))
    return band(rng.normal(size=(len(t), 2)), 400, 3200) * (np.sin(np.pi * t) ** 2)[:, None]


def keys(long):
    out = np.zeros((round((long + 0.1) * SR), 2))
    t = 0.0
    while t < long:
        i = round(t * SR)
        out[i : i + 900] += band(rng.normal(size=900), 1800, 5200)[:, None] * np.exp(-np.arange(900) / 120)[:, None] * rng.uniform(0.6, 1)
        t += rng.choice([0.07, 0.09, 0.12, 0.2, 0.34])
    return out / np.abs(out).max()


noises = [(1.2, whoosh(1.6), -20), (2.6, applause(4.2, 90), -17), (2.6, cheer(2.6), -23)]
noises += [(lines["shipped"]["end"] - 0.1, applause(1.7, 60), -18)]
for name, more in (("birdsong", 2.8), ("echomuse", 2.6), ("beamng", 2.6), ("tabernetes", 2.8)):
    noises += [(lines[name]["end"] - 0.05, applause(more, 80), -18), (lines[name]["end"] - 0.05, cheer(1.7), -25)]
noises += [(lines["transcriber"]["end"] + 0.25, applause(1.6, 26, 0.5), -28)]
noises += [(lines["absent"]["end"] + 0.15, crickets(1.7), -34)]
noises += [(lines["havegot"]["end"] + 0.1, applause(1.0, 18), -26), (lines["datacentre"]["end"] + 0.05, applause(1.0, 18), -26)]
noises += [(begin["newyear"] + 0.05 + t, boom(s), -15) for t, s in ((0, 1), (0.8, 0.6), (1.5, 0.8), (2.1, 0.5), (2.7, 0.7))]
noises += [(begin["newyear"] + 0.1, cheer(4.5), -17), (begin["newyear"] + 0.1, applause(4.2, 120), -18)]
noises += [(lines["diamond"]["end"] + t, boom(s), -17) for t, s in ((0, 1), (0.7, 0.7), (1.5, 0.8))]
noises += [(lines["diamond"]["end"] - 0.05, cheer(3.4), -18), (lines["diamond"]["end"] - 0.05, applause(3.6, 120), -18)]
noises += [(lines["goodnight"]["end"] - 2.5, keys(8.4), -31)]


def lufs(x):
    p = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-f", "f32le", "-ar", str(SR), "-ac", "2", "-i", "-", "-af", "ebur128", "-f", "null", "-"], input=x.astype(np.float32).tobytes(), capture_output=True)
    return float(re.findall(rb"I:\s+(-?[\d.]+) LUFS", p.stderr)[-1])


def put(on, at, x, gain=1.0):
    i = max(0, round(at * SR))
    n = min(len(x), len(on) - i)
    if n > 0:
        on[i : i + n] += x[:n] * gain


def main():
    size = round(total * SR)
    with ThreadPoolExecutor(4) as pool:
        played = list(pool.map(Cue.render, cues))
        loud = dict(zip(lines, pool.map(lambda v: lufs(np.concatenate([v["voice"]] * 3)), lines.values()), strict=True))
    music, noise, said = (np.zeros((size, 2)) for _ in range(3))
    for c, x in zip(cues, played, strict=True):
        put(music, c.at, x)
    music *= 10 ** ((-19 - lufs(music)) / 20)
    for at, x, db in noises:
        rms = np.sqrt(np.mean(x**2)) + 1e-9
        put(noise, at, x, 10 ** (db / 20) * min(0.1 / rms, 3) * 3)
    levels = {}
    for name, v in lines.items():
        x = v["voice"] * 10 ** ((-16 - loud[name]) / 20)
        put(said, v["at"], x)
        frames = [np.sqrt(np.mean(x[i : i + SR // 30] ** 2)) for i in range(0, len(x), SR // 30)]
        top = np.percentile(frames, 92)
        levels[name] = [round(float(min(1, f / top)), 2) for f in frames]
    (AUDIO / "levels.json").write_text(json.dumps(levels), encoding="utf-8")
    # Under a voice the band drops by 11 dB, a little ahead of the word, and comes back slowly.
    speaking = np.zeros(size)
    for v in lines.values():
        speaking[max(0, round((v["at"] - 0.12) * SR)) : round((v["end"] + 0.1) * SR)] = 1
    step = 480
    env, now = np.zeros(size // step + 1), 0.0
    for i in range(len(env)):
        want = speaking[min(size - 1, i * step)]
        now += (want - now) * (0.09 if want > now else 0.035)
        env[i] = now
    duck = np.interp(np.arange(size), np.arange(len(env)) * step, env)
    out = said + music * (10 ** (-11 * duck / 20))[:, None] + noise * (10 ** (-6 * duck / 20))[:, None]
    out[-round(1.5 * SR) :] *= np.linspace(1, 0, round(1.5 * SR))[:, None]
    gain = -14 - lufs(out)
    p = subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "f32le", "-ar", str(SR), "-ac", "2", "-i", "-", "-af", f"volume={gain:.2f}dB,alimiter=limit=0.84:attack=4:release=70:level=0", str(AUDIO / "mix.wav")], input=out.astype(np.float32).tobytes())
    p.check_returncode()
    captions()
    quiet = music[speaking == 0]
    print(f"mix.wav {total:.2f} s, {gain:+.1f} dB; {len(cues)} cues; music where nobody speaks {20 * np.log10(np.sqrt(np.mean(quiet**2))):.1f} dB")


def captions():
    """A sentence or two at a time, with the speaker's name when it changes."""
    stamp = lambda t: f"{int(t // 3600):02}:{int(t // 60 % 60):02}:{int(t % 60):02},{int(t * 1000 % 1000):03}"  # noqa: E731
    rows, who = [], None
    for name, v in lines.items():
        text, say = v["s"]["text"], v["s"].get("say", v["s"]["text"])
        words, times = text.split(), [marks[name][k] for k in sorted(marks[name], key=int)]
        ratio = len(times) / len(words)
        pieces, now = [], []
        for i, w in enumerate(words):
            now.append(i)
            long = len(" ".join(words[k] for k in now))
            ends = w[-1] in ".!?" and not w.endswith("...")
            if (ends and long > 34) or (w[-1] in ",:." and long > 58) or long > 78:
                pieces.append(now)
                now = []
        if now:
            if pieces and len(" ".join(words[k] for k in pieces[-1] + now)) < 96:
                pieces[-1] += now
            else:
                pieces.append(now)
        assert say or text
        for k, piece in enumerate(pieces):
            start = v["at"] + times[min(len(times) - 1, round(piece[0] * ratio))]
            end = v["at"] + times[min(len(times) - 1, round(pieces[k + 1][0] * ratio))] - 0.04 if k + 1 < len(pieces) else v["end"] + 0.15
            line = " ".join(words[i] for i in piece)
            if v["who"] != who:
                line, who = f"{v['who'].upper()}: {line}", v["who"]
            if len(line) > 44:
                half = min((i for i, ch in enumerate(line) if ch == " "), key=lambda i: abs(i - len(line) / 2))
                line = f"{line[:half]}\n{line[half + 1:]}"
            rows.append(f"{len(rows) + 1}\n{stamp(start)} --> {stamp(end)}\n{line}\n")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "the-sloppies.srt").write_text("\n".join(rows), encoding="utf-8")


main()
