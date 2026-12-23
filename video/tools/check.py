"""Is everything here that making a video needs? Run this first, before any work on one.

    python tools/check.py            # everything: make a video, voice it, upload it
    python tools/check.py film       # only the parts named: film, help, voice, music, upload
    python tools/check.py help agent hub   # a help video whose agent answers, or that runs a hub

Prints a line for each need, and how to put right what is missing, and exits 1 if
anything is. It asks ElevenLabs and OpenRouter whether a key arrives with a request,
which generates nothing and costs nothing, and never prints a key. Standard library only.
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

VIDEO = Path(__file__).resolve().parent.parent
ENVIRONMENT = "claude.ai/code, the environment's settings, Network secrets"
PARTS = ("film", "help", "voice", "music", "upload", "agent", "hub")
missing = []


def need(what, fine, fix="", found=""):
    print(f"{'ok     ' if fine else 'MISSING'}  {what}{f' ({found})' if found else ''}")
    if not fine:
        missing.append(what)
        print(f"         {fix}")


def ask(url, headers=None):
    """The status and body of a GET, or None and why it got no answer."""
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "exuvia-video", **(headers or {})}), timeout=30) as response:
            return response.status, response.read(4000).decode(errors="replace")
    except urllib.error.HTTPError as error:
        return error.code, error.read(4000).decode(errors="replace")
    except OSError as error:
        return None, str(error)


def tools():
    need("ffmpeg and ffprobe", bool(shutil.which("ffmpeg") and shutil.which("ffprobe")), "Install ffmpeg.")
    need("Node", bool(shutil.which("node")), "Install Node 22 or newer.")
    need("bun", bool(shutil.which("bun")), "Install bun (bun.sh): it bundles the films.")
    ready = (VIDEO / "node_modules" / "playwright-core").is_dir()
    need("the video tools' packages", ready, "Run `bun install` in video/.")
    if ready and shutil.which("node"):
        # The films need WebGL 2 that draws in floats, which software drawing has too.
        page = (
            'import { launch } from "./tools/browser.mjs";'
            'const b = await launch({ args: ["--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"] });'
            "const p = await b.newPage();"
            'console.log(await p.evaluate(() => !!document.createElement("canvas").getContext("webgl2")?.getExtension("EXT_color_buffer_float")));'
            "await b.close();"
        )
        try:
            run = subprocess.run(["node", "--input-type=module", "-e", page], cwd=VIDEO, capture_output=True, text=True, timeout=90)
            fine, why = run.stdout.strip() == "true", (run.stderr.strip().splitlines() or ["it has no WebGL 2 with float targets"])[-1]
        except subprocess.TimeoutExpired:
            fine, why = False, "it did not start in 90 s"
        need("Chrome, drawing WebGL 2", fine, f"Install Chrome, or set CHROME_PATH to a Chromium: {why}")
    free = shutil.disk_usage(VIDEO).free / 1e9
    need("disk for a 4K render", free > 15, "Free up to 15 GB.", f"{free:.0f} GB free")
    try:
        memory = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1e9
        need("memory for a 4K render", memory > 6, "4K needs about 7 GB with two workers. Use a bigger machine, or --workers 1.", f"{memory:.0f} GB: --workers {max(1, min(os.cpu_count() or 1, int(memory // 4)))}")
    except (AttributeError, ValueError):
        pass  # Windows does not say this way
    status, why = ask("https://exuvia.run/")
    need("the live site, which is filmed", status == 200, f"Allow exuvia.run in the environment's network access: {status or why}")


def elevenlabs():
    key = os.environ.get("ELEVENLABS_API_KEY") or os.environ.get("ELEVEN_RAW_API_KEY")
    status, body = ask("https://api.elevenlabs.io/v1/user/subscription", {"xi-api-key": key or "proxy-injected"})
    # A key that may only make speech is refused here, but by name: it did arrive.
    fine = status == 200 or "missing_permissions" in body
    fix = f"No key reaches ElevenLabs from here. Add it as a network secret ({ENVIRONMENT}): website api.elevenlabs.io, header xi-api-key, no prefix. Then start a new session in that environment. Outside the cloud, set ELEVENLABS_API_KEY."
    if status is None:
        fix = f"api.elevenlabs.io does not answer: {body}. Allow it in the environment's network access."
    found = ""
    if status == 200:
        try:
            plan = json.loads(body)
            found = f"{plan['character_limit'] - plan['character_count']:,} characters left"
        except (KeyError, ValueError, TypeError):
            pass
    need("an ElevenLabs key", fine, fix, found)


def openrouter():
    status, _ = ask("https://openrouter.ai/api/v1/key", {"Authorization": f"Bearer {os.environ.get('OPENROUTER_API_KEY') or 'proxy-injected'}"})
    need("an OpenRouter key", status == 200, f"The agent on camera answers through it. Add it as a network secret ({ENVIRONMENT}): website openrouter.ai, header Authorization, prefix Bearer. Or set OPENROUTER_API_KEY.")


def youtube():
    folder = Path(os.environ.get("EXUVIA_YOUTUBE_DIR") or Path.home() / ".config" / "exuvia")
    token = os.environ.get("EXUVIA_YT_TOKEN_JSON")
    fine = (folder / "youtube_token.json").is_file()
    if token:
        try:
            fine = isinstance(json.loads(token), dict)
        except ValueError:
            fine = False
    need("the YouTube sign-in", fine, "Set the environment variable EXUVIA_YT_TOKEN_JSON on the cloud environment (AGENTS.md here says how), or run `uv run scripts/youtube_upload.py --auth` on your own machine.")
    need("uv", bool(shutil.which("uv")), "Install uv: it runs scripts/youtube_upload.py.")


asked = sys.argv[1:] or ["film", "voice", "music", "upload"]
if unknown := [part for part in asked if part not in PARTS]:
    sys.exit(f"No part called {', '.join(unknown)}.\n\n{__doc__}")
if {"film", "help"} & set(asked):
    tools()
if "help" in asked:
    need("uv, which runs exuvia on camera", bool(shutil.which("uv")), "Install uv.")
if "music" in asked:
    need("numpy and scipy", all(importlib.util.find_spec(name) for name in ("numpy", "scipy")), "Run `pip install numpy scipy`: tools/score.py makes the overview's music with them.")
if "voice" in asked:
    elevenlabs()
if "agent" in asked:
    openrouter()
if "hub" in asked:
    docker = shutil.which("docker")
    need("Docker, running", bool(docker) and subprocess.run([docker, "info"], capture_output=True).returncode == 0, "The hub videos run deploy/compose.yaml: start Docker.")
if "upload" in asked:
    youtube()
if missing:
    print(f"\n{len(missing)} missing: {', '.join(missing)}. Put these right before starting.")
    sys.exit(1)
print("\nEverything is here.")
