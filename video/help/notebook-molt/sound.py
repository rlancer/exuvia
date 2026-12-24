"""The film's sound: a quiet bed from ElevenLabs, and the shell cracking. No voice, and the film works without it.

    python help/notebook-molt/sound.py          # makes what is missing, then the mix
    python help/notebook-molt/sound.py music    # the music again
    python help/notebook-molt/sound.py crack    # the crack again

The music is asked for in parts as long as the scenes they sit under, from
script.json, so it opens up as the shell bursts: change a scene's length and
make it again. Writes audio/music.mp3, audio/crack.mp3 and audio/mix.wav, which
tools/render.mjs puts under the picture. The key is the proxy's, or
ELEVENLABS_API_KEY. Standard library and ffmpeg only.
"""
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

HOME = Path(__file__).resolve().parent
AUDIO = HOME / "audio"
KEY = os.environ.get("ELEVENLABS_API_KEY") or "proxy-injected"
at, total = {}, 0.0
for scene in json.loads((HOME / "script.json").read_text(encoding="utf-8"))["segments"]:
    at[scene["id"]] = total
    total += scene["dur"]
# film.ts: the crack starts to run, and the shell bursts.
CRACK, BURST = at["molt"] + 0.25, at["molt"] + 1.15


def ask(path, body, target):
    request = urllib.request.Request(
        f"https://api.elevenlabs.io/v1/{path}?output_format=mp3_44100_128",
        data=json.dumps(body).encode(), headers={"xi-api-key": KEY, "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=600) as response:
            target.write_bytes(response.read())
    except urllib.error.HTTPError as error:
        sys.exit(f"{path} answered {error.code}: {error.read().decode(errors='replace')[:1500]}")
    print(target.name)


def part(name, start, end, wants, without=()):
    return {"section_name": name, "positive_local_styles": wants, "negative_local_styles": list(without), "duration_ms": round((end - start) * 1000), "lines": []}


def music():
    ask("music", {"composition_plan": {
        "positive_global_styles": ["instrumental", "minimal modern electronic underscore", "warm analog synth", "felt piano", "soft sub bass", "100 bpm", "D major", "calm, confident, premium", "spacious mix"],
        "negative_global_styles": ["vocals", "choir", "corporate ukulele", "EDM drop", "heavy drums", "distorted guitar", "cheesy"],
        "sections": [
            part("The notebook", 0, BURST, ["sparse felt piano over a warm pad", "plucks slowly crowd in", "growing unease", "thins to a held low note at the end"], ["drums"]),
            part("The molt", BURST, at["agent"], ["wide shimmering pad blooms", "release", "airy, weightless"], ["drums"]),
            part("The product", at["agent"], at["end"], ["steady gentle pulsing arpeggio", "light tight electronic percussion", "hopeful plucked synth melody", "builds slowly"]),
            part("Home", at["end"], total + 1.5, ["percussion drops away", "one resolved final chord", "rings out"], ["drums"]),
        ],
    }, "model_id": "music_v1", "respect_sections_durations": True}, AUDIO / "music.mp3")


def crack():
    ask("sound-generation", {
        "text": "A thin dry shell cracking open: a quick run of brittle clicks, then a soft deep airy burst. Close, clean, no music.",
        "duration_seconds": 2.5, "prompt_influence": 0.6,
    }, AUDIO / "crack.mp3")


def ffmpeg(*args):
    return subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-y", *args], check=True, capture_output=True, text=True).stderr


def loudness(path):
    return float(re.findall(r"I:\s+(-?[\d.]+) LUFS", ffmpeg("-i", str(path), "-af", "ebur128", "-f", "null", "-"))[-1])


def mix():
    # The bed is quiet, for someone who opens the sound in a feed. The crack runs with the picture's.
    bed = f"[0]aresample=48000,aformat=channel_layouts=stereo,volume={-18 - loudness(AUDIO / 'music.mp3'):.2f}dB,apad,atrim=0:{total:.3f},afade=t=in:d=0.6,afade=t=out:st={total - 2:.3f}:d=2[bed]"
    hit = f"[1]aresample=48000,aformat=channel_layouts=stereo,volume={-17 - loudness(AUDIO / 'crack.mp3'):.2f}dB,afade=t=out:st=2:d=0.5,adelay={round(CRACK * 1000)}:all=1[hit]"
    ffmpeg("-i", str(AUDIO / "music.mp3"), "-i", str(AUDIO / "crack.mp3"), "-filter_complex", f"{bed};{hit};[bed][hit]amix=inputs=2:normalize=0:duration=first,alimiter=limit=0.8:level=0[out]", "-map", "[out]", "-ar", "48000", "-c:a", "pcm_s24le", str(AUDIO / "mix.wav"))
    print(f"mix.wav: {total:.2f} s, {loudness(AUDIO / 'mix.wav')} LUFS")


AUDIO.mkdir(exist_ok=True)
step = sys.argv[1] if len(sys.argv) > 1 else None
if step not in (None, "music", "crack"):
    sys.exit(__doc__)
if step == "music" or not (AUDIO / "music.mp3").exists():
    music()
if step == "crack" or not (AUDIO / "crack.mp3").exists():
    crack()
mix()
