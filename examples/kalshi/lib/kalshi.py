"""Read Kalshi's API: market data without a key, your account with one. Only ever sends GET."""

from __future__ import annotations

import base64
import os
import random
import time

import httpx

HOSTS = {
    "production": "https://external-api-read.kalshi.com",
    "demo": "https://external-api-read.demo.kalshi.co",
}
ROOT = "/trade-api/v2"
KEY_ID, PRIVATE_KEY = "KALSHI_API_KEY_ID", "KALSHI_PRIVATE_KEY"
WHERE = "in Settings → Manage variables"
# Kalshi limits requests without a key by IP address, which a cloud's machines share, so be patient.
PATIENCE = 180


class KalshiError(RuntimeError):
    pass


def has_key() -> bool:
    """Whether the project has a key. Half of one is a mistake worth stopping for."""
    missing = [name for name in (KEY_ID, PRIVATE_KEY) if not os.environ.get(name, "").strip()]
    if len(missing) == 1:
        raise KalshiError(f"{missing[0]} is not set. Kalshi needs both {KEY_ID} and {PRIVATE_KEY}: add it {WHERE}.")
    return not missing


def _signed(path: str) -> dict[str, str]:
    """The three headers Kalshi asks for: https://docs.kalshi.com/getting_started/api_keys"""
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    if not has_key():
        raise KalshiError(f"Add {KEY_ID} and {PRIVATE_KEY} {WHERE}.")
    # A key kept on one line of a .env file has its line breaks written as \n.
    pem = os.environ[PRIVATE_KEY].strip().replace("\\n", "\n")
    try:
        key = serialization.load_pem_private_key(pem.encode(), password=None)
    except (ValueError, TypeError):
        raise KalshiError(
            f"{PRIVATE_KEY} is not a private key. Load the whole file Kalshi gave you, "
            f"with its BEGIN and END lines, {WHERE}."
        ) from None
    stamp = str(int(time.time() * 1000))
    message = f"{stamp}GET{path}".encode()
    if isinstance(key, Ed25519PrivateKey):
        signature = key.sign(message)
    else:
        pss = padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.DIGEST_LENGTH)
        signature = key.sign(message, pss, hashes.SHA256())
    return {
        "KALSHI-ACCESS-KEY": os.environ[KEY_ID].strip(),
        "KALSHI-ACCESS-TIMESTAMP": stamp,
        "KALSHI-ACCESS-SIGNATURE": base64.b64encode(signature).decode(),
    }


def get(path: str, *, account: str | None = None, **query) -> dict:
    """One GET. `account` ("production" or "demo") signs it with the project's key for that environment."""
    host = HOSTS.get(account or "production")
    if host is None:
        raise KalshiError(f"kalshi_env is {account!r}. Use production or demo.")
    give_up = time.monotonic() + PATIENCE
    longest = 1.0
    while True:
        # Signed again on every try: Kalshi takes a signature for 30 seconds only.
        headers = _signed(ROOT + path) if account else {}
        r = httpx.get(host + ROOT + path, params=query, headers=headers, timeout=30)
        if (r.status_code != 429 and r.status_code < 500) or time.monotonic() > give_up:
            break
        time.sleep(float(r.headers.get("retry-after") or random.uniform(0.3, longest)))
        longest = min(longest * 1.5, 6)
    if r.status_code == 401 and account:
        other = "demo" if account == "production" else "production"
        raise KalshiError(
            f"Kalshi did not accept the key for {account}. Check that {KEY_ID} belongs to {PRIVATE_KEY}. "
            f"If the key was made on {other}, set the kalshi_env parameter to {other}."
        )
    if r.is_error:
        raise KalshiError(f"Kalshi answered {r.status_code} to GET {path}: {r.text[:300]}")
    return r.json()


def pages(path: str, field: str, *, account: str | None = None, **query) -> list[dict]:
    """Every row of a list that comes in pages."""
    rows: list[dict] = []
    cursor = None
    while True:
        page = get(path, account=account, **query, **({"cursor": cursor} if cursor else {}))
        rows += page.get(field) or []
        if not page.get("cursor") or page["cursor"] == cursor:
            return rows
        cursor = page["cursor"]
