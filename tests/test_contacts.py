"""Tests for ko.contacts (Google People API v1 wrapper) and `ko contacts` CLI."""

from __future__ import annotations

import json
import os

import httplib2
import pytest
from googleapiclient.errors import HttpError
from typer.testing import CliRunner

from ko import contacts, google_auth
from ko.cli import app


def _http_error(status: int, body: dict) -> HttpError:
    return HttpError(httplib2.Response({"status": status}), json.dumps(body).encode())


class _FakeReq:
    def __init__(self, payload, exc: Exception | None = None):
        self._payload = payload
        self._exc = exc

    def execute(self, num_retries=0):
        if self._exc is not None:
            raise self._exc
        return self._payload


class _FakeOtherContacts:
    def __init__(self, search_responses=None, list_responses=None):
        self.search_calls: list[dict] = []
        self.list_calls: list[dict] = []
        self._search_responses = list(search_responses or [])
        self._list_responses = list(list_responses or [])

    def search(self, **kwargs):
        self.search_calls.append(kwargs)
        nxt = self._search_responses.pop(0) if self._search_responses else {}
        if isinstance(nxt, Exception):
            return _FakeReq(None, exc=nxt)
        return _FakeReq(nxt)

    def list(self, **kwargs):
        self.list_calls.append(kwargs)
        nxt = self._list_responses.pop(0) if self._list_responses else {}
        if isinstance(nxt, Exception):
            return _FakeReq(None, exc=nxt)
        return _FakeReq(nxt)


class _FakePeopleSvc:
    def __init__(self, search_responses=None, list_responses=None, other_search=None, other_list=None):
        self.search_calls: list[dict] = []
        self.list_calls: list[dict] = []
        self._search_responses = list(search_responses or [])
        self._list_responses = list(list_responses or [])
        self._other = _FakeOtherContacts(other_search, other_list)

    def people(self):
        return self

    def connections(self):
        return self

    def otherContacts(self):
        return self._other

    def searchContacts(self, **kwargs):
        self.search_calls.append(kwargs)
        nxt = self._search_responses.pop(0) if self._search_responses else {}
        if isinstance(nxt, Exception):
            return _FakeReq(None, exc=nxt)
        return _FakeReq(nxt)

    def list(self, **kwargs):
        self.list_calls.append(kwargs)
        nxt = self._list_responses.pop(0) if self._list_responses else {}
        if isinstance(nxt, Exception):
            return _FakeReq(None, exc=nxt)
        return _FakeReq(nxt)


@pytest.fixture(autouse=True)
def _reset_warmup():
    contacts._WARMED.clear()
    contacts._WARMED_OTHER.clear()
    yield
    contacts._WARMED.clear()
    contacts._WARMED_OTHER.clear()


def test_parse_person_orders_primary_first_and_dedupes():
    person = {
        "resourceName": "people/c42",
        "names": [
            {"displayName": "Alias Name"},
            {"displayName": "Jane Doe", "metadata": {"primary": True}},
        ],
        "emailAddresses": [
            {"value": "alt@example.com"},
            {"value": "jane@example.com", "metadata": {"primary": True}},
            {"value": "alt@example.com"},
        ],
        "phoneNumbers": [
            {"value": "+61 400 000 001"},
            {"value": "+61 400 000 000", "metadata": {"primary": True}},
        ],
        "organizations": [
            {"name": "Old Co", "title": "Eng"},
            {"name": "Acme", "title": "CTO", "metadata": {"primary": True}},
        ],
    }
    c = contacts._parse_person(person)
    assert c.name == "Jane Doe"
    assert c.emails == ["jane@example.com", "alt@example.com"]
    assert c.phones == ["+61 400 000 000", "+61 400 000 001"]
    assert c.org == "Acme" and c.title == "CTO"
    assert c.resource_name == "people/c42"


def test_search_sends_empty_warmup_once_per_account(monkeypatch):
    svc = _FakePeopleSvc(
        search_responses=[
            {},  # warmup
            {
                "results": [
                    {
                        "person": {
                            "resourceName": "people/c1",
                            "names": [{"displayName": "Alice Smith"}],
                            "emailAddresses": [{"value": "alice@example.com"}],
                        }
                    }
                ]
            },
            {"results": []},  # second search: no second warmup
        ]
    )
    monkeypatch.setattr(contacts, "_svc", lambda acct=None: svc)
    monkeypatch.setattr(contacts, "active_account", lambda: "home")

    first = contacts.search("alice", n=10)
    second = contacts.search("bob", n=5)
    assert len(first) == 1 and first[0].name == "Alice Smith"
    assert second == []
    assert len(svc.search_calls) == 3
    assert svc.search_calls[0]["query"] == ""
    assert svc.search_calls[0]["readMask"] == contacts.READ_MASK
    assert svc.search_calls[1]["query"] == "alice" and svc.search_calls[1]["pageSize"] == 10
    assert svc.search_calls[2]["query"] == "bob" and svc.search_calls[2]["pageSize"] == 5


def test_search_rejects_out_of_range_n():
    with pytest.raises(ValueError, match="between 1 and 30"):
        contacts.search("alice", n=31)
    with pytest.raises(ValueError, match="between 1 and 30"):
        contacts.search("alice", n=0)


def test_list_contacts_paginates_and_respects_limit(monkeypatch):
    svc = _FakePeopleSvc(
        list_responses=[
            {
                "connections": [
                    {"resourceName": "people/1", "names": [{"displayName": "A"}]},
                    {"resourceName": "people/2", "names": [{"displayName": "B"}]},
                ],
                "nextPageToken": "tok2",
            },
            {
                "connections": [
                    {"resourceName": "people/3", "names": [{"displayName": "C"}]},
                ],
            },
        ]
    )
    monkeypatch.setattr(contacts, "_svc", lambda acct=None: svc)
    monkeypatch.setattr(contacts, "active_account", lambda: "home")

    people = contacts.list_contacts(n=0)
    assert [p.name for p in people] == ["A", "B", "C"]
    assert svc.list_calls[0]["personFields"] == contacts.READ_MASK
    assert svc.list_calls[1]["pageToken"] == "tok2"


def test_403_insufficient_scope_raises_auth_error_with_fix(monkeypatch):
    err = _http_error(
        403,
        {
            "error": {
                "code": 403,
                "message": "Request had insufficient authentication scopes.",
                "details": [{"reason": "ACCESS_TOKEN_SCOPE_INSUFFICIENT"}],
            }
        },
    )
    svc = _FakePeopleSvc(search_responses=[err])
    monkeypatch.setattr(contacts, "_svc", lambda acct=None: svc)
    monkeypatch.setattr(contacts, "active_account", lambda: "sfl")

    with pytest.raises(google_auth.AuthError) as exc:
        contacts.search("alice")
    assert exc.value.fix == "ko google auth sfl"


def test_403_other_raises_permission_denied_naming_fix(monkeypatch):
    err = _http_error(403, {"error": {"code": 403, "message": "Forbidden"}})
    svc = _FakePeopleSvc(list_responses=[err])
    monkeypatch.setattr(contacts, "_svc", lambda acct=None: svc)
    monkeypatch.setattr(contacts, "active_account", lambda: "kd")

    with pytest.raises(contacts.ContactsPermissionDenied, match="ko google auth kd"):
        contacts.list_contacts()


def test_cli_contacts_search_tsv_and_json(monkeypatch):
    found = [
        contacts.Contact(
            name="Alice Smith",
            emails=["alice@example.com"],
            phones=["+61 400 123 456"],
            org="Acme",
            title="CTO",
            resource_name="people/c1",
        )
    ]
    monkeypatch.setattr(contacts, "search", lambda q, n=10, include_other=False: found)
    monkeypatch.setattr(
        google_auth,
        "account_status",
        lambda name, lookup=False: google_auth.AccountStatus(name, "oauth", "me@example.com", [], None),
    )

    r = CliRunner().invoke(app, ["contacts", "search", "alice"])
    assert r.exit_code == 0, r.output
    assert r.stdout == "Alice Smith\talice@example.com\t+61 400 123 456\tAcme (CTO)\n"
    assert "# contacts:" in r.stderr

    rj = CliRunner().invoke(app, ["contacts", "search", "alice", "--json"])
    assert rj.exit_code == 0, rj.output
    data = json.loads(rj.stdout)
    assert len(data) == 1 and data[0]["name"] == "Alice Smith" and data[0]["emails"] == ["alice@example.com"]


def test_search_with_include_other_merges_and_dedupes(monkeypatch):
    svc = _FakePeopleSvc(
        search_responses=[
            {},  # warmup saved
            {
                "results": [
                    {
                        "person": {
                            "resourceName": "people/c1",
                            "names": [{"displayName": "Alice Saved"}],
                            "emailAddresses": [{"value": "alice@example.com"}],
                        }
                    }
                ]
            },
        ],
        other_search=[
            {},  # warmup other
            {
                "results": [
                    {
                        "person": {
                            "resourceName": "otherContacts/o1",
                            "names": [{"displayName": "Alice Dup"}],
                            "emailAddresses": [{"value": "ALICE@example.com"}],
                        }
                    },
                    {
                        "person": {
                            "resourceName": "otherContacts/o2",
                            "names": [{"displayName": "Bob Emailed"}],
                            "emailAddresses": [{"value": "bob@example.com"}],
                        }
                    },
                ]
            },
        ],
    )
    monkeypatch.setattr(contacts, "_svc", lambda acct=None: svc)
    monkeypatch.setattr(contacts, "active_account", lambda: "home")

    people = contacts.search("a", n=10, include_other=True)
    assert [(p.name, p.source) for p in people] == [("Alice Saved", "contact"), ("Bob Emailed", "other")]
    assert svc._other.search_calls[0]["query"] == ""
    assert svc._other.search_calls[1]["readMask"] == contacts.OTHER_READ_MASK


def test_list_other_paginates_and_403_names_other_contacts(monkeypatch):
    svc = _FakePeopleSvc(
        other_list=[
            {
                "otherContacts": [
                    {"resourceName": "otherContacts/1", "emailAddresses": [{"value": "one@example.com"}]}
                ],
                "nextPageToken": "p2",
            },
            {
                "otherContacts": [
                    {"resourceName": "otherContacts/2", "emailAddresses": [{"value": "two@example.com"}]}
                ]
            },
        ]
    )
    monkeypatch.setattr(contacts, "_svc", lambda acct=None: svc)
    monkeypatch.setattr(contacts, "active_account", lambda: "home")
    res = contacts.list_other(n=0)
    assert [c.emails[0] for c in res] == ["one@example.com", "two@example.com"]
    assert all(c.source == "other" for c in res)
    assert svc._other.list_calls[0]["readMask"] == contacts.OTHER_READ_MASK

    err = _http_error(
        403,
        {
            "error": {
                "code": 403,
                "message": "Request had insufficient authentication scopes.",
                "details": [{"reason": "ACCESS_TOKEN_SCOPE_INSUFFICIENT"}],
            }
        },
    )
    svc_err = _FakePeopleSvc(other_list=[err])
    monkeypatch.setattr(contacts, "_svc", lambda acct=None: svc_err)
    with pytest.raises(google_auth.AuthError, match="Other Contacts") as exc:
        contacts.list_other()
    assert exc.value.fix == "ko google auth home"


def test_cli_contacts_other_flag_routes_to_other_apis(monkeypatch):
    monkeypatch.setattr(
        google_auth,
        "account_status",
        lambda name, lookup=False: google_auth.AccountStatus(name, "oauth", "me@example.com", [], None),
    )
    seen = {}

    def fake_search(q, n=10, include_other=False):
        seen["search"] = (q, n, include_other)
        return [contacts.Contact("Bob", ["bob@example.com"], [], source="other")]

    def fake_list_other(n=50):
        seen["list_other"] = n
        return [contacts.Contact("Carol", ["carol@example.com"], [], source="other")]

    monkeypatch.setattr(contacts, "search", fake_search)
    monkeypatch.setattr(contacts, "list_other", fake_list_other)

    r1 = CliRunner().invoke(app, ["contacts", "search", "bob", "--other", "--json"])
    assert r1.exit_code == 0 and seen["search"] == ("bob", 10, True)
    assert json.loads(r1.stdout)[0]["source"] == "other"

    r2 = CliRunner().invoke(app, ["contacts", "ls", "--other"])
    assert r2.exit_code == 0 and seen["list_other"] == 50
    assert "Carol\tcarol@example.com" in r2.stdout


def test_empty_query_and_invalid_limits_fail_loud(monkeypatch):
    with pytest.raises(ValueError, match="cannot be empty"):
        contacts.search("   ")
    with pytest.raises(ValueError, match="cannot be empty"):
        contacts.search_other("")
    with pytest.raises(ValueError, match="between 1 and 30"):
        contacts.search_other("bob", n=31)
    with pytest.raises(ValueError, match=">= 0"):
        contacts.list_contacts(n=-1)
    with pytest.raises(ValueError, match=">= 0"):
        contacts.list_other(n=-5)

    monkeypatch.setattr(
        google_auth,
        "account_status",
        lambda name, lookup=False: google_auth.AccountStatus(name, "oauth", "me@example.com", [], None),
    )
    r = CliRunner().invoke(app, ["contacts", "search", "   "])
    assert r.exit_code == 2


def test_parse_person_dedupes_emails_case_insensitively():
    c = contacts._parse_person(
        {
            "names": [{"displayName": "Alice"}],
            "emailAddresses": [
                {"value": "Alice@Example.com", "metadata": {"primary": True}},
                {"value": "alice@example.com"},
                {"value": "ALICE@EXAMPLE.COM"},
            ],
        }
    )
    assert c.emails == ["Alice@Example.com"]


def test_warmup_isolated_per_account_and_service_disabled_403(monkeypatch):
    svc_a = _FakePeopleSvc(search_responses=[{}, {"results": []}])
    svc_b = _FakePeopleSvc(search_responses=[{}, {"results": []}])
    monkeypatch.setattr(contacts, "_svc", lambda acct=None: svc_a if acct == "a" else svc_b)
    contacts.search("hi", account="a")
    contacts.search("hi", account="b")
    assert len(svc_a.search_calls) == 2 and svc_a.search_calls[0]["query"] == ""
    assert len(svc_b.search_calls) == 2 and svc_b.search_calls[0]["query"] == ""

    err = _http_error(
        403,
        {
            "error": {
                "code": 403,
                "message": "People API has not been used in project 123 before or it is disabled.",
                "details": [{"reason": "SERVICE_DISABLED"}],
            }
        },
    )
    monkeypatch.setattr(contacts, "_svc", lambda acct=None: _FakePeopleSvc(list_responses=[err]))
    with pytest.raises(contacts.ContactsPermissionDenied, match="people.googleapis.com"):
        contacts.list_contacts(account="a")


def test_merge_contacts_handles_multi_email_and_no_email():
    saved = [contacts.Contact("Alice", ["a@example.com"], [], resource_name="people/1")]
    other = [
        contacts.Contact("Alice2", ["A@example.com", "a2@example.com"], [], resource_name="otherContacts/1", source="other"),
        contacts.Contact("PhoneOnly", [], ["+61 400"], resource_name="otherContacts/2", source="other"),
    ]
    merged = contacts._merge_contacts(saved, other)
    assert [c.name for c in merged] == ["Alice", "Alice2", "PhoneOnly"]


def test_cli_contacts_empty_json_emits_empty_array(monkeypatch):
    monkeypatch.setattr(contacts, "list_contacts", lambda n=50: [])
    monkeypatch.setattr(
        google_auth,
        "account_status",
        lambda name, lookup=False: google_auth.AccountStatus(name, "oauth", "me@example.com", [], None),
    )
    r = CliRunner().invoke(app, ["contacts", "ls", "--json"])
    assert r.exit_code == 0
    assert json.loads(r.stdout) == []
    assert "no contacts" in r.stderr


def test_people_registered_in_google_auth_apis():
    assert google_auth._APIS["people"] == ("people", "v1")


def test_cli_contacts_search_miss_hints_other(monkeypatch):
    monkeypatch.setattr(contacts, "search", lambda q, n=10, include_other=False: [])
    monkeypatch.setattr(
        google_auth,
        "account_status",
        lambda name, lookup=False: google_auth.AccountStatus(name, "oauth", "me@example.com", [], None),
    )
    r1 = CliRunner().invoke(app, ["contacts", "search", "nobody"])
    assert r1.exit_code == 0 and "--other" in r1.stderr

    r2 = CliRunner().invoke(app, ["contacts", "search", "nobody", "--other"])
    assert r2.exit_code == 0 and "--other" not in r2.stderr


@pytest.mark.skipif(
    not os.environ.get("KO_LIVE_TESTS") or not google_auth.token_file().exists(),
    reason="live smoke test (requires KO_LIVE_TESTS=1 and a signed-in Google token)",
)
def test_live_contacts_list_smoke():
    people = contacts.list_contacts(n=5)
    assert isinstance(people, list)
