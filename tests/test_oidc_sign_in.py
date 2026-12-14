"""Check the FastAPI routes for sign-in with an OpenID Connect provider."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.testclient import TestClient

from opendle.oidc import OidcClaimValue, OidcTransportError, VerifiedIdToken
from opendle.oidc_sign_in import (
    ExternalIdentity,
    OidcSignIn,
    SignInProvider,
    SignInRefused,
    google_provider,
    google_trusted_email,
    verified_email,
)
from opendle.passkey_fastapi import AuthStore, PasskeyAuth
from passkey_support import CONFIG, ORIGIN, FakeClock, MemoryStore
from test_oidc import (
    QueueOidcTransport,
    client,
    discovery_document,
    oidc_response,
    rsa_jwk,
    signed_token,
)

if TYPE_CHECKING:
    from collections.abc import Generator

    import httpx2

    from opendle.contracts import JsonObject

_STATE_COOKIE = "__Host-app_oidc"
_SESSION_COOKIE = "__Host-app_session"


class Site:
    """Hold one application with one test provider and recorded calls."""

    def __init__(self) -> None:
        """Mount the provider routes and a route that signs a user in."""
        self.transport = QueueOidcTransport([])
        self.store = MemoryStore()
        self.resolved: list[ExternalIdentity] = []
        self.linked: list[tuple[str, ExternalIdentity]] = []
        self.refusal: str | None = None
        self.auth = PasskeyAuth(
            config=CONFIG,
            store_factory=self._unit_of_work,
            cookie_prefix="app",
            clock=FakeClock(),
        )
        self.provider = SignInProvider(
            id="example",
            label="Example",
            client=client(self.transport),
            trusted_email=verified_email,
        )
        self.sign_in = OidcSignIn(
            auth=self.auth,
            providers=[self.provider],
            resolve_user=self._resolve,
            link_identity=self._link,
            cookie_prefix="app",
            secure=True,
            linked_path="/settings",
        )
        app = FastAPI()
        app.include_router(self.sign_in.router(), prefix="/auth/oidc")

        @app.post("/test-sign-in")
        def test_sign_in(  # pyright: ignore[reportUnusedFunction]
            request: Request, response: Response
        ) -> None:
            self.auth.sign_in("user-1", request, response)

        self.client = TestClient(app, base_url=ORIGIN, follow_redirects=False)

    @contextmanager
    def _unit_of_work(self) -> Generator[AuthStore]:
        yield self.store

    def _resolve(self, identity: ExternalIdentity) -> str:
        if self.refusal is not None:
            raise SignInRefused(self.refusal)
        self.resolved.append(identity)
        return "user-1"

    def _link(self, user_id: str, identity: ExternalIdentity) -> None:
        if self.refusal is not None:
            raise SignInRefused(self.refusal)
        self.linked.append((user_id, identity))

    def start(self, intent: str = "sign-in") -> dict[str, list[str]]:
        """Start a flow and return the query of the provider URL."""
        self.transport.responses.append(oidc_response(discovery_document()))
        response = self.client.get(
            "/auth/oidc/example/start", params={"intent": intent}
        )
        assert response.status_code == HTTPStatus.SEE_OTHER
        return parse_qs(urlsplit(response.headers["location"]).query)

    def finish(
        self, query: dict[str, list[str]], claims: JsonObject | None = None
    ) -> httpx2.Response:
        """Answer as the provider and call the callback."""
        token_claims: JsonObject = {
            "nonce": query["nonce"][0],
            "email": "person@example.org",
            "email_verified": True,
            "name": " Person One ",
            "picture": "https://pictures.example.org/one.png",
        }
        token_claims.update(claims or {})
        self.transport.responses.extend(
            [
                oidc_response(discovery_document()),
                oidc_response(
                    {"keys": [rsa_jwk()]},
                    headers={"Content-Type": "application/jwk-set+json"},
                ),
                oidc_response({"id_token": signed_token(claims=token_claims)}),
            ]
        )
        return self.client.get(
            "/auth/oidc/example/callback",
            params={"code": "one-code", "state": query["state"][0]},
        )


def test_start_sends_the_browser_to_the_provider_with_a_state_cookie() -> None:
    """The start route asks for the scopes and keeps the flow in a cookie."""
    site = Site()
    query = site.start()
    assert query["scope"] == ["openid email profile"]
    assert "prompt" not in query
    assert query["code_challenge_method"] == ["S256"]
    cookie = site.client.cookies[_STATE_COOKIE]
    assert query["state"][0] in cookie
    assert query["nonce"][0] in cookie
    assert [view.model_dump() for view in site.sign_in.views()] == [
        {"id": "example", "label": "Example"}
    ]


def test_callback_signs_the_user_in_and_ends_the_flow() -> None:
    """A valid answer gives the identity to the host and starts a session."""
    site = Site()
    query = site.start()
    response = site.finish(query)
    assert response.status_code == HTTPStatus.SEE_OTHER
    assert response.headers["location"] == "/"
    assert response.headers["cache-control"] == "no-store"
    assert _SESSION_COOKIE in site.client.cookies
    assert _STATE_COOKIE not in site.client.cookies
    [identity] = site.resolved
    assert (identity.provider, identity.issuer, identity.subject) == (
        "example",
        "https://identity.example.test",
        "allowed-subject",
    )
    assert identity.email == identity.trusted_email == "person@example.org"
    assert identity.name == "Person One"
    assert identity.picture == "https://pictures.example.org/one.png"
    # The state is good for one callback.
    again = site.client.get(
        "/auth/oidc/example/callback",
        params={"code": "one-code", "state": query["state"][0]},
    )
    assert again.headers["location"] == "/#sign-in=expired"


def test_callback_keeps_unverified_and_unsafe_claims_out() -> None:
    """An address without verification and a non-HTTPS picture are absent."""
    site = Site()
    site.finish(
        site.start(),
        {"email_verified": False, "picture": "http://pictures.example.org/a.png"},
    )
    [identity] = site.resolved
    assert identity.email is None
    assert identity.trusted_email is None
    assert identity.picture is None


@pytest.mark.parametrize(
    ("params", "location"),
    [
        ({"error": "access_denied"}, "/#sign-in=cancelled"),
        ({"error": "server_error"}, "/#sign-in=failed"),
        ({}, "/#sign-in=failed"),
    ],
)
def test_callback_reports_a_provider_error(
    params: dict[str, str], location: str
) -> None:
    """A provider error or a missing code ends the flow with a result code."""
    site = Site()
    query = site.start()
    response = site.client.get(
        "/auth/oidc/example/callback", params={"state": query["state"][0], **params}
    )
    assert response.headers["location"] == location
    assert _STATE_COOKIE not in site.client.cookies


def test_callback_refuses_a_wrong_or_missing_state() -> None:
    """Another state or a missing cookie does not exchange the code."""
    site = Site()
    site.start()
    response = site.client.get(
        "/auth/oidc/example/callback", params={"code": "one-code", "state": "other"}
    )
    assert response.headers["location"] == "/#sign-in=expired"
    assert site.transport.responses == []
    missing = site.client.get("/auth/oidc/example/callback", params={"code": "c"})
    assert missing.headers["location"] == "/#sign-in=expired"


def test_callback_reports_a_token_that_is_not_valid() -> None:
    """A wrong nonce gives `failed` and no session."""
    site = Site()
    response = site.finish(site.start(), {"nonce": "A" * 43})
    assert response.headers["location"] == "/#sign-in=failed"
    assert _SESSION_COOKIE not in site.client.cookies
    assert site.resolved == []


def test_start_reports_a_discovery_failure() -> None:
    """The browser goes back with `failed` when the provider is not available."""
    site = Site()
    site.transport.responses.append(OidcTransportError("down"))
    response = site.client.get("/auth/oidc/example/start")
    assert response.headers["location"] == "/#sign-in=failed"


def test_unknown_provider_is_not_found() -> None:
    """Only configured providers have routes."""
    site = Site()
    assert site.client.get("/auth/oidc/other/start").status_code == HTTPStatus.NOT_FOUND


def test_host_refusal_goes_to_the_page() -> None:
    """A `SignInRefused` code from the host goes to the fragment."""
    site = Site()
    site.refusal = "email-in-use"
    response = site.finish(site.start())
    assert response.headers["location"] == "/#sign-in=email-in-use"
    assert _SESSION_COOKIE not in site.client.cookies


def test_store_refusal_becomes_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    """A store that refuses the session, for example for a locked user."""
    site = Site()

    def refuse(*_args: object) -> None:
        raise HTTPException(status_code=403, detail="This account is locked.")

    monkeypatch.setattr(site.auth, "sign_in", refuse)
    response = site.finish(site.start())
    assert response.headers["location"] == "/#sign-in=refused"


def test_link_adds_the_identity_to_the_signed_in_user() -> None:
    """A link needs a session and goes back to the link page."""
    site = Site()
    site.client.post(
        "/test-sign-in", headers={"origin": ORIGIN, "sec-fetch-site": "same-origin"}
    )
    response = site.finish(site.start("link"))
    assert response.headers["location"] == "/settings#sign-in=linked"
    [(user_id, identity)] = site.linked
    assert (user_id, identity.subject) == ("user-1", "allowed-subject")
    site.refusal = "identity-in-use"
    refused = site.finish(site.start("link"))
    assert refused.headers["location"] == "/settings#sign-in=identity-in-use"


def test_link_without_a_session_reports_signed_out() -> None:
    """A link callback without a session adds nothing."""
    site = Site()
    response = site.finish(site.start("link"))
    assert response.headers["location"] == "/settings#sign-in=signed-out"
    assert site.linked == []


def _token(claims: dict[str, OidcClaimValue]) -> VerifiedIdToken:
    now = datetime(2026, 8, 25, 10, tzinfo=UTC)
    return VerifiedIdToken(
        issuer="https://accounts.google.com",
        subject="1",
        audiences=("client",),
        issued_at=now,
        expires_at=now + timedelta(minutes=5),
        claims=claims,
    )


@pytest.mark.parametrize(
    ("claims", "trusted"),
    [
        ({"email": "a@gmail.com", "email_verified": True}, "a@gmail.com"),
        (
            {"email": "a@Corp.example", "email_verified": True, "hd": "corp.example"},
            "a@Corp.example",
        ),
        ({"email": "a@outlook.example", "email_verified": True}, None),
        ({"email": "a@gmail.com", "email_verified": False}, None),
        ({"email": "a@gmail.com", "email_verified": "true"}, None),
        ({"email": "not an address", "email_verified": True}, None),
        ({"email_verified": True}, None),
    ],
)
def test_google_is_the_authority_for_gmail_and_workspace_addresses(
    claims: dict[str, OidcClaimValue], trusted: str | None
) -> None:
    """Only a verified address that Google hosts joins a known user."""
    assert google_trusted_email(_token(claims)) == trusted


def test_google_provider_asks_for_the_account_choice() -> None:
    """The Google preset uses the exact issuer and shows the account choice."""
    provider = google_provider(
        client_id="id.apps.googleusercontent.com",
        client_secret="secret",  # noqa: S106 - Test value.
        redirect_uri="https://app.example/auth/oidc/google/callback",
    )
    assert (provider.id, provider.label, provider.select_account) == (
        "google",
        "Google",
        True,
    )
    assert provider.scopes == ("email", "profile")
    assert "secret" not in repr(provider)


@pytest.mark.parametrize(
    "options",
    [
        {"signed_in_path": "https://other.example/"},
        {"linked_path": "//other.example/"},
        {"linked_path": "/settings#x"},
        {"result_fragment": "Sign In"},
    ],
)
def test_sign_in_refuses_unsafe_paths(options: dict[str, str]) -> None:
    """The pages after a flow are local paths."""
    site = Site()
    with pytest.raises(ValueError, match=r"must be a local path|result fragment"):
        OidcSignIn(
            auth=site.auth,
            providers=[],
            resolve_user=lambda _identity: "user",
            link_identity=lambda _user, _identity: None,
            cookie_prefix="app",
            secure=True,
            **options,  # pyright: ignore[reportArgumentType]
        )


def test_configuration_errors() -> None:
    """Provider IDs, duplicate providers and result codes are checked."""
    site = Site()
    with pytest.raises(ValueError, match="provider ID"):
        SignInProvider(id="Bad ID", label="Bad", client=site.provider.client)
    with pytest.raises(ValueError, match="its own ID"):
        OidcSignIn(
            auth=site.auth,
            providers=[site.provider, site.provider],
            resolve_user=lambda _identity: "user",
            link_identity=lambda _user, _identity: None,
            cookie_prefix="app",
            secure=True,
        )
    with pytest.raises(ValueError, match="result code"):
        SignInRefused("Not Valid")
