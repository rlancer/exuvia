"""Where node outputs are kept.

Every successful run writes its output as a content-addressed file under the
project, ``.exuvia/artifacts/<node>/<digest>.<ext>``. By default that folder
is the only copy, and a hub export carries it.

With ``EXUVIA_ARTIFACT_STORE=s3://<bucket>/<prefix>`` the durable copy lives
in an S3-compatible object store (AWS S3, Cloudflare R2, MinIO, …) and the
local folder is only a cache:

* a run's output is uploaded as soon as the run finishes;
* a read in a process that does not have the file yet downloads it first, so
  a fresh container starts with an empty cache and fills it on demand;
* the project database records which outputs are uploaded, and a hub export
  leaves those out, so the export holds code and history but not data.

Objects are keyed ``<prefix><project>/<node>/<digest>.<ext>``. Configuration:

    EXUVIA_ARTIFACT_STORE   s3://bucket/optional/prefix
    EXUVIA_S3_ENDPOINT      e.g. https://<account>.r2.cloudflarestorage.com
                            (default: AWS, https://s3.<region>.amazonaws.com)
    EXUVIA_S3_REGION        default AWS_REGION, then the region botocore is
                            configured with (AWS_DEFAULT_REGION, the profile),
                            then us-east-1 (R2: auto)
    EXUVIA_S3_ADDRESSING    path (default) or virtual (bucket in the host name)
    EXUVIA_S3_SIGNING       hub (default): the hub signs each request with the
                            credentials below; proxy: EXUVIA_S3_ENDPOINT is a
                            signing proxy that holds them, and the hub sends
                            requests unsigned (``ProxySigning``)

The bucket's credentials are whatever botocore's default chain finds, as the
AWS CLI would (``AwsCredentials``): AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY
/ AWS_SESSION_TOKEN, AWS_PROFILE and the shared config and credentials files
(with their SSO, credential_process and assume-role profiles), web identity
(AWS_ROLE_ARN + AWS_WEB_IDENTITY_TOKEN_FILE, as IRSA sets), the ECS and EKS
Pod Identity container endpoint, and EC2 instance metadata (IMDSv2). They are
looked for when the store is first used, not when it is configured, and
temporary ones are refreshed before they expire: every request is signed with
the keys of that moment. A request S3 refuses for its credentials (an expired
token, an unknown key) makes the chain run again and is sent once more.
``CREDENTIAL_ENV`` names every variable that leads to them; node processes
start without those when a bucket is configured (pool.node_environ).

With ``EXUVIA_S3_SIGNING=proxy`` the hub has no credentials at all and never
looks for any: ``EXUVIA_S3_ENDPOINT`` is a proxy that holds them, limits what
may be asked and signs each request before passing it on to S3. The hub sends
each request with its ``x-amz-content-sha256`` and ``x-amz-date`` and no
``Authorization``.

Requests are signed with AWS Signature Version 4 over httpx (botocore only
finds the keys); only GetObject, HeadObject, PutObject, DeleteObject and
ListObjectsV2 are used.

Downloads are checked. An object is read in ranged GETs of at most
``PART_BYTES``, and each answer must name the range asked for and carry
exactly its bytes; an output, named by its content (``<sha256[:16]>.<ext>``),
must then hash to its name. A download that fails either check raises and
leaves no file, so a wrong byte never reaches a run. Parts also keep every
answer small enough for a proxy in front of the store to hold and check whole.
``PARALLEL_PARTS`` parts are in flight at once, each written to its place in
the file, so a download does not wait for one first byte per part; a part
whose connection drops, or that the store answers with a 5xx, is asked for
again (``PART_RETRIES``) before the download fails.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import os
import re
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, BinaryIO, Iterator
from urllib.parse import parse_qsl, quote, urlsplit

import httpx

EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()
ARTIFACTS_DIR = ".exuvia/artifacts/"
# The most one GET of a download asks for.
PART_BYTES = 8 * 1024 * 1024
# How many parts of one download are asked for at once.
PARALLEL_PARTS = 4
# How many more times a part is asked for after a dropped connection or a 5xx
# (S3's 503 "slow down" among them), and the first wait before that, doubling.
PART_RETRIES = 2
PART_RETRY_DELAY = 0.25
# An output's file name: the first 16 hex digits of its SHA-256, or the full
# 64-hex SHA-256 (uploaded folder files under ``.files/``), then the extension
# (including compound extensions like ``.manifest.json``).
CONTENT_NAME = re.compile(r"^([0-9a-f]{64}|[0-9a-f]{16})\.[A-Za-z0-9]+(?:\.[A-Za-z0-9]+)*$")
# Small objects kept in the in-memory cache (JSON outputs and multi-output manifests).
MEMORY_CACHE_DEFAULT_MB = 16.0
MEMORY_CACHE_ENTRY_MAX = 2 * 1024 * 1024


class ArtifactStoreError(RuntimeError):
    def __init__(self, message: str, *, kind: str = "error", status_code: int | None = None):
        super().__init__(message)
        self.kind = kind
        self.status_code = status_code


class _Transient(ArtifactStoreError):
    """An answer worth asking again for (a 5xx)."""


class _Stopped(ArtifactStoreError):
    """Another part of the same download failed: this one gave up."""


# -- signing ------------------------------------------------------------------
def _hmac(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def sigv4_headers(
    method: str,
    url: str,
    headers: dict[str, str],
    *,
    access_key: str,
    secret_key: str,
    region: str,
    payload_hash: str,
    now: dt.datetime | None = None,
    session_token: str | None = None,
    service: str = "s3",
) -> dict[str, str]:
    """``headers`` plus the SigV4 ``Authorization`` (and date/hash) headers.

    Every header passed in is signed, along with ``host``. The URL path must
    already be percent-encoded the way S3 expects (``S3Store._url`` does).
    """
    now = now or dt.datetime.now(dt.timezone.utc)
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    day = amz_date[:8]
    parts = urlsplit(url)
    out = dict(headers)
    out["x-amz-date"] = amz_date
    out["x-amz-content-sha256"] = payload_hash
    if session_token:
        out["x-amz-security-token"] = session_token
    signed = {k.lower(): " ".join(str(v).strip().split()) for k, v in out.items()}
    signed["host"] = parts.netloc
    names = sorted(signed)
    query = "&".join(
        f"{k}={v}"
        for k, v in sorted(
            (quote(k, safe="-_.~"), quote(v, safe="-_.~"))
            for k, v in parse_qsl(parts.query, keep_blank_values=True)
        )
    )
    canonical = "\n".join(
        [
            method.upper(),
            parts.path or "/",
            query,
            "".join(f"{n}:{signed[n]}\n" for n in names),
            ";".join(names),
            payload_hash,
        ]
    )
    scope = f"{day}/{region}/{service}/aws4_request"
    to_sign = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(canonical.encode()).hexdigest()])
    key = _hmac(_hmac(_hmac(_hmac(f"AWS4{secret_key}".encode(), day), region), service), "aws4_request")
    signature = hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()
    out["Authorization"] = (
        f"AWS4-HMAC-SHA256 Credential={access_key}/{scope}, SignedHeaders={';'.join(names)}, Signature={signature}"
    )
    return out


def _length(value: str | None) -> int | None:
    """A Content-Length as a byte count, or None when absent or malformed."""
    if value is None or not value.strip().isdigit():
        return None
    return int(value.strip())


# -- credentials ----------------------------------------------------------------
# What a request is signed with: access key id, secret key, session token.
Keys = tuple[str, str, str | None]

# Every variable through which botocore's default chain reaches credentials
# (botocore.credentials.create_credential_resolver and its providers): the
# keys themselves, the profile and files that hold them or say how to get
# them (SSO, credential_process, assume-role), web identity (IRSA), and the
# ECS / EKS Pod Identity container endpoint. When a bucket is configured
# these are the hub's, and node processes start without them (pool.py).
# Region and endpoint settings are not here: they reach no credential.
CREDENTIAL_ENV = frozenset({
    # EnvProvider
    "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "AWS_SECURITY_TOKEN",
    "AWS_CREDENTIAL_EXPIRATION",
    # profiles and the files they live in (SharedCredentialProvider,
    # ConfigProvider, ProcessProvider, SSOProvider, AssumeRoleProvider), the
    # old EC2 credentials file (OriginalEC2Provider) and boto 2's (BotoProvider)
    "AWS_PROFILE", "AWS_DEFAULT_PROFILE", "AWS_SHARED_CREDENTIALS_FILE", "AWS_CONFIG_FILE",
    "AWS_CREDENTIAL_FILE", "BOTO_CONFIG",
    # AssumeRoleWithWebIdentityProvider
    "AWS_ROLE_ARN", "AWS_ROLE_SESSION_NAME", "AWS_WEB_IDENTITY_TOKEN_FILE",
    # ContainerProvider: ECS task roles and EKS Pod Identity
    "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI", "AWS_CONTAINER_CREDENTIALS_FULL_URI",
    "AWS_CONTAINER_AUTHORIZATION_TOKEN", "AWS_CONTAINER_AUTHORIZATION_TOKEN_FILE",
})

# What S3 says when the keys a request was signed with are no good any more
# (or not yet known): worth finding the credentials again and asking once more.
CREDENTIAL_ERRORS = frozenset({
    "ExpiredToken", "ExpiredTokenException", "InvalidToken", "TokenRefreshRequired", "InvalidAccessKeyId",
})

NO_CREDENTIALS = (
    "no AWS credentials found for the artifact store: botocore looked in AWS_ACCESS_KEY_ID / "
    "AWS_SECRET_ACCESS_KEY, AWS_PROFILE and the shared config and credentials files, web identity "
    "(AWS_ROLE_ARN + AWS_WEB_IDENTITY_TOKEN_FILE), the ECS / EKS container endpoint and EC2 instance "
    "metadata, and none had any (README, \"Storage\")"
)


SIGNING_MODES = ("hub", "proxy")


class ProxySigning:
    """No credentials in the hub (``EXUVIA_S3_SIGNING=proxy``): the endpoint
    is a signing proxy that holds them and signs every request it passes on
    to S3, so the hub sends them unsigned, with only the payload hash and
    date the signature covers. Nothing is ever looked for, so a hub with no
    AWS settings at all never waits on instance metadata."""

    method = "proxy"

    def keys(self) -> Keys | None:
        return None

    def refresh(self, used: Keys | None) -> bool:
        return False  # the proxy's keys are its own business


class StaticCredentials:
    """Keys given outright (tests, a host that builds its own store)."""

    method = "static"

    def __init__(self, access_key: str, secret_key: str, session_token: str | None = None):
        self._keys: Keys = (access_key, secret_key, session_token or None)

    def keys(self) -> Keys:
        return self._keys

    def refresh(self, used: Keys) -> bool:
        return False  # nothing to find again


class AwsCredentials:
    """The keys botocore's default credential chain finds, as the AWS CLI
    and boto3 would, refreshed while the hub runs.

    The chain runs on first use, never on import or when the store is
    configured, so a hub without a bucket never touches it. Temporary
    credentials come back as botocore ``RefreshableCredentials``, which fetch
    new ones before the old expire; ``keys()`` is called for every request.

    A hub with no credentials anywhere fails with ``NO_CREDENTIALS`` when the
    store is first used. On a machine that is not on EC2 the chain's last
    step, instance metadata, waits up to ``AWS_METADATA_SERVICE_TIMEOUT``
    (botocore's default: 1 s, one attempt) for an answer that does not come;
    a failure is remembered for ``RETRY_AFTER_S`` so that every upload in the
    meantime does not wait again. ``AWS_EC2_METADATA_DISABLED=true`` skips
    the step.
    """

    # How long a failed search is remembered before the chain runs again.
    RETRY_AFTER_S = 30.0
    # The least time between two searches S3's refusals force (refresh).
    REFRESH_EVERY_S = 10.0

    def __init__(self, session_factory: Any = None):
        self._session_factory = session_factory
        self._lock = threading.Lock()
        self._creds: Any = None
        self._failed: tuple[float, str] | None = None
        self._forced_at: float | None = None

    def _session(self) -> Any:
        if self._session_factory is not None:
            return self._session_factory()
        import botocore.session

        return botocore.session.Session()

    def _search(self) -> Any:
        """Run the chain afresh (a new session reads the environment and the
        files again). ArtifactStoreError when it finds nothing."""
        from botocore.exceptions import BotoCoreError

        try:
            creds = self._session().get_credentials()
        except BotoCoreError as e:
            raise ArtifactStoreError(f"could not get AWS credentials for the artifact store: {e}") from e
        if creds is None:
            raise ArtifactStoreError(NO_CREDENTIALS)
        return creds

    def _current(self) -> Any:
        with self._lock:
            if self._creds is None:
                if self._failed is not None and time.monotonic() - self._failed[0] < self.RETRY_AFTER_S:
                    raise ArtifactStoreError(self._failed[1])
                try:
                    self._creds = self._search()
                except ArtifactStoreError as e:
                    self._failed = (time.monotonic(), str(e))
                    raise
                self._failed = None
            return self._creds

    @staticmethod
    def _frozen(creds: Any) -> Keys:
        try:
            f = creds.get_frozen_credentials()
        except Exception as e:  # botocore raises several kinds when a refresh fails
            raise ArtifactStoreError(
                f"could not get the artifact store's AWS credentials from {getattr(creds, 'method', '?')}: "
                f"{type(e).__name__}: {e}"
            ) from e
        return (f.access_key, f.secret_key, f.token or None)

    def keys(self) -> Keys:
        return self._frozen(self._current())

    @property
    def method(self) -> str:
        """Where the keys come from, as botocore names it (env,
        shared-credentials-file, assume-role-with-web-identity,
        container-role, iam-role, sso, ...). Runs the chain if it has not
        run yet."""
        return str(getattr(self._current(), "method", "") or "unknown")

    def refresh(self, used: Keys) -> bool:
        """S3 refused a request signed with ``used`` for its credentials:
        run the chain again (at most once every ``REFRESH_EVERY_S``). True
        when there are other keys to sign the retry with."""
        with self._lock:
            if self._creds is not None:
                try:
                    now = self._frozen(self._creds)
                except ArtifactStoreError:
                    now = used
                if now != used:
                    return True  # another request has already found new ones
            if self._forced_at is not None and time.monotonic() - self._forced_at < self.REFRESH_EVERY_S:
                return False
            self._forced_at = time.monotonic()
            try:
                self._creds = self._search()
            except ArtifactStoreError:
                return False
            return self._frozen(self._creds) != used


def _error_code(res: httpx.Response) -> str | None:
    """The ``<Code>`` of an S3 error answer (or its x-amz-error-code header)."""
    code = res.headers.get("x-amz-error-code")
    if code:
        return code.strip()
    m = re.search(rb"<Code>\s*([^<\s]+)\s*</Code>", res.content[:4096])
    return m.group(1).decode("utf-8", "replace") if m else None


# -- store --------------------------------------------------------------------
class S3Store:
    """An S3-compatible bucket (or a prefix of one) holding node outputs."""

    is_remote: bool = True

    def __init__(
        self,
        bucket: str,
        prefix: str = "",
        *,
        endpoint: str | None = None,
        region: str = "us-east-1",
        access_key: str = "",
        secret_key: str = "",
        session_token: str | None = None,
        credentials: StaticCredentials | AwsCredentials | ProxySigning | None = None,
        virtual_host: bool = False,
        transport: httpx.BaseTransport | None = None,
        part_bytes: int = PART_BYTES,
        parallel_parts: int = PARALLEL_PARTS,
    ):
        if not bucket:
            raise ValueError("an S3 artifact store needs a bucket")
        self.bucket = bucket
        self.prefix = prefix.strip("/") + "/" if prefix.strip("/") else ""
        self.endpoint = (endpoint or f"https://s3.{region}.amazonaws.com").rstrip("/")
        self.region = region
        # The keys given, or (from the environment, _from_env) botocore's chain.
        self.credentials = credentials or StaticCredentials(access_key, secret_key, session_token)
        self.virtual_host = virtual_host
        self.part_bytes = part_bytes
        self.parallel_parts = max(1, parallel_parts)
        self._has_custom_transport = transport is not None
        self.http = httpx.Client(transport=transport, timeout=httpx.Timeout(30.0, read=300.0))

    def close(self) -> None:
        self.http.close()

    def describe(self) -> str:
        return f"s3://{self.bucket}/{self.prefix}"

    def s3_uri(self, key: str) -> str:
        """Full ``s3://bucket/prefix/key`` URI for an object under this store."""
        return f"s3://{self.bucket}/{self.prefix}{key.lstrip('/')}"

    def project_uri(self, project_id: str) -> str:
        """Copyable ``s3://bucket/prefix/<project>/`` prefix for one project."""
        return f"s3://{self.bucket}/{self.prefix}{project_id.strip('/')}/"

    def supports_direct_read(self) -> bool:
        """Whether DuckDB httpfs can read objects directly over the network.
        True for both SigV4 hub signing (``s3://``) and signing proxies
        (``http(s)://``); False only when an in-process custom httpx transport
        is attached (unit-test mocks)."""
        return not self._has_custom_transport

    def duckdb_read_uri(self, key: str) -> str:
        """URI DuckDB httpfs reads for ``key``: ``s3://...`` with hub signing,
        or the signing proxy's ``http(s)://...`` URL with ``EXUVIA_S3_SIGNING=proxy``."""
        if isinstance(self.credentials, ProxySigning):
            return self._url(key)
        return self.s3_uri(key)

    def project_read_prefix(self, project_id: str) -> str:
        """Prefix matching ``duckdb_external_file_cache()`` entries for ``project_id``."""
        pid = project_id.strip("/")
        if isinstance(self.credentials, ProxySigning):
            return f"{self._bucket_url()}/{quote(self.prefix + pid + '/', safe='/-_.~')}"
        return self.project_uri(pid)

    def duckdb_config(self) -> dict[str, Any] | None:
        """Parameters for DuckDB httpfs direct reads: SigV4 S3 secret config
        (``mode='s3'``) or unsigned proxy HTTP config (``mode='http'``), or
        None when direct reads are not possible."""
        if not self.supports_direct_read():
            return None
        if isinstance(self.credentials, ProxySigning):
            fp = hashlib.blake2b(f"proxy\0{self.endpoint}\0{self.bucket}\0{self.virtual_host}".encode(), digest_size=16).hexdigest()
            return {"mode": "http", "endpoint": self.endpoint, "fingerprint": fp}
        keys = self.credentials.keys()
        if keys is None:
            return None
        access_key, secret_key, session_token = keys
        u = urlsplit(self.endpoint)
        endpoint = u.netloc + (u.path if u.path not in ("", "/") else "")
        use_ssl = u.scheme != "http"
        url_style = "vhost" if self.virtual_host else "path"
        fp = hashlib.blake2b(
            f"{access_key}\0{secret_key}\0{session_token or ''}\0{endpoint}\0{self.region}\0{use_ssl}\0{url_style}".encode(),
            digest_size=16,
        ).hexdigest()
        return {
            "mode": "s3",
            "key_id": access_key,
            "secret": secret_key,
            "session_token": session_token,
            "region": self.region,
            "endpoint": endpoint,
            "use_ssl": use_ssl,
            "url_style": url_style,
            "fingerprint": fp,
        }

    def _bucket_url(self) -> str:
        if self.virtual_host:
            u = urlsplit(self.endpoint)
            return f"{u.scheme}://{self.bucket}.{u.netloc}{u.path}"
        return f"{self.endpoint}/{self.bucket}"

    def _url(self, key: str) -> str:
        return f"{self._bucket_url()}/{quote(self.prefix + key, safe='/-_.~')}"

    def _signed(
        self, method: str, url: str, payload_hash: str = EMPTY_SHA256, headers: dict[str, str] | None = None
    ) -> tuple[dict[str, str], Keys | None]:
        """The headers to send, signed with the credentials of this moment,
        and those credentials (for ``_refused``). Behind a signing proxy
        (``ProxySigning``): only the payload hash and the date, unsigned."""
        keys = self.credentials.keys()
        if keys is None:
            return {**(headers or {}), "x-amz-date": dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ"),
                    "x-amz-content-sha256": payload_hash}, None
        access_key, secret_key, session_token = keys
        signed = sigv4_headers(
            method,
            url,
            headers or {},
            access_key=access_key,
            secret_key=secret_key,
            region=self.region,
            payload_hash=payload_hash,
            session_token=session_token,
        )
        return signed, keys

    def _refused(self, res: httpx.Response, used: Keys | None) -> bool:
        """Whether S3 refused the request for the credentials it was signed
        with (an expired token, a key it does not know) and there are new
        ones to send it again with. A HEAD answer has no body to say why: a
        400 to one counts (S3's answer to an expired or malformed token), a
        403 does not, since that is also how S3 answers a HEAD for a missing
        object when the policy grants no unconditioned s3:ListBucket. The
        body must have been read."""
        if res.status_code not in (400, 403):
            return False
        code = _error_code(res)
        if code is None and not (res.request.method == "HEAD" and res.status_code == 400):
            return False
        if code is not None and code not in CREDENTIAL_ERRORS:
            return False
        return self.credentials.refresh(used)

    def _request(self, method: str, url: str, content: bytes | None = None) -> httpx.Response:
        payload_hash = hashlib.sha256(content).hexdigest() if content is not None else EMPTY_SHA256
        for attempt in range(2):
            headers, used = self._signed(method, url, payload_hash)
            res = self.http.request(method, url, content=content, headers=headers)
            if attempt or not self._refused(res, used):
                return res
        raise AssertionError("unreachable")

    def put(self, key: str, path: Path, *, storage_class: str | None = None) -> None:
        """Upload a file as ``key``: one PutObject, streamed from disk. The
        signature covers the body's SHA-256, so the file is read twice (to
        hash it, then to send it) and never held whole. ``storage_class``:
        the object's, when not the bucket's default."""
        url = self._url(key)
        digest, size = hashlib.sha256(), 0
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                digest.update(chunk)
                size += len(chunk)
        for attempt in range(2):
            headers, used = self._signed(
                "PUT", url, digest.hexdigest(), {"x-amz-storage-class": storage_class} if storage_class else None
            )
            # A known length, not chunked: PutObject needs Content-Length.
            headers["Content-Length"] = str(size)
            with open(path, "rb") as f:
                res = self.http.request("PUT", url, content=f, headers=headers)
            if attempt or not self._refused(res, used):
                break
        if res.status_code >= 300:
            raise ArtifactStoreError(f"PUT {key} -> {res.status_code} {res.text[:200]}", status_code=res.status_code)

    def put_bytes(self, key: str, data: bytes) -> None:
        """Upload an in-memory payload (e.g. a small manifest or part) as ``key``."""
        url = self._url(key)
        payload_hash = hashlib.sha256(data).hexdigest()
        for attempt in range(2):
            headers, used = self._signed("PUT", url, payload_hash, {"Content-Length": str(len(data))})
            res = self.http.request("PUT", url, content=data, headers=headers)
            if attempt or not self._refused(res, used):
                break
        if res.status_code >= 300:
            raise ArtifactStoreError(f"PUT {key} -> {res.status_code} {res.text[:200]}", status_code=res.status_code)

    def head(self, key: str) -> dict[str, Any] | None:
        """Object metadata from one HeadObject, or None when absent (404).
        Distinguishes permission errors (401/403) from unavailable storage
        (transport errors, 5xx, missing credentials)."""
        try:
            res = self._request("HEAD", self._url(key))
        except ArtifactStoreError as e:
            raise ArtifactStoreError(str(e), kind="unavailable", status_code=e.status_code) from e
        except httpx.TransportError as e:
            raise ArtifactStoreError(f"HEAD {key}: {type(e).__name__}: {e}", kind="unavailable") from e
        if res.status_code == 404:
            return None
        if res.status_code in (401, 403):
            raise ArtifactStoreError(f"HEAD {key} -> {res.status_code}", kind="permission", status_code=res.status_code)
        if res.status_code >= 500:
            raise ArtifactStoreError(f"HEAD {key} -> {res.status_code}", kind="unavailable", status_code=res.status_code)
        if res.status_code >= 300:
            raise ArtifactStoreError(f"HEAD {key} -> {res.status_code}", status_code=res.status_code)
        return {
            "bytes": _length(res.headers.get("content-length")),
            "etag": res.headers.get("etag"),
            "last_modified": res.headers.get("last-modified"),
        }

    def exists(self, key: str) -> bool:
        res = self._request("HEAD", self._url(key))
        if res.status_code == 404:
            return False
        if res.status_code >= 300:
            raise ArtifactStoreError(f"HEAD {key} -> {res.status_code}", status_code=res.status_code)
        return True

    def get_bytes(self, key: str, *, max_bytes: int | None = None, verify_hash: bool = True) -> bytes | None:
        """Read a small object in a single GET (no separate HEAD), checking
        its content hash when named ``<sha256[:16]>.<ext>``. Returns None on
        404; raises ArtifactStoreError on error, size limit or hash mismatch."""
        url = self._url(key)
        for attempt in range(2):
            headers, used = self._signed("GET", url)
            with self.http.stream("GET", url, headers=headers) as res:
                if res.status_code == 404:
                    return None
                if res.status_code >= 300:
                    res.read()
                    if not attempt and self._refused(res, used):
                        continue
                    kind = "permission" if res.status_code in (401, 403) else "unavailable" if res.status_code >= 500 else "error"
                    raise ArtifactStoreError(
                        f"GET {key} -> {res.status_code} {res.text[:200]}", kind=kind, status_code=res.status_code
                    )
                expected_len = _length(res.headers.get("content-length"))
                if max_bytes is not None and expected_len is not None and expected_len > max_bytes:
                    raise ArtifactStoreError(f"GET {key}: {expected_len} bytes exceeds limit {max_bytes}")
                buf = bytearray()
                for chunk in res.iter_bytes():
                    buf.extend(chunk)
                    if max_bytes is not None and len(buf) > max_bytes:
                        raise ArtifactStoreError(f"GET {key}: response exceeds limit {max_bytes} bytes")
                data = bytes(buf)
                if expected_len is not None and len(data) != expected_len:
                    raise ArtifactStoreError(f"GET {key}: got {len(data)} bytes, expected {expected_len}")
                if verify_hash:
                    named = CONTENT_NAME.match(key.rsplit("/", 1)[-1])
                    if named:
                        want = named.group(1)
                        got = hashlib.sha256(data).hexdigest()[:len(want)]
                        if got != want:
                            raise ArtifactStoreError(
                                f"GET {key}: the download does not hash to its name ({got})"
                            )
                return data
        raise AssertionError("unreachable")

    def fetch(self, key: str, dest: Path) -> bool:
        """Download ``key`` to ``dest`` (atomically), in checked parts (see the
        module docstring). False when it does not exist; ArtifactStoreError
        when the store's answers do not add up to the object."""
        url = self._url(key)
        head = self._request("HEAD", url)
        if head.status_code == 404:
            return False
        if head.status_code >= 300:
            raise ArtifactStoreError(f"HEAD {key} -> {head.status_code}")
        size = _length(head.headers.get("content-length"))
        if size is None:
            raise ArtifactStoreError(f"HEAD {key} gave no Content-Length")
        dest.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=dest.parent, suffix=".part")
        os.close(fd)
        try:
            named = CONTENT_NAME.match(key.rsplit("/", 1)[-1])
            digest = self._parts(key, url, size, Path(tmp), hashed=named is not None)
            if named:
                want = named.group(1)
                got = digest.hexdigest()[:len(want)]
                if got != want:
                    raise ArtifactStoreError(f"GET {key}: the download does not hash to its name ({got})")
            os.replace(tmp, dest)
            return True
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def _parts(self, key: str, url: str, size: int, tmp: Path, hashed: bool) -> Any:
        """Fill ``tmp`` with the ``size``-byte object in parts, up to
        ``parallel_parts`` at once, each written at its own offset. Returns
        the file's SHA-256 (when ``hashed``), taken in order as each part
        lands, while later parts are still coming. The first part to fail
        stops the others and raises."""
        with open(tmp, "wb") as f:
            f.truncate(size)
        ranges = [(start, min(start + self.part_bytes, size) - 1) for start in range(0, size, self.part_bytes)]
        digest = hashlib.sha256()
        if not ranges:
            return digest
        stop = threading.Event()
        with ThreadPoolExecutor(max_workers=min(self.parallel_parts, len(ranges))) as pool:
            futures = [pool.submit(self._part, key, url, first, last, size, tmp, stop) for first, last in ranges]
            try:
                # Unbuffered: a read-ahead would keep bytes of parts not yet written.
                with open(tmp, "rb", buffering=0) as f:
                    buf = bytearray(64 * 1024)
                    for fut, (first, last) in zip(futures, ranges, strict=True):
                        fut.result()
                        if not hashed:
                            continue
                        f.seek(first)
                        left = last - first + 1
                        while left:
                            n = f.readinto(memoryview(buf)[: min(left, len(buf))])
                            if not n:
                                raise ArtifactStoreError(f"GET {key}: bytes {first}-{last} are not in the file")
                            digest.update(memoryview(buf)[:n])
                            left -= n
            except BaseException as e:
                stop.set()
                for fut in futures:
                    fut.cancel()
                pool.shutdown(wait=True)
                if isinstance(e, _Stopped):
                    # Say why: the part that failed, not one it stopped.
                    for fut in futures:
                        why = None if fut.cancelled() else fut.exception()
                        if why is not None and not isinstance(why, _Stopped):
                            raise why from None
                raise
        return digest

    def _part(self, key: str, url: str, first: int, last: int, size: int, path: Path, stop: threading.Event) -> None:
        """Bytes ``first``..``last`` of a ``size``-byte object, written at
        their offset in ``path``; asked for again after a dropped connection
        or a 5xx, up to PART_RETRIES times. ArtifactStoreError when they
        can't be had."""
        try:
            for attempt in range(PART_RETRIES + 1):
                try:
                    # A small buffer: Python 3.14's default is 128 KB, for each part in flight.
                    with open(path, "r+b", buffering=8 * 1024) as out:
                        out.seek(first)
                        self._get_part(key, url, first, last, size, out, stop)
                    return
                except (httpx.TransportError, _Transient) as e:
                    if stop.is_set():
                        raise _Stopped(f"GET {key} bytes {first}-{last}: stopped") from e
                    if attempt == PART_RETRIES:
                        raise ArtifactStoreError(
                            f"GET {key} bytes {first}-{last}: {type(e).__name__}: {e} (asked {attempt + 1} times)"
                        ) from e
                    if stop.wait(PART_RETRY_DELAY * 2**attempt):
                        raise _Stopped(f"GET {key} bytes {first}-{last}: stopped") from e
        except BaseException:
            stop.set()  # the download has failed: the other parts stop
            raise

    def _get_part(
        self, key: str, url: str, first: int, last: int, size: int, out: BinaryIO, stop: threading.Event
    ) -> None:
        """One GET of bytes ``first``..``last``, written to ``out``.
        Streamed: a part is never held whole, and an answer that is not the
        range asked for is refused before its body is read (or as soon as it
        runs long)."""
        for attempt in range(2):
            headers, used = self._signed("GET", url, headers={"Range": f"bytes={first}-{last}"})
            with self.http.stream("GET", url, headers=headers) as res:
                if res.status_code >= 300:
                    res.read()
                    if not attempt and self._refused(res, used):
                        continue  # signed again with the credentials found anew
                    error = _Transient if res.status_code >= 500 else ArtifactStoreError
                    raise error(f"GET {key} bytes {first}-{last} -> {res.status_code} {res.text[:200]}")
                self._write_part(key, res, first, last, size, out, stop)
                return

    @staticmethod
    def _write_part(
        key: str, res: httpx.Response, first: int, last: int, size: int, out: BinaryIO, stop: threading.Event
    ) -> None:
        want = last - first + 1
        got = 0
        if res.status_code == 206:
            answered = res.headers.get("content-range")
            if answered != f"bytes {first}-{last}/{size}":
                raise ArtifactStoreError(f"GET {key}: asked for bytes {first}-{last}/{size}, got {answered}")
        elif not (res.status_code == 200 and first == 0 and last == size - 1):
            # A 200 is the whole object: right only when the whole object was asked for.
            raise ArtifactStoreError(f"GET {key}: asked for bytes {first}-{last}, got the whole object ({res.status_code})")
        for chunk in res.iter_bytes():
            if stop.is_set():
                raise _Stopped(f"GET {key} bytes {first}-{last}: stopped")
            got += len(chunk)
            if got > want:
                break
            out.write(chunk)
        if got != want:
            came = f"more than {want}" if got > want else str(got)
            raise ArtifactStoreError(f"GET {key}: bytes {first}-{last} came back as {came} bytes")

    def _get_range_single(self, key: str, url: str, first: int, last: int) -> bytes:
        want = last - first + 1
        for retry in range(PART_RETRIES + 1):
            try:
                for attempt in range(2):
                    headers, used = self._signed("GET", url, headers={"Range": f"bytes={first}-{last}"})
                    with self.http.stream("GET", url, headers=headers) as res:
                        if res.status_code >= 300:
                            res.read()
                            if not attempt and self._refused(res, used):
                                continue
                            err = _Transient if res.status_code >= 500 else ArtifactStoreError
                            raise err(f"GET {key} bytes {first}-{last} -> {res.status_code} {res.text[:200]}")
                        if res.status_code == 206:
                            cr = res.headers.get("content-range") or ""
                            if not cr.startswith(f"bytes {first}-{last}/"):
                                raise ArtifactStoreError(f"GET {key}: asked for bytes {first}-{last}, got {cr!r}")
                        elif res.status_code != 200 or first != 0:
                            raise ArtifactStoreError(
                                f"GET {key}: asked for bytes {first}-{last}, got status {res.status_code}"
                            )
                        buf = bytearray()
                        for chunk in res.iter_bytes():
                            buf.extend(chunk)
                            if len(buf) > want:
                                raise ArtifactStoreError(
                                    f"GET {key}: bytes {first}-{last} came back as more than {want} bytes"
                                )
                        if len(buf) != want:
                            raise ArtifactStoreError(
                                f"GET {key}: bytes {first}-{last} came back as {len(buf)} bytes, expected {want}"
                            )
                        return bytes(buf)
            except (httpx.TransportError, _Transient) as e:
                if retry == PART_RETRIES:
                    raise ArtifactStoreError(
                        f"GET {key} bytes {first}-{last}: {type(e).__name__}: {e} (asked {retry + 1} times)"
                    ) from e
                time.sleep(PART_RETRY_DELAY * 2**retry)
        raise ArtifactStoreError(f"GET {key} bytes {first}-{last}: failed")

    def get_range(self, key: str, first: int, last: int, *, max_bytes: int = PART_BYTES) -> bytes:
        """Fetch an exact inclusive byte range ``first..last`` of ``key`` into memory.

        Reuses SigV4 / proxy signing, credential refresh, and transient 5xx retries
        without downloading the whole object to disk. Ranges larger than ``part_bytes``
        (up to ``max_bytes``) are fetched in bounded ``part_bytes`` chunks so every HTTP
        response stays proxy-friendly.
        """
        if first < 0 or last < first:
            raise ValueError(f"invalid byte range {first}-{last}")
        want = last - first + 1
        if want > max_bytes:
            raise ArtifactStoreError(f"GET {key} bytes {first}-{last}: exceeds max_bytes ({max_bytes})")
        url = self._url(key)
        chunk_sz = max(1, self.part_bytes)
        if want <= chunk_sz:
            return self._get_range_single(key, url, first, last)
        out = bytearray()
        pos = first
        while pos <= last:
            end = min(last, pos + chunk_sz - 1)
            out.extend(self._get_range_single(key, url, pos, end))
            pos = end + 1
        return bytes(out)

    def get_suffix(self, key: str, n_bytes: int, *, max_bytes: int = PART_BYTES) -> bytes:
        """Fetch up to the last ``n_bytes`` of ``key`` in a single ranged GET (for footers)."""
        if n_bytes <= 0 or n_bytes > max_bytes:
            raise ValueError(f"invalid suffix length {n_bytes}")
        url = self._url(key)
        for retry in range(PART_RETRIES + 1):
            try:
                for attempt in range(2):
                    headers, used = self._signed("GET", url, headers={"Range": f"bytes=-{n_bytes}"})
                    with self.http.stream("GET", url, headers=headers) as res:
                        if res.status_code == 416:
                            res.read()
                            cr416 = (res.headers.get("content-range") or "").strip()
                            if cr416 == "bytes */0":
                                return b""
                            raise ArtifactStoreError(f"GET {key} bytes -{n_bytes} -> 416 ({cr416 or res.text[:200]})")
                        if res.status_code >= 300:
                            res.read()
                            if not attempt and self._refused(res, used):
                                continue
                            err = _Transient if res.status_code >= 500 else ArtifactStoreError
                            raise err(f"GET {key} bytes -{n_bytes} -> {res.status_code} {res.text[:200]}")
                        if res.status_code not in (200, 206):
                            raise ArtifactStoreError(f"GET {key} bytes -{n_bytes} -> {res.status_code}")
                        expected_len: int | None = None
                        if res.status_code == 206:
                            cr = (res.headers.get("content-range") or "").strip()
                            m = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", cr)
                            if not m:
                                raise ArtifactStoreError(f"GET {key}: suffix -{n_bytes} returned invalid Content-Range {cr!r}")
                            c_start, c_end, c_total = int(m.group(1)), int(m.group(2)), int(m.group(3))
                            expected_start = max(0, c_total - n_bytes)
                            if c_total == 0 or c_end != c_total - 1 or c_start != expected_start or c_start > c_end:
                                raise ArtifactStoreError(
                                    f"GET {key}: asked for suffix -{n_bytes}, got Content-Range {cr!r}"
                                )
                            expected_len = c_end - c_start + 1
                        else:
                            expected_len = _length(res.headers.get("content-length"))
                            if expected_len is not None and expected_len > n_bytes:
                                raise ArtifactStoreError(
                                    f"GET {key}: suffix -{n_bytes} returned 200 with {expected_len} bytes (> {n_bytes})"
                                )
                        buf = bytearray()
                        for chunk in res.iter_bytes():
                            buf.extend(chunk)
                            if len(buf) > n_bytes:
                                raise ArtifactStoreError(
                                    f"GET {key}: suffix -{n_bytes} came back as more than {n_bytes} bytes"
                                )
                        if expected_len is not None and len(buf) != expected_len:
                            raise ArtifactStoreError(
                                f"GET {key}: suffix -{n_bytes} came back as {len(buf)} bytes, expected {expected_len}"
                            )
                        return bytes(buf)
            except (httpx.TransportError, _Transient) as e:
                if retry == PART_RETRIES:
                    raise ArtifactStoreError(
                        f"GET {key} bytes -{n_bytes}: {type(e).__name__}: {e} (asked {retry + 1} times)"
                    ) from e
                time.sleep(PART_RETRY_DELAY * 2**retry)
        raise ArtifactStoreError(f"GET {key} bytes -{n_bytes}: failed")

    def delete(self, key: str) -> None:
        res = self._request("DELETE", self._url(key))
        if res.status_code >= 300 and res.status_code != 404:
            raise ArtifactStoreError(f"DELETE {key} -> {res.status_code}")

    def keys(self, under: str) -> Iterator[str]:
        """Every key below ``under`` (relative to this store's prefix)."""
        for key, _, _ in self.objects(under):
            yield key

    def objects(self, under: str) -> Iterator[tuple[str, int | None, str | None]]:
        """Every key below ``under`` (relative to this store's prefix) with
        its size in bytes and its storage class (None: the listing says none)."""
        base = self._bucket_url() + ("/" if self.virtual_host else "")
        token: str | None = None
        while True:
            query = f"list-type=2&prefix={quote(self.prefix + under, safe='')}"
            if token:
                query += f"&continuation-token={quote(token, safe='')}"
            res = self._request("GET", f"{base}?{query}")
            if res.status_code >= 300:
                raise ArtifactStoreError(f"LIST {under} -> {res.status_code} {res.text[:200]}")
            root = ET.fromstring(res.content)
            ns = root.tag[: root.tag.index("}") + 1] if root.tag.startswith("{") else ""
            for item in root.iter(f"{ns}Contents"):
                k = item.findtext(f"{ns}Key") or ""
                if k.startswith(self.prefix):
                    yield k[len(self.prefix):], _length(item.findtext(f"{ns}Size")), item.findtext(f"{ns}StorageClass") or None
            if (root.findtext(f"{ns}IsTruncated") or "").lower() != "true":
                return
            token = root.findtext(f"{ns}NextContinuationToken")
            if not token:
                return

    def delete_under(self, under: str) -> int:
        """Delete every key below ``under``; returns how many."""
        doomed = list(self.keys(under))
        for key in doomed:
            self.delete(key)
        return len(doomed)


# -- configuration --------------------------------------------------------------
def parse_store_url(url: str, setting: str = "EXUVIA_ARTIFACT_STORE") -> tuple[str, str]:
    """``s3://bucket/prefix`` → (bucket, prefix). ``setting``: what the error names."""
    u = urlsplit(url)
    if u.scheme != "s3" or not u.netloc:
        raise ValueError(f"{setting} must look like s3://bucket/prefix, got {url!r}")
    return u.netloc, u.path.strip("/")


# The settings a store is built from: a change to any rebuilds it, and so
# finds the credentials again.
_ENV = (
    "EXUVIA_ARTIFACT_STORE",
    "EXUVIA_S3_ENDPOINT",
    "EXUVIA_S3_REGION",
    "EXUVIA_S3_ADDRESSING",
    "EXUVIA_S3_SIGNING",
    "AWS_REGION",
    "AWS_DEFAULT_REGION",
    *sorted(CREDENTIAL_ENV),
)
_lock = threading.Lock()
_configured: tuple[str, S3Store | None] | None = None


def _env_spec() -> str:
    return "|".join(os.environ.get(k, "") for k in _ENV)


def _region() -> str:
    """EXUVIA_S3_REGION, then AWS_REGION, then the region botocore is
    configured with (AWS_DEFAULT_REGION, the profile's ``region``), then
    us-east-1. Reading botocore's settings reads files, never the network."""
    region = os.environ.get("EXUVIA_S3_REGION") or os.environ.get("AWS_REGION")
    if region:
        return region
    try:
        import botocore.session

        region = botocore.session.Session().get_config_variable("region")
    except Exception:  # noqa: BLE001 - a broken profile: the credentials will say what is wrong with it
        region = None
    return region or "us-east-1"


def _from_env() -> S3Store | None:
    url = os.environ.get("EXUVIA_ARTIFACT_STORE", "").strip()
    return open_store(url) if url else None


def open_store(url: str, setting: str = "EXUVIA_ARTIFACT_STORE") -> S3Store:
    """A store at ``url`` (the value of ``setting``), reached as the
    ``EXUVIA_S3_*`` settings say, with the credentials botocore finds."""
    bucket, prefix = parse_store_url(url, setting)
    endpoint = os.environ.get("EXUVIA_S3_ENDPOINT", "").strip() or None
    signing = os.environ.get("EXUVIA_S3_SIGNING", "").strip().lower() or "hub"
    if signing not in SIGNING_MODES:
        raise ValueError(f"EXUVIA_S3_SIGNING must be hub or proxy, not {signing!r}")
    if signing == "proxy" and endpoint is None:
        raise ValueError("EXUVIA_S3_SIGNING=proxy needs EXUVIA_S3_ENDPOINT, the signing proxy's address: "
                         "without it requests would go to AWS unsigned")
    return S3Store(
        bucket,
        prefix,
        endpoint=endpoint,
        region=_region(),
        credentials=ProxySigning() if signing == "proxy" else AwsCredentials(),
        virtual_host=os.environ.get("EXUVIA_S3_ADDRESSING", "path").lower() == "virtual",
    )


def artifact_store() -> S3Store | None:
    """The configured remote store, or None when outputs stay on local disk.

    One client per process, rebuilt when the environment changes."""
    global _configured
    spec = _env_spec()
    old: S3Store | None = None
    with _lock:
        if _configured is None or _configured[0] != spec:
            if _configured is not None:
                old = _configured[1]
            _configured = (spec, _from_env())
        store = _configured[1]
    if old is not None and old is not store:
        old.close()
    return store


def set_artifact_store(store: S3Store | None) -> None:
    """Pin this process's store until the environment changes (tests, or a
    host that builds its own client)."""
    global _configured
    with _lock:
        _configured = (_env_spec(), store)


def artifact_key(project_id: str, rel_path: str) -> str | None:
    """Object key for an output recorded at ``rel_path`` (relative to the
    project root), or None when the path is not under the artifacts folder."""
    if not rel_path.startswith(ARTIFACTS_DIR):
        return None
    rest = rel_path[len(ARTIFACTS_DIR):]
    if not rest or any(part in ("", ".", "..") for part in rest.split("/")):
        return None
    return f"{project_id}/{rest}"


# -- local scratch cleanup on S3 hubs ------------------------------------------
# A file written or read this recently is left alone when sweeping uploaded
# local copies: a downstream node or download may be about to open it.
CACHE_GRACE_S = 15 * 60


def trim_cache(root: Path, stored: set[str], limit: int = 0, *, now: float | None = None) -> tuple[int, int]:
    """Delete uploaded local copies under ``root``'s artifacts folder until it
    holds ``limit`` bytes or less (default 0: sweep every uploaded copy past
    ``CACHE_GRACE_S``). Only files recorded as uploaded (``stored``, paths
    relative to ``root``) go, never ones read in the last ``CACHE_GRACE_S``,
    and never local-only or failed uploads. Returns (files, bytes) deleted."""
    folder = root / ARTIFACTS_DIR
    if not folder.is_dir():
        return 0, 0
    now = time.time() if now is None else now
    total, candidates = 0, []
    for path in folder.rglob("*"):
        try:
            st = path.stat()
        except OSError:
            continue
        if not path.is_file():
            continue
        total += st.st_size
        rel = path.relative_to(root).as_posix()
        if rel in stored and st.st_mtime < now - CACHE_GRACE_S:
            candidates.append((st.st_mtime, st.st_size, path))
    files = freed = 0
    for _, size, path in sorted(candidates, key=lambda c: c[0]):
        if limit > 0 and total <= limit:
            break
        try:
            path.unlink()
        except OSError:  # open on Windows, or gone already: try the next one
            continue
        total -= size
        files += 1
        freed += size
    return files, freed


# -- direct S3 reads, visibility and in-memory object cache --------------------
URI_VISIBILITY_MODES = ("project", "admin", "off")
MEMORY_CACHE_BYTES = int(MEMORY_CACHE_DEFAULT_MB * 1024 * 1024)


def direct_read_enabled() -> bool:
    """Whether direct S3/HTTP Parquet reads by DuckDB are active (always on
    whenever the configured remote store supports direct network reads)."""
    store = artifact_store()
    return store is not None and store.supports_direct_read()


def storage_uri_visibility() -> str:
    """``EXUVIA_STORAGE_SHOW_URIS``: who sees S3 prefixes and object URIs on
    the project Storage page. ``project`` (default: signed-in project members,
    never share links), ``admin`` (hub admins/operator only), or ``off``."""
    raw = os.environ.get("EXUVIA_STORAGE_SHOW_URIS", "").strip().lower() or "project"
    if raw not in URI_VISIBILITY_MODES:
        raise ValueError(f"EXUVIA_STORAGE_SHOW_URIS must be one of {', '.join(URI_VISIBILITY_MODES)}, got {raw!r}")
    return raw


class BytesCache:
    """Byte-limited LRU cache of small, immutable remote objects (JSON outputs
    and multi-output manifests), keyed by ``(project_id, rel_path)``."""

    def __init__(self, budget: int = MEMORY_CACHE_BYTES, entry_max: int = MEMORY_CACHE_ENTRY_MAX) -> None:
        self.budget = budget
        self.entry_max = entry_max
        self._lock = threading.Lock()
        self._entries: "OrderedDict[tuple[str, str], bytes]" = OrderedDict()
        self.bytes = 0
        self.hits = 0
        self.misses = 0
        self.evictions = 0

    def get(self, project_id: str, rel: str) -> bytes | None:
        key = (project_id, rel)
        with self._lock:
            val = self._entries.get(key)
            if val is not None:
                self._entries.move_to_end(key)
                self.hits += 1
                return val
            self.misses += 1
            return None

    def put(self, project_id: str, rel: str, data: bytes) -> None:
        limit = self.budget
        size = len(data)
        if limit <= 0 or size > min(self.entry_max, limit):
            return
        key = (project_id, rel)
        with self._lock:
            old = self._entries.pop(key, None)
            if old is not None:
                self.bytes -= len(old)
            self._entries[key] = data
            self.bytes += size
            while self.bytes > limit and self._entries:
                _, evicted = self._entries.popitem(last=False)
                self.bytes -= len(evicted)
                self.evictions += 1

    def drop_project(self, project_id: str) -> None:
        with self._lock:
            for key in [k for k in self._entries if k[0] == project_id]:
                self.bytes -= len(self._entries.pop(key))

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self.bytes = 0

    def project_stats(self, project_id: str) -> dict[str, Any]:
        with self._lock:
            mine = [len(v) for (pid, _), v in self._entries.items() if pid == project_id]
            return {
                "entries": len(mine),
                "bytes": sum(mine),
                "budget": self.budget,
                "total_bytes": self.bytes,
                "hits": self.hits,
                "misses": self.misses,
                "evictions": self.evictions,
            }


_mem_cache = BytesCache()


def memory_cache() -> BytesCache:
    """Process-wide byte-limited cache of small immutable S3 objects."""
    return _mem_cache

