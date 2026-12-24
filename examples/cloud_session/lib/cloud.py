"""Start a Claude Code scheduled task over HTTP, and check the answer it pushes back."""

import hashlib
import json
import urllib.error
import urllib.request

MAX_TEXT = 65_536  # characters the API takes
FIELDS = ("recommendation", "first_step", "stop_condition")
UNSURE = "A session may have started: look at claude.ai/code before running this node again."


def brief_hash(brief):
    if not isinstance(brief, dict) or not isinstance(brief.get("task"), str) or not brief["task"].strip():
        raise ValueError('Push a brief like {"task": "What should we pilot?"}')
    return hashlib.sha256(json.dumps(brief, sort_keys=True).encode()).hexdigest()


def start(brief, url, token, timeout=60):
    digest = brief_hash(brief)
    if not url or not token:
        raise RuntimeError("Set ROUTINE_FIRE_URL and ROUTINE_FIRE_TOKEN as project secrets.")
    text = json.dumps({"brief_hash": digest, "brief": brief}, ensure_ascii=False)
    if len(text) > MAX_TEXT:
        raise ValueError(f"The brief is {len(text):,} characters. The API takes {MAX_TEXT:,}.")
    request = urllib.request.Request(url, data=json.dumps({"text": text}).encode(), headers={
        "Authorization": f"Bearer {token}",
        "anthropic-version": "2023-06-01",
        "anthropic-beta": "experimental-cc-routine-2026-04-01",
        "Content-Type": "application/json",
    })
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read()
    except urllib.error.HTTPError as e:
        if e.code >= 500:
            raise RuntimeError(f"The API answered {e.code}. {UNSURE}") from None
        hint = {
            401: "Generate a new token for the task.",
            404: "Check ROUTINE_FIRE_URL.",
            429: f"The hourly limit is reached. Retry after {e.headers.get('Retry-After', 'some')} seconds.",
        }.get(e.code, "Check that the task isn't paused and your account may start it.")
        raise RuntimeError(f"No session was started: the API answered {e.code}. {hint}") from None
    except OSError as e:  # a timeout, or a connection lost before the answer
        raise RuntimeError(f"No answer from the API ({e}). {UNSURE}") from None
    try:
        link = json.loads(body)["claude_code_session_url"]
    except (ValueError, KeyError, TypeError):
        raise RuntimeError(f"The API's answer had no session link. {UNSURE}") from None
    return {"brief_hash": digest, "session_url": link}


def accept(brief, answer):
    if not isinstance(answer, dict):
        raise ValueError("The answer isn't a JSON object.")
    if answer.get("brief_hash") != brief_hash(brief):
        raise ValueError("The answer is for another brief. Wait for this brief's session to push its own.")
    wrong = [f for f in FIELDS if not isinstance(answer.get(f), str) or not answer[f].strip()]
    if wrong:
        raise ValueError(f"The answer has no text for {', '.join(wrong)}.")
    return {f: answer[f].strip() for f in FIELDS}
