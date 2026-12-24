"""Unit tests for scripts/youtube_upload.py (no network or Google credentials required)."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
SCRIPT_PATH = REPO / "scripts" / "youtube_upload.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("youtube_upload", SCRIPT_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


yt_upload = _load_module()


def test_parse_publish_at() -> None:
    now = datetime(2026, 12, 19, 12, 0, 0, tzinfo=timezone.utc)
    assert yt_upload.parse_publish_at("2026-12-20T15:00:00Z", now=now) == "2026-12-20T15:00:00Z"
    for bad in (
        "2026-12-20",
        "2026-12-20T15:00:00+00:00",
        "2026-02-30T15:00:00Z",
        "2026-12-19T12:00:00Z",
        "2026-12-18T15:00:00Z",
    ):
        with pytest.raises(SystemExit):
            yt_upload.parse_publish_at(bad, now=now)


def test_parse_site_videos() -> None:
    videos = yt_upload.parse_site_videos()
    assert "exuvia-overview" in videos
    assert "getting-started" in videos
    assert "views" in videos
    assert videos["exuvia-overview"]["id"] == "IqUeOYIP2Zg"
    assert videos["getting-started"]["docs"] == "getting-started"
    assert re.fullmatch(r"[\w-]{11}", videos["views"]["id"])  # a remake gets a new ID


def test_known_video_names() -> None:
    names = yt_upload.known_video_names()
    assert names[0] == "exuvia-overview"
    assert "getting-started" in names
    assert "fork" in names
    assert "timeline" in names


def test_find_4k_video_picks_newest_and_ignores_1080p(tmp_path: Path) -> None:
    d1 = tmp_path / "out"
    d2 = tmp_path / "videos"
    d1.mkdir()
    d2.mkdir()
    # Non-4K file must never be selected automatically.
    (d1 / "views.mp4").write_bytes(b"old-1080p")
    assert yt_upload.find_4k_video("views", [d1, d2]) is None

    older = d1 / "views_4k.mp4"
    newer = d2 / "views_4k.mp4"
    older.write_bytes(b"v1")
    newer.write_bytes(b"v2")
    os.utime(older, (1_700_000_000, 1_700_000_000))
    os.utime(newer, (1_700_001_000, 1_700_001_000))
    assert yt_upload.find_4k_video("views", [d1, d2]) == newer


def test_append_chapters_idempotent() -> None:
    chapters = "0:00 Introduction\n0:45 Build a view\n"
    desc = "Walkthrough.\n\nhttps://exuvia.run/"
    merged = yt_upload.append_chapters(desc, chapters)
    assert merged.endswith("0:00 Introduction\n0:45 Build a view")
    # Calling again does not duplicate chapters.
    assert yt_upload.append_chapters(merged, chapters) == merged
    # Existing timestamps also prevent duplication.
    custom = "Summary\n\n0:00 Start\n1:00 End"
    assert yt_upload.append_chapters(custom, chapters) == custom


def test_validate_form_catches_youtube_limits(tmp_path: Path) -> None:
    good_thumb = tmp_path / "poster.jpg"
    good_thumb.write_bytes(b"\xff\xd8\xff" + b"0" * 100)
    form = {
        "title": "Building a view | exuvia",
        "description": "Clean description\n\n0:00 Intro",
        "tags": ["exuvia", "python"],
        "thumbnail": good_thumb,
    }
    assert yt_upload.validate_form(form) == []

    bad = {
        "title": "x" * 101,
        "description": "Use <tag> here " + ("a" * 5000),
        "tags": ["a" * 300, "b" * 300],
        "thumbnail": tmp_path / "missing.jpg",
    }
    problems = yt_upload.validate_form(bad)
    assert len(problems) == 5


def test_cli_list_and_dry_run(tmp_path: Path) -> None:
    res = subprocess.run(
        [sys.executable, str(SCRIPT_PATH), "--list"],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "exuvia-overview" in res.stdout
    assert "getting-started" in res.stdout

    # Dry run with explicit video, captions, chapters, and no ffprobe failure (use empty file only when ffprobe skipped).
    video = tmp_path / "fork_4k.mp4"
    srt = tmp_path / "fork_4k.srt"
    chapters = tmp_path / "fork_4k-chapters.txt"
    video.write_bytes(b"not-a-real-mp4")
    srt.write_text("1\n00:00:00,000 --> 00:00:02,000\nHello\n", encoding="utf-8")
    chapters.write_text("0:00 Introduction\n0:30 Make a copy\n", encoding="utf-8")

    # Point PATH to an empty directory so ffprobe is not invoked on the dummy file.
    env = dict(os.environ, PATH="")
    res2 = subprocess.run(
        [sys.executable, str(SCRIPT_PATH), "fork", "--video", str(video), "--dry-run"],
        cwd=REPO,
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )
    assert "Make a copy | exuvia" in res2.stdout
    assert "Visibility:  unlisted; Science & Technology" in res2.stdout
    assert str(srt) in res2.stdout
    assert str(chapters) in res2.stdout


@pytest.mark.skipif(os.name == "nt", reason="stands in for ffprobe with a shell script")
def test_cli_wants_short_for_an_upright_video_and_only_then(tmp_path: Path) -> None:
    video = tmp_path / "fork_4k.mp4"
    video.write_bytes(b"not-a-real-mp4")
    ffprobe = tmp_path / "ffprobe"

    def dry_run(size: tuple[int, int], *flags: str) -> subprocess.CompletedProcess[str]:
        found = {"streams": [{"width": size[0], "height": size[1], "r_frame_rate": "30/1"}], "format": {"duration": "59.6"}}
        ffprobe.write_text(f"#!/bin/sh\necho '{json.dumps(found)}'\n", encoding="utf-8")
        ffprobe.chmod(0o755)
        return subprocess.run(
            [sys.executable, str(SCRIPT_PATH), "fork", "--video", str(video), "--dry-run", *flags],
            cwd=REPO,
            capture_output=True,
            text=True,
            env=dict(os.environ, PATH=str(tmp_path)),
        )

    assert dry_run((3840, 2160)).returncode == 0
    assert dry_run((2160, 3840), "--short").returncode == 0
    assert "or pass --short" in dry_run((2160, 3840)).stderr
    assert "expected upright" in dry_run((3840, 2160), "--short").stderr


def test_find_caption_track_matches_named_and_studio_unnamed() -> None:
    asr = {"id": "asr1", "snippet": {"trackKind": "asr", "language": "en", "name": ""}}
    studio = {"id": "cap1", "snippet": {"trackKind": "standard", "language": "en", "name": ""}}
    named = {"id": "cap2", "snippet": {"trackKind": "standard", "language": "en", "name": "English"}}
    other = {"id": "cap3", "snippet": {"trackKind": "standard", "language": "es", "name": "Spanish"}}

    assert yt_upload.find_caption_track([asr, other]) is None
    assert yt_upload.find_caption_track([asr, studio]) == studio
    assert yt_upload.find_caption_track([asr, named]) == named


def test_load_env_token_info(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EXUVIA_YT_TOKEN_JSON", raising=False)
    assert yt_upload.load_env_token_info() is None

    monkeypatch.setenv("EXUVIA_YT_TOKEN_JSON", '{"client_id": "abc", "refresh_token": "r"}')
    assert yt_upload.load_env_token_info() == {"client_id": "abc", "refresh_token": "r"}

    monkeypatch.setenv("EXUVIA_YT_TOKEN_JSON", "not-json")
    with pytest.raises(SystemExit, match="not valid JSON"):
        yt_upload.load_env_token_info()

    monkeypatch.setenv("EXUVIA_YT_TOKEN_JSON", "[]")
    with pytest.raises(SystemExit, match="must be a JSON object"):
        yt_upload.load_env_token_info()


def test_cli_rejects_public_with_publish_at() -> None:
    res = subprocess.run(
        [
            sys.executable,
            str(SCRIPT_PATH),
            "getting-started",
            "--dry-run",
            "--privacy",
            "public",
            "--publish-at",
            "2099-01-01T15:00:00Z",
        ],
        cwd=REPO,
        capture_output=True,
        text=True,
    )
    assert res.returncode != 0
    assert "--publish-at requires private visibility" in res.stderr


def test_configure_ca_bundle(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    bundle = tmp_path / "ca.pem"
    bundle.write_text("dummy", encoding="utf-8")

    monkeypatch.delenv("HTTPLIB2_CA_CERTS", raising=False)
    monkeypatch.setenv("SSL_CERT_FILE", str(bundle))
    monkeypatch.delenv("REQUESTS_CA_BUNDLE", raising=False)
    yt_upload._configure_ca_bundle()
    assert os.environ["HTTPLIB2_CA_CERTS"] == str(bundle)

    # Does not overwrite an explicit HTTPLIB2_CA_CERTS setting.
    explicit = tmp_path / "custom.pem"
    explicit.write_text("custom", encoding="utf-8")
    monkeypatch.setenv("HTTPLIB2_CA_CERTS", str(explicit))
    yt_upload._configure_ca_bundle()
    assert os.environ["HTTPLIB2_CA_CERTS"] == str(explicit)

