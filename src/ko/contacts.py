"""Google Contacts — read-only wrapper over the People API v1.

Uses the shared OAuth token from `ko google` (`contacts.readonly` for saved contacts,
`contacts.other.readonly` for Other contacts — people you've emailed but never saved).
Output holds personal data, so this module makes no LLM calls and writes no cache to disk.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import NoReturn

from googleapiclient.errors import HttpError

from ko.google_auth import (
    AuthError,
    GoogleError,
    active_account,
    raise_for_status,
    service,
)

READ_MASK = "names,emailAddresses,phoneNumbers,organizations"
# `otherContacts` only allows emailAddresses, metadata, names, phoneNumbers (not organizations).
OTHER_READ_MASK = "names,emailAddresses,phoneNumbers"
SEARCH_MAX_RESULTS = 30
LIST_PAGE_MAX = 1000

# Google recommends one empty-query warmup per account before searchContacts / otherContacts.search
# so the server-side search cache is fresh. Kept in memory only (never written to disk).
_WARMED: set[str] = set()
_WARMED_OTHER: set[str] = set()


@dataclass
class Contact:
    name: str
    emails: list[str]
    phones: list[str]
    org: str = ""
    title: str = ""
    resource_name: str = ""
    source: str = "contact"  # "contact" | "other"


class ContactsError(GoogleError):
    pass


class ContactsNotFound(ContactsError):
    pass


class ContactsPermissionDenied(ContactsError):
    pass


def _error_details(e: HttpError) -> tuple[str, list[str]]:
    """Extract (message, reasons) from a Google HttpError payload."""
    try:
        err = json.loads(e.content.decode("utf-8", "replace")).get("error", {})
    except (ValueError, AttributeError):
        return (e.reason or "", [])
    msg = err.get("message") or e.reason or ""
    reasons = [d.get("reason", "") for d in err.get("details") or [] if isinstance(d, dict)]
    for item in err.get("errors") or []:
        if isinstance(item, dict) and item.get("reason"):
            reasons.append(item["reason"])
    return msg, reasons


def _handle(e: HttpError, context: str, account: str | None = None, *, other: bool = False) -> NoReturn:
    acct = account or active_account()
    if e.resp.status == 403:
        msg, reasons = _error_details(e)
        low = msg.lower()
        if "ACCESS_TOKEN_SCOPE_INSUFFICIENT" in reasons or "insufficient authentication scopes" in low:
            kind = "Other Contacts" if other else "Contacts"
            raise AuthError(
                f"account '{acct}' doesn't have {kind} access yet",
                fix=f"ko google auth {acct}",
            ) from e
        if "SERVICE_DISABLED" in reasons or "has not been used in project" in low or "is disabled" in low:
            raise ContactsPermissionDenied(
                f"People API is not enabled on the OAuth project ({msg}). "
                "Enable `people.googleapis.com` in Google Cloud Console."
            ) from e
    raise_for_status(
        e,
        context,
        not_found=ContactsNotFound,
        permission=ContactsPermissionDenied,
        hint=f"Re-consent with `ko google auth {acct}` (and ensure the People API is enabled).",
    )


def _svc(account: str | None = None):
    return service("people", readonly=True, account=account)


def _primary_first(items: list[dict]) -> list[dict]:
    """Order People API repeated fields with primary entries first, preserving relative order."""
    return sorted(
        items,
        key=lambda item: not bool((item.get("metadata") or {}).get("primary")),
    )


def _dedupe(values: list[str], *, case_insensitive: bool = False) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for v in values:
        v = v.strip()
        key = v.lower() if case_insensitive else v
        if v and key not in seen:
            seen.add(key)
            out.append(v)
    return out


def _parse_person(person: dict, *, source: str = "contact") -> Contact:
    names = _primary_first(person.get("names") or [])
    name = ""
    for n in names:
        display = (n.get("displayName") or "").strip()
        if display:
            name = display
            break
    emails = _dedupe(
        [e.get("value", "") for e in _primary_first(person.get("emailAddresses") or [])],
        case_insensitive=True,
    )
    phones = _dedupe([p.get("value", "") for p in _primary_first(person.get("phoneNumbers") or [])])
    orgs = _primary_first(person.get("organizations") or [])
    org = (orgs[0].get("name") or "").strip() if orgs else ""
    title = (orgs[0].get("title") or "").strip() if orgs else ""
    return Contact(
        name=name,
        emails=emails,
        phones=phones,
        org=org,
        title=title,
        resource_name=person.get("resourceName", ""),
        source=source,
    )


def _warmup(svc, acct: str) -> None:
    """Google's recommended empty-query warmup before `searchContacts`."""
    if acct in _WARMED:
        return
    try:
        svc.people().searchContacts(query="", readMask=READ_MASK, pageSize=1).execute(num_retries=2)
    except HttpError as e:
        _handle(e, "contacts search warmup", account=acct)
    _WARMED.add(acct)


def _warmup_other(svc, acct: str) -> None:
    """Google's recommended empty-query warmup before `otherContacts.search`."""
    if acct in _WARMED_OTHER:
        return
    try:
        svc.otherContacts().search(query="", readMask=OTHER_READ_MASK, pageSize=1).execute(num_retries=2)
    except HttpError as e:
        _handle(e, "other contacts search warmup", account=acct, other=True)
    _WARMED_OTHER.add(acct)


def _merge_contacts(saved: list[Contact], other: list[Contact]) -> list[Contact]:
    """Append Other contacts not already present in saved contacts (by resource_name or email)."""
    seen_res = {c.resource_name for c in saved if c.resource_name}
    seen_emails = {e.lower() for c in saved for e in c.emails}
    out = list(saved)
    for c in other:
        if c.resource_name and c.resource_name in seen_res:
            continue
        if c.emails and all(e.lower() in seen_emails for e in c.emails):
            continue
        out.append(c)
        if c.resource_name:
            seen_res.add(c.resource_name)
        seen_emails.update(e.lower() for e in c.emails)
    return out


def search_other(query: str, *, n: int = 10, account: str | None = None) -> list[Contact]:
    """Search Other contacts (people emailed, never saved) via `otherContacts.search` (max n=30)."""
    if not query or not query.strip():
        raise ValueError("search query cannot be empty (use `ko contacts ls --other` to list all)")
    if n < 1 or n > SEARCH_MAX_RESULTS:
        raise ValueError(
            f"n must be between 1 and {SEARCH_MAX_RESULTS} for contacts search "
            "(Google's search limit; use `ko contacts ls --other` to list more)"
        )
    acct = account or active_account()
    svc = _svc(acct)
    _warmup_other(svc, acct)
    try:
        resp = svc.otherContacts().search(
            query=query.strip(),
            readMask=OTHER_READ_MASK,
            pageSize=n,
        ).execute(num_retries=2)
    except HttpError as e:
        _handle(e, f"other contacts search {query!r}", account=acct, other=True)
    return [_parse_person(r.get("person") or {}, source="other") for r in resp.get("results") or []]


def search(
    query: str,
    *,
    n: int = 10,
    include_other: bool = False,
    account: str | None = None,
) -> list[Contact]:
    """Search saved contacts via `people.searchContacts` (max n=30 per source; up to 2*n with
    `include_other=True` after deduplicating against saved contacts)."""
    if not query or not query.strip():
        raise ValueError("search query cannot be empty (use `ko contacts ls` to list all)")
    if n < 1 or n > SEARCH_MAX_RESULTS:
        raise ValueError(
            f"n must be between 1 and {SEARCH_MAX_RESULTS} for contacts search "
            "(Google's searchContacts limit; use `ko contacts ls` to list more)"
        )
    acct = account or active_account()
    svc = _svc(acct)
    _warmup(svc, acct)
    try:
        resp = svc.people().searchContacts(
            query=query.strip(),
            readMask=READ_MASK,
            pageSize=n,
        ).execute(num_retries=2)
    except HttpError as e:
        _handle(e, f"contacts search {query!r}", account=acct)
    saved = [_parse_person(r.get("person") or {}, source="contact") for r in resp.get("results") or []]
    if not include_other:
        return saved
    other = search_other(query, n=n, account=acct)
    return _merge_contacts(saved, other)


def list_contacts(*, n: int | None = 50, account: str | None = None) -> list[Contact]:
    """List saved contacts via `people.connections.list`. `n=None` or `0` fetches all."""
    if n is not None and n < 0:
        raise ValueError("n must be >= 0 (0 = all contacts)")
    acct = account or active_account()
    svc = _svc(acct)
    limit = None if not n else n
    out: list[Contact] = []
    page_token: str | None = None
    while True:
        page_size = LIST_PAGE_MAX if limit is None else min(LIST_PAGE_MAX, limit - len(out))
        if page_size <= 0:
            break
        kwargs = {
            "resourceName": "people/me",
            "personFields": READ_MASK,
            "pageSize": page_size,
            "sortOrder": "FIRST_NAME_ASCENDING",
        }
        if page_token:
            kwargs["pageToken"] = page_token
        try:
            resp = svc.people().connections().list(**kwargs).execute(num_retries=2)
        except HttpError as e:
            _handle(e, "contacts list", account=acct)
        for person in resp.get("connections") or []:
            out.append(_parse_person(person, source="contact"))
            if limit is not None and len(out) >= limit:
                return out
        page_token = resp.get("nextPageToken")
        if not page_token:
            break
    return out


def list_other(*, n: int | None = 50, account: str | None = None) -> list[Contact]:
    """List Other contacts (people emailed, never saved) via `otherContacts.list`. `n=None` or `0` = all."""
    if n is not None and n < 0:
        raise ValueError("n must be >= 0 (0 = all contacts)")
    acct = account or active_account()
    svc = _svc(acct)
    limit = None if not n else n
    out: list[Contact] = []
    page_token: str | None = None
    while True:
        page_size = LIST_PAGE_MAX if limit is None else min(LIST_PAGE_MAX, limit - len(out))
        if page_size <= 0:
            break
        kwargs = {
            "readMask": OTHER_READ_MASK,
            "pageSize": page_size,
        }
        if page_token:
            kwargs["pageToken"] = page_token
        try:
            resp = svc.otherContacts().list(**kwargs).execute(num_retries=2)
        except HttpError as e:
            _handle(e, "other contacts list", account=acct, other=True)
        for person in resp.get("otherContacts") or []:
            out.append(_parse_person(person, source="other"))
            if limit is not None and len(out) >= limit:
                return out
        page_token = resp.get("nextPageToken")
        if not page_token:
            break
    return out
