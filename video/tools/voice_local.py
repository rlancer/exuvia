"""The overview's narration from Kokoro, an open voice model that runs on this machine: no key, no bill.

    pip install kokoro-onnx soundfile numpy
    python tools/voice_local.py <folder with kokoro-v1.0.onnx and voices-v1.0.bin>
    EXUVIA_VIDEO_VOICE_ID=kokoro-af_heart python tools/audio.py mix

The two model files are on the kokoro-onnx project's GitHub releases. For the ElevenLabs
voice instead, run `python tools/audio.py voice`: it voices every line again.
Either way, this script's last step (also `--pads` alone) then puts each scene on
the beat of tools/score.py by lengthening the silence after the line before it.
"""
import json
import math
import subprocess
import sys
from pathlib import Path

VIDEO = Path(__file__).resolve().parent.parent
AUDIO = VIDEO / "audio"
VOICE = "af_heart"
SPEED = {"number": 0.92, "end": 0.92, "taxi": 0.96, "soccer": 0.96}
BEAT = 60 / 96
ON_A_BAR = {"climate", "end"}  # the rest start on a beat
LEAST = {"number": 0.45, "code": 0.8, "agent": 1.9, "molt": 0.9, "climate": 0.5, "taxi": 0.8, "graph": 0.6, "soccer": 0.6, "end": 5.6}
script = json.loads((VIDEO / "script.json").read_text(encoding="utf-8"))
segments = script["segments"]


def voice(models: Path) -> None:
    import numpy as np
    import soundfile as sf
    from kokoro_onnx import Kokoro

    kokoro = Kokoro(str(models / "kokoro-v1.0.onnx"), str(models / "voices-v1.0.bin"))
    AUDIO.mkdir(exist_ok=True)
    for s in segments:
        # Its dictionary has no "exuvia".
        sounds = kokoro.tokenizer.phonemize(s["text"], "en-us").replace("ɛɡzjˈuːviə", "ɪɡzˈuːviə")
        take, rate = kokoro.create(sounds, voice=VOICE, speed=SPEED.get(s["id"], 0.98), lang="en-us", is_phonemes=True)
        loud = np.flatnonzero(np.abs(take) > 0.006)
        take = take[max(0, loud[0] - 900) : loud[-1] + 1800]
        take[:200] *= np.linspace(0, 1, 200)
        take[-1200:] *= np.linspace(1, 0, 1200)
        raw = AUDIO / "raw.wav"
        sf.write(raw, take, rate)
        warm = "highpass=f=70,equalizer=f=220:t=q:w=1:g=1.2,equalizer=f=6500:t=q:w=1.2:g=1.5,acompressor=threshold=0.12:ratio=2:attack=8:release=140"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(raw), "-ar", "48000", "-af", warm, "-b:a", "192k", str(AUDIO / f"voice-{s['id']}.mp3")], check=True)
        raw.unlink()
        print(s["id"])
    (AUDIO / "marks.json").write_text("{}\n", encoding="utf-8")  # nobody has timed these words: they go by their share of the line
    made = {s["id"]: {"voice": f"kokoro-{VOICE}", "text": s["text"]} for s in segments}
    (AUDIO / "voices.json").write_text(json.dumps(made, indent=1) + "\n", encoding="utf-8")


def pads() -> None:
    def seconds(name):
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(AUDIO / f"voice-{name}.mp3")], capture_output=True, text=True, check=True)
        return round(float(out.stdout), 3)

    lengths = {s["id"]: {"duration": seconds(s["id"])} for s in segments}
    (AUDIO / "timings.json").write_text(json.dumps(lengths, indent=1) + "\n", encoding="utf-8")
    clock, zero = 0.0, None
    for i, s in enumerate(segments):
        if s["id"] == "orbit":
            zero = clock
        s["pad"] = LEAST.get(s["id"], 0.7)
        end = clock + s.get("lead", script["lead"]) + lengths[s["id"]]["duration"] + s["pad"]
        if zero is not None and i + 1 < len(segments):
            grid = BEAT * (4 if segments[i + 1]["id"] in ON_A_BAR else 1)
            want = zero + math.ceil((end - zero - 0.12) / grid) * grid
            s["pad"], end = round(s["pad"] + want - end, 3), want
        clock = end
    lines = ",\n".join("    { " + json.dumps(s, ensure_ascii=False)[1:-1] + " }" for s in segments)
    about = "".join(f"  {json.dumps(k)}: {json.dumps(v, ensure_ascii=False)},\n" for k, v in script.items() if k != "segments")
    (VIDEO / "script.json").write_text(f'{{\n{about}  "segments": [\n{lines}\n  ]\n}}\n', encoding="utf-8")
    print(f"{clock:.2f} s")


if sys.argv[1:] != ["--pads"]:
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    voice(Path(sys.argv[1]))
pads()
