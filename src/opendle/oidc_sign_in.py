"""Optional FastAPI routes for sign-in with an OpenID Connect provider.

The module joins `opendle.oidc` to `opendle.passkey_fastapi.PasskeyAuth`. A
provider such as Google proves an identity; the host maps the identity to
its user and `PasskeyAuth.sign_in` starts the browser session.

The flow keeps its state, nonce, and PKCE verifier in one short `__Host-`
cookie, so it needs no server storage. The host owns the account policy:
which identity opens which user, account creation, and identity links.
"""

# FastAPI keeps the route functions; no other code calls them.
# pyright: reportUnusedFunction=false

import hmac
import logging
import re
import secrets
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel

from opendle.oidc import (
    OidcClaimValue,
    OidcClient,
    OidcError,
    OidcTransport,
    VerifiedIdToken,
)

if TYPE_CHECKING:
    from opendle.passkey_fastapi import PasskeyAuth

__all__ = [
    "GOOGLE_ISSUER",
    "ExternalIdentity",
    "IdentityLinker",
    "OidcSignIn",
    "SignInIntent",
    "SignInProvider",
    "SignInProviderView",
    "SignInRefused",
    "SignInResolver",
    "TrustedEmail",
    "google_provider",
    "google_trusted_email",
    "verified_email",
]

GOOGLE_ISSUER = "https://accounts.google.com"
"""The exact issuer of Google identity tokens."""

type SignInIntent = Literal["sign-in", "link"]
"""`sign-in` starts a session. `link` adds the identity to the signed-in user."""

type TrustedEmail = Callable[[VerifiedIdToken], str | None]
"""Return the address that the provider is the authority for, or `None`."""

_LOG = logging.getLogger("opendle.oidc_sign_in")
_STATE_SECONDS = 600
_NAME = re.compile(r"[a-z][a-z0-9-]{0,31}")
_EMAIL = re.compile(r"[^@\s]{1,64}@[^@\s]{1,252}\.[^@\s]{1,63}")
_MAXIMUM_EMAIL_CHARACTERS = 254
_MAXIMUM_NAME_CHARACTERS = 200
_MAXIMUM_PICTURE_CHARACTERS = 2_000
_INTENTS: frozenset[str] = frozenset({"sign-in", "link"})
_COOKIE_PARTS = 5


class SignInRefused(Exception):  # noqa: N818 - The name states the result.
    """Stop a sign-in or a link with a result code for the browser.

    The code goes to the page in the URL fragment, for example
    `/#sign-in=email-in-use`. Use lowercase letters, digits and hyphens.
    """

    def __init__(self, code: str) -> None:
        """Keep the result code.

        Raises:
            ValueError: If the code has other characters or is too long.

        """
        if _NAME.fullmatch(code) is None:
            msg = "A sign-in result code has lowercase letters, digits and hyphens."
            raise ValueError(msg)
        super().__init__(code)
        self.code = code


@dataclass(frozen=True, slots=True)
class ExternalIdentity:
    """Describe a verified identity of a provider.

    `issuer` and `subject` together identify the person; an address can
    change. `email` is an address that the provider verified. Use
    `trusted_email` only to join the identity to a known user with that
    address: the provider is its authority now.
    """

    provider: str
    issuer: str
    subject: str
    email: str | None
    trusted_email: str | None
    name: str
    picture: str | None
    claims: Mapping[str, OidcClaimValue] = field(repr=False)


type SignInResolver = Callable[[ExternalIdentity], str]
"""Return the user ID for an identity, or raise `SignInRefused`."""

type IdentityLinker = Callable[[str, ExternalIdentity], None]
"""Add an identity to a signed-in user, or raise `SignInRefused`."""


def verified_email(token: VerifiedIdToken) -> str | None:
    """Return the `email` claim when `email_verified` is true."""
    email = token.claims.get("email")
    if (
        token.claims.get("email_verified") is not True
        or not isinstance(email, str)
        or len(email) > _MAXIMUM_EMAIL_CHARACTERS
        or _EMAIL.fullmatch(email) is None
    ):
        return None
    return email


def google_trusted_email(token: VerifiedIdToken) -> str | None:
    """Return a verified address that Google is the authority for.

    Google is the authority for a `gmail.com` address and for an address of
    the Google Workspace domain in the `hd` claim. Google verified other
    addresses one time only, so their owner can be another person now.
    """
    email = verified_email(token)
    if email is None:
        return None
    domain = email.rpartition("@")[2].lower()
    hosted_domain = token.claims.get("hd")
    if domain == "gmail.com" or (
        isinstance(hosted_domain, str) and domain == hosted_domain.lower()
    ):
        return email
    return None


@dataclass(frozen=True, slots=True)
class SignInProvider:
    """Describe one provider for sign-in.

    `id` is the route segment and the value in `ExternalIdentity.provider`.
    `scopes` come after `openid`. `trusted_email` selects the address that
    can join a known user.
    """

    id: str
    label: str
    client: OidcClient = field(repr=False)
    scopes: tuple[str, ...] = ("email", "profile")
    trusted_email: TrustedEmail = lambda _token: None
    select_account: bool = False

    def __post_init__(self) -> None:
        """Check the route segment.

        Raises:
            ValueError: If the ID has other characters than lowercase letters,
                digits and hyphens.

        """
        if _NAME.fullmatch(self.id) is None:
            msg = "A provider ID has lowercase letters, digits and hyphens."
            raise ValueError(msg)


def google_provider(
    *,
    client_id: str,
    client_secret: str,
    redirect_uri: str,
    transport: OidcTransport | None = None,
) -> SignInProvider:
    """Return the Google provider with the scopes `openid email profile`.

    Register `redirect_uri` as an authorized redirect URI of a Google OAuth
    client of type "Web application". Google shows its account choice.
    """
    return SignInProvider(
        id="google",
        label="Google",
        client=OidcClient(
            issuer=GOOGLE_ISSUER,
            client_id=client_id,
            client_secret=client_secret,
            redirect_uri=redirect_uri,
            transport=transport,
        ),
        trusted_email=google_trusted_email,
        select_account=True,
    )


class SignInProviderView(BaseModel):
    """Describe a configured provider for the sign-in page."""

    id: str
    label: str


@dataclass(frozen=True, slots=True)
class _FlowState:
    provider: str
    intent: SignInIntent
    state: str
    nonce: str
    verifier: str

    def cookie(self) -> str:
        return (
            f"{self.provider}.{self.intent}.{self.state}.{self.nonce}.{self.verifier}"
        )

    @classmethod
    def parse(cls, value: str | None) -> _FlowState | None:
        parts = (value or "").split(".")
        if len(parts) != _COOKIE_PARTS or parts[1] not in _INTENTS:
            return None
        intent: SignInIntent = "link" if parts[1] == "link" else "sign-in"
        return cls(parts[0], intent, parts[2], parts[3], parts[4])


class OidcSignIn:
    """Supply the start and callback routes of the configured providers.

    Each route ends with a redirect to a page of the host. A failure adds a
    result code in the fragment: `cancelled`, `expired`, `failed`,
    `signed-out`, `refused`, or a code of `SignInRefused`. A link adds
    `linked`.
    """

    def __init__(  # noqa: PLR0913 - The host sets each page and callback.
        self,
        *,
        auth: PasskeyAuth,
        providers: Sequence[SignInProvider],
        resolve_user: SignInResolver,
        link_identity: IdentityLinker,
        cookie_prefix: str,
        secure: bool,
        signed_in_path: str = "/",
        linked_path: str = "/",
        result_fragment: str = "sign-in",
    ) -> None:
        """Configure the routes.

        `resolve_user` and `link_identity` run in a unit of work of the
        host. `signed_in_path` and `linked_path` are local paths: the
        browser goes to them after a sign-in and after a link.

        Raises:
            ValueError: If two providers have one ID or a path is not local.

        """
        ids = [provider.id for provider in providers]
        if len(set(ids)) != len(ids):
            msg = "Each sign-in provider needs its own ID."
            raise ValueError(msg)
        for path in (signed_in_path, linked_path):
            if not path.startswith("/") or path.startswith("//") or "#" in path:
                msg = "A sign-in page path must be a local path without a fragment."
                raise ValueError(msg)
        if _NAME.fullmatch(result_fragment) is None:
            msg = "The result fragment has lowercase letters, digits and hyphens."
            raise ValueError(msg)
        self._auth = auth
        self._providers = {provider.id: provider for provider in providers}
        self._resolve_user = resolve_user
        self._link_identity = link_identity
        self._secure = secure
        self._cookie = f"{'__Host-' if secure else ''}{cookie_prefix}_oidc"
        self._paths: dict[SignInIntent, str] = {
            "sign-in": signed_in_path,
            "link": linked_path,
        }
        self._fragment = result_fragment

    def views(self) -> list[SignInProviderView]:
        """Return the configured providers, for the sign-in page."""
        return [
            SignInProviderView(id=provider.id, label=provider.label)
            for provider in self._providers.values()
        ]

    def router(self) -> APIRouter:
        """Return `GET /{provider}/start` and `GET /{provider}/callback`.

        Mount the router so that the callback URL is the `redirect_uri` of
        each provider client.
        """
        router = APIRouter()

        @router.get("/{provider_id}/start", status_code=303)
        def start(
            provider_id: str,
            intent: Annotated[SignInIntent, Query()] = "sign-in",
        ) -> RedirectResponse:
            provider = self._provider(provider_id)
            client = provider.client
            try:
                metadata = client.discover()
            except OidcError as error:
                _LOG.warning("The %s discovery failed: %s", provider.id, error)
                return self._result(intent, "failed")
            flow = _FlowState(
                provider.id,
                intent,
                secrets.token_urlsafe(32),
                secrets.token_urlsafe(32),
                secrets.token_urlsafe(32),
            )
            response = RedirectResponse(
                client.authorization_url(
                    metadata,
                    state=flow.state,
                    nonce=flow.nonce,
                    code_verifier=flow.verifier,
                    scopes=provider.scopes,
                    prompt_select_account=provider.select_account,
                ),
                status_code=303,
            )
            self._set_cookie(response, flow.cookie(), _STATE_SECONDS)
            return response

        @router.get("/{provider_id}/callback", status_code=303)
        def callback(
            provider_id: str,
            request: Request,
            code: Annotated[str | None, Query(max_length=4000)] = None,
            state: Annotated[str | None, Query(max_length=100)] = None,
            error: Annotated[str | None, Query(max_length=100)] = None,
        ) -> RedirectResponse:
            provider = self._provider(provider_id)
            flow = _FlowState.parse(request.cookies.get(self._cookie))
            if (
                flow is None
                or flow.provider != provider.id
                or state is None
                or not hmac.compare_digest(state.encode(), flow.state.encode())
            ):
                return self._result("sign-in", "expired")
            if error is not None or code is None:
                return self._result(
                    flow.intent, "cancelled" if error == "access_denied" else "failed"
                )
            try:
                identity = _identity(provider, flow, code)
            except (OidcError, ValueError) as failure:
                _LOG.warning("The %s sign-in failed: %s", provider.id, failure)
                return self._result(flow.intent, "failed")
            try:
                if flow.intent == "link":
                    return self._link(identity, request)
                return self._sign_in(identity, request)
            except SignInRefused as refused:
                return self._result(flow.intent, refused.code)

        return router

    def _provider(self, provider_id: str) -> SignInProvider:
        provider = self._providers.get(provider_id)
        if provider is None:
            raise HTTPException(status_code=404, detail="Not found.")
        return provider

    def _sign_in(
        self, identity: ExternalIdentity, request: Request
    ) -> RedirectResponse:
        user_id = self._resolve_user(identity)
        response = self._redirect(self._paths["sign-in"])
        try:
            self._auth.sign_in(user_id, request, response)
        except HTTPException:
            # The store refuses a session, for example for a locked user.
            code = "refused"
            raise SignInRefused(code) from None
        return response

    def _link(self, identity: ExternalIdentity, request: Request) -> RedirectResponse:
        try:
            principal = self._auth.session_principal(request)
        except HTTPException:
            code = "signed-out"
            raise SignInRefused(code) from None
        self._link_identity(principal.user_id, identity)
        return self._result("link", "linked")

    def _result(self, intent: SignInIntent, code: str) -> RedirectResponse:
        return self._redirect(f"{self._paths[intent]}#{self._fragment}={code}")

    def _redirect(self, location: str) -> RedirectResponse:
        response = RedirectResponse(location, status_code=303)
        # Each answer ends the flow: a state is good for one callback.
        self._set_cookie(response, "", 0)
        response.headers["Cache-Control"] = "no-store"
        return response

    def _set_cookie(self, response: RedirectResponse, value: str, max_age: int) -> None:
        response.set_cookie(
            self._cookie,
            value,
            max_age=max_age,
            path="/",
            secure=self._secure,
            httponly=True,
            # The provider sends the browser back with a top-level GET.
            samesite="lax",
        )


def _identity(
    provider: SignInProvider, flow: _FlowState, code: str
) -> ExternalIdentity:
    client = provider.client
    metadata = client.discover()
    keys = client.fetch_signing_keys(metadata)
    token = client.verify_id_token(
        metadata,
        id_token=client.exchange_code(metadata, code=code, code_verifier=flow.verifier),
        expected_nonce=flow.nonce,
        signing_keys=keys,
    )
    email = verified_email(token)
    name = token.claims.get("name")
    picture = token.claims.get("picture")
    return ExternalIdentity(
        provider=provider.id,
        issuer=token.issuer,
        subject=token.subject,
        email=email,
        trusted_email=None if email is None else provider.trusted_email(token),
        name=name.strip()[:_MAXIMUM_NAME_CHARACTERS] if isinstance(name, str) else "",
        picture=picture
        if isinstance(picture, str)
        and picture.startswith("https://")
        and len(picture) <= _MAXIMUM_PICTURE_CHARACTERS
        else None,
        claims=token.claims,
    )
