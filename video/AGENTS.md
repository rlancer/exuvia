# AGENTS.md

The rules for making the videos here (`README.md` in this folder says how) and
for publishing them. The rules for the repo as a whole are in `../AGENTS.md`.

## Before any work on a video: check that everything is here

Run `python tools/check.py` in `video/` first, before writing a script, filming or
rendering. (`bun install` there first if it asks for it.) It checks the tools, the
browser, disk and memory, the live site, the ElevenLabs key and the YouTube sign-in,
and says how to put right what is missing. For a help video:
`python tools/check.py help voice upload`, with `agent` when the agent answers on
camera and `hub` when it runs one.

- **If something is missing, stop and say so first**, with the fix it printed. Don't
  start and find out at the end, and don't work around it: no other voice, no
  generating in the owner's signed-in browser, unless the owner says to.
- **Keys are network secrets of the cloud environment**, so a session has them only
  when it was started in that environment. A plain chat, or a session in another one,
  has none, and cloning the repo there does not bring them. Never ask for a key in
  the chat.
- `voice_local.py` (a free voice) is for timing a draft, not for a finished video.

## Always 4K

Every finished video is 3840x2160: the one shown to the owner to approve and the one
uploaded. That is what `render.mjs` and `record.mjs` make unless told otherwise, and
their files end in `_4k`. 1080p is only for `--draft` and for looking at single
frames. YouTube cannot swap a video's file, so a 1080p upload means a second upload
and a new address.

For a phone, send a smaller copy as well, still 4K if it fits:
`ffmpeg -i <name>_4k.mp4 -c:v libx264 -crf 24 -maxrate 14M -bufsize 28M -c:a copy -movflags +faststart <name>_4k-small.mp4`.

## Publishing videos to YouTube

`README.md` here says how the videos are made. They go to the channel
@exuvia_run (`UCcV_9kEYeFa5ea-PNuRHRnQ`, "exuvia") through the YouTube Data
API v3 (`scripts/youtube_upload.py`), with YouTube Studio in Chrome as the
fallback.

### Through the YouTube Data API (`scripts/youtube_upload.py`)

Run from the repo root with `uv run scripts/youtube_upload.py` (inline
script metadata pulls `google-api-python-client` and
`google-auth-oauthlib` without changing `pyproject.toml`):

```bash
uv run scripts/youtube_upload.py --auth                      # first-time sign-in and channel check
uv run scripts/youtube_upload.py --list                      # videos, site IDs, and local _4k renders
uv run scripts/youtube_upload.py <name> --dry-run            # check files, chapters, captions, thumbnail
uv run scripts/youtube_upload.py <name>                      # upload Unlisted (default)
uv run scripts/youtube_upload.py <name> --update             # update title/description/tags on existing ID
uv run scripts/youtube_upload.py <name> --captions           # upload/replace English .srt on existing ID
uv run scripts/youtube_upload.py <name> --set-thumbnail      # upload poster thumbnail on existing ID
uv run scripts/youtube_upload.py <name> --publish            # switch an existing video to Public
```

- **Credentials live outside the repo**, in `~/.config/exuvia/` (or
  `$EXUVIA_YOUTUBE_DIR`):
  - `youtube_client.json`: Desktop app OAuth client JSON with the YouTube
    Data API v3 enabled.
  - `youtube_token.json`: written by `--auth` after a one-time browser
    sign-in (scopes: `youtube.upload`, `youtube`, `youtube.force-ssl` for
    captions). Choose **exuvia (`@exuvia_run`)** during sign-in, not a
    personal account or another brand channel. Use `--auth --reauth` to
    re-sign in. Never print or commit either file.
- **Cloud sessions (`claude.ai/code`).** In the cloud environment menu,
  choose **Edit** and add an **environment variable** (not a network
  secret — a network secret on `youtube.googleapis.com` can overwrite the
  OAuth bearer token) named `EXUVIA_YT_TOKEN_JSON` containing the JSON from
  a local `~/.config/exuvia/youtube_token.json`. `scripts/youtube_upload.py`
  reads `EXUVIA_YT_TOKEN_JSON` directly and refreshes it in memory without
  needing `youtube_client.json` on disk. If a proxy intercepts
  `youtube.googleapis.com`, set
  `EXUVIA_YT_API_ENDPOINT=https://www.googleapis.com/`.
  Note: if the Google Cloud OAuth consent screen is still in **Testing**
  mode, refresh tokens expire after 7 days (re-run `--auth --reauth`
  locally and update `EXUVIA_YT_TOKEN_JSON`, or publish the consent screen).
- **Channel verification.** Every API call checks that the token is signed
  in to `@exuvia_run` (`UCcV_9kEYeFa5ea-PNuRHRnQ`) and aborts otherwise.
- **Use the `_4k` files.** By default the script looks for
  `<name>_4k.mp4` in `video/out/` (or `video/out/help/`) and `~/Videos/`
  (picking the newer one if both exist) along with its sibling
  `<name>_4k.srt` and `<name>_4k-chapters.txt`, and never falls back to a
  non-`_4k` 1080p file. Pass `--video <path>` to point elsewhere.
- **An upright video is a Short.** YouTube makes one of any square or upright
  video of up to three minutes. The script takes one only with `--short`, so
  that a wrong file is not uploaded by mistake.
- **Defaults.** Visibility is **Unlisted** (never `--public` or
  `--publish-at` unless asked), category **Science & Technology** (`28`),
  video language **English** (`en`), not made for kids, no altered or
  synthetic content. Chapters from `<name>_4k-chapters.txt` are appended
  to the description unchanged; `<name>_4k.srt` is uploaded as the
  `English` caption track; `site/src/assets/videos/<name>.jpg` is uploaded
  as the custom thumbnail (if YouTube answers HTTP 403 because the
  channel's phone number is not verified yet, the script warns and
  continues).
- **Private lock.** If YouTube locks an upload from an unaudited API
  project to `private`, the script warns so visibility can be switched in
  YouTube Studio (Content → Visibility).
- **Leave alone** the channel's settings, monetization, end screens, cards,
  playlists and every other video.
- **Check the watch page** (`https://www.youtube.com/watch?v=<id>`): the
  title, the "Unlisted" badge, English captions playing, and the chapters
  in the progress bar. Chapters can lag the upload by more than ten
  minutes while timestamps in the description are already links.
- Report each video's title, ID and `youtu.be/<id>` link.

### Fallback: YouTube Studio in Chrome

If the API cannot be used (no local credentials, or Studio-only actions
such as picking a frame from the video when custom thumbnails are locked),
upload through YouTube Studio in Chrome (the Claude in Chrome tools):

- **Use the `_4k` files.** Finished renders are in `~/Videos` as
  `<name>_4k.mp4`, `<name>_4k.srt` and `<name>_4k-chapters.txt`. Upload
  those. A file of the same name without `_4k` is an older 1080p take whose
  captions and chapters no longer match the picture.
- **Check the channel before every upload.** The Google account in Chrome
  manages several channels and Studio opens on another one. Open
  `https://studio.youtube.com/channel/UCcV_9kEYeFa5ea-PNuRHRnQ` (the name
  under the avatar reads "exuvia"), or switch with avatar → Switch account
  → "exuvia @exuvia_run".
- **Getting the mp4 in.** `file_upload` takes under 10 MB a call, a
  `browser_batch` counts as one call, and Chrome refuses a page's `fetch`
  from `127.0.0.1`, so the video goes in as pieces:
  1. `split -b 7M -d` the mp4 into the session's scratchpad.
  2. With `javascript_tool`, add an `<input type="file">` to the Studio
     page whose `change` handler keeps each `File` in a `window` object by
     name. `file_upload` every piece to it, one piece per call.
  3. Join them: `new File(pieces, '<name>_4k.mp4', {type: 'video/mp4'})`.
     Compare its size and SHA-256 (`crypto.subtle.digest`) with the file on
     disk, inside the page: the tool blanks a hash it is asked to return.
  4. Create → Upload videos, then put the `File` on the dialog's
     `input[name=Filedata]` through a `DataTransfer` and dispatch `change`.
     Stay on the page until then: a navigation loses the pieces.
- **Details.** Title and description as given (the chapters file goes into
  the description unchanged); "No, it's not made for kids"; under Show
  more: the tags, Video language English, Caption certification "This
  content has never aired on television in the U.S.", Category "Science &
  Technology".
- **Subtitles.** Video elements → Subtitles → Add → Upload file → "With
  timing". Continue opens a native file chooser by calling `click()` on
  `#captions-file-loader`: replace that input's `click` with a no-op, press
  Continue, `file_upload` a copy of the `.srt` from the scratchpad to that
  input, then Done.
- **Visibility: Unlisted.** Never Public, scheduled or premiered unless
  asked. Save once the line at the foot of the dialog has moved on from
  "Uploading n%" to "Processing" or "Checks complete"; the processing can
  finish after the save.
- **Thumbnail.** Until the owner verifies the channel's phone number,
  Studio answers Thumbnail → Upload file with an "Unlock more on YouTube"
  dialog: cancel it (the verification is the owner's) and pick the title
  card under "Select from video". The intended 1280x720 picture is
  `site/src/assets/videos/<name>.jpg`, the site's poster for the video, for
  Upload file once custom thumbnails are allowed.
- **Leave alone** the channel's settings, monetization, end screens, cards,
  playlists and every other video. Under the description Studio says
  external links need a one-time verification to be clickable: that is the
  owner's to do, and the upload saves without it.
- **Check the watch page** (`https://www.youtube.com/watch?v=<id>`): the
  title, the "Unlisted" badge, English captions playing, and the chapters
  in the progress bar. The chapters lag the save: for more than ten
  minutes the description's timestamps are links while the bar is still
  one piece. Look again later before calling them missing.
- Report each video's title, ID and `youtu.be/<id>` link.
