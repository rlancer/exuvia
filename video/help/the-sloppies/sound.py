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
MUTED, VIBES, EPIANO, GUITAR, PAD = 59, 11, 4, 24, 89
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


def swing(cue, start, bars, bpm=152, tune=True, drive=1.0, first=0, big=True):
    """The house band: walking bass, a proper kit, piano, and the tune on a muted trumpet, for the opening, midnight and the end."""
    beat = 60 / bpm
    at = lambda bar, step: start + (bar * 4 + step // 2 + (0.64 if step % 2 else 0)) * beat  # noqa: E731
    for bar in range(bars):
        root, kind = CHANGES[(bar + first) % 8]
        tones, after = triad(root, kind), CHANGES[(bar + first + 1) % 8][0]
        for i, p in enumerate([root - 12, tones[1] - 12, tones[2] - 12, after - 12 + (1 if after < root else -1)]):
            cue.note(at(bar, i * 2), p, beat * 0.9, 104 * drive, BASS)
            cue.note(at(bar, i * 2), 36, 0.1, (92 if i % 2 == 0 else 66) * drive, "drums")
        for step in (0, 2, 3, 4, 6, 7):
            cue.note(at(bar, step), 51, 0.2, (78 if step % 4 else 62) * drive, "drums")
        for step in (2, 6):
            cue.note(at(bar, step), 38, 0.1, 88 * drive, "drums")
        if bar % 4 == 3:
            for k, p in enumerate((50, 50, 47, 47, 43, 43)):
                cue.note(at(bar, 5) + k * beat / 4.2, p, 0.1, (78 + k * 6) * drive, "drums")
        for step in (3, 6) if bar % 2 else (1, 5):
            cue.chord(at(bar, step), [p + 12 for p in tones[1:]], beat * 0.4, 80 * drive, PIANO, 44)
            if big:
                cue.chord(at(bar, step), [p + 12 for p in tones], beat * 0.3, 78 * drive, TROMBONE, 40)
    if tune:
        for turn in range(1 + (bars + first) // 8):
            for step, p, long in TUNE:
                bar = step // 8 - first + turn * 8
                if 0 <= bar < bars:
                    cue.note(at(bar, step % 8), p, long * beat * 0.46, 98 * drive, MUTED, 78)
                    cue.chord(at(bar, step % 8), [p - 12, p], long * beat * 0.4, 84 * drive, PIANO, 54)


def hit(cue, t, root=C, long=0.5, loud=118):
    """The whole band at once."""
    cue.chord(t, [root + 12, root + 16, root + 19, root + 24], long, loud, BRASS)
    cue.chord(t, [root + 24, root + 28, root + 31], long, loud - 6, TRUMPET, 80)
    cue.chord(t, [root, root + 7], long, loud - 8, TROMBONE, 48)
    cue.note(t, root - 12, long, loud, TIMPANI)
    cue.note(t, 49, 1.5, loud - 8, "drums")
    cue.note(t, 36, 0.3, loud, "drums")


def fanfare(cue, t, quick=0.12, root=C):
    """Ta-ta-ta-TAAA, and a run up to a last bang."""
    for i in range(3):
        cue.chord(t + i * quick, [root + 19, root + 24], quick * 0.8, 110, TRUMPET, 76)
        cue.chord(t + i * quick, [root + 12, root + 16], quick * 0.8, 104, BRASS, 52)
    hit(cue, t + 3 * quick, root, 0.95, 122)
    for i, p in enumerate((0, 4, 7, 12, 16, 19, 24)):
        cue.note(t + 3 * quick + i * 0.045, root + 24 + p, 0.6, 90, GLOCK, 90)
    hit(cue, t + 3 * quick + 1.05, root + 5, 0.16, 112)
    hit(cue, t + 3 * quick + 1.3, root, 0.3, 122)


def roll(cue, start, end, loud=104, drum=38):
    n = max(2, int((end - start) * 17))
    for i in range(n):
        cue.note(start + (end - start) * i / n, drum, 0.05, 40 + (loud - 40) * (i / n) ** 1.2 + rng.integers(-5, 6), "drums")


cues = []


def cue(name, at, end, **more):
    cues.append(Cue(name, at, end, **more))
    return cues[-1]


def end_of(name):
    return lines[name]["end"]


def band_from(name, first, last, bpm, phase, **more):
    """The band under these lines, stopping dead at the end of the last."""
    c = cue(name, begin[first], end_of(last) + 0.02, level=0, fade=0.08, rise=0.03)
    swing(c, 0.02, int((c.end - c.at) / (240 / bpm)) + 1, bpm, first=phase, **more)
    return c


def light(name, first, last, style, bpm, level=2):
    """Something quieter to talk over, and not the same thing twice."""
    c = cue(name, begin[first], end_of(last) + 0.02, level=level, fade=0.25, rise=0.05)
    beat, bar = 60 / bpm, 0
    count = 3 if style == "waltz" else 4
    while bar * count * beat < c.end - c.at:
        t = 0.02 + bar * count * beat
        root, kind = {"trio": CHANGES, "groove": [(D, "m7"), (G, "7")], "waltz": [(F, "maj7"), (D, "m7"), (B - 1 - 12, "maj7"), (C, "7")], "bossa": [(D, "m7"), (G, "7"), (C, "maj7"), (A, "m7")]}[style][bar % (8 if style == "trio" else 2 if style == "groove" else 4)]
        tones = triad(root, kind)
        if style == "trio":  # bass, brushes, vibes
            for k, p in enumerate((root - 12, tones[1] - 12, tones[2] - 12, tones[1] - 12)):
                c.note(t + k * beat, p, beat * 0.9, 92, BASS)
                c.note(t + k * beat, 42, 0.05, 40 if k % 2 == 0 else 58, "drums")
            c.chord(t + 1.64 * beat, [p + 12 for p in tones[1:]], beat * 1.2, 70, VIBES, 84)
            if bar % 2:
                c.note(t + 3.64 * beat, tones[2] + 12, beat * 0.5, 66, VIBES, 84)
        elif style == "groove":  # an electric piano with its sleeves rolled up
            for off in (0, 1.5, 2.5):
                c.note(t + off * beat, root - 12 + (7 if off == 2.5 else 0), beat * 0.5, 98, 33)
            for off in (0.5, 1.75, 3):
                c.chord(t + off * beat, [p + 12 for p in tones], beat * 0.35, 74, EPIANO, 78)
            for k in range(8):
                c.note(t + k * beat / 2, 42, 0.05, 56 if k % 2 else 44, "drums")
            for k in (1, 3):
                c.note(t + k * beat, 37, 0.1, 74, "drums")
            c.note(t, 36, 0.1, 82, "drums")
        elif style == "waltz":  # a slow turn, for planets
            c.note(t, root - 12, beat * 2.8, 74, STRINGS)
            c.chord(t, [p + 12 for p in tones], beat * 3, 56, PAD)
            for k in range(6):
                c.note(t + k * beat / 2, tones[(0, 1, 2, 3, 2, 1)[k]] + 12, beat, 74, HARP, 40 + k * 9)
        elif style == "bossa":  # nylon strings and a shaker
            for off, up in ((0, 0), (1.5, 0), (2, 7), (3.5, 7)):
                c.note(t + off * beat, root - 12 + up, beat * 0.8, 88, BASS)
            for off in (0, 1, 1.5, 2.5, 3.5):
                c.chord(t + off * beat, [p + 12 for p in tones[1:]], beat * 0.3, 76, GUITAR, 46)
            for k in range(8):
                c.note(t + k * beat / 2, 70, 0.05, 54 if k % 2 else 40, "drums")
        bar += 1
    return c


def button(name, after, kind="rim"):
    """What the band makes of a joke, right after it."""
    t0 = end_of(after) + 0.04
    c = cue(name, t0, t0 + 1.6, level=1, fade=0.4)
    if kind == "rim":  # ba-dum, tss
        for t, p, v in ((0, 38, 112), (0.13, 47, 108), (0.3, 36, 116), (0.3, 49, 108)):
            c.note(t, p, 0.5, v, "drums")
    elif kind == "wah":  # the sad trombone
        for i, p in enumerate((58, 57, 56, 55)):
            c.note(i * 0.24, p, 0.22 if i < 3 else 0.8, 112, TROMBONE)
            c.note(i * 0.24, p - 12, 0.22 if i < 3 else 0.8, 96, BASSOON)
    elif kind == "dun":  # dun, dun, DUUUN
        for i, (p, n) in enumerate(((48, 0.2), (48, 0.2), (42, 1.0))):
            c.chord(i * 0.26, [p, p + 6, p + 12, p + 15], n, 116, BRASS)
            c.note(i * 0.26, p - 12, n, 118, TIMPANI)
    elif kind == "screw":  # the last one, rolling away
        for i, t in enumerate((0, 0.19, 0.33, 0.43, 0.5, 0.55)):
            c.note(t, 98 - i, 0.1, 104 - i * 11, GLOCK, 40 + i * 14)
    elif kind == "stamp":
        c.note(0, 36, 0.3, 120, "drums")
        c.note(0, 33, 0.5, 120, TIMPANI)
    elif kind == "sizzle":
        for i in range(9):
            c.note(i * 0.05, 46 if i % 3 else 55, 0.4, 74 - i * 5, "drums")
    elif kind == "tuba":
        c.note(0, 34, 0.5, 118, 58)
    elif kind == "tock":
        c.note(0.12, 76, 0.1, 112, "drums")
    elif kind == "bong":
        c.note(0, 64, 1.2, 104, BELLS)
        c.note(0.22, 60, 1.2, 104, BELLS)
    elif kind == "drip":
        c.note(0.1, 91, 0.2, 96, MUSICBOX)
        c.note(0.42, 86, 0.2, 88, MUSICBOX)
    elif kind == "meek":
        c.note(0, 63, 0.3, 92, BASSOON)
        c.note(0.34, 62, 0.7, 84, BASSOON)
    elif kind == "aah":
        c.chord(0, [60, 64, 67, 72, 76], 1.5, 112, CHOIR)
        for i, p in enumerate((72, 76, 79, 84, 88, 91)):
            c.note(i * 0.07, p, 0.9, 92, HARP)


# 1. The overture, and the only awards show with more commits than viewers.
c = cue("open", 0, lines["welcome"]["end"] + 0.05, level=1, fade=0.1)
roll(c, 0.05, 1.0, 108)
hit(c, 1.0, G, 0.16)
hit(c, 1.25, C, 0.3)
swing(c, 1.6, int((c.end - 1.6) / (240 / 168)) + 1, 168)
c = cue("sag", begin["food"], end_of("food"), fade=0.2)
for i, p in enumerate((60, 57, 53, 50, 45)):  # the band falls down the stairs
    c.note(i * 0.17, p, 0.25, 104, BASSOON)
    c.note(i * 0.17, p + 12, 0.25, 88, CLARINET)
button("b-long", "long", "wah")
c = cue("boxes", begin["shipped"], end_of("shipped"), level=1, fade=0.3)
for i in range(16):
    c.note(i * 0.36, (45, 52, 50, 52, 43, 52, 48, 50)[i % 8], 0.2, 98, PIZZ)
    if i % 4 == 2:
        c.chord(i * 0.36, [60, 64, 69], 0.12, 84, CLARINET, 88)
button("b-shipped", "shipped", "screw")

# 2. The nature film.
c = cue("nature", begin["born"], end_of("born") + 0.1, level=2, fade=0.3)
beat, bar = 60 / 112, 0
while bar * 4 * beat < c.end - c.at:
    root, kind = [(A, "m7"), (F, "maj7"), (C, "maj7"), (G, "")][bar % 4]
    tones = triad(root, kind)
    for i, k in enumerate((0, 2, 1, 2, 0, 2, 1, 2)):
        c.note((bar * 4 + i / 2) * beat, tones[k] + 12, 0.25, 92 if i % 4 else 106, MARIMBA, 40 + i * 6)
        c.note((bar * 4 + i / 2) * beat, 70, 0.05, 62 if i % 2 else 80, "drums")
    c.note(bar * 4 * beat, root - 12, 0.5, 108, PIZZ)
    c.note((bar * 4 + 2) * beat, root - 5, 0.5, 98, PIZZ)
    for i, p in enumerate((76, 74, 72, 69) if bar % 2 == 0 else (71, 74, 79)):
        c.note((bar * 4 + 0.5 + i * 0.75) * beat, p, 0.5, 92, FLUTE, 90)
    bar += 1
button("b-born", "born", "stamp")
light("eighth", "eighth", "eighth", "trio", 138)
light("sign", "sign", "codex", "groove", 100)
c = cue("window", begin["window"], end_of("window"), level=3, fade=0.3)
for i in range(20):  # on tiptoe
    c.note(i * 0.42, (45, 48, 51, 50)[i % 4], 0.12, 96, PIZZ)
    if i % 4 == 3:
        c.note(i * 0.42 + 0.21, 69, 0.2, 72, CLARINET, 88)

# 3. The methodology, and what the band thinks of it.
c = cue("lift", begin["rules"], end_of("rules") - 1.35, level=-1, fade=0.1)
for i in range(40):
    c.note(i * 0.34, triad([C, A, D, G][i // 8 % 4], ["maj7", "m7", "m7", "7"][i // 8 % 4])[i % 4] + 12, 0.3, 82, MARIMBA)
    if i % 8 == 0:
        c.note(i * 0.34, [C, A, D, G][i // 8 % 4] - 12, 1.2, 92, BASS)
c = cue("playoff", end_of("rules") - 1.35, end_of("timer") + 1.3, level=2, fade=0.4, rise=0.25)
for i, (root, kind) in enumerate([(C, ""), (F, ""), (G, ""), (C, ""), (F, ""), (G, "")]):  # soaring, and not asking
    c.chord(i * 1.1, [p + 12 for p in triad(root, kind)] , 1.15, 98, STRINGS)
    c.note(i * 1.1, root - 12, 1.1, 112, TROMBONE)
    for k, p in enumerate((67, 72, 74) if i % 2 == 0 else (76, 74, 72)):
        c.note(i * 1.1 + k * 0.36, p, 0.4, 108, HORN, 76)
    c.note(i * 1.1, 49, 1, 84, "drums")
hit(c, end_of("timer") - c.at + 0.1, G, 0.12)
hit(c, end_of("timer") - c.at + 0.35, C, 0.5)

# 4. The awards.
light("fly", "flyline", "flyline", "bossa", 128)
button("b-bug", "bug")
light("kitherm", "kitherm", "kitherm", "bossa", 128)
button("b-legs", "legs", "sizzle")
c = cue("suspense", begin["birdnom"], word("head", "HEAD"), level=1, fade=0.1)
roll(c, word("birdnom", "The Sloppy") - c.at, word("head", "Less") - c.at + 0.3, 116)
for i in range(6):  # and the drummer loses heart
    c.note(word("head", "Less") - c.at + 0.45 + i * (0.16 + i * 0.05), 38, 0.05, 90 - i * 12, "drums")


def won(name, line, kind):
    """Each winner has a sound of its own. The fanfare is kept for the Diamond."""
    c = cue(name, end_of(line) - 0.05, stop[line] + 0.4, level=3, fade=0.5)
    if kind == "birds":  # a trill, and an answer from the next tree
        for i in range(10):
            c.note(i * 0.055, 91 if i % 2 else 88, 0.05, 104, FLUTE, 34)
        for i, p in enumerate((95, 91, 96)):
            c.note(0.68 + i * 0.12, p, 0.1, 96, 72, 98)
        c.chord(0.05, [53, 60, 65, 69, 76], 1.6, 88, HARP)
    elif kind == "boot":  # something switched on
        for i, p in enumerate((48, 55, 60, 67, 72, 79)):
            c.note(i * 0.09, p, 1.3 - i * 0.09, 82 + i * 6, 5, 30 + i * 14)
        c.chord(0.56, [72, 76, 79, 83], 1.1, 92, 89)
    elif kind == "engine":  # one chord, on a guitar, with the window down
        for t, root, long in ((0, 45, 0.14), (0.2, 45, 0.14), (0.4, 50, 0.3), (0.78, 52, 0.9)):
            c.chord(t, [root, root + 7, root + 12], long, 112, 29)
            c.note(t, root - 12, long, 112, 33)
            c.note(t, 36, 0.2, 116, "drums")
        c.note(0.78, 49, 1.2, 104, "drums")
    elif kind == "tabs":  # popping open, all over the place
        for i, p in enumerate((60, 67, 64, 72, 69, 76, 74, 81, 79, 88)):
            c.note(i * 0.075, p, 0.08, 96 + i * 2, XYLO if i % 2 else PIZZ, 20 + (i * 37) % 90)
        c.chord(0.86, [72, 79, 84], 0.2, 106, XYLO)


won("won-birdsong", "birdsong", "birds")
c = cue("easy", begin["plate"], end_of("plate"), level=2, fade=0.05, rise=0.3)
for i in range(12):
    root, kind = [(F, "maj7"), (D, "m7"), (G, "7"), (C, "maj7")][i % 4]
    for k, p in enumerate(triad(root, kind)):
        c.note(i * 1.2 + k * 0.15, p + 12, 1.1, 96, HARP, 40 + k * 14)
    for k, p in enumerate(((84, 88), (86, 81), (83, 86), (88, 91))[i % 4]):
        c.note(i * 1.2 + 0.6 + k * 0.17, p, 0.12, 92, FLUTE, 96)
button("b-bigger", "bigger", "tuba")
light("hardware", "hardware", "hardware", "groove", 104)
button("b-nobody2", "nobody2", "tock")
c = cue("roll-echo", begin["echomuse"], word("echomuse", "ECHO"), level=1, fade=0.05)
for i in range(12):  # a heart, or a boot
    c.note(i * 0.42, 38, 0.2, 100 + i * 2, TIMPANI)
    c.note(i * 0.42 + 0.14, 36, 0.2, 86 + i * 2, TIMPANI)
won("won-echo", "echomuse", "boot")
c = cue("wake", begin["drawer"], end_of("drawer"), level=2, rise=0.3, fade=0.05)
for i in range(24):
    c.note(i * 0.52, [45, 52, 50, 53][i % 4], 0.4, 100, PIZZ)
    c.note(i * 0.52 + 0.26, [60, 64, 62, 65][i % 4] + 12, 0.25, 84, CLARINET, 86)
for i, p in enumerate((60, 64, 67, 72, 76)):
    c.note(word("drawer", "wakes") - c.at + i * 0.08, p + 12, 0.9, 108, GLOCK)
c = cue("horror", begin["indrawer"], end_of("indrawer") + 0.05, level=3, fade=0.05)
for i in range(60):  # low strings, shivering
    c.chord(i * 0.09, [50, 51, 56], 0.08, 88, STRINGS)
    if i % 6 == 0:
        c.note(i * 0.09, 40, 0.4, 118, TIMPANI)
button("b-weekend", "weekend")

# 5. A word from our sponsor.
c = cue("tokens", begin["tokens"] - 0.1, end_of("limit"), level=3, fade=0.4, rise=0.3)
for i in range(9):
    root, kind = [(D, "m7"), (G, "7"), (C, "maj7"), (A, "m7")][i % 4]
    c.chord(i * 1.4, [p + 12 for p in triad(root, kind)], 1.4, 82, STRINGS)
    c.note(i * 1.4, root - 12, 1.3, 98, BASS)
    for k in range(8):
        c.note(i * 1.4 + k * 0.175, 42 if k % 2 else 70, 0.05, 58, "drums")
    for k, p in enumerate(((77, 76, 74), (71, 74, 77), (79, 76, 72), (74, 72, 69))[i % 4]):
        c.note(i * 1.4 + 0.2 + k * 0.38, p - 12, 0.45, 106, TENOR, 80)
button("b-limit", "limit", "bong")

# 6. It does not appear to sleep; its fans; the stampede.
c = cue("pace", begin["sleep"], end_of("whosleep"), level=2, fade=0.05)
t, step = 0.0, 0
while t < c.end - c.at:
    c.note(t, 76 if step % 2 else 77, 0.05, 98, "drums")
    c.note(t, [45, 57, 52, 57, 48, 57, 52, 60][step % 8] + (step // 24) * 2, 0.12, 94 + step // 4, PIZZ)
    t += 0.36 - 0.25 * min(1, t / (c.end - c.at))
    step += 1
button("b-fans", "havefans", "aah")
c = cue("stampede", begin["stampede"], begin["someone"] - 0.5, level=2, fade=0.7)
beat = 60 / 184
for i in range(int((c.end - c.at) / beat)):
    root = [A, A, F, G][i // 4 % 4]
    for k, off in enumerate((0, 0.5, 0.75)):
        c.note((i + off) * beat, root - 12 + (7 if k == 1 else 0), 0.1, 112, PIZZ)
        c.note((i + off) * beat, 37 if k else 36, 0.05, 108 - k * 14, "drums")
    c.note(i * beat, 38 if i % 2 else 36, 0.05, 104, "drums")
    c.chord((i + 0.5) * beat, [p + 12 for p in triad(root, "m" if root == A else "")], 0.1, 84, STRINGS)
    if i % 16 in (0, 1, 2, 4, 5, 6, 8, 9, 10, 12, 14):
        c.note(i * beat, {0: 81, 1: 81, 2: 84, 4: 81, 5: 79, 6: 76, 8: 77, 9: 81, 10: 84, 12: 86, 14: 83}[i % 16] - 12, beat * 0.8, 100, CLARINET, 78)

# 7. Made for Someone: a piano. The band thinks about it, and is told.
c = cue("someone", word("someone", "And the Sloppy") - 0.4, end_of("parent") + 0.5, level=4, fade=0.8, rise=0.4)
for i in range(9):
    root, kind, high = [(C, "maj7", 76), (A, "m7", 72), (F, "maj7", 69), (G, "", 71), (C, "maj7", 79), (A, "m7", 76), (F, "maj7", 72), (C, "", 72), (C, "", 76)][i]
    t = 0.2 + i * 2.5
    c.note(t, root - 12, 2.6, 66, PIANO)
    for k, p in enumerate(triad(root, kind)[1:]):
        c.note(t + 0.32 + k * 0.31, p + 12, 2.0, 58, PIANO)
    c.note(t + 0.02, high, 2.4, 78, PIANO)
    c.note(t + 1.56, high - 2 if i % 2 else high + 3, 0.9, 68, PIANO)
c = cue("nerve", end_of("parent") + 0.65, lines["band"]["at"] + 0.1, level=2, fade=0.03)
for i, p in enumerate((79, 84)):
    c.chord(i * 0.3, [p, p - 12, p - 24], 0.28, 108, TRUMPET)
button("b-puddle", "puddle", "drip")

# 8. In memoriam.
c = cue("memoriam", begin["memoriam"], end_of("knew") + 0.7, level=4, fade=0.8, rise=0.3)
for i in range(16):
    root, kind = [(A, "m"), (F, ""), (C, ""), (G, "")][i % 4]
    t = i * 1.85
    c.chord(t, [p + 12 for p in triad(root, kind)], 1.95, 70 + i * 3, STRINGS)
    c.note(t, root - 12, 1.9, 84, STRINGS)
    for k in range(6):
        c.note(t + k * 0.308, triad(root, kind)[k % 3] + 12 * (k // 3), 0.5, 84, PIANO)
    for k, p in enumerate(((76, 81), (84, 81), (79, 76), (74, 71))[i % 4]):
        c.note(t + k * 0.92, p, 1.0, 100, 40, 80)  # one violin, far too moved
    if i > 4:
        c.chord(t, [p + 24 for p in triad(root, kind)], 1.9, 60 + i * 4, CHOIR)

# 9. Whole Worlds; a road song; are we there yet.
light("worlds", "worlds", "worlds", "waltz", 116, 4)
c = cue("roll-beam", begin["beamng"], word("beamng", "Beam"), level=1, fade=0.05)
for i in range(40):  # ticking over
    c.chord(i * 0.11, [33, 40], 0.08, 74 + i, 29)
won("won-beam", "beamng", "engine")
c = cue("road", begin["fullsize"], begin["games"] - 0.2, level=1, fade=0.4)
beat = 60 / 156
for i in range(int((c.end - c.at) / (beat / 2))):
    root = [45, 45, 50, 45, 52, 50, 45, 52][i // 8 % 8]
    c.note(i * beat / 2, root - 12, 0.18, 112, 33)
    c.chord(i * beat / 2, [root, root + (7 if i % 4 < 2 else 9)], 0.16, 84, 25, 46)
    c.note(i * beat / 2, 42, 0.05, 82, "drums")
    if i % 4 == 2:
        c.note(i * beat / 2, 38, 0.1, 110, "drums")
    if i % 8 in (0, 5):
        c.note(i * beat / 2, 36, 0.1, 114, "drums")
    if i % 16 in (0, 3, 6, 8, 10, 12):
        c.note(i * beat / 2, {0: 69, 3: 72, 6: 74, 8: 75, 10: 74, 12: 72}[i % 16], 0.3, 104, 27, 84)

# 10. The games cupboard, on the wrong machine; and what it says about C++.
c = cue("games", begin["games"], end_of("games") + 0.4, level=-8, fade=0.2)
beat = 60 / 144
for i in range(int((c.end - c.at) / (beat / 2))):
    root, kind = [(C, ""), (A, "m"), (F, ""), (G, "")][i // 16 % 4]
    c.note(i * beat / 2, triad(root, kind)[i % 3] + 12, 0.09, 62, SQUARE, 50)
    if i % 2 == 0:
        c.note(i * beat / 2, root - 12, 0.14, 104, SAW, 64)
        c.note(i * beat / 2, 42 if i % 4 else 36, 0.05, 102, "drums")
    if i % 16 in (0, 3, 6, 8, 11, 14):
        c.note(i * beat / 2, {0: 79, 3: 76, 6: 84, 8: 81, 11: 79, 14: 76}[i % 16] - 12, 0.2, 88, SQUARE, 84)

# 11. The gentleman at the door.
c = cue("door", begin["door"], end_of("oink"), level=3, fade=0.1)
for i in range(int((c.end - c.at) / 0.4)):
    c.note(i * 0.4, [40, 43, 46, 45][i // 2 % 4] if i % 2 == 0 else 52, 0.2, 110 if i % 2 == 0 else 74, PIZZ)
    if i % 8 in (5, 6, 7):
        c.note(i * 0.4, {5: 70, 6: 69, 7: 64}[i % 8], 0.3, 96, CLARINET, 88)
button("b-moo", "moo", "dun")
button("b-install", "install")

# 12. Because They Could, and the tab that is playing the music.
light("could", "could", "could", "trio", 152)
c = cue("roll-tab", begin["tabernetes"], word("tabernetes", "Taber"), level=1, fade=0.05)
t = 0.0
for i in range(40):  # somebody clicking, faster and faster
    c.note(t, 75 if i % 2 else 76, 0.05, 92, "drums")
    t += max(0.05, 0.24 - i * 0.014)
won("won-tab", "tabernetes", "tabs")
SHUT = end_of("music") + 0.75
c = cue("tabmusic", begin["cluster"], SHUT, level=3, fade=0.02, rise=0.02)
beat = 60 / 138
for i in range(int((c.end - c.at) / (beat / 2))):  # the hold music of somebody's tab
    root, kind = [(C, "maj7"), (A, "m7"), (D, "m7"), (G, "7")][i // 8 % 4]
    if i % 2 == 0:
        c.note(i * beat / 2, [root - 12, root - 5][i // 2 % 2], 0.3, 104, BASS)
    if i % 8 in (0, 3, 6):
        c.chord(i * beat / 2, [p + 12 for p in triad(root, kind)], 0.2, 88, 4)
    c.note(i * beat / 2, 70 if i % 2 else 42, 0.05, 82, "drums")
    if i % 32 in (0, 2, 3, 5, 8, 10, 12, 16, 18, 19, 21, 24, 26, 28, 30):
        c.note(i * beat / 2, {0: 76, 2: 79, 3: 84, 5: 83, 8: 81, 10: 79, 12: 76, 16: 77, 18: 81, 19: 86, 21: 84, 24: 83, 26: 81, 28: 79, 30: 74}[i % 32] - 12, 0.4, 88, VIBES, 80)

# 13. The countdown, in no particular order.
band_from("midnight", "midnight", "midnight", 176, 4)
c = cue("count", begin["ten"], begin["newyear"] - 0.02, level=2, fade=0.05)
SAID = [("ten", "Ten"), ("ten", "Nine"), ("ten", "Eight"), ("ten", "SIX"), ("sevenp", "Seven"), ("right2", "Seven"), ("right2", "Six"), ("right2", "Five"), ("right2", "Four"), ("three", "Three"), ("three", "Two"), ("three", "One"), ("zero", "ZERO")]
for i, (name, w) in enumerate(SAID):
    t = word(name, w) - c.at
    if name == "sevenp":
        c.note(t - 0.1, 55, 0.3, 110, BASSOON)
        continue
    c.note(t, 36, 0.4, 116, TIMPANI)
    c.chord(t, [48 + i, 55 + i, 60 + i], 0.35, 92 + i * 2, BRASS)
    c.note(t, 84, 0.4, 118, BELLS)
roll(c, word("ten", "Ten") - c.at, word("ten", "SIX") - c.at, 96)
roll(c, word("right2", "Seven") - c.at, c.end - c.at, 122)
AULD = [(60, 1), (65, 1.5), (65, 0.5), (65, 1), (69, 1), (67, 1.5), (65, 0.5), (67, 1), (69, 1), (65, 1.5), (65, 0.5), (69, 1), (72, 1), (74, 3), (74, 1),
        (72, 1.5), (69, 0.5), (69, 1), (65, 1), (67, 1.5), (65, 0.5), (67, 1), (69, 1), (65, 1.5), (62, 0.5), (62, 1), (60, 1), (65, 3)]
HARMONY = [(F, ""), (C, "7"), (F, ""), (B - 1, ""), (F, ""), (C, "7"), (D, "m"), (F, "")]
c = cue("newyear", begin["newyear"], begin["diamond"] + 0.2, level=3, fade=0.3)
hit(c, 0.05, F, 0.6, 126)
t = 0.05
for p, n in AULD[1:9]:
    c.chord(t, [p, p + 12], n * 0.34, 108, TRUMPET, 76)
    c.chord(t, [p - 12, p - 8], n * 0.34, 112, BRASS, 50)
    c.note(t, p + 24, n * 0.4, 108, BELLS)
    c.note(t, 49 if n > 1 else 38, 0.3, 112, "drums")
    c.note(t, 36, 0.3, 116, "drums")
    t += n * 0.34
c = cue("diamond", begin["diamond"] + 0.2, word("diamond", "SKYLIGHT"), level=2, fade=0.05)
roll(c, 0, c.end - c.at, 122)
c = cue("won-diamond", end_of("diamond") - 0.1, begin["skylight"], level=4, fade=0.9)
fanfare(c, 0, 0.12, F)
for i, (root, kind) in enumerate([(F, ""), (D, "m"), (B - 13, ""), (C, "")]):  # the long look: strings climbing, no brass
    c.chord(1.75 + i * 0.75, [p + 12 for p in triad(root, kind)], 0.85, 84 + i * 6, STRINGS)
    c.note(1.75 + i * 0.75, root - 12, 0.8, 92, STRINGS)
    for k in range(4):
        c.note(1.75 + i * 0.75 + k * 0.18, triad(root, kind)[k % 3] + 24 + 12 * (k // 3), 0.5, 82, HARP, 40 + k * 14)
hit(c, 4.8, F, 1.3, 116)
# The same old song, on a music box, with the roof off.
c = cue("sky", begin["skylight"], end_of("roof") + 0.35, level=6, fade=0.5, rise=0.6)
pace = (c.end - c.at) / 32.5
t = 0.2
for p, n in AULD:
    c.note(t, p + 12, n * pace * 1.1, 98, MUSICBOX, 74)
    c.note(t, p, n * pace, 68, STRINGS, 60)
    t += n * pace
for i, (root, kind) in enumerate(HARMONY):
    start = 0.2 + pace * (1 + i * 4)
    c.chord(start, [p + 12 for p in triad(root, kind)], pace * 4.1, 66, STRINGS, 50)
    c.note(start, root - 12, pace * 4, 76, STRINGS, 64)
    for k, p in enumerate(triad(root, kind)[:3]):
        c.note(start + k * pace, p + 24, pace, 66, HARP, 96)
# 14. It sleeps. The terminal does not.
c = cue("end", begin["goodnight"], end_of("right3") + 0.5, level=4, fade=0.8, rise=0.4)
for i in range(12):
    root, kind = [(C, "maj7"), (A, "m7"), (F, "maj7"), (G, "7")][i % 4]
    for k, p in enumerate(triad(root, kind)):
        c.note(i * 1.5 + k * 0.33, p + 12, 1.4, 78, PIANO)
    c.note(i * 1.5, root - 12, 1.4, 84, BASS)
    c.note(i * 1.5 + 0.5, (76, 72, 69, 74)[i % 4], 0.9, 84, TENOR, 80)
c = cue("curtain", end_of("onemore") + 0.45, total, level=2, fade=0.4)
swing(c, 0.05, 5, 176)
hit(c, 5 * 240 / 176 + 0.05, G, 0.15)
hit(c, 5 * 240 / 176 + 0.3, C, 0.9, 124)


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


def oinks(n, long=1.3, wild=0.5):
    """The audience laughing: `n` pigs, each a few snorts, no two the same size."""
    size = round((long + 0.6) * SR)
    out = np.zeros((size, 2))
    for _ in range(n):
        f0, side, loud = rng.uniform(95, 260), rng.uniform(0.1, 0.9), rng.uniform(0.35, 1)
        t = rng.uniform(0, 0.28)
        while t < long:
            d = rng.uniform(0.09, 0.2)
            x = np.arange(round(d * SR)) / SR
            f = f0 * (1.35 - 0.6 * x / d) * rng.uniform(0.9, 1.15 + wild * 0.3)
            buzz = 2 * ((np.cumsum(f) / SR) % 1) - 1
            rough = 0.55 + 0.45 * np.sign(np.sin(2 * np.pi * rng.uniform(26, 44) * x))
            y = band(buzz * rough + rng.normal(size=len(x)) * 0.7, 420, 1500) + 0.6 * band(buzz, 1500, 2900)
            y *= np.sin(np.pi * x / d) ** 0.6 * loud * (1 - 0.7 * t / long)
            k = round(t * SR)
            m = min(len(y), size - k)
            out[k : k + m] += y[:m, None] * [1 - side, side]
            t += d + rng.uniform(0.02, 0.14)
    return out / (np.abs(out).max() + 1e-9)


def crash(long=1.4):
    """A statuette, in kit form."""
    out = np.zeros((round((long + 0.5) * SR), 2))
    for _ in range(26):
        t0, f, d = rng.uniform(0, long) ** 1.3 * 0.8, rng.uniform(500, 4200), rng.uniform(0.05, 0.4)
        x = np.arange(round(d * SR)) / SR
        y = (np.sin(2 * np.pi * f * x) + 0.6 * np.sin(2 * np.pi * f * 2.76 * x)) * np.exp(-x * 9 / d) + rng.normal(size=len(x)) * np.exp(-x * 90)
        k = round(t0 * SR)
        out[k : k + len(y)] += y[:, None] * rng.uniform(0.2, 1, 2)
    return out / np.abs(out).max()


def click():
    x = np.arange(2600) / SR
    y = rng.normal(size=2600) * np.exp(-x * 900) + np.sin(2 * np.pi * 1900 * x) * np.exp(-x * 260)
    return np.stack([y, y], 1)


LAUGHS = {"food": 12, "long": 12, "shipped": 14, "born": 14, "mark": 16, "sign": 14, "meeting": 18, "kiro": 16, "timer": 12, "bug": 18, "legs": 14, "bigger": 18, "weekend": 18, "limit": 14, "havefans": 20, "always": 18, "fine": 12, "moo": 14, "install": 16, "deposit": 12}
noises = [(1.2, whoosh(1.2), -20), (1.6, applause(3.4, 90), -20), (1.6, cheer(2.4), -24), (word("shipped", "four boxes") - 0.1, crash(), -24)]
noises += [(end_of(k) + 0.1, oinks(n, 0.9 + n / 40), -20 + n / 6) for k, n in LAUGHS.items() if n]
noises += [(end_of("absent") + 0.35, crickets(1.2), -30), (end_of("absent") + 1.55, oinks(1, 0.12), -22)]
noises += [(end_of("birdsong") + 0.5, applause(1.5, 30, 0.4), -25), (end_of("echomuse") + 0.1, applause(1.9, 70), -21)]
noises += [(end_of("beamng") + 0.1, cheer(1.7), -22), (end_of("tabernetes") + 0.7, applause(1.2, 45), -23), (end_of("tabernetes") + 0.7, cheer(1.2), -25)]
noises += [(word("games", "seven hundred") + 0.5 + k * 0.45, crash(1.2), -21) for k in range(4)]
noises += [(begin["indrawer"] - 0.05, crash(0.3), -26), (word("window", "window") + 0.35, whoosh(0.5), -22), (SHUT - 0.02, click(), -14)]
noises += [(begin["newyear"] + t, boom(z), -15) for t, z in ((0, 1), (0.8, 0.6), (1.5, 0.8), (2.1, 0.7))]
noises += [(begin["newyear"], cheer(4.0), -17), (begin["newyear"], applause(3.8, 120), -19), (begin["newyear"], oinks(30, 2.6), -19)]
noises += [(end_of("diamond") + t, boom(z), -17) for t, z in ((0, 1), (0.7, 0.7), (4.6, 0.8), (5.2, 0.6))]
noises += [(end_of("diamond") - 0.05, cheer(2.6), -18), (end_of("diamond") - 0.05, applause(3.2, 120), -19)]
noises += [(begin["onemore"] - 0.6, keys(2.6), -27), (end_of("onemore") + 1.0, applause(6.5, 90, 0.6), -23)]


def lufs(x):
    p = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-f", "f32le", "-ar", str(SR), "-ac", "2", "-i", "-", "-af", "ebur128", "-f", "null", "-"], input=x.astype(np.float32).tobytes(), capture_output=True)
    return float(re.findall(rb"I:\s+(-?[\d.]+) LUFS", p.stderr)[-1])


def put(on, at, x, gain=1.0):
    i = max(0, round(at * SR))
    n = min(len(x), len(on) - i)
    if n > 0:
        on[i : i + n] += x[:n] * gain


# Said under the breath.
QUIET = {"band", "hadroof", "deposit", "right3", "onemore", "found", "fine"}


def main():
    size = round(total * SR)
    with ThreadPoolExecutor(4) as pool:
        played = list(pool.map(Cue.render, cues))
        loud = dict(zip(lines, pool.map(lambda v: lufs(np.concatenate([v["voice"]] * 3)), lines.values()), strict=True))
    music, noise, said = (np.zeros((size, 2)) for _ in range(3))
    for c, x in zip(cues, played, strict=True):
        put(music, c.at, x)
    b, a = butter(1, 5200 / (SR / 2))  # sampled brass and cymbals are all edge
    music = lfilter(b, a, music, axis=0)
    music *= 10 ** ((-16.5 - lufs(music)) / 20)
    for at, x, db in noises:
        rms = np.sqrt(np.mean(x**2)) + 1e-9
        put(noise, at, x, 10 ** (db / 20) * min(0.1 / rms, 3) * 3)
    levels = {}
    for name, v in lines.items():
        x = v["voice"] * 10 ** ((-14 - (5 if name in QUIET else 0) - loud[name]) / 20)
        put(said, v["at"], x)
        frames = [np.sqrt(np.mean(x[i : i + SR // 30] ** 2)) for i in range(0, len(x), SR // 30)]
        top = np.percentile(frames, 92)
        levels[name] = [round(float(min(1, f / top)), 2) for f in frames]
    (AUDIO / "levels.json").write_text(json.dumps(levels), encoding="utf-8")
    # Under a voice the band drops by 6.5 dB, a little ahead of the word, and is back at once when it ends.
    speaking = np.zeros(size)
    for v in lines.values():
        speaking[max(0, round((v["at"] - 0.12) * SR)) : round((v["end"] + 0.02) * SR)] = 1
    step = 480
    env, now = np.zeros(size // step + 1), 0.0
    for i in range(len(env)):
        want = speaking[min(size - 1, i * step)]
        now += (want - now) * (0.14 if want > now else 0.1)
        env[i] = now
    duck = np.interp(np.arange(size), np.arange(len(env)) * step, env)
    out = said + music * (10 ** (-6.5 * duck / 20))[:, None] + noise * (10 ** (-3 * duck / 20))[:, None]
    out[-round(1.5 * SR) :] *= np.linspace(1, 0, round(1.5 * SR))[:, None]
    gain = -14 - lufs(out)
    p = subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "f32le", "-ar", str(SR), "-ac", "2", "-i", "-", "-af", f"volume={gain:.2f}dB,alimiter=limit=0.84:attack=4:release=70:level=0", str(AUDIO / "mix.wav")], input=out.astype(np.float32).tobytes())
    p.check_returncode()
    captions()
    level = lambda x: 20 * np.log10(np.sqrt(np.mean(x**2)) + 1e-9)  # noqa: E731
    bed = music * (10 ** (-6.5 * duck / 20))[:, None]
    talking = speaking == 1
    print(f"mix.wav {total:.2f} s, {gain:+.1f} dB; {len(cues)} cues; under the voices the band is {level(said[talking]) - level(bed[talking]):.1f} dB below them; between them it is {level(said[talking]) - level(bed[~talking]):.1f} dB below")


def captions():
    """A sentence or two at a time, with the speaker's name when it changes."""
    stamp = lambda t: f"{int(t // 3600):02}:{int(t // 60 % 60):02}:{int(t % 60):02},{int(t * 1000 % 1000):03}"  # noqa: E731
    rows, who = [], None
    for name, v in lines.items():
        text, say = v["s"]["text"], v["s"].get("say", v["s"]["text"])
        acting = [m.span() for m in re.finditer(r"\[[^\]]*\]", say)]
        words = text.split()
        times = [marks[name][k] for k in sorted(marks[name], key=int) if not any(a <= int(k) < b for a, b in acting)]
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
        for k, piece in enumerate(pieces):
            start = v["at"] + times[min(len(times) - 1, round(piece[0] * ratio))]
            end = v["at"] + times[min(len(times) - 1, round(pieces[k + 1][0] * ratio))] - 0.04 if k + 1 < len(pieces) else v["end"] + 0.15
            line = " ".join(words[i] for i in piece)
            if v["who"] != who:
                line, who = f"{v['who'].upper()}: {line}", v["who"]
            if len(line) > 44:
                half = min((i for i, ch in enumerate(line) if ch == " "), key=lambda i: abs(i - len(line) / 2))
                line = f"{line[:half]}\n{line[half + 1:]}"
            rows.append([start, end, line])
    for row, after in zip(rows, [*rows[1:], [total, 0, ""]], strict=True):  # long enough to read, and never two at once
        row[1] = min(max(row[1], row[0] + 0.9), after[0] - 0.02)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "the-sloppies.srt").write_text("\n".join(f"{i}\n{stamp(a)} --> {stamp(b)}\n{line}\n" for i, (a, b, line) in enumerate(rows, 1)), encoding="utf-8")


main()
