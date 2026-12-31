# The videos

This folder makes exuvia's videos: the overview film, below, and the help
videos, short tutorials recorded from the real app ([Help videos](#help-videos)).
Nothing here is part of the package or the website.

## The overview film

The source of exuvia's overview film: just under two minutes, 1920x1080, made for
YouTube. It follows one number, the 34,533 things in orbit, back to the app that
counts them, the graph behind the app, the rule in `objects.sql` that decides what
counts and the runs it leaves, and then on to other apps.

The picture is one field of 30,000 dots that never leaves the screen: each scene
is what they turn into. `src/main.js` is a pure function of time (`seek(t)` puts
everything where it belongs at second `t`), `src/shapes.js` says where the dots of
each shape are and `src/light.js` draws them in WebGL. The dots of the apps are the
home page's own (`site/src/assets/clouds/`), the animals are `site/src/lib/poly.ts`,
and the app and the workbench are filmed on the live site by
`tools/capture_overview.mjs`. `tools/render.mjs` calls `seek` once per frame and
pipes the pictures into ffmpeg.

The narration is one file per segment of `script.json`, from ElevenLabs
(`tools/audio.py voice`) or from an open model on this machine
(`tools/voice_local.py`). The music is made by `tools/score.py`. Each scene lasts as
long as its line takes to say. `said(id, phrase)` in `main.js` puts a moment of a
scene on a word of its line, and the pads in `script.json` put each scene on a beat.
The film says 34,533 aloud, so it stops with an error when the site's data has
moved on: change the line, the texts and the counts in `src/`, and voice it again.

### Making it

Needs ffmpeg on the PATH and Chrome or Edge (or `CHROME_PATH` naming a
Chromium). The sound needs network access to `api.elevenlabs.io` (and
`openrouter.ai` for `--lyria`) through a proxy that adds the API keys:
`audio.py` sends a placeholder for it to replace. Without that proxy, put
the keys in the environment (`ELEVENLABS_API_KEY`, and `OPENROUTER_API_KEY`
for `--lyria`) and `audio.py` sends those. The narration is billed by
the character, about 1,600 for the whole script.

```bash
cd video
bun install                              # playwright-core and the two typefaces
python tools/check.py                    # is everything here? Put right what it says is missing before going on
node tools/capture_overview.mjs          # shots/: the live app counting up, and the workbench with its rule open
python tools/audio.py --dry-run          # what the narration costs, in characters
python tools/audio.py voice              # audio/voice-*.mp3 and marks.json, when each word is said (or tools/voice_local.py, which costs nothing)
python tools/voice_local.py --pads       # each scene onto the beat
python tools/score.py                    # audio/music.wav
python tools/audio.py mix                # audio/mix.wav and timings.json; out/exuvia-overview.srt
node tools/render.mjs --workers 2        # out/exuvia-overview_4k.mp4 and _4k.srt, 3840x2160
```

- `node tools/render.mjs --serve` serves the page: open the address it prints
  and the film plays in the browser, without sound. `?t=12` holds the frame
  at 12 seconds, `?from=40` starts playing there.
- `node tools/render.mjs --stills 3,17.5,60` writes single frames to
  `out/stills/`, and `--stills scenes` two per scene.
- `python tools/audio.py` only voices the segments that have no file yet or
  whose text or voice changed since theirs was made (`audio/voices.json` keeps
  what each was made from), so editing one line pays for one line. No mix is
  made from lines that no longer match the script.
  `voice nodes run` voices those segments again whatever they say; `music`
  makes new music; `mix` only mixes. Render again afterwards: the scene
  lengths follow `audio/timings.json`.
- A scene that needs a product shot uses the site's
  (`site/src/assets/shots/`); one that doesn't exist yet is added to
  `site/tools/capture.mjs` and captured, never drawn by hand.

#### Always in 4K

`render.mjs` makes 3840x2160 from the same 1920x1080 layout: the dots, type and lines
are drawn at that size, and `capture_overview.mjs` films the app at it. `--draft` makes
both 1920x1080, to look at while working and never to publish. Single frames
(`--stills`) are 1920x1080 too; add `--scale 2` to check one at full size.

Each worker is a page and an encoder, and a 4K encoder takes about 2.5 GB: keep
`--workers` to what the memory holds (`tools/check.py` says how many). On two cores and
no graphics card, the overview takes about half an hour.

### What is where

| | |
|---|---|
| `script.json` | the narration, one segment per scene, with the pause after each |
| `src/` | the page: `index.html` (the scenes), `style.css`, `main.js` (the timeline and every animation) |
| `audio/voices.json` | the text each narration file was made from. Not in git, like the audio |
| `assets/` | the mark, the lobster and its shell, exported from `site/src/lib/brand.ts` and `polysvg.ts`; `sea.jpg`, the backdrop, generated with `tools/gen_image.py` from the site's home card |
| `audio/timings.json` | the length of each narration segment as last generated. The audio itself is not in git |
| `tools/` | `check.py`, what to run first; `capture_overview.mjs`, `audio.py`, `voice_local.py`, `score.py`, `render.mjs`, `gen_image.py`; `container.mjs`, which runs a command in the container `Containerfile` makes ([Recording in a container](#recording-in-a-container)) |
| `shots/` | the footage `capture_overview.mjs` films, and the bundled page; not in git |
| `out/` | what the tools write; not in git |

### Uploading

Upload from the repo root with `uv run scripts/youtube_upload.py exuvia-overview`
(see `video/AGENTS.md` for first-time `--auth` setup and options). It picks
`out/exuvia-overview_4k.mp4` (or `~/Videos/exuvia-overview_4k.mp4`), its
`.srt` English captions, and `site/src/assets/videos/exuvia-overview.jpg`
as the thumbnail. A render at a scale other than 1 or 2 is named for its
height (`--scale 3` writes `_3240p`).

## Help videos

A help video is one task, shown in the real app, tied to the docs page it
explains (`help/<name>/script.json` names it under `docs`). It is not
animated from screenshots: Playwright drives a real `exuvia` and a real
shell while the camera films them, so when the UI changes, the video is
recorded again by running its script, not by hand.

| | |
|---|---|
| `help/<name>/script.json` | the narration: one segment per beat, in order, with the pause after each and the chapters |
| `help/<name>/video.mjs` | the actions: `beat(id, fn)` per segment, the clicks and typing that line describes |
| `help/<name>/audio/timings.json` | each line's length as last voiced; the voices themselves are not in git |
| `help/tools/record.mjs` | records a video: runs `video.mjs`, films it, and puts the narration under it |
| `help/tools/studio.mjs` | the camera (Chrome's screencast, one page at a time), the pointer, typing, the beat clock |
| `help/tools/terminal.py`, `terminal.html` | a real terminal: bash in a pseudo-terminal, drawn with xterm.js |
| `help/tools/cursor.js` | the pointer, click rings and keycaps drawn into each page (headless Chrome draws none) |
| `help/tools/card.html`, `card.js` | the title card a video opens and closes on: its words, and a drawing in the overview film's dots |

How the picture keeps to the voice: `beat(id, fn)` starts a line, runs its
actions while it is said, and ends when both the line (and its pause) and
the actions are done. A run or the agent may take longer than the line; the
picture goes on and the next line waits for it. The moment each beat started
is written to `out/help/<name>/timeline.json`, and `tools/audio.py` lays each
voice file there, so the sound follows the picture. `said(phrase, { lead })`
waits for a word of the current line (estimated from where it sits in the text,
optionally `lead` seconds ahead), pointer actions (`click`, `hover`, `point`,
`move`) accept `{ on: phrase }` to glide ahead so the click lands right on the
spoken word, and `fast(4, fn)` plays a long wait four times faster, with a
badge saying so.

Everything on screen is real. Commands run in bash with a fresh home folder
(`/tmp/exuvia-<name>`, so the paths exuvia prints stay short) and uv's own
cache; `uvx exuvia` there is the release on PyPI, which every merge to
`main` that touches the package publishes. The browser is 1280x720 at 3x,
so the recording is 3840x2160 with text that reads on a phone (1.5x for
a draft), and dark, as every help video is. The whole browser is told the scale
(`--force-device-scale-factor`): headless Chrome's screencast otherwise sends
frames at the layout's size, 1280x720, whatever the page's scale.
A bug that shows on camera is filed as an issue and
left showing, not hidden by the script.

`s.card({ kicker, title, url, art })` is a title card. `art` is what its dots
draw: `mark` (exuvia's, without one), `graph` or `earth`. A card is not filmed
live, as its dots are drawn too slowly for that in 4K: once the take is over,
`drawCards` renders it a frame at a time for as long as it was on screen.

`getting-started` asks the built-in agent for a project and films what it
makes, so every take is different: look through one before it is published.
Its script finds the files the agent wrote on disk, and stops with an error
when one it needs is not there.

`deploy-free` puts that project (`examples/quakes`) online. The deploy it
shows is a real one, of `.github/workflows/deploy-quakes.yml`; the new
repository and its secrets are acted out by `deploy-free/standin/gh`, and
labelled on screen. It needs `EXUVIA_QUAKES_URL`, the address at the end of
that workflow's deploy step.

### Recording one

Needs ffmpeg, a Chrome (or `CHROME_PATH`), `uv` and Python 3, and network
access to PyPI. A video that turns the agent on uses OpenRouter, and the
voice uses ElevenLabs, both through a proxy that adds the keys, as for the
overview. Without the proxy, `ELEVENLABS_API_KEY` in the environment voices
the lines, and `OPENROUTER_API_KEY` in the environment of `record.mjs`
reaches the workbench the video starts (a project's `.env` never replaces a
variable that is already set), so the agent answers.

```bash
cd video
bun install
python tools/check.py help voice                               # is everything here? Add agent or hub for a video that needs them
node help/tools/record.mjs getting-started --draft --stills    # silent, timed from estimates: out/help/getting-started-draft.mp4
python tools/audio.py --script help/getting-started/script.json --dry-run   # the characters the voice would cost
python tools/audio.py --script help/getting-started/script.json voice       # voices every line, and pays for each
node help/tools/record.mjs getting-started                     # out/help/getting-started_4k.mp4 and _4k.srt
```

A finished take is 4K (3840x2160), from the same 1280x720 layout, and a
`--draft` is 1080p. A 4K take's files carry `_4k` in their
names (`out/help/getting-started_4k.mp4`, `_4k.srt`, `_4k-chapters.txt`), so
they can't be mistaken for 1080p ones (`--scale 1.5`); any other scale is named
by its height (`_1440p`, `_720p`). Chrome films 1080p live at about 40
frames a second but 4K at about 12, so a 4K take is filmed three times
slower: the pointer, the typing, every pause and the page's CSS animations
run at a third of their speed, and the beat clock plays it back at speed
(about 35 frames a second). What the app does on its own (a run, the agent,
a toast's timer) keeps its real pace while filming, so it looks three times
quicker on screen. `--slow N` sets the factor. A 4K take takes about three
times its length to film, and its frames need several gigabytes of disk
until the mp4 is made.

Each take also writes `out/help/<name>-chapters.txt`, YouTube's chapter
list (`M:SS title`, from 0:00), from the times its beats really started: a
segment of `script.json` with a `chapter` title starts one. It warns when two
chapters are less than ten seconds apart, which YouTube refuses.

`--draft` needs no voice, so the wording and the actions can be settled
before any is paid for. `--stills` also writes a frame per beat to
`out/help/<name>-stills/`. `audio.py voice` voices every line
again, changed or not: after changing one, name it (`audio.py --script … voice build`).

A new video is a folder in `help/` with a `script.json` and a `video.mjs`
that exports `async function film(studio, { stage })`; `getting-started`
shows the pieces.

A video of a change that isn't released yet runs the checkout instead of
`uvx exuvia`: `project-docs`, `timeline`, `fork`, `ask-why`, `files`, `editable-tables` and `view-chat` read the command from
`EXUVIA` (`EXUVIA="uv run --project /path/to/exuvia exuvia"`, after `mise
run ui-build` there). Those seven start exuvia off camera and show no
terminal, so they also record on Windows; the terminal is bash in a
pseudo-terminal, which Windows doesn't have (see
[Recording in a container](#recording-in-a-container)).

`kalshi` films `examples/kalshi` on invented data, as Kalshi's Developer
Agreement forbids sharing its own: a copy of the project asks
`kalshi/market.mjs`, on this machine, in place of Kalshi, and a label on every
page says "Made-up data". Never film that example on real markets or a real
account.

Two people signed in at once each get a browser window of their own:
`studio.window({ label })` is a context with its own cookies, its pages
made with `newPage(url, { context })`, and the label names whose window
is on screen. `studio.window({ label, headers })` also sends `headers`
with each of the window's requests: `fork` runs `exuvia hub` with
`EXUVIA_AUTH=headers` and no proxy in front, and each window says who
its person is the way a sign-in proxy would (`fork/hub.mjs`), so it needs
no Docker; `editable-tables` and `view-chat` do the same. The hub videos (`deploy-hub`, then `team` and `data-api`,
which start from the hub `deploy-hub` ends with, `deploy-hub/hub.mjs`)
run `deploy/compose.yaml` for real, so they need a running Docker daemon
with Compose, and the network to pull the published images.

### A film of a view: `climate-warming`

`help/climate-warming` is not a recording. It is a film like the overview, a
page that is a pure function of time, and its globe is the demo's own:
`film/film.ts` imports the engine, shaders, colours and data code of
`examples/climate_warming/views/living_planet` and moves the camera itself,
so a change to the view is in the next render. Around the globe it shows real
footage, which `capture.mjs` takes: the workbench running the graph, and the
published page's controls and explore mode, filmed on a clock it steps frame
by frame, so a machine without a graphics card films it smoothly too.

```bash
# in the repo root: a clean copy of the project, served, for its first run
cp -r examples/climate_warming /tmp/climate && uv run exuvia serve /tmp/climate --port 7431
# in video/, while it is served
node help/climate-warming/capture.mjs run http://127.0.0.1:7431
# then its published page, from the repo root, and from video/ the rest of the footage (about five minutes)
uv run exuvia publish-view /tmp/climate living_planet --chrome none --no-precompress --out /tmp/climate-page
node help/climate-warming/capture.mjs page /tmp/climate-page

python tools/audio.py --script help/climate-warming/script.json   # narration, music and mix, as for the overview
node tools/render.mjs --film climate-warming --stills scenes      # out/help/stills/
node tools/render.mjs --film climate-warming --workers 4   # out/help/climate-warming_4k.mp4, .srt and -chapters.txt
```

A script's `voice_id` picks its narrator (Matilda without one; this film has
George). A script in `help/` with a `lead` is a film: `audio.py` lays its lines end
to end, and its `music` is the prompt for its own score. `--poster` also
writes the video's poster for the site.

With `one_take` the whole narration is read in one request and cut apart at the
silences between the lines, so the voice doesn't shift from line to line;
changing one line voices them all again. `music_at` is when the music starts, in
seconds. The published film keeps the picture that `audio/timings.json` was
written for: its later narration was laid at the same starts with `--timeline`,
so making the narration again moves the scenes by a few tenths of a second.

The film also has a silent loop, for wherever a moving picture of the globe is
wanted. Its last second fades into its first:

```bash
node tools/render.mjs --film climate-warming --clip loop
ffmpeg -i out/help/climate-warming-loop.mp4 -filter_complex \
  "[0]split[a][b];[a]trim=1:15,setpts=PTS-STARTPTS[a];[b]trim=0:1,setpts=PTS-STARTPTS[b];[a][b]xfade=duration=1:offset=13,scale=1600:900" \
  -an -c:v libx264 -preset veryslow -crf 27 -pix_fmt yuv420p -movflags +faststart out/help/climate-warming-seamless.mp4
```

### And another: `nyc-taxi`

`help/nyc-taxi` is made the same way from `examples/nyc_taxi/views/drawn_by_cabs`:
`film/film.ts` moves that view's camera and the clock of its Friday, and
`capture.mjs` films the graph's real run and the published page's "Pick a
corner". The steps are the ones above, with these names:

```bash
cp -r examples/nyc_taxi /tmp/nyc && uv run exuvia serve /tmp/nyc --port 7441
node help/nyc-taxi/capture.mjs run http://127.0.0.1:7441
uv run exuvia publish-view /tmp/nyc drawn_by_cabs --chrome none --no-precompress --out /tmp/nyc-page
node help/nyc-taxi/capture.mjs page /tmp/nyc-page
```

Signs, numbers and the minute of the day follow the words of the narration
(`word("shift", "a third")`), so changing a line in `script.json` that the film
listens for stops the render with the word it misses. The numbers on screen are
computed from the data; the ones that are spoken are checked by hand when the
script or the data changes.

### A page of reports: `sec-research`

`help/sec-research` is made the same way from `examples/sec_research`. The same 144
reports are on screen from start to end: sheets of paper with their own text, then
the squares of the page's grid, then the passages of the search index. `data.py`
takes all of it from a copy of the project that has run, `capture.mjs` films the
graph's real run and the published page, and `film/film.ts` stops with an error when
the numbers that are spoken no longer match the data.

It needs the font P052 (`apt install fonts-urw-base35`), Palatino's free twin, for the
page's own look. The search index needs an OpenRouter key and costs about ten cents;
behind a proxy that adds the key, any placeholder will do as its value. The SEC wants an
address to write to: use a project address, not a person's.

```bash
# in the repo root: a clean copy of the project, with its two variables, served
cp -r examples/sec_research /tmp/sec
uv run exuvia env set SEC_CONTACT --plain /tmp/sec && uv run exuvia env set OPENROUTER_API_KEY /tmp/sec
uv run exuvia serve /tmp/sec --port 7451
# in video/, while it is served, for its first run
node help/sec-research/capture.mjs run http://127.0.0.1:7451
node help/sec-research/capture.mjs nodes http://127.0.0.1:7451      # edits a step of that copy, on camera
# in the repo root: the tables (two minutes), then the published page
OPENROUTER_API_KEY=... uv run --with umap-learn python video/help/sec-research/data.py /tmp/sec
uv run exuvia publish-view /tmp/sec company_worries --chrome none --no-precompress --out /tmp/sec-page
# in video/
node help/sec-research/capture.mjs page /tmp/sec-page
python tools/audio.py --script help/sec-research/script.json
node tools/render.mjs --film sec-research --workers 4 --poster
```

"About nine in ten" is measured by `data.py` over the 200 questions in `questions.txt`:
89% of an exact search's top ten are in the twelve groups a search opens (81% for short
phrases). "Ninety-six percent of the squares" is from the example's README.

### An upright one, for a feed: `notebook-molt`

`help/notebook-molt` is just under a minute at 1080x1350 (`size` in its `script.json`),
made to be read with the sound off: it has no narration, only a quiet bed, and its headlines and
the length of each scene are in `script.json`. A notebook cracks like a shell,
and its dots, the overview film's own (`src/shapes.js`, `src/light.js`), become
files in a graph. The notebook is drawn. What comes after it is filmed by
`capture.mjs`: Claude Code adding a node to `examples/climate_warming` (`claude`
has to be signed in), that node's chart and runs, the live climate app, its
outputs in a bucket (`lake`) and a hub with people on it (`team`; the head of
`capture.mjs` says how to set up those two).

```bash
mkdir /tmp/molt && cp -r ../examples/climate_warming /tmp/molt/      # a new copy for each take: exuvia remembers the last one's node
uvx exuvia run /tmp/molt/climate_warming && uvx exuvia serve /tmp/molt/climate_warming --port 7461
node help/notebook-molt/capture.mjs agent /tmp/molt                  # in a second terminal, with the workbench still up
node help/notebook-molt/capture.mjs runs
node help/notebook-molt/capture.mjs page
python help/notebook-molt/sound.py                                   # music and the crack, from ElevenLabs, and the mix
node tools/render.mjs --film notebook-molt --draft                   # without --draft, 2160x2700
```

`--cut short` renders the same film at 9:16 for a YouTube Short, to
`out/help/notebook-molt-short_4k.mp4`. Its size is in `cuts` in `script.json`,
and `film.ts` lowers everything a little so that nothing that matters is under
YouTube's title at the foot or its buttons at the right.

A feed plays it muted, so it has to work without the sound; the music is for
whoever turns it on. `sound.py music` asks for another take of it.

### An awards night: `the-sloppies`

`help/the-sloppies` is the awards of [The Sloppies](https://slop.exuvia.run/), 2026: two hosts, five winners, a
countdown and the Diamond. All of it is drawn in SVG by `film/` (`cast.ts` the hosts, `set.ts` the theatre, `art.ts` our
own drawing of each project, `page.ts` the page's statuette and wolf), and no maker's artwork is in it. Two voices read
it: `voices` in its `script.json` names them, `who` says whose line it is, and `say` spells a name the way it sounds and tells the voice how to act (`[whispering]`). `tempo` hurries a line along.

`sound.py` is the score, written note by note and played by FluidSynth on the FluidR3 soundfont (MIT), the applause and
the fireworks, the mix, the captions, and `audio/levels.json`, which moves the hosts' mouths. No music is bought.

```bash
apt install fluidsynth fluid-soundfont-gm && pip install mido numpy scipy
python tools/audio.py --script help/the-sloppies/script.json     # the voices
python help/the-sloppies/sound.py                                # always after audio.py, which writes a mix of its own
node tools/render.mjs --film the-sloppies --workers 4            # about half an hour
```

The render stops when a winner is no longer in `awards.json`. The figures, spoken and on screen, are the page's of
28 December 2026: check them there before making it again.

### Which machine records which

| Videos | Need | Windows | Linux, macOS | The container |
|---|---|---|---|---|
| `project-docs`, `timeline`, `fork`, `ask-why`, `files`, `editable-tables`, `view-chat` | Chrome | yes | yes | yes, with `uvx exuvia` (the checkout isn't in it) |
| `kalshi` | Chrome, and the checkout, whose example it copies | not tried | yes | no: the checkout isn't in it |
| `getting-started`, `exploring-data`, `history`, `schedules`, `views` | a terminal | no | yes | yes |
| `own-agent` | a terminal, and `claude` signed in | no | yes | yes, after `claude /login` in it once |
| `deploy-free` | a terminal, and `EXUVIA_QUAKES_URL` | no | yes | yes |
| `deploy-hub`, `team`, `data-api` | Docker with Compose | no | yes | no: it has no Docker |

### A film of an analysis: `inflation-forecast`

`help/inflation-forecast` scores banks' forecasts of US inflation against the prediction
market Kalshi, drawn on one canvas by `film/film.ts`, then shows the project that did it:
`examples/inflation_forecast`. Every number is that project's (`data.py` writes
`film/data.json` from a copy that has run), and the film stops with an error when a spoken
one no longer matches. `capture.mjs` films the real run and the published view. The code
on screen is read from the project's files, so a change to it is in the next render.

It shows real Kalshi data by the owner's decision, for this film and its live demo only:
`kalshi` stays on invented data.

```bash
# in the repo root: a clean copy of the project, served
cp -r examples/inflation_forecast /tmp/inflation && uv run exuvia serve /tmp/inflation --port 7461
# in video/, while it is served, for its first run: about ten minutes, most of it Kalshi's rate limit
node help/inflation-forecast/capture.mjs run http://127.0.0.1:7461
# in the repo root: the numbers, then the published view
uv run python video/help/inflation-forecast/data.py /tmp/inflation
uv run exuvia publish-view /tmp/inflation scoreboard --chrome none --no-precompress --out /tmp/inflation-page
# in video/
node help/inflation-forecast/capture.mjs app /tmp/inflation-page
python tools/audio.py --script help/inflation-forecast/script.json
node tools/render.mjs --film inflation-forecast --workers 4 --poster
```

### How to do deep research: `privacy-laws`

`help/privacy-laws` says what exuvia is, then how to do deep research with it and when a single agent is enough, with
`examples/privacy_laws`. It is one canvas like the film above, with the real workbench, agent and page in it. `data.py`
takes the answers from the example. The costs that are spoken are the example's README's: check them there. It needs the
font P052 (`apt install fonts-urw-base35`).

Each part is filmed from a project of its own. What was prepared for the camera is said on screen:

- **quakes**: a copy of `examples/quakes` that has not run.
- **empty**: a folder with no nodes, and a key. `build` asks the real agent, which writes the boxes and doesn't run them
  (about $0.04).
- **clean**: a copy of `examples/privacy_laws`, after its run.
- **planted**: in `data/findings.parquet`, Oregon's `cure_days` is `30` with the repealed sentence as its quote, and Oregon
  is taken out of `data/judged.parquet`. Run it with a key: the reviewer has to dispute it (about $0.15).
- **changed**: a copy that has run, in which the state of the node `changes` says `30` for `Oregon cure_days`. Run `changes`
  again and it writes the post.
- **ten**: ten states in `nodes/states.py` and in `data/findings.parquet`, no rows in `data/judged.parquet`, a key, and in
  `nodes/judged.py` `AT_ONCE = 2`, `retries=0` and a low `SPEND`. Run `findings` first. `stop` pays for model calls (about $0.55).

```bash
uv run python video/help/privacy-laws/data.py
# in video/, each project served by `exuvia serve`
node help/privacy-laws/capture.mjs intro <quakes> <its folder>
node help/privacy-laws/capture.mjs build <empty>
node help/privacy-laws/capture.mjs research <clean>
node help/privacy-laws/capture.mjs quotes <clean>
node help/privacy-laws/capture.mjs answers <clean>
node help/privacy-laws/capture.mjs verdicts <planted>
node help/privacy-laws/capture.mjs correct <planted>     # once: it saves the correction
node help/privacy-laws/capture.mjs post <changed>
node help/privacy-laws/capture.mjs stop <ten>
node help/privacy-laws/capture.mjs log <ten>
node help/privacy-laws/capture.mjs page https://exuvia.run/demos/privacy-laws
python tools/audio.py --script help/privacy-laws/script.json
node tools/render.mjs --film privacy-laws --workers 4
# the thumbnail is a drawing of its own, not a frame, so no --poster
node tools/render.mjs --film privacy-laws --stills -1 --dir poster
ffmpeg -y -i out/help/poster/*.png -vf scale=1280:720 -q:v 2 ../site/src/assets/videos/privacy-laws.jpg
```

### Recording in a container

On Windows, the videos that film a terminal record in a Linux container:
`Containerfile` here is Debian with Node, Chromium (as `CHROME_PATH`),
ffmpeg, Python, uv, bun and Claude Code, and the Noto fonts the terminal
needs (without Noto Sans Symbols 2, Claude Code's `⏵⏵` status line is
boxes on camera). `tools/container.mjs` builds the image the first time it
is used and runs a command in it, with this folder mounted at `/video`, so a
take's files land in `out/` here as they would on Linux. It takes Podman,
or Docker where there is no Podman (`CONTAINER_ENGINE` names either), and
the machine's Node or Bun:

```bash
cd video
node tools/container.mjs claude /login                         # once: the sign-in own-agent's `claude` uses
node tools/container.mjs node help/tools/record.mjs own-agent --draft
node tools/container.mjs node help/tools/record.mjs own-agent
node tools/container.mjs                                       # a shell in it
node tools/container.mjs --build                               # the image again (a newer Claude Code, say)
```

Two volumes outlive each run: `exuvia-video-modules`, the container's own
`node_modules` (installed with bun on each start, quickly once it is
there), and `exuvia-video-claude`, its `/root/.claude`, where the sign-in
stays. `ELEVENLABS_API_KEY` and `OPENROUTER_API_KEY` go in when they are
set outside, so `audio.py` runs in it too. The container has
`--shm-size=2g`, as Chromium needs more shared memory than the default.

### Uploading

Upload from the repo root with `uv run scripts/youtube_upload.py <name>`
(see `video/AGENTS.md` for `--auth`, `--dry-run`, `--update`, and
`--captions`). It picks `out/help/<name>_4k.mp4` (or
`~/Videos/<name>_4k.mp4`), uploads the sibling `.srt` as English captions,
appends `-chapters.txt` to the description, and sets
`site/src/assets/videos/<name>.jpg` as the thumbnail.
