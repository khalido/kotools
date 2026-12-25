"""Gemini Notebook API v1 — REST wrapper over `https://notebook.googleapis.com/v1`.

Uses the shared OAuth token from `ko google` via `AuthorizedSession` (there is no discovery
doc in google-api-python-client, and ko's own OAuth client does not need `x-goog-user-project`).
Public preview supports personal Google accounts only (Workspace accounts 403 with
`WORKSPACE_ACCOUNT_NOT_SUPPORTED`), and the account must have opened notebook.google.com once.
"""

from __future__ import annotations

import mimetypes
import re
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NoReturn
from urllib.parse import urlparse

import requests

from ko import config
from ko.google_auth import (
    AuthError,
    GoogleError,
    active_account,
    get_credentials,
)

# Programming errors must crash with a traceback rather than hide inside per-source failures.
_FATAL_ERRORS = (
    AuthError,
    config.MissingKeyError,
    config.ConfigError,
    TypeError,
    AttributeError,
    NameError,
    ImportError,
)

API_BASE = "https://notebook.googleapis.com/v1"
UPLOAD_BASE = "https://notebook.googleapis.com/upload/v1"

MAX_INLINE_BYTES = 1_000_000  # 1 MB inline text limit
MAX_UPLOAD_BYTES = 200 * 1024 * 1024  # 200 MiB file upload limit
DEFAULT_POLL_INTERVAL = 2.0
DEFAULT_POLL_TIMEOUT = 300.0
RATE_LIMIT_RETRIES = 5
DEFAULT_TIMEOUT = 60
UPLOAD_TIMEOUT = 300

_NOTEBOOK_URL_RE = re.compile(r"https?://notebook(?:lm)?\.google\.com/notebook/([A-Za-z0-9_-]+)")
_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
_BARE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{24,}$")
_RESOURCE_TAIL_RE = re.compile(r"^[A-Za-z0-9_-]+$")

_EXT_MIME = {
    ".md": "text/markdown",
    ".markdown": "text/markdown",
    ".txt": "text/plain",
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".m4a": "audio/mp4",
    ".ogg": "audio/ogg",
    ".flac": "audio/flac",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".mp4": "video/mp4",
}

_MIME_KIND = {
    "application/pdf": "pdf",
    "text/markdown": "markdown",
    "text/plain": "text",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": "pptx",
    "application/vnd.google.gemini.chat": "chat",
    "application/vnd.google-apps.document": "gdoc",
    "application/vnd.google-apps.presentation": "gslides",
}


@dataclass
class Notebook:
    id: str
    name: str
    title: str
    created: str = ""


@dataclass
class Source:
    id: str
    name: str
    title: str
    kind: str
    url: str = ""
    mime_type: str = ""
    state: str = ""
    created: str = ""
    error: str = ""


@dataclass
class AddResult:
    target: str
    status: str  # "added" | "skipped" | "failed"
    source: Source | None = None
    error: str = ""


class NotebookError(GoogleError):
    pass


class NotebookNotFound(NotebookError):
    pass


class NotebookPermissionDenied(NotebookError):
    pass


def alias_key(name: str) -> str:
    """Normalise a notebook title for matching (same rule as `ko gsheets` / `ko tt`)."""
    return re.sub(r"^\W+", "", name.strip()).casefold()


def _explicit_notebook_id(ref: str) -> str | None:
    """Extract an unambiguous notebook ID (URL, `notebooks/<id>`, or UUID)."""
    v = ref.strip()
    if m := _NOTEBOOK_URL_RE.search(v):
        return m.group(1)
    if v.startswith("notebooks/"):
        tail = v.removeprefix("notebooks/")
        if _RESOURCE_TAIL_RE.fullmatch(tail):
            return tail
    if _UUID_RE.match(v):
        return v
    return None


def notebook_id(ref: str) -> str | None:
    """Extract a bare notebook ID from a Notebook URL, resource name, or ID; None if it's a title."""
    if explicit := _explicit_notebook_id(ref):
        return explicit
    v = ref.strip()
    if _BARE_ID_RE.match(v):
        return v
    return None


def _url_key(url: str) -> str:
    return url.strip().rstrip("/")


def _is_url(value: str) -> bool:
    return value.startswith(("http://", "https://"))


def _source_kind(url: str, mime_type: str) -> str:
    if url:
        host = (urlparse(url).hostname or "").lower()
        if host in ("youtu.be", "youtube.com", "www.youtube.com", "m.youtube.com"):
            return "youtube"
        return "web"
    base_mime = mime_type.split(";", 1)[0].strip().lower()
    if base_mime in _MIME_KIND:
        return _MIME_KIND[base_mime]
    if base_mime.startswith(("audio/", "image/", "video/")):
        return base_mime.split("/", 1)[0]
    return base_mime or "source"


def _parse_notebook(raw: dict) -> Notebook:
    name = raw.get("name", "")
    nid = name.removeprefix("notebooks/") if name.startswith("notebooks/") else name
    return Notebook(
        id=nid,
        name=name or f"notebooks/{nid}",
        title=(raw.get("displayName") or "").strip() or "(untitled)",
        created=raw.get("createTime", ""),
    )


def _parse_source(raw: dict) -> Source:
    name = raw.get("name", "")
    sid = name.rsplit("/", 1)[-1] if "/" in name else name
    url = raw.get("originalUrl") or (raw.get("webContent") or {}).get("url") or ""
    mime = raw.get("mimeType") or ""
    err_obj = raw.get("error") or {}
    err_msg = ""
    if isinstance(err_obj, dict):
        err_msg = err_obj.get("message") or ""
    elif isinstance(err_obj, str):
        err_msg = err_obj
    return Source(
        id=sid,
        name=name,
        title=(raw.get("displayName") or "").strip() or "(untitled)",
        kind=_source_kind(url, mime),
        url=url,
        mime_type=mime,
        state=raw.get("state") or "",
        created=raw.get("createTime") or "",
        error=err_msg,
    )


def _session(*, readonly: bool, account: str | None = None, max_refresh_attempts: int = 2):
    from google.auth.transport.requests import AuthorizedSession

    creds = get_credentials(readonly=readonly, account=account)
    return AuthorizedSession(creds, max_refresh_attempts=max_refresh_attempts)


def _error_details(resp: requests.Response) -> tuple[str, list[str]]:
    from ko.google_auth import error_details

    try:
        data = resp.json()
    except (ValueError, AttributeError):
        data = resp.text or ""
    return error_details(data, fallback=resp.reason or "")


def _raise_for_response(resp: requests.Response, context: str, acct: str) -> NoReturn:
    msg, reasons = _error_details(resp)
    low = msg.lower()
    if resp.status_code == 401:
        raise AuthError(
            f"authentication failed for '{acct}' ({msg or 'unauthorized'})",
            fix=f"ko google auth {acct}",
        )
    if resp.status_code == 403:
        if "WORKSPACE_ACCOUNT_NOT_SUPPORTED" in reasons or "workspace_account_not_supported" in low:
            raise AuthError(
                f"account '{acct}' is a Workspace account — Gemini Notebook API only supports "
                "personal Google accounts. Sign in a personal Gmail and pass `-a <tag>`",
                fix="ko google auth <tag>",
            )
        if "ACCESS_TOKEN_SCOPE_INSUFFICIENT" in reasons or "insufficient authentication scopes" in low:
            raise AuthError(
                f"account '{acct}' doesn't have Gemini Notebook access yet",
                fix=f"ko google auth {acct}",
            )
        if "SERVICE_DISABLED" in reasons or "has not been used in project" in low or "is disabled" in low:
            raise NotebookPermissionDenied(
                f"Gemini Notebook API is not enabled on the OAuth project ({msg}). "
                "Enable `notebook.googleapis.com` in Google Cloud Console."
            )
        raise NotebookPermissionDenied(
            f"Permission denied for {context}: {msg or 'forbidden'}. "
            f"Notebook requires a personal Google account that has opened "
            f"https://notebook.google.com once and consented (`ko google auth {acct}`)."
        )
    if resp.status_code == 404:
        if "account not found" in low:
            raise NotebookError(
                f"account '{acct}' hasn't opened Gemini Notebook yet — visit "
                "https://notebook.google.com once while signed into it, then retry"
            )
        detail = f" ({msg})" if msg else ""
        raise NotebookNotFound(f"Not found: {context}{detail}")
    if resp.status_code == 429:
        raise NotebookError(
            f"Rate limited by Gemini Notebook API (20 source adds/min limit) for {context}: "
            f"{msg or 'too many requests'}"
        )
    raise NotebookError(f"[{resp.status_code}] {msg or resp.reason}")


def _retry_delay(resp: requests.Response, attempt: int) -> float:
    raw = resp.headers.get("Retry-After")
    if raw:
        try:
            return max(0.5, float(raw))
        except ValueError:
            pass
    return float(2 ** (attempt + 1))


def _request(
    method: str,
    url: str,
    *,
    context: str,
    readonly: bool,
    account: str | None = None,
    params: dict[str, Any] | None = None,
    json_body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    data_factory: Callable[[], Any] | None = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> dict:
    from google.auth.exceptions import RefreshError
    from google.auth.transport.requests import Request as GoogleRequest

    acct = account or active_account()
    # Streaming uploads must not let AuthorizedSession retry a 401 with an already-drained
    # file handle (it sends 0 bytes). Disable its auto-refresh and refresh + reopen once here.
    sess_kwargs: dict[str, Any] = {"readonly": readonly, "account": acct}
    if data_factory is not None:
        sess_kwargs["max_refresh_attempts"] = 0
    sess = _session(**sess_kwargs)
    refreshed_upload = False
    try:
        for attempt in range(RATE_LIMIT_RETRIES + 1):
            data = data_factory() if data_factory is not None else None
            try:
                try:
                    resp = sess.request(
                        method,
                        url,
                        params=params,
                        json=json_body,
                        headers=headers,
                        data=data,
                        timeout=timeout,
                    )
                finally:
                    if hasattr(data, "close"):
                        data.close()
            except RefreshError as e:
                raise AuthError(
                    f"token for '{acct}' couldn't refresh ({e})",
                    fix=f"ko google auth {acct}",
                ) from e
            except requests.RequestException as e:
                raise ConnectionError(str(e)) from e

            if resp.status_code == 401 and data_factory is not None and not refreshed_upload:
                creds = getattr(sess, "credentials", None)
                if creds is not None and hasattr(creds, "refresh"):
                    refreshed_upload = True
                    try:
                        creds.refresh(GoogleRequest())
                    except RefreshError as e:
                        raise AuthError(
                            f"token for '{acct}' couldn't refresh ({e})",
                            fix=f"ko google auth {acct}",
                        ) from e
                    continue

            if resp.status_code == 429 and attempt < RATE_LIMIT_RETRIES:
                wait = _retry_delay(resp, attempt)
                print(
                    f"[notebook] rate limited (429) on {context}; retrying in {wait:.0f}s "
                    f"({attempt + 1}/{RATE_LIMIT_RETRIES})…",
                    file=sys.stderr,
                )
                time.sleep(wait)
                continue

            if resp.status_code >= 400:
                _raise_for_response(resp, context, acct)
            if not resp.content:
                return {}
            try:
                return resp.json()
            except ValueError as e:
                raise NotebookError(f"unexpected non-JSON response from Notebook API for {context}") from e
        raise NotebookError(f"Rate limited by Gemini Notebook API for {context}")
    finally:
        if hasattr(sess, "close"):
            sess.close()


# --- notebooks ---


def list_notebooks(
    *,
    owned_only: bool = True,
    n: int | None = None,
    account: str | None = None,
) -> list[Notebook]:
    """List notebooks accessible to the account (owned only by default)."""
    if n is not None and n < 0:
        raise ValueError("n must be >= 0 (0 = all)")
    limit = None if not n else n
    out: list[Notebook] = []
    page_token: str | None = None
    while True:
        params: dict[str, Any] = {}
        if owned_only:
            params["filter"] = "notebook.is_owner = true"
        if page_token:
            params["pageToken"] = page_token
        if limit is not None:
            params["pageSize"] = min(100, limit - len(out))
        data = _request(
            "GET",
            f"{API_BASE}/notebooks",
            context="notebooks list",
            readonly=True,
            account=account,
            params=params,
        )
        for item in data.get("notebooks") or []:
            out.append(_parse_notebook(item))
            if limit is not None and len(out) >= limit:
                return out
        page_token = data.get("nextPageToken")
        if not page_token:
            break
    return out


def get_notebook(nb_id: str, *, account: str | None = None) -> Notebook:
    """Fetch metadata for one notebook by ID or resource name."""
    nid = nb_id.removeprefix("notebooks/").strip("/")
    data = _request(
        "GET",
        f"{API_BASE}/notebooks/{nid}",
        context=f"notebook {nid}",
        readonly=True,
        account=account,
    )
    return _parse_notebook(data)


def create_notebook(title: str, *, account: str | None = None) -> Notebook:
    """Create a new notebook with `title`."""
    if not title.strip():
        raise ValueError("notebook title cannot be empty")
    data = _request(
        "POST",
        f"{API_BASE}/notebooks",
        context=f"create notebook {title!r}",
        readonly=False,
        account=account,
        json_body={"displayName": title.strip()},
    )
    return _parse_notebook(data)


def rename_notebook(nb_id: str, title: str, *, account: str | None = None) -> Notebook:
    """Patch a notebook's displayName."""
    if not title.strip():
        raise ValueError("notebook title cannot be empty")
    nid = nb_id.removeprefix("notebooks/").strip("/")
    data = _request(
        "PATCH",
        f"{API_BASE}/notebooks/{nid}",
        context=f"rename notebook {nid}",
        readonly=False,
        account=account,
        params={"updateMask": "display_name"},
        json_body={"displayName": title.strip()},
    )
    return _parse_notebook(data)


def resolve_notebook(ref: str, *, account: str | None = None) -> Notebook:
    """Resolve a notebook URL, resource name, bare ID, or title (exact then unique substring)."""
    explicit = _explicit_notebook_id(ref)
    if explicit is not None:
        return get_notebook(explicit, account=account)

    # A >=24-char spaceless token might be a bare ID OR a slugged title (e.g. `2026-Q4-Product-Strategy`):
    # try direct lookup first, and fall back to title matching on 404.
    guessed = notebook_id(ref)
    if guessed is not None:
        try:
            return get_notebook(guessed, account=account)
        except NotebookNotFound:
            pass

    notebooks = list_notebooks(owned_only=False, account=account)
    raw = ref.strip()
    for nb in notebooks:
        if nb.id == raw or nb.name == raw:
            return nb

    key = alias_key(ref)
    if not key:
        raise NotebookNotFound(f"no notebook matching {ref!r} — run `ko nb ls` to see your notebooks")

    exact = [nb for nb in notebooks if alias_key(nb.title) == key]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        choices = ", ".join(f"{nb.title!r} ({nb.id})" for nb in exact)
        raise NotebookError(
            f"{len(exact)} notebooks match {ref!r} exactly: {choices} — pass the id"
        )

    matches = [nb for nb in notebooks if key in alias_key(nb.title)]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        choices = ", ".join(f"{nb.title!r} ({nb.id})" for nb in matches)
        raise NotebookError(
            f"{len(matches)} notebooks match {ref!r}: {choices} — use a more specific name or the id"
        )
    raise NotebookNotFound(
        f"no notebook matching {ref!r} — run `ko nb ls` to see your notebooks"
    )


# --- sources ---


def list_sources(nb_id: str, *, account: str | None = None) -> list[Source]:
    """List every source in a notebook."""
    nid = nb_id.removeprefix("notebooks/").strip("/")
    out: list[Source] = []
    page_token: str | None = None
    while True:
        params: dict[str, Any] = {"pageSize": 100}
        if page_token:
            params["pageToken"] = page_token
        data = _request(
            "GET",
            f"{API_BASE}/notebooks/{nid}/sources",
            context=f"sources for notebook {nid}",
            readonly=True,
            account=account,
            params=params,
        )
        for item in data.get("sources") or []:
            out.append(_parse_source(item))
        page_token = data.get("nextPageToken")
        if not page_token:
            break
    return out


def get_source(source_name: str, *, account: str | None = None) -> Source:
    """Get a single source by resource name (`notebooks/{nb}/sources/{src}`)."""
    clean = source_name.lstrip("/")
    if not clean:
        raise NotebookError("missing source resource name")
    data = _request(
        "GET",
        f"{API_BASE}/{clean}",
        context=f"source {clean}",
        readonly=True,
        account=account,
    )
    return _parse_source(data)


def add_url_source(
    nb_id: str,
    url: str,
    *,
    title: str | None = None,
    account: str | None = None,
) -> Source:
    """Add a public web page or YouTube URL as a `webContent` source."""
    nid = nb_id.removeprefix("notebooks/").strip("/")
    body: dict[str, Any] = {"webContent": {"url": url}}
    if title:
        body["displayName"] = title
    data = _request(
        "POST",
        f"{API_BASE}/notebooks/{nid}/sources",
        context=f"add URL {url}",
        readonly=False,
        account=account,
        json_body=body,
    )
    return _parse_source(data)


def add_text_source(
    nb_id: str,
    text: str,
    *,
    title: str | None = None,
    mime_type: str = "text/markdown",
    account: str | None = None,
) -> Source:
    """Add inline text/Markdown as a `textContent` source (enforces the 1 MB API limit)."""
    if not text or not text.strip():
        raise NotebookError("cannot add an empty text source")
    size = len(text.encode("utf-8"))
    if size > MAX_INLINE_BYTES:
        raise NotebookError(
            f"inline text is {size:,} bytes, over the 1 MB ({MAX_INLINE_BYTES:,} B) Notebook API limit — "
            "write it to a file and upload it instead"
        )
    nid = nb_id.removeprefix("notebooks/").strip("/")
    body: dict[str, Any] = {"textContent": {"content": text}, "mimeType": mime_type}
    if title:
        body["displayName"] = title
    data = _request(
        "POST",
        f"{API_BASE}/notebooks/{nid}/sources",
        context=f"add text source {title or '(untitled)'}",
        readonly=False,
        account=account,
        json_body=body,
    )
    return _parse_source(data)


def guess_mime_type(path: Path) -> str:
    """MIME type for a local upload file; fails loud if unknown rather than guessing octet-stream."""
    ext = path.suffix.lower()
    if ext in _EXT_MIME:
        return _EXT_MIME[ext]
    guessed, _ = mimetypes.guess_type(path.name)
    if guessed:
        return guessed
    raise NotebookError(
        f"cannot determine MIME type for {path.name!r} — use a supported file extension "
        "(.pdf, .md, .txt, .docx, .pptx, .mp3, .wav, .png, .jpg, …)"
    )


def upload_file_source(
    nb_id: str,
    path: Path,
    *,
    title: str | None = None,
    account: str | None = None,
) -> Source:
    """Upload a local file via `UploadSource` (`/upload/v1/{parent}/sources:upload`, up to 200 MiB)."""
    if not path.is_file():
        raise NotebookError(f"file not found: {path}")
    size = path.stat().st_size
    if size == 0:
        raise NotebookError(f"file is empty: {path}")
    if size > MAX_UPLOAD_BYTES:
        mb = size / (1024 * 1024)
        raise NotebookError(
            f"{path.name} is {mb:.1f} MiB, over the 200 MiB Gemini Notebook upload limit"
        )
    mime = guess_mime_type(path)
    nid = nb_id.removeprefix("notebooks/").strip("/")
    display = title or path.name
    data = _request(
        "POST",
        f"{UPLOAD_BASE}/notebooks/{nid}/sources:upload",
        context=f"upload {path.name}",
        readonly=False,
        account=account,
        params={"uploadType": "media", "source.displayName": display},
        headers={"Content-Type": mime},
        data_factory=lambda: path.open("rb"),
        timeout=UPLOAD_TIMEOUT,
    )
    # UploadSourceResponse wraps the Source under `"source"`; unwrap if present.
    if isinstance(data.get("source"), dict):
        data = data["source"]
    return _parse_source(data)


def _mark_failed(s: Source, error: str) -> Source:
    return Source(
        id=s.id,
        name=s.name,
        title=s.title,
        kind=s.kind,
        url=s.url,
        mime_type=s.mime_type,
        state="FAILED",
        created=s.created,
        error=error,
    )


def poll_sources(
    sources: list[Source],
    *,
    interval: float = DEFAULT_POLL_INTERVAL,
    timeout: float = DEFAULT_POLL_TIMEOUT,
    account: str | None = None,
) -> list[Source]:
    """Poll each pending source every `interval` seconds until `ACTIVE` or `FAILED`."""
    states = list(sources)
    for i, s in enumerate(states):
        if s.state in ("DELETING", "DELETED"):
            states[i] = _mark_failed(s, f"source entered terminal state {s.state}")
        elif s.state not in ("ACTIVE", "FAILED") and not s.name:
            states[i] = _mark_failed(s, "missing source resource name from API response")

    deadline = time.monotonic() + timeout
    while True:
        pending = [i for i, s in enumerate(states) if s.state not in ("ACTIVE", "FAILED")]
        if not pending:
            return states
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            for i in pending:
                s = states[i]
                states[i] = _mark_failed(
                    s, f"timed out after {timeout:.0f}s (last state: {s.state or 'unknown'})"
                )
            return states
        time.sleep(min(interval, remaining))
        for i in pending:
            try:
                updated = get_source(states[i].name, account=account)
            except (*_FATAL_ERRORS, NotebookPermissionDenied):
                raise
            except Exception as e:
                states[i] = _mark_failed(states[i], f"polling failed: {e}")
                continue
            if updated.state in ("DELETING", "DELETED"):
                states[i] = _mark_failed(updated, f"source entered terminal state {updated.state}")
            else:
                states[i] = updated


def _markdown_title(text: str) -> str:
    """First `# Heading` line from Markdown stdin, skipping leading YAML frontmatter or HTML comments."""
    lines = text.splitlines()
    i = 0
    # Skip leading blank lines and YAML frontmatter (--- ... ---)
    while i < len(lines) and not lines[i].strip():
        i += 1
    if i < len(lines) and lines[i].strip() == "---":
        end = next((j for j in range(i + 1, len(lines)) if lines[j].strip() == "---"), None)
        if end is not None:
            i = end + 1
    in_comment = False
    while i < len(lines):
        s = lines[i].strip()
        i += 1
        if not s:
            continue
        if in_comment:
            if "-->" in s:
                in_comment = False
            continue
        if s.startswith("<!--"):
            if "-->" not in s:
                in_comment = True
            continue
        if s.startswith("# "):
            return s[2:].strip()[:200]
        break
    return ""


def add_sources(
    nb_id: str,
    targets: list[str],
    *,
    stdin_text: str | None = None,
    fetch_urls: bool = False,
    title: str | None = None,
    account: str | None = None,
    poll_interval: float = DEFAULT_POLL_INTERVAL,
    poll_timeout: float = DEFAULT_POLL_TIMEOUT,
) -> list[AddResult]:
    """Add URLs, local files, or stdin (`-`) to a notebook, deduping URLs and polling until ready.

    Raises AuthError / NotebookPermissionDenied immediately so an unauthed or Workspace account
    fails once instead of once per target. Per-source failures are captured in AddResult.
    """
    if title and len(targets) > 1:
        raise ValueError("--title can only be used when adding a single source")

    has_direct_url = any(_is_url(t) and not fetch_urls for t in targets)
    seen_urls: set[str] = set()
    if has_direct_url:
        for existing in list_sources(nb_id, account=account):
            if existing.url:
                seen_urls.add(_url_key(existing.url))

    results: list[AddResult] = []
    pending_indices: list[int] = []

    for target in targets:
        try:
            if target == "-":
                text = stdin_text if stdin_text is not None else ""
                src_title = title or _markdown_title(text) or "stdin"
                src = add_text_source(nb_id, text, title=src_title, mime_type="text/markdown", account=account)
            elif _is_url(target):
                key = _url_key(target)
                if key in seen_urls:
                    reason = "duplicate URL in batch" if fetch_urls else "already in notebook"
                    results.append(AddResult(target=target, status="skipped", error=reason))
                    continue
                if fetch_urls:
                    from ko import fetch as fetch_mod

                    fetched = fetch_mod.fetch(target, save=False)
                    for told in filter(None, (fetched.paid_note, fetched.warning)):
                        print(f"[{target}: {told}]", file=sys.stderr)
                    src_title = title or fetched.title or target
                    src = add_text_source(
                        nb_id,
                        fetched.text,
                        title=src_title,
                        mime_type="text/markdown",
                        account=account,
                    )
                    seen_urls.add(key)
                else:
                    src = add_url_source(nb_id, target, title=title, account=account)
                    seen_urls.add(key)
            else:
                src = upload_file_source(nb_id, Path(target), title=title, account=account)
        except (*_FATAL_ERRORS, NotebookPermissionDenied):
            raise
        except Exception as e:
            results.append(AddResult(target=target, status="failed", error=str(e)))
            continue

        pending_indices.append(len(results))
        results.append(AddResult(target=target, status="added", source=src))

    if pending_indices:
        polled = poll_sources(
            [results[i].source for i in pending_indices if results[i].source is not None],
            interval=poll_interval,
            timeout=poll_timeout,
            account=account,
        )
        for idx, src in zip(pending_indices, polled, strict=True):
            if src.state == "FAILED":
                results[idx] = AddResult(
                    target=results[idx].target,
                    status="failed",
                    source=src,
                    error=src.error or "source processing failed",
                )
            else:
                results[idx] = AddResult(target=results[idx].target, status="added", source=src)

    return results
