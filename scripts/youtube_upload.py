# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "google-api-python-client",
#   "google-auth-oauthlib",
# ]
# ///
"""Upload exuvia's videos to the @exuvia_run channel through the YouTube Data API v3.

    uv run scripts/youtube_upload.py --auth
    uv run scripts/youtube_upload.py --list
    uv run scripts/youtube_upload.py getting-started --dry-run
    uv run scripts/youtube_upload.py getting-started                         # unlisted (default)
    uv run scripts/youtube_upload.py getting-started --public
    uv run scripts/youtube_upload.py getting-started --private
    uv run scripts/youtube_upload.py getting-started --publish-at 2026-12-20T15:00:00Z
    uv run scripts/youtube_upload.py getting-started --update
    uv run scripts/youtube_upload.py getting-started --captions
    uv run scripts/youtube_upload.py getting-started --set-thumbnail
    uv run scripts/youtube_upload.py getting-started --publish
    uv run scripts/youtube_upload.py <name> --video <name>_4k.mp4 --short    # an upright one

Run from the repo root. The name is `exuvia-overview` or a help video folder
under `video/help/<name>/` (or any name when `--video` is passed).

By default the script looks for the 4K render (`<name>_4k.mp4`) in
`video/out/` (or `video/out/help/`) and `~/Videos/`, using the newer one if
both exist, along with its matching `<stem>.srt` captions, `<stem>-chapters.txt`
chapters, and `site/src/assets/videos/<name>.jpg` thumbnail. It never silently
falls back to an older non-`_4k` file.

Defaults match `video/AGENTS.md`:
  - Channel:    exuvia (@exuvia_run, UCcV_9kEYeFa5ea-PNuRHRnQ)
  - Visibility: unlisted (never public or scheduled unless asked)
  - Category:   Science & Technology (28)
  - Language:   English (en), with English captions from the `.srt`
  - Audience:   not made for kids; no altered or synthetic content

Credentials live outside the repo, in `~/.config/exuvia/` (or
`$EXUVIA_YOUTUBE_DIR`):
  youtube_client.json  Desktop app OAuth client JSON with YouTube Data API v3
                       enabled
  youtube_token.json   written after the first browser sign-in (`--auth`):
                       choose the exuvia (@exuvia_run) channel, not a personal
                       one or another brand channel
For headless or cloud sessions (e.g. Claude Code on the web at claude.ai/code),
set the `EXUVIA_YT_TOKEN_JSON` environment variable to the contents of
`youtube_token.json` instead — no local files or browser sign-in are needed.
Neither credentials file nor environment variable is ever printed.
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
VIDEO_DIR = ROOT / "video"
SITE_VIDEOS_TS = ROOT / "site" / "src" / "lib" / "videos.ts"
POSTERS_DIR = ROOT / "site" / "src" / "assets" / "videos"
CONFIG = Path(os.environ.get("EXUVIA_YOUTUBE_DIR") or Path.home() / ".config" / "exuvia")
CLIENT = CONFIG / "youtube_client.json"
TOKEN = CONFIG / "youtube_token.json"

TOKEN_ENV = "EXUVIA_YT_TOKEN_JSON"
CHANNEL_HANDLE = "@exuvia_run"
CHANNEL_ID = "UCcV_9kEYeFa5ea-PNuRHRnQ"
CAPTION_NAME = "English"
LANGUAGE = "en"
CATEGORY_SCIENCE_TECH = "28"
CATEGORIES = {
    "27": "Education",
    CATEGORY_SCIENCE_TECH: "Science & Technology",
}
DEFAULT_TAGS = [
    "exuvia",
    "python",
    "sql",
    "duckdb",
    "data pipeline",
    "data apps",
    "ai",
]
# youtube.force-ssl is required by captions.list / captions.insert / captions.update.
SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube",
    "https://www.googleapis.com/auth/youtube.force-ssl",
]
CAPTIONS_SCOPE = SCOPES[2]
PUBLISH_AT_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


def parse_publish_at(raw: str, now: datetime | None = None) -> str:
    """Validate a UTC ISO-8601 timestamp (YYYY-MM-DDTHH:MM:SSZ) for YouTube scheduled publishing."""
    if not PUBLISH_AT_RE.match(raw):
        sys.exit(
            f"Invalid --publish-at {raw!r}: expected UTC timestamp YYYY-MM-DDTHH:MM:SSZ "
            "(for example 2026-12-20T15:00:00Z)."
        )
    try:
        when = datetime.strptime(raw, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as err:
        sys.exit(f"Invalid --publish-at {raw!r}: {err}")
    current = now or datetime.now(timezone.utc)
    if when <= current:
        sys.exit(f"--publish-at {raw!r} must be in the future (UTC).")
    return raw


def parse_site_videos(path: Path = SITE_VIDEOS_TS) -> dict[str, dict[str, str]]:
    """Extract video metadata (id, title, length, summary, docs) from site/src/lib/videos.ts."""
    if not path.is_file():
        return {}
    text = path.read_text(encoding="utf-8")
    start = text.find("export const VIDEOS = {")
    if start == -1:
        return {}
    end = text.find("} satisfies Record<", start)
    block = text[start:end] if end != -1 else text[start:]

    entry_re = re.compile(
        r'^\s*(?:"([a-z0-9-]+)"|([a-z0-9-]+))\s*:\s*\{(.*?)^\s*\},',
        re.MULTILINE | re.DOTALL,
    )
    field_re = re.compile(r'^\s*(id|title|length|summary|docs)\s*:\s*"((?:[^"\\]|\\.)*)"\s*,', re.MULTILINE)
    videos: dict[str, dict[str, str]] = {}
    for match in entry_re.finditer(block):
        key = match.group(1) or match.group(2)
        body = match.group(3)
        fields: dict[str, str] = {}
        for fmatch in field_re.finditer(body):
            fields[fmatch.group(1)] = json.loads(f'"{fmatch.group(2)}"')
        if fields:
            videos[key] = fields
    return videos


def known_video_names() -> list[str]:
    """Return `exuvia-overview` followed by every help video folder with a script.json."""
    names: list[str] = []
    if (VIDEO_DIR / "script.json").is_file():
        names.append("exuvia-overview")
    help_dir = VIDEO_DIR / "help"
    if help_dir.is_dir():
        for script in sorted(help_dir.glob("*/script.json")):
            names.append(script.parent.name)
    return names


def script_path_for(name: str) -> Path | None:
    if name == "exuvia-overview":
        p = VIDEO_DIR / "script.json"
        return p if p.is_file() else None
    p = VIDEO_DIR / "help" / name / "script.json"
    return p if p.is_file() else None


def find_4k_video(name: str, search_dirs: list[Path] | None = None) -> Path | None:
    """Find `<name>_4k.mp4` in video/out and ~/Videos, picking the newest if multiple exist."""
    if search_dirs is None:
        out_dir = VIDEO_DIR / "out" if name == "exuvia-overview" else VIDEO_DIR / "out" / "help"
        search_dirs = [out_dir, Path.home() / "Videos"]
    candidates = [d / f"{name}_4k.mp4" for d in search_dirs if (d / f"{name}_4k.mp4").is_file()]
    if not candidates:
        return None
    return max(candidates, key=lambda p: p.stat().st_mtime)


def sibling_srt(video: Path) -> Path | None:
    p = video.with_suffix(".srt")
    return p if p.is_file() else None


def sibling_chapters(video: Path) -> Path | None:
    p = video.with_name(f"{video.stem}-chapters.txt")
    return p if p.is_file() else None


def default_thumbnail(name: str) -> Path | None:
    for ext in (".jpg", ".jpeg", ".png"):
        p = POSTERS_DIR / f"{name}{ext}"
        if p.is_file():
            return p
    return None


def build_default_description(summary: str, docs: str | None) -> str:
    parts: list[str] = []
    if summary:
        parts.append(summary.strip())
    if docs:
        parts.append(f"Docs: https://exuvia.run/docs/{docs}/\nhttps://exuvia.run/")
    else:
        parts.append("https://exuvia.run/")
    return "\n\n".join(parts)


CHAPTER_START_RE = re.compile(r"^(?:0:00|00:00|0:00:00|00:00:00)\s+\S")
CHAPTER_LINE_RE = re.compile(r"^(?:\d{1,2}:)?\d{1,2}:\d{2}\s+\S")


def extract_chapters(description: str) -> str | None:
    """Extract a YouTube chapters block starting at 0:00 from a description, if present."""
    lines = description.splitlines()
    for i, line in enumerate(lines):
        if CHAPTER_START_RE.match(line.strip()):
            block = [line.strip()]
            for nxt in lines[i + 1 :]:
                stripped = nxt.strip()
                if CHAPTER_LINE_RE.match(stripped):
                    block.append(stripped)
                else:
                    break
            return "\n".join(block)
    return None


def append_chapters(description: str, chapters_text: str) -> str:
    chapters = chapters_text.strip()
    if not chapters:
        return description
    if chapters in description:
        return description
    # Avoid duplicating chapters if timestamps starting at 0:00 are already included.
    if extract_chapters(description):
        return description
    return f"{description.rstrip()}\n\n{chapters}" if description.strip() else chapters


def resolve_update_chapters(
    form: dict[str, Any],
    live_description: str,
    *,
    no_chapters: bool = False,
) -> tuple[str, str]:
    """Keep live YouTube chapters on --update when no local chapters file is present,
    unless --no-chapters was passed. Returns (description, human_status)."""
    desc = str(form["description"])
    live_chapters = extract_chapters(live_description)
    if no_chapters:
        if live_chapters and not extract_chapters(desc):
            count = len(live_chapters.splitlines())
            return desc, f"removing {count} live chapters (--no-chapters)"
        return desc, "none (--no-chapters)"
    if form.get("chapters"):
        return desc, f"from {form['chapters']}"
    if extract_chapters(desc):
        return desc, "inline in description"
    if live_chapters:
        count = len(live_chapters.splitlines())
        return append_chapters(desc, live_chapters), f"kept {count} live chapters from YouTube"
    return desc, "none (no local chapters file and none on live video)"


def load_form(name: str, args: argparse.Namespace) -> dict[str, Any]:
    site_videos = parse_site_videos()
    site_info = site_videos.get(name, {})
    spath = script_path_for(name)
    script_data = json.loads(spath.read_text(encoding="utf-8")) if spath else {}
    yt_meta = script_data.get("youtube") if isinstance(script_data.get("youtube"), dict) else {}

    if not spath and not site_info and not args.video and not args.video_id:
        available = ", ".join(known_video_names())
        sys.exit(f"Unknown video {name!r}. Known videos: {available} (or pass --video / --video-id).")

    raw_title = (
        args.title
        or yt_meta.get("title")
        or site_info.get("title")
        or script_data.get("title")
        or name
    )
    if not args.title and not yt_meta.get("title") and "exuvia" not in raw_title.lower():
        raw_title = f"{raw_title} | exuvia"

    docs = site_info.get("docs") or script_data.get("docs")
    intro_text = ""
    segments = script_data.get("segments")
    if isinstance(segments, list) and segments and isinstance(segments[0], dict):
        intro_text = str(segments[0].get("text", "")).strip()
    summary = site_info.get("summary") or intro_text

    if args.description_file:
        description = Path(args.description_file).read_text(encoding="utf-8").strip()
    elif args.description is not None:
        description = args.description.strip()
    elif yt_meta.get("description"):
        description = str(yt_meta["description"]).strip()
    else:
        description = build_default_description(summary, docs)

    if args.tags is not None:
        tags = [t.strip() for t in args.tags.split(",") if t.strip()]
    elif yt_meta.get("tags"):
        tags = [str(t).strip() for t in yt_meta["tags"] if str(t).strip()]
    else:
        tags = list(DEFAULT_TAGS)

    playlists = list(args.playlist or yt_meta.get("playlists") or [])
    category = str(args.category or yt_meta.get("category") or CATEGORY_SCIENCE_TECH)
    video_id = str(args.video_id or yt_meta.get("video") or site_info.get("id") or "")

    video_path = Path(args.video).expanduser() if args.video else find_4k_video(name)

    chapters_path: Path | None = None
    if not args.no_chapters:
        if args.chapters:
            chapters_path = Path(args.chapters).expanduser()
            if not chapters_path.is_file():
                sys.exit(f"Missing chapters file: {chapters_path}")
        elif video_path:
            chapters_path = sibling_chapters(video_path)
    if chapters_path and chapters_path.is_file():
        description = append_chapters(description, chapters_path.read_text(encoding="utf-8"))

    captions_path: Path | None = None
    if not args.no_captions:
        if args.captions_file:
            captions_path = Path(args.captions_file).expanduser()
        elif video_path:
            captions_path = sibling_srt(video_path)

    thumb_path: Path | None = None
    if not args.no_thumbnail:
        if args.thumbnail:
            thumb_path = Path(args.thumbnail).expanduser()
        else:
            thumb_path = default_thumbnail(name)

    return {
        "name": name,
        "title": raw_title,
        "description": description,
        "tags": tags,
        "playlists": playlists,
        "category": category,
        "video_id": video_id,
        "video": video_path,
        "captions": captions_path,
        "chapters": chapters_path,
        "thumbnail": thumb_path,
        "docs": docs,
    }


def validate_form(form: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    if not form["title"]:
        problems.append("Title is empty.")
    if len(form["title"]) > 100:
        problems.append(f"Title is {len(form['title'])} characters; YouTube allows at most 100.")
    if len(form["description"].encode("utf-8")) > 5000:
        problems.append("Description is over YouTube's 5,000-byte limit.")
    if any(c in form["title"] + form["description"] for c in "<>"):
        problems.append(
            "Title or description contains '<' or '>', which YouTube refuses (invalidDescription): "
            "write arrows as '->' or '→' and omit angle brackets."
        )
    tags = form["tags"]
    tag_chars = sum(len(t) + (2 if " " in t else 0) for t in tags) + max(0, len(tags) - 1)
    if tag_chars > 500:
        problems.append(f"Tags are {tag_chars} characters; YouTube allows at most 500.")
    thumb: Path | None = form["thumbnail"]
    if thumb is not None:
        if not thumb.is_file():
            problems.append(f"Missing thumbnail: {thumb}")
        elif thumb.stat().st_size > 2 * 1024 * 1024:
            problems.append(f"Thumbnail {thumb} is over YouTube's 2 MB limit.")
        elif thumb.suffix.lower() not in (".jpg", ".jpeg", ".png"):
            problems.append(f"Thumbnail {thumb} must be JPEG or PNG.")
    return problems


def probe(video: Path) -> dict[str, Any] | None:
    if not shutil.which("ffprobe"):
        return None
    out = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height,r_frame_rate:format=duration",
            "-of",
            "json",
            str(video),
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    info = json.loads(out)
    stream = info["streams"][0]
    num, den = (int(x) for x in stream["r_frame_rate"].split("/"))
    return {
        "width": stream["width"],
        "height": stream["height"],
        "fps": num / den,
        "duration": float(info["format"]["duration"]),
    }


def describe_probe(info: dict[str, Any] | None) -> str:
    if not info:
        return "ffprobe not found"
    return f"{info['width']}x{info['height']}, {info['fps']:g} fps, {info['duration']:.2f} s"


def load_env_token_info() -> dict[str, Any] | None:
    raw = os.environ.get(TOKEN_ENV, "").strip()
    if not raw:
        return None
    try:
        info = json.loads(raw)
    except json.JSONDecodeError as err:
        sys.exit(f"{TOKEN_ENV} is not valid JSON: {err}")
    if not isinstance(info, dict):
        sys.exit(f"{TOKEN_ENV} must be a JSON object (the contents of youtube_token.json).")
    return info


def credentials(reauth: bool = False):
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow

    env_info = None if reauth else load_env_token_info()
    if env_info is not None:
        creds = Credentials.from_authorized_user_info(env_info)
        if creds.valid:
            return creds
        if creds.expired and creds.refresh_token:
            creds.refresh(Request())
            return creds
        sys.exit(
            f"{TOKEN_ENV} is expired or missing a refresh_token. "
            "Re-run `uv run scripts/youtube_upload.py --auth --reauth` locally "
            f"and update {TOKEN_ENV}."
        )

    creds = None
    if TOKEN.exists() and not reauth:
        # Keep the scopes the token was actually granted; a refresh cannot expand them.
        creds = Credentials.from_authorized_user_file(str(TOKEN))
    if creds and creds.valid:
        return creds
    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
        except Exception:  # noqa: BLE001 - revoked or expired testing token falls back to interactive sign-in
            creds = None
    if not creds or not creds.valid:
        if not CLIENT.exists():
            sys.exit(
                f"No OAuth client at {CLIENT}.\n"
                "Save a Desktop app OAuth client JSON from Google Cloud (with the YouTube Data API v3 enabled)\n"
                f"at {CLIENT} (or set EXUVIA_YOUTUBE_DIR to the folder containing youtube_client.json)."
            )
        print(
            f"Opening the browser to sign in. Choose the exuvia ({CHANNEL_HANDLE}) channel, "
            "not a personal account or another brand channel."
        )
        creds = InstalledAppFlow.from_client_secrets_file(str(CLIENT), SCOPES).run_local_server(port=0)
    CONFIG.mkdir(parents=True, exist_ok=True)
    TOKEN.write_text(creds.to_json(), encoding="utf-8")
    try:
        TOKEN.chmod(0o600)
    except OSError:
        pass
    return creds


def _configure_ca_bundle() -> None:
    if not os.environ.get("HTTPLIB2_CA_CERTS"):
        ca_bundle = os.environ.get("SSL_CERT_FILE") or os.environ.get("REQUESTS_CA_BUNDLE")
        if ca_bundle and Path(ca_bundle).is_file():
            os.environ["HTTPLIB2_CA_CERTS"] = ca_bundle


def youtube(reauth: bool = False):
    _configure_ca_bundle()

    from googleapiclient.discovery import build

    creds = credentials(reauth=reauth)
    endpoint = os.environ.get("EXUVIA_YT_API_ENDPOINT")
    kwargs: dict[str, Any] = {"credentials": creds}
    if endpoint:
        kwargs["client_options"] = {"api_endpoint": endpoint}
    yt = build("youtube", "v3", **kwargs)
    mine = yt.channels().list(part="snippet,statistics", mine=True).execute().get("items", [])
    if not mine:
        sys.exit(
            f"Signed in to a Google account with no YouTube channel (expected {CHANNEL_HANDLE}).\n"
            f"Re-run with --auth --reauth (or delete {TOKEN}) and choose the exuvia ({CHANNEL_HANDLE}) channel."
        )
    channel = mine[0]
    cid = channel.get("id", "")
    title = channel.get("snippet", {}).get("title", "")
    handle = channel.get("snippet", {}).get("customUrl", "")
    if cid != CHANNEL_ID and handle.lower() != CHANNEL_HANDLE:
        sys.exit(
            f"Signed in to {title!r} ({handle or cid}), not exuvia ({CHANNEL_HANDLE} / {CHANNEL_ID}).\n"
            f"Re-run with --auth --reauth (or delete {TOKEN}) and choose exuvia ({CHANNEL_HANDLE})."
        )
    print(f"\nSigned in to {title} ({handle or cid}, id={cid}).")
    return yt, channel, creds


def snippet_body(form: dict[str, Any]) -> dict[str, Any]:
    return {
        "title": form["title"],
        "description": form["description"],
        "tags": form["tags"],
        "categoryId": form["category"],
        "defaultLanguage": LANGUAGE,
        "defaultAudioLanguage": LANGUAGE,
    }


def find_playlist(yt, title: str) -> str | None:
    token = None
    while True:
        res = yt.playlists().list(part="snippet", mine=True, maxResults=50, pageToken=token).execute()
        for item in res.get("items", []):
            if item["snippet"]["title"] == title:
                return item["id"]
        token = res.get("nextPageToken")
        if not token:
            return None


def ensure_playlist(yt, title: str) -> str:
    found = find_playlist(yt, title)
    if found:
        return found
    print(f"Creating public playlist {title!r}")
    res = (
        yt.playlists()
        .insert(
            part="snippet,status",
            body={
                "snippet": {"title": title, "defaultLanguage": LANGUAGE},
                "status": {"privacyStatus": "public"},
            },
        )
        .execute()
    )
    return res["id"]


def add_to_playlist(yt, pid: str, vid: str, title: str) -> None:
    from googleapiclient.errors import HttpError

    for tries in range(6):
        try:
            yt.playlistItems().insert(
                part="snippet",
                body={
                    "snippet": {
                        "playlistId": pid,
                        "resourceId": {"kind": "youtube#video", "videoId": vid},
                    }
                },
            ).execute()
            print(f"  playlist: added to {title!r}")
            return
        except HttpError as err:
            if err.resp.status not in (404, 409, 500, 503) or tries == 5:
                print(f"  playlist: could not add to {title!r} (HTTP {err.resp.status}); add it in Studio.")
                return
            time.sleep(5 * (tries + 1))


def upload_video(yt, video: Path, body: dict[str, Any]) -> str:
    from googleapiclient.errors import HttpError
    from googleapiclient.http import MediaFileUpload

    media = MediaFileUpload(str(video), mimetype="video/mp4", chunksize=8 * 1024 * 1024, resumable=True)
    req = yt.videos().insert(part="snippet,status", body=body, media_body=media)
    response, tries = None, 0
    while response is None:
        try:
            status, response = req.next_chunk()
            if status:
                print(f"  uploaded {status.progress() * 100:.0f}%")
        except HttpError as err:
            if err.resp.status not in (500, 502, 503, 504) or tries >= 5:
                raise
            tries += 1
            print(f"  server error {err.resp.status}, retrying ({tries}/5)")
            time.sleep(2**tries)
    return response["id"]


def set_thumbnail(yt, vid: str, thumb: Path) -> str | None:
    from googleapiclient.errors import HttpError
    from googleapiclient.http import MediaFileUpload

    mime, _ = mimetypes.guess_type(str(thumb))
    if mime not in ("image/jpeg", "image/png"):
        mime = "image/jpeg" if thumb.suffix.lower() in (".jpg", ".jpeg") else "image/png"
    try:
        yt.thumbnails().set(videoId=vid, media_body=MediaFileUpload(str(thumb), mimetype=mime)).execute()
        print(f"  thumbnail: uploaded {thumb.name}")
        return None
    except HttpError as err:
        if err.resp.status == 403:
            return (
                f"Custom thumbnails returned HTTP 403 (channel phone verification may be required). "
                f"Skipped {thumb.name}; pick a frame or verify the channel in Studio."
            )
        raise


def find_caption_track(tracks: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Return an existing English standard caption track (API-named or unnamed Studio upload)."""
    for track in tracks:
        snip = track.get("snippet", {})
        if (
            snip.get("trackKind") == "standard"
            and snip.get("language") == LANGUAGE
            and snip.get("name", "") in (CAPTION_NAME, "")
        ):
            return track
    return None


def set_captions(yt, vid: str, srt: Path) -> str | None:
    """Upload an .srt as the video's English caption track, replacing our earlier one."""
    from googleapiclient.errors import HttpError
    from googleapiclient.http import MediaFileUpload

    media = MediaFileUpload(str(srt), mimetype="application/octet-stream")
    try:
        tracks = yt.captions().list(part="snippet", videoId=vid).execute().get("items", [])
    except HttpError as err:
        if err.resp.status == 403 and b"insufficient" in err.content.lower():
            return (
                f"The YouTube token lacks the {CAPTIONS_SCOPE} scope needed for captions. "
                "Re-run with --auth --reauth, then run --captions."
            )
        raise
    existing = find_caption_track(tracks)
    if existing:
        yt.captions().update(
            part="snippet",
            body={"id": existing["id"], "snippet": {"isDraft": False}},
            media_body=media,
        ).execute()
        print(f"  captions: replaced {CAPTION_NAME!r} track from {srt.name}")
    else:
        yt.captions().insert(
            part="snippet",
            body={
                "snippet": {
                    "videoId": vid,
                    "language": LANGUAGE,
                    "name": CAPTION_NAME,
                    "isDraft": False,
                }
            },
            media_body=media,
        ).execute()
        print(f"  captions: added {CAPTION_NAME!r} track from {srt.name}")
    return None


def publicly_visible(vid: str) -> bool:
    """Check YouTube's oEmbed endpoint unauthenticated (answers 200 for public and unlisted)."""
    url = f"https://www.youtube.com/oembed?format=json&url=https://www.youtube.com/watch?v={vid}"
    try:
        with urllib.request.urlopen(url, timeout=20) as resp:
            return resp.status == 200
    except urllib.error.URLError:
        return False


def cmd_auth(reauth: bool) -> None:
    yt, channel, creds = youtube(reauth=reauth)
    stats = channel.get("statistics", {})
    token_source = f"${TOKEN_ENV}" if (not reauth and os.environ.get(TOKEN_ENV, "").strip()) else str(TOKEN)
    print(f"  token:       {token_source}")
    print(f"  videos:      {stats.get('videoCount', '?')}")
    print(f"  subscribers: {stats.get('subscriberCount', '?')}")
    granted = set(creds.scopes or [])
    if granted:
        print(f"  scopes:      {', '.join(sorted(granted))}")
        missing = [s for s in SCOPES if s not in granted]
        if missing:
            print("  WARNING: token is missing scopes:", ", ".join(missing))
            print("  Run `uv run scripts/youtube_upload.py --auth --reauth` to grant all required scopes.")
        else:
            print("  scopes:      all required upload, channel, and caption scopes present")
    else:
        print("  scopes:      not recorded in token (will be checked on API calls)")
    # Quick read-only API check: list playlists on the channel.
    playlists = yt.playlists().list(part="snippet", mine=True, maxResults=10).execute().get("items", [])
    print(f"  playlists:   {len(playlists)} found")


def cmd_list() -> None:
    site_videos = parse_site_videos()
    for name in known_video_names():
        vid = site_videos.get(name, {}).get("id", "")
        local = find_4k_video(name)
        thumb = default_thumbnail(name)
        status = f"id={vid}" if vid else "not in site/src/lib/videos.ts"
        media = str(local) if local else "no _4k.mp4 found"
        poster = thumb.name if thumb else "no poster"
        print(f"  {name:18s} {status:30s} [{poster}]  {media}")


def change_existing(form: dict[str, Any], args: argparse.Namespace) -> None:
    vid = form["video_id"]
    if not vid:
        sys.exit(f"{form['name']} has no video ID in site/src/lib/videos.ts; pass --video-id <id>.")
    yt, _, _ = youtube()
    items = yt.videos().list(part="snippet,status", id=vid).execute().get("items", [])
    if not items:
        sys.exit(f"Video {vid} was not found on {CHANNEL_HANDLE}.")
    current = items[0]

    if args.captions:
        srt: Path | None = form["captions"]
        if not srt or not srt.is_file():
            sys.exit(f"Missing captions file for {form['name']}; pass --captions-file <path>.")
        if not args.yes and input(f"Upload {srt.name} as English captions of {vid}? Type yes: ").strip().lower() != "yes":
            sys.exit("Nothing changed.")
        problem = set_captions(yt, vid, srt)
        if problem:
            sys.exit(problem)
        return

    if args.set_thumbnail:
        thumb: Path | None = form["thumbnail"]
        if not thumb or not thumb.is_file():
            sys.exit(f"Missing thumbnail for {form['name']}; pass --thumbnail <path>.")
        if not args.yes and input(f"Upload {thumb.name} as thumbnail of {vid}? Type yes: ").strip().lower() != "yes":
            sys.exit("Nothing changed.")
        problem = set_thumbnail(yt, vid, thumb)
        if problem:
            sys.exit(problem)
        return

    if args.update:
        desc, chapter_status = resolve_update_chapters(
            form, current["snippet"].get("description", ""), no_chapters=args.no_chapters
        )
        updated_form = {**form, "description": desc}
        problems = validate_form(updated_form)
        if problems:
            sys.exit("Cannot update:\n  - " + "\n  - ".join(problems))
        print(f"Update {vid}:\n  {current['snippet']['title']}\n  -> {updated_form['title']}\n  Chapters: {chapter_status}")
        if not args.yes and input("Send title, description, tags and category? Type yes: ").strip().lower() != "yes":
            sys.exit("Nothing changed.")
        yt.videos().update(part="snippet", body={"id": vid, "snippet": snippet_body(updated_form)}).execute()
        print("Updated.")
        return

    target_privacy = "public" if args.publish else args.set_privacy
    status = current["status"]
    if status.get("privacyStatus") == target_privacy:
        print(f"{vid} is already {target_privacy}.")
    else:
        print(f"Change {vid} ({status.get('privacyStatus')} -> {target_privacy}): {current['snippet']['title']}")
        if not args.yes and input(f"Set visibility to {target_privacy}? Type yes: ").strip().lower() != "yes":
            sys.exit("Nothing changed.")
        keep = {
            k: status[k]
            for k in ("embeddable", "license", "publicStatsViewable", "selfDeclaredMadeForKids", "containsSyntheticMedia")
            if k in status
        }
        yt.videos().update(part="status", body={"id": vid, "status": {**keep, "privacyStatus": target_privacy}}).execute()
    time.sleep(3)
    after = yt.videos().list(part="status", id=vid).execute()["items"][0]["status"].get("privacyStatus")
    vis_note = f"; seen from outside: {'yes' if publicly_visible(vid) else 'not yet'}" if target_privacy != "private" else ""
    print(f"  visibility: {after}{vis_note}")
    if target_privacy != "private" and after == "private":
        print("YouTube kept it private: switch it in YouTube Studio (Content -> Visibility).")
    print(f"Watch: https://youtu.be/{vid}")


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("name", nargs="?", help="video name: `exuvia-overview`, a folder in `video/help/`, or custom with --video")
    ap.add_argument("--auth", action="store_true", help="sign in (if needed) and verify the @exuvia_run token without uploading")
    ap.add_argument("--reauth", action="store_true", help="with --auth, force a fresh browser sign-in to replace the token")
    ap.add_argument("--list", action="store_true", help="list known exuvia videos, their site IDs, and local _4k files")
    ap.add_argument("--video", help="path to the mp4 file (default: newest `<name>_4k.mp4` in video/out or ~/Videos)")
    ap.add_argument("--video-id", help="existing YouTube video ID (for --update, --captions, --set-thumbnail, --publish, --set-privacy)")
    ap.add_argument("--title", help="override the video title")
    ap.add_argument("--description", help="override the video description")
    ap.add_argument("--description-file", help="read the video description from a text file")
    ap.add_argument("--tags", help="comma-separated tags")
    ap.add_argument("--category", help=f"YouTube category ID (default: {CATEGORY_SCIENCE_TECH}, Science & Technology)")
    ap.add_argument("--chapters", help="chapters text file to append to description (default: sibling `<stem>-chapters.txt`)")
    ap.add_argument("--no-chapters", action="store_true", help="do not append a chapters file (and on --update, drop any live chapters)")
    ap.add_argument("--captions-file", help="path to .srt captions file (default: sibling `<stem>.srt`)")
    ap.add_argument("--no-captions", action="store_true", help="skip uploading captions")
    ap.add_argument("--thumbnail", help="path to JPEG/PNG thumbnail (default: `site/src/assets/videos/<name>.jpg`)")
    ap.add_argument("--no-thumbnail", action="store_true", help="skip uploading a custom thumbnail")
    ap.add_argument("--playlist", action="append", help="add uploaded video to this playlist (repeatable)")
    ap.add_argument("--privacy", choices=["unlisted", "private", "public"], help="upload visibility (default: unlisted)")
    ap.add_argument("--private", action="store_true", help="upload as private (same as --privacy private)")
    ap.add_argument("--public", action="store_true", help="upload as public (same as --privacy public)")
    ap.add_argument(
        "--publish-at",
        metavar="YYYY-MM-DDTHH:MM:SSZ",
        help="schedule upload to go public at this UTC time (uploads private with status.publishAt)",
    )
    ap.add_argument("--dry-run", action="store_true", help="show the form and check files; upload nothing")
    ap.add_argument("--short", action="store_true", help="the video is an upright YouTube Short, not landscape")
    ap.add_argument("--no-wait", action="store_true", help="do not poll YouTube until processing finishes")
    ap.add_argument("--update", action="store_true", help="update title, description, tags and category on an existing video")
    ap.add_argument("--captions", action="store_true", help="upload/replace English .srt captions on an existing video")
    ap.add_argument("--set-thumbnail", action="store_true", help="upload the thumbnail on an existing video")
    ap.add_argument("--publish", action="store_true", help="make an existing video public")
    ap.add_argument("--set-privacy", choices=["unlisted", "private", "public"], help="change an existing video's visibility")
    ap.add_argument("--yes", action="store_true", help="do not prompt before modifying YouTube")
    return ap


def main(argv: list[str] | None = None) -> None:
    ap = build_parser()
    args = ap.parse_args(argv)

    if args.list:
        cmd_list()
        return
    if args.auth:
        cmd_auth(reauth=args.reauth)
        return
    if not args.name:
        ap.error("provide a video name, or pass --auth / --list")

    if args.private and args.public:
        sys.exit("Cannot combine --private and --public.")

    privacy = "private" if args.private else ("public" if args.public else (args.privacy or "unlisted"))
    publish_at = parse_publish_at(args.publish_at) if args.publish_at else None

    existing_ops = [args.update, args.captions, args.set_thumbnail, args.publish, bool(args.set_privacy)]
    if sum(bool(x) for x in existing_ops) > 1:
        sys.exit("Pass only one of --update, --captions, --set-thumbnail, --publish, --set-privacy at a time.")
    is_existing_op = any(existing_ops)

    if publish_at:
        if is_existing_op:
            sys.exit("--publish-at can only be used on a new upload.")
        if args.public or (args.privacy and args.privacy != "private"):
            sys.exit("--publish-at requires private visibility; omit --privacy or pass --private.")
        privacy = "private"

    form = load_form(args.name, args)

    if is_existing_op:
        if args.update:
            problems = validate_form(form)
            if problems:
                sys.exit("Cannot update:\n  - " + "\n  - ".join(problems))
        if args.dry_run:
            action = (
                "update metadata of"
                if args.update
                else "upload captions for"
                if args.captions
                else "upload thumbnail for"
                if args.set_thumbnail
                else f"set visibility to {'public' if args.publish else args.set_privacy} on"
            )
            print(f"Would {action} {form['video_id'] or '<missing --video-id>'}: {form['title']}")
            if args.update:
                print(f"  Description: {len(form['description'])} chars")
                if args.no_chapters:
                    ch_note = "none (--no-chapters; any live chapters on YouTube will be removed)"
                elif form["chapters"]:
                    ch_note = str(form["chapters"])
                elif extract_chapters(form["description"]):
                    ch_note = "inline in description"
                else:
                    ch_note = (
                        "none found locally (will keep live chapters from YouTube; "
                        "pass --chapters <file> to replace or --no-chapters to remove)"
                    )
                print(f"  Chapters:    {ch_note}")
            if args.captions:
                print(f"  Captions:  {form['captions'] or 'none found'}")
            if args.set_thumbnail:
                print(f"  Thumbnail: {form['thumbnail'] or 'none found'}")
            return
        change_existing(form, args)
        return

    problems = validate_form(form)
    video: Path | None = form["video"]
    if not video or not video.is_file():
        problems.insert(
            0,
            f"Missing 4K video file for {args.name!r} (looked for {args.name}_4k.mp4 in video/out and ~/Videos; "
            "or pass --video <path>).",
        )
    if args.captions_file and (not form["captions"] or not form["captions"].is_file()):
        problems.append(f"Missing captions file: {args.captions_file}")
    if problems:
        sys.exit("Not ready to upload:\n  - " + "\n  - ".join(problems))

    assert video is not None
    info = probe(video)
    upright = bool(info) and info["width"] <= info["height"]
    if info and upright != args.short:
        sys.exit(
            f"{video} is {describe_probe(info)}: "
            + ("expected upright (9:16) for --short." if args.short else "expected landscape (16:9), or pass --short.")
        )

    print(f"\n{form['name']}")
    print(f"  Title:       {form['title']}")
    first_line = form["description"].splitlines()[0][:80] if form["description"] else ""
    print(f"  Description: {len(form['description'])} chars, first line: {first_line}")
    print(f"  Chapters:    {form['chapters'] or 'none'}")
    print(f"  Tags:        {', '.join(form['tags'])}")
    print(f"  Video:       {video} ({video.stat().st_size / 1e6:.1f} MB; {describe_probe(info)})")
    if info and info["height"] < 2160:
        print(f"  WARNING:     video height is {info['height']}p (not 4K/2160p).")
    print(f"  Captions:    {form['captions'] or 'none'}")
    print(f"  Thumbnail:   {form['thumbnail'] or 'none (YouTube picks a frame)'}")
    if form["playlists"]:
        print(f"  Playlists:   {', '.join(form['playlists'])}")
    vis_label = f"{privacy} (scheduled for {publish_at})" if publish_at else privacy
    cat_label = CATEGORIES.get(form["category"], form["category"])
    print(f"  Visibility:  {vis_label}; {cat_label}; English; not made for kids; no altered or synthetic content")
    if form["video_id"]:
        print(f"\nNote: site/src/lib/videos.ts already lists video ID {form['video_id']}. Uploading makes a new video.")
    if args.dry_run:
        return

    yt, _, _ = youtube()
    confirm_vis = f"private, scheduled for {publish_at}" if publish_at else privacy
    if not args.yes and input(f"Upload to {CHANNEL_HANDLE} as {confirm_vis}? Type yes: ").strip().lower() != "yes":
        sys.exit("Nothing uploaded.")

    status_body: dict[str, Any] = {
        "privacyStatus": privacy,
        "selfDeclaredMadeForKids": False,
        "containsSyntheticMedia": False,
    }
    if publish_at:
        status_body["publishAt"] = publish_at
    body = {"snippet": snippet_body(form), "status": status_body}

    print("Uploading the video")
    vid = upload_video(yt, video, body)
    print(f"  video ID: {vid}")

    if form["thumbnail"]:
        print("Setting the thumbnail")
        problem = set_thumbnail(yt, vid, form["thumbnail"])
        if problem:
            print(f"  warning: {problem}")

    if form["captions"] and form["captions"].is_file():
        print("Uploading English captions")
        problem = set_captions(yt, vid, form["captions"])
        if problem:
            print(f"  warning: {problem}")

    for title in form["playlists"]:
        add_to_playlist(yt, ensure_playlist(yt, title), vid, title)

    if not args.no_wait:
        print("Waiting for YouTube to process", end="", flush=True)
        item: dict[str, Any] = {}
        for _ in range(90):
            items = yt.videos().list(part="snippet,status,processingDetails", id=vid).execute().get("items", [])
            item = items[0] if items else {}
            state = item.get("processingDetails", {}).get("processingStatus")
            if state in ("succeeded", "failed", "terminated"):
                break
            print(".", end="", flush=True)
            time.sleep(10)
        print()
        status = item.get("status", {})
        actual_privacy = status.get("privacyStatus")
        print(f"  title:      {item.get('snippet', {}).get('title')}")
        print(f"  processing: {item.get('processingDetails', {}).get('processingStatus', 'unknown')}")
        print(f"  upload:     {status.get('uploadStatus')}")
        print(f"  visibility: {actual_privacy}")
        if status.get("publishAt"):
            print(f"  scheduled:  {status['publishAt']}")
        if privacy != "private" and actual_privacy == "private":
            print(
                "\nYouTube locked this upload to private (unaudited API project). "
                "Switch visibility in YouTube Studio (Content -> Visibility)."
            )
        elif actual_privacy in ("public", "unlisted"):
            seen = False
            for _ in range(6):
                seen = publicly_visible(vid)
                if seen:
                    break
                time.sleep(5)
            print(f"  oEmbed ok:  {'yes' if seen else 'not yet'}")

    print(f"\nTitle: {form['title']}")
    print(f"ID:    {vid}")
    print(f"URL:   https://youtu.be/{vid}")
    print(f"Watch: https://www.youtube.com/watch?v={vid}")


if __name__ == "__main__":
    main()
