"""The film's sound, from ElevenLabs: the narration, the music, and the mix.

    python tools/audio.py                    # the narration that is missing or whose text changed, music if missing, the mix
    python tools/audio.py --dry-run          # what that would generate, and how many characters it costs
    python tools/audio.py voice [id ...]     # the narration again (these segments, or every one)
    python tools/audio.py music              # the music again (--lyria: from OpenRouter's Lyria, which bills that account)
    python tools/audio.py mix                # only the mix, from the files in audio/

    python tools/audio.py --script help/getting-started/script.json voice     # a help video's narration
    python tools/audio.py --script help/getting-started/script.json --timeline out/help/getting-started/timeline.json mix
    python tools/audio.py --script help/climate-warming/script.json           # a rendered film in help/: everything, like the overview

Writes audio/voice-<id>.mp3 per segment of script.json, audio/voices.json (the
voice and text each of those was made from, so a run only pays for lines that changed),
audio/music.<ext>, audio/timings.json (each segment's length, which sets the
length of its scene: src/main.js reads it), audio/mix.wav (what
tools/render.mjs puts under the picture) and out/exuvia-overview.srt
(captions to upload with the video).

The narration is ElevenLabs text to speech, the music its music endpoint.
OpenRouter's Lyria makes the music instead when --lyria asks for it, never by
itself: it bills another account. The
API keys come from the network proxy this runs behind, which adds them to
requests that carry a placeholder; without that proxy, ELEVENLABS_API_KEY
and OPENROUTER_API_KEY in the environment are sent instead.
EXUVIA_VIDEO_VOICE_ID picks the voice (default the script's `voice_id`, or
Matilda), EXUVIA_VIDEO_VOICE_MODEL the model (default eleven_v4).
A help video (help/<name>/script.json, see help/tools/record.mjs) uses the
same voice: --script names its script, its audio/ folder sits beside it, its
captions go to out/help/<name>.srt (or wherever --captions says), and it has
no music. --timeline gives the moment each line starts in the recording
(record.mjs writes it), in place of laying the lines end to end. A script in
help/ with a `lead` is a film rendered by tools/render.mjs, not a recording:
its lines are laid end to end like the overview's, and its `music` is the
prompt for its own. With `one_take`, every line is read in one request and cut
apart after, so the voice keeps one pitch and pace from line to line; a changed
line then voices them all. `music_at` starts the music that many seconds in, at
its own tempo, in place of stretching it to the film's length. A script with
`voices` ({"name": voice id}) has several speakers, and each line's `who` says which.

Standard library and ffmpeg only.
"""
import base64
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

VIDEO = Path(__file__).resolve().parent.parent
argv = sys.argv[1:]


def option(name):
    """Takes `--name value` out of argv and returns the value (None when absent)."""
    if f"--{name}" not in argv:
        return None
    i = argv.index(f"--{name}")
    value = argv[i + 1]
    del argv[i : i + 2]
    return Path(value).resolve()


SCRIPT = option("script") or VIDEO / "script.json"
TIMELINE = option("timeline")
AUDIO = SCRIPT.parent / "audio"
HELP = SCRIPT != VIDEO / "script.json"
OUT = VIDEO / "out" / "help" if HELP else VIDEO / "out"
# --captions names the file: a help video's take at another size (record.mjs
# --scale) has its own, beside its own video, so a 4K take never replaces
# the 1080p take's captions, which are timed from that take's beats.
CAPTIONS = option("captions") or OUT / (f"{SCRIPT.parent.name}.srt" if HELP else "exuvia-overview.srt")
ELEVENLABS = "https://api.elevenlabs.io/v1"
OPENROUTER = "https://openrouter.ai/api/v1"
# The proxy replaces the placeholders with the real keys. Where there is no proxy, the keys are read
# from the environment; none is ever in this file.
ELEVENLABS_HEADERS = {
    "xi-api-key": os.environ.get("ELEVENLABS_API_KEY") or os.environ.get("ELEVEN_RAW_API_KEY") or "proxy-injected"
}
OPENROUTER_HEADERS = {"Authorization": f"Bearer {os.environ.get('OPENROUTER_API_KEY') or 'proxy-injected'}"}
VOICE_MODEL = os.environ.get("EXUVIA_VIDEO_VOICE_MODEL", "eleven_v4")
LYRIA = os.environ.get("EXUVIA_VIDEO_MUSIC_MODEL", "google/lyria-3-pro-preview")
MUSIC_PROMPT = (
    "A {seconds} second instrumental underscore for a calm, confident software product film. "
    "Deep-sea atmosphere: warm analog synth pads and a soft sub bass open it; after about eight "
    "seconds a gentle pulsing arpeggio and light, tight electronic percussion come in and build "
    "slowly, with a hopeful melody on felt piano and plucked synth. Modern, minimal, spacious, in "
    "a major key at about 100 bpm. It leaves room for a narrator throughout, lifts in the last ten "
    "seconds and ends on a clean, resolved final chord at about {seconds} seconds. Instrumental "
    "only, no vocals."
)

script = json.loads(SCRIPT.read_text(encoding="utf-8"))
MATILDA = "XrExE9yKIg1WjnnlVkGX"
VOICE = os.environ.get("EXUVIA_VIDEO_VOICE_ID") or script.get("voice_id", MATILDA)
# More than one speaker: `voices` names them, and each segment says `who` speaks it.
VOICES = script.get("voices", {})
ONE_TAKE = script.get("one_take", False)
WANTS_MUSIC = script.get("music", True)
if isinstance(WANTS_MUSIC, str):
    MUSIC_PROMPT = WANTS_MUSIC
RECORDED = HELP and "lead" not in script
segments = script["segments"]
MADE_FROM = AUDIO / "voices.json"
MUSIC_AT = script.get("music_at")


class Refused(Exception):
    """The service answered, but no: the status and what it said."""


def post(url, body, headers, timeout=600):
    request = urllib.request.Request(
        url, data=json.dumps(body).encode(), headers={**headers, "Content-Type": "application/json"}
    )
    try:
        return urllib.request.urlopen(request, timeout=timeout)
    except urllib.error.HTTPError as error:
        raise Refused(f"{url} answered {error.code}: {error.read().decode(errors='replace')[:1500]}") from None


def seconds(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        capture_output=True, text=True, check=True,
    )
    return float(out.stdout.strip())


def made_from():
    return json.loads(MADE_FROM.read_text(encoding="utf-8")) if MADE_FROM.exists() else {}


def voice_of(segment):
    return VOICES[segment["who"]] if VOICES else VOICE


def spoken(segment):
    """The line as it is sent to be read: `say` spells a name the way it sounds or says how to act, `text` is what the captions show."""
    return segment.get("say", segment["text"])


def made_with(segment):
    made = {"voice": voice_of(segment), "text": spoken(segment)}
    return {**made, "tempo": segment["tempo"]} if "tempo" in segment else made


def stale(only):
    """The segments to voice: `only` if given, else those with no file, or made from another text or by another voice."""
    # An entry that is only a text is from before voices were kept, when there was one.
    have = {k: v if isinstance(v, dict) else {"voice": MATILDA, "text": v} for k, v in made_from().items()}
    if only:
        todo = [s for s in segments if s["id"] in only]
    else:
        todo = [s for s in segments if not (AUDIO / f"voice-{s['id']}.mp3").exists() or have.get(s["id"]) != made_with(s)]
    return segments if ONE_TAKE and todo else todo


def silences(path):
    """Where nobody speaks: (start, end) in seconds."""
    run = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-af", "silencedetect=noise=-50dB:d=0.25", "-f", "null", "-"],
        capture_output=True, text=True, check=True,
    )
    starts = [float(t) for t in re.findall(r"silence_start: (-?[\d.]+)", run.stderr)]
    ends = [float(t) for t in re.findall(r"silence_end: ([\d.]+)", run.stderr)]
    return list(zip(starts, ends, strict=False))


def one_take():
    """Every line in one request, cut apart at the silences between them."""
    url = f"{ELEVENLABS}/text-to-speech/{VOICE}/with-timestamps?output_format=mp3_44100_128"
    body = {
        "text": "\n\n".join(spoken(s) for s in segments),
        "model_id": VOICE_MODEL,
        "voice_settings": {"stability": 0.75, "similarity_boost": 0.8},
    }
    try:
        with post(url, body, ELEVENLABS_HEADERS) as response:
            answer = json.load(response)
    except Refused as error:
        sys.exit(f"voice: {error}")
    times = answer["alignment"]
    if "".join(times["characters"]) != body["text"]:
        sys.exit("voice: the times that came back are not for the text that was sent")
    take = AUDIO / "take.mp3"
    take.write_bytes(base64.b64decode(answer["audio_base64"]))
    # The times are a few tenths of a second off, enough to cut into a word. They say which silence
    # is between two lines; the silence itself says where to cut.
    quiet = silences(take)
    starts, ends, first = [quiet[0][1] if quiet and quiet[0][0] <= 0 else 0.0], [], 0
    for segment in segments[:-1]:
        first += len(segment["text"]) + 2
        about = times["character_start_times_seconds"][first]
        gap = min(quiet, key=lambda q: abs(q[1] - about), default=None)
        if gap is None or abs(gap[1] - about) > 0.4:
            sys.exit(f"voice: no silence after {segment['id']}, at about {about:.2f} s of {take}")
        ends.append(gap[0])
        starts.append(gap[1])
    ends.append(quiet[-1][0] if quiet and quiet[-1][0] > starts[-1] and quiet[-1][1] > seconds(take) - 0.1 else seconds(take))
    for segment, start, end in zip(segments, starts, ends, strict=True):
        target = AUDIO / f"voice-{segment['id']}.mp3"
        length = end - start + 0.1
        fades = f"afade=t=in:d=0.02,afade=t=out:st={length - 0.05:.3f}:d=0.05"
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-ss", f"{max(0, start - 0.03):.3f}", "-t", f"{length:.3f}", "-i", str(take), "-af", fades, "-b:a", "192k", str(target)],
            check=True,
        )
        print(f"{target.name}: {seconds(target):.2f} s ({len(segment['text'])} characters)")
    MADE_FROM.write_text(json.dumps({s["id"]: made_with(s) for s in segments}, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    # When each word of a line starts, by where it starts in the text: a film puts moments of a scene on these.
    marks, first = {}, 0
    for segment, start in zip(segments, starts, strict=True):
        begun = [m.start() for m in re.finditer(r"\S+", segment["text"])]
        said = times["character_start_times_seconds"]
        marks[segment["id"]] = {str(i): round(max(0, said[first + i] - max(0, start - 0.03)), 3) for i in begun}
        first += len(segment["text"]) + 2
    (AUDIO / "marks.json").write_text(json.dumps(marks) + "\n", encoding="utf-8")


def voice(todo):
    if ONE_TAKE and todo:
        return one_take()
    have = made_from()
    marks_file = AUDIO / "marks.json"
    marks = json.loads(marks_file.read_text(encoding="utf-8")) if marks_file.exists() else {}
    for segment in todo:
        target = AUDIO / f"voice-{segment['id']}.mp3"
        raw = AUDIO / f"raw-{segment['id']}.mp3"
        url = f"{ELEVENLABS}/text-to-speech/{voice_of(segment)}/with-timestamps?output_format=mp3_44100_128"
        try:
            with post(url, {"text": spoken(segment), "model_id": VOICE_MODEL, **({"voice_settings": script["voice_settings"]} if "voice_settings" in script else {})}, ELEVENLABS_HEADERS) as response:
                answer = json.load(response)
                raw.write_bytes(base64.b64decode(answer["audio_base64"]))
        except Refused as error:
            sys.exit(f"voice {segment['id']}: {error}")
        # Trim the silence the model leaves at either end, so a scene's length is the line's.
        trim = "silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.03"
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-i", str(raw), "-af", f"{trim},areverse,{trim},areverse,atempo={segment.get('tempo', 1)}", "-b:a", "192k", str(target)],
            check=True,
        )
        # When each word starts in the trimmed file, as one_take keeps it.
        quiet = silences(raw)
        cut = max(0, quiet[0][1] - 0.03) if quiet and quiet[0][0] <= 0.01 else 0
        times = (answer.get("alignment") or {}).get("character_start_times_seconds") or []
        if len(times) == len(spoken(segment)):
            marks[segment["id"]] = {str(m.start()): round(max(0, times[m.start()] - cut) / segment.get("tempo", 1), 3) for m in re.finditer(r"\S+", spoken(segment))}
            marks_file.write_text(json.dumps(marks) + "\n", encoding="utf-8")
        raw.unlink()
        have[segment["id"]] = made_with(segment)
        MADE_FROM.write_text(json.dumps(have, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"{target.name}: {seconds(target):.2f} s ({len(segment['text'])} characters)")


def timeline():
    """Each segment's start and length: where the recording started it (--timeline), else as src/main.js lays the scenes out."""
    if TIMELINE:
        recorded = json.loads(TIMELINE.read_text(encoding="utf-8"))
        starts = {beat["id"]: beat["at"] for beat in recorded["beats"]}
        rows = [
            {"id": s["id"], "at": starts[s["id"]], "duration": seconds(AUDIO / f"voice-{s['id']}.mp3"), "text": s["text"]}
            for s in segments
            if s["id"] in starts
        ]
        return rows, recorded["duration"]
    at, rows = 0.0, []
    for segment in segments:
        length = seconds(AUDIO / f"voice-{segment['id']}.mp3")
        lead = segment.get("lead", script["lead"])
        rows.append({"id": segment["id"], "at": at + lead, "duration": length, "text": segment["text"]})
        at += lead + length + segment["pad"]
    return rows, at


def music_file():
    return next(iter(sorted(AUDIO.glob("music.*"))), None)


def keep_music(data, kind):
    for old in AUDIO.glob("music.*"):
        old.unlink()
    target = AUDIO / f"music.{kind}"
    target.write_bytes(data)
    print(f"{target.name}: {seconds(target):.2f} s")


def music_elevenlabs(total):
    body = {
        "prompt": MUSIC_PROMPT.format(seconds=round(total + 4)),
        "music_length_ms": round((total + 4) * 1000),
        "force_instrumental": True,
    }
    with post(f"{ELEVENLABS}/music?output_format=mp3_44100_128", body, ELEVENLABS_HEADERS, timeout=900) as response:
        keep_music(response.read(), "mp3")


def music_lyria(total):
    """Lyria through OpenRouter: audio comes back as a stream of base64 pieces, beside the model's notes."""
    body = {
        "model": LYRIA,
        "modalities": ["text", "audio"],
        "stream": True,
        "messages": [{"role": "user", "content": MUSIC_PROMPT.format(seconds=round(total + 4))}],
    }
    pieces, kind = [], None
    with post(f"{OPENROUTER}/chat/completions", body, OPENROUTER_HEADERS, timeout=900) as response:
        for line in response:
            line = line.decode().strip()
            if not line.startswith("data: ") or line == "data: [DONE]":
                continue
            event = json.loads(line[6:])
            if "error" in event:
                raise Refused(f"music: {json.dumps(event['error'])[:1500]}")
            for choice in event.get("choices", []):
                audio = (choice.get("delta") or {}).get("audio") or {}
                if audio.get("data"):
                    pieces.append(audio["data"])
                kind = audio.get("format") or kind
    if not pieces:
        raise Refused("music: the answer held no audio")
    data = b"".join(base64.b64decode(piece) for piece in pieces)
    keep_music(data, kind or ("wav" if data[:4] == b"RIFF" else "mp3"))


def music(total):
    try:
        (music_lyria if LYRIA_ASKED else music_elevenlabs)(total)
    except Refused as error:
        sys.exit(f"music: {error}")


def stamp(t):
    ms = round(t * 1000)
    return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"


def write_timings():
    """Each segment's length, which the overview's scenes (src/main.js) and a help video's beats are timed by."""
    lengths = {s["id"]: {"duration": round(seconds(AUDIO / f"voice-{s['id']}.mp3"), 3)} for s in segments}
    (AUDIO / "timings.json").write_text(json.dumps(lengths, indent=1) + "\n", encoding="utf-8")


def loudness(*paths):
    """The loudness of these files, one after another, in LUFS."""
    inputs = [part for path in paths for part in ("-i", str(path))]
    joined = "".join(f"[{i}]" for i in range(len(paths))) + f"concat=n={len(paths)}:v=0:a=1,ebur128=framelog=quiet[o]"
    run = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostats", *inputs, "-filter_complex", joined, "-map", "[o]", "-f", "null", "-"],
        capture_output=True, text=True, check=True,
    )
    return float(re.findall(r"I:\s+(-?[\d.]+) LUFS", run.stderr)[-1])


def encode(inputs, graph, label, total, target, *codec):
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", *inputs, "-filter_complex", graph, "-map", f"[{label}]", "-t", f"{total:.3f}", "-ar", "48000", *codec, str(target)],
        check=True,
    )


def mix(rows, total):
    write_timings()
    OUT.mkdir(parents=True, exist_ok=True)
    CAPTIONS.write_text(
        "\n".join(f"{i}\n{stamp(row['at'])} --> {stamp(row['at'] + row['duration'])}\n{row['text']}\n" for i, row in enumerate(rows, 1)),
        encoding="utf-8",
    )
    inputs, chains = [], []
    for i, row in enumerate(rows):
        inputs += ["-i", str(AUDIO / f"voice-{row['id']}.mp3")]
        chains.append(f"[{i}]aresample=48000,aformat=channel_layouts=stereo,adelay={round(row['at'] * 1000)}:all=1[v{i}]")
    n = len(rows)
    voices = "".join(f"[v{i}]" for i in range(n))
    graph = ";".join(chains) + f";{voices}amix=inputs={n}:normalize=0,apad=whole_dur={total:.3f},asplit=2[voice][key]"
    if WANTS_MUSIC and music_file():
        inputs += ["-i", str(music_file())]
        level = -16 - loudness(*(AUDIO / f"voice-{row['id']}.mp3" for row in rows))
        # Slowed or sped up by a few percent at most, so that its last chord rings out as the picture fades.
        tempo = max(0.94, min(1.06, seconds(music_file()) / (total + 1.5)))
        fit = f"atempo={tempo:.4f}" if MUSIC_AT is None else f"adelay={round(MUSIC_AT * 1000)}:all=1"
        # The music sits 9 dB under the voice and dips a little, slowly, while it speaks: more than that is
        # heard as pumping. It fades out with the picture.
        graph += (
            f";[{n}]aresample=48000,aformat=channel_layouts=stereo,{fit},apad,atrim=0:{total:.3f},"
            f"volume={-25 - loudness(music_file()):.2f}dB,afade=t=in:d=1.5,afade=t=out:st={total - 2.5:.3f}:d=2.5[bed]"
            f";[voice]volume={level:.2f}dB[said];[key]volume={level:.2f}dB[cue]"
            ";[bed][cue]sidechaincompress=threshold=0.03:ratio=1.8:attack=250:release=1500:knee=6[ducked]"
            ";[said][ducked]amix=inputs=2:normalize=0[sum]"
        )
    else:
        graph += ";[key]anullsink;[voice]anull[sum]"
    target = AUDIO / "mix.wav"
    if WANTS_MUSIC and music_file():
        # One gain for the whole film: loudnorm would ride the level, and the music would swell where nobody speaks.
        whole = AUDIO / "sum.wav"
        encode(inputs, graph, "sum", total, whole, "-c:a", "pcm_f32le")
        encode(["-i", str(whole)], f"[0]volume={-14 - loudness(whole):.2f}dB,alimiter=limit=0.8:attack=5:release=80:level=0[out]", "out", total, target)
        whole.unlink()
    else:
        encode(inputs, graph + ";[sum]loudnorm=I=-14:TP=-1.5:LRA=11,alimiter=limit=0.89[out]", "out", total, target)
    print(f"mix.wav: {total:.2f} s")


AUDIO.mkdir(exist_ok=True)
dry = "--dry-run" in argv
LYRIA_ASKED = "--lyria" in argv
step, *ids = [a for a in argv if a not in ("--dry-run", "--lyria")] or ["all"]
if step not in ("all", "voice", "music", "mix"):
    sys.exit(__doc__)
todo = stale(set(ids) or {s["id"] for s in segments}) if step == "voice" else stale(None) if step == "all" else []
if dry:
    for segment in todo:
        print(f"voice {segment['id']}: {len(segment['text'])} characters")
    print(f"{sum(len(s['text']) for s in todo)} characters of narration in all")
    if step == "music" or (step == "all" and WANTS_MUSIC and not music_file()):
        print("and the music")
    sys.exit(0)
voice(todo)
if RECORDED and not TIMELINE:
    # A help video is recorded to these lengths first (help/tools/record.mjs), and mixed from what it recorded.
    write_timings()
    if step == "mix":
        sys.exit("a help video's mix needs --timeline: help/tools/record.mjs passes it")
    sys.exit(0)
if old := stale(None):
    sys.exit(f"these lines are missing, or made from another text or by another voice: {', '.join(s['id'] for s in old)}. Run the voice step first.")
rows, total = timeline()
if step == "music" or (step == "all" and WANTS_MUSIC and not music_file()):
    music(total)
mix(rows, total)
